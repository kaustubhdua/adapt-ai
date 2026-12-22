"""Local OpenAI-compatible gateway that rotates between free LLM providers.

  python tools/gateway.py [--port 8787]
Point any OpenAI-compatible tool at it:  base URL http://127.0.0.1:8787/v1   api key = contents of <AI_HOME>\\run\\gateway-key.txt
(model "auto", or "local", "cloud", or "<provider>:<model>").

What it does (stdlib only):
  * tries providers in priority order (config/providers.json); skips ones with no key set
  * on 429 / quota / 5xx / timeout it puts that provider on a COOLDOWN (honours Retry-After, else exponential backoff,
    or until 00:00 UTC for daily quotas) and moves to the next one; when the cooldown ends it comes back by itself
  * counts its own requests per minute/day against each provider's published limits so it avoids hitting them
  * if everything is cooling down it WAITS (up to X-AI-Max-Wait seconds, default from config) and retries, so long
    jobs keep going instead of failing
  * daily budget (requests/tokens) that STOPS work when reached. It never switches to a paid service.
  * privacy: providers flagged trains_on_prompts are skipped unless AI_ALLOW_TRAINING_TIERS=1; AI_LOCAL_ONLY=1 forces local
Limits of the design (honest): failover happens BEFORE the first response byte. If a provider dies mid-stream, that one
reply is cut short and the client must retry. Models differ in quality and tool-calling ability between providers.
"""
import argparse, hmac, json, os, re, secrets, sys, threading, time, urllib.error, urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import AI_HOME, ROOT  # noqa: E402

RUN = os.path.join(AI_HOME, "run")
LOG = os.path.join(AI_HOME, "logs", "gateway.log")
BAD_STATUS_NO_COOLDOWN = {400, 404, 413, 422}   # request/model problem: just try the next provider
LOOPBACK = re.compile(r"^https?://(127\.0\.0\.1|localhost|\[::1\])[:/]")


def utc_midnight_after(ts):
    d = datetime.fromtimestamp(ts, timezone.utc)
    return datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp() + 86400


def day_key(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


class Pool:
    """All routing state. Pure logic + injectable clock so it can be unit-tested without a network."""

    def __init__(self, cfg, env=None, now=time.time, state_path=None):
        self.cfg, self.env, self.now = cfg, (os.environ if env is None else env), now
        self.lock = threading.RLock()
        self.state_path = state_path
        self.st = {}      # per provider
        self.usage = {"day": "", "requests": 0, "tokens": 0}
        self.events = []          # recent switches, newest last, shown in the UI
        self.last_ok = None
        self.models = {}  # name -> (ts, [ids])
        self.bad_models = {}  # (provider, model) -> until
        if state_path and os.path.exists(state_path):
            try:
                d = json.load(open(state_path, encoding="utf-8"))
                self.st, self.usage = d.get("st", {}), d.get("usage", self.usage)
            except Exception:
                pass

    # ---- config helpers
    def providers(self):
        return self.cfg["providers"]

    def url(self, p):
        return re.sub(r"\$\{(\w+)\}", lambda m: self.env.get(m.group(1), ""), p["base_url"]).rstrip("/")

    def key(self, p):
        return self.env.get(p["key_env"], "") if p.get("key_env") else ""

    def usable(self, p):
        if p.get("local"):
            return True
        if not self.key(p) and not p.get("keyless"):
            return False
        # every ${VAR} in the base URL (e.g. Cloudflare account id) must be set
        return all(self.env.get(v) for v in re.findall(r"\$\{(\w+)\}", p["base_url"]))

    def s(self, name):
        return self.st.setdefault(name, {"cool_until": 0, "fails": 0, "hits": [], "day": "", "day_hits": 0, "reason": "", "ok": 0})

    def _roll_day(self, ts):
        k = day_key(ts)
        if self.usage["day"] != k:
            self.usage = {"day": k, "requests": 0, "tokens": 0}
        for s in self.st.values():
            if s["day"] != k:
                s["day"], s["day_hits"] = k, 0

    # ---- budget
    def budget_left(self):
        with self.lock:
            self._roll_day(self.now())
            b = self.cfg.get("budget", {})
            rq = int(self.env.get("AI_BUDGET_REQUESTS", b.get("requests_per_day", 0)) or 0)
            tk = int(self.env.get("AI_BUDGET_TOKENS", b.get("tokens_per_day", 0)) or 0)
            if rq and self.usage["requests"] >= rq:
                return f"daily request budget reached ({rq})"
            if tk and self.usage["tokens"] >= tk:
                return f"daily token budget reached ({tk})"
            return None

    # ---- eligibility
    def ready_at(self, p, ts):
        """Earliest time this provider may be tried (<= ts means now)."""
        s = self.s(p["name"])
        t = s["cool_until"]
        if p.get("rpm"):
            recent = [h for h in s["hits"] if h > ts - 60]
            if len(recent) >= p["rpm"]:
                t = max(t, min(recent) + 60)
        if p.get("rpd") and s["day"] == day_key(ts) and s["day_hits"] >= p["rpd"]:
            t = max(t, utc_midnight_after(ts))
        return t

    def candidates(self, mode="auto", local_only=False):
        """Providers allowed for this request, in priority order (strategy applied)."""
        allow_train = self.env.get("AI_ALLOW_TRAINING_TIERS") == "1"
        local_only = local_only or self.env.get("AI_LOCAL_ONLY") == "1" or mode == "local"
        out = []
        for p in self.providers():
            if not self.usable(p):
                continue
            if local_only and not p.get("local"):
                continue
            if mode == "cloud" and p.get("local"):
                continue
            if p.get("trains_on_prompts") and not allow_train:
                continue
            if p.get("spend_risk_level") and self.env.get("AI_ALLOW_SPEND_RISK") != "1":
                continue    # can bill after a free allowance and the gateway cannot cap it: opt in explicitly
            out.append(p)
        if self.cfg.get("strategy") == "local_first":
            out.sort(key=lambda p: 0 if p.get("local") else 1)
        return out

    def pick(self, mode="auto", local_only=False, exclude=()):
        """-> (provider|None, wait_seconds|None). wait is None when nothing could ever be used."""
        with self.lock:
            ts = self.now()
            self._roll_day(ts)
            cands = [c for c in self.candidates(mode, local_only) if c["name"] not in exclude]
            if not cands:
                return None, None
            soonest = None
            for p in cands:
                r = self.ready_at(p, ts)
                if r <= ts:
                    return p, 0
                soonest = r if soonest is None else min(soonest, r)
            return None, max(0.0, soonest - ts)

    # ---- outcomes
    def note_attempt(self, p):
        with self.lock:
            ts = self.now()
            s = self.s(p["name"])
            self._roll_day(ts)
            s["hits"] = [h for h in s["hits"] if h > ts - 60] + [ts]
            s["day_hits"] += 1
            self.usage["requests"] += 1

    def ok(self, p, tokens=0):
        with self.lock:
            s = self.s(p["name"])
            s.update(fails=0, reason="", ok=s.get("ok", 0) + 1)
            self.usage["tokens"] += int(tokens or 0)
            if self.last_ok and self.last_ok != p["name"]:
                self.add_event(self.now(), p["name"], f"switched to {p['name']}")
            self.last_ok = p["name"]
            self.save()

    def fail(self, p, status, retry_after=None, body=""):
        """Record a failure; returns a short reason string."""
        with self.lock:
            ts = self.now()
            s = self.s(p["name"])
            if status in BAD_STATUS_NO_COOLDOWN:
                s["reason"] = f"HTTP {status} (request/model issue, no cooldown)"
                return s["reason"]
            if p.get("local") and status == 0:
                # The local model is the last stop. A timeout there means the CPU is busy (long agent prompts take
                # minutes), not that it is down; cooling it would turn every request into a 429 with nobody left.
                s["reason"] = "local model busy or slow (timeout); no cooldown"
                self.add_event(ts, p["name"], f"{p['name']} timed out (busy), kept in rotation")
                self.save()
                return s["reason"]
            s["fails"] += 1
            f = min(s["fails"], 6)
            low = (body or "").lower()
            if status == 429:
                if retry_after:
                    wait = retry_after
                elif re.search(r"per day|daily|quota|exhaust", low):
                    wait = utc_midnight_after(ts) - ts
                else:
                    wait = min(60 * 2 ** (f - 1), 3600)
            elif status in (401, 403):
                wait, s["reason"] = 3600, f"HTTP {status} (check the {p.get('key_env')} key)"
            elif status == 402:
                wait = utc_midnight_after(ts) - ts
            else:  # 5xx, timeouts, connection errors (status 0)
                wait = min(30 * 2 ** (f - 1), 600)
            s["cool_until"] = ts + wait
            self.add_event(ts, p["name"], f"{p['name']} {'hit its limit' if status == 429 else 'failed (HTTP ' + str(status or 'network') + ')'}, resting {int(wait)}s")
            s["reason"] = s["reason"] if status in (401, 403) else f"HTTP {status or 'network error'}, cooling {int(wait)}s"
            self.save()
            return s["reason"]

    def add_event(self, ts, name, text):
        self.events.append({"t": ts, "provider": name, "text": text})
        del self.events[:-30]

    def mark_bad_model(self, p, model, seconds=3600):
        with self.lock:
            self.bad_models[(p["name"], model)] = self.now() + seconds

    def choose_model(self, p, ids):
        """Pick the preferred available model id for provider p from a list of ids."""
        ts = self.now()
        ids = [i for i in ids if self.bad_models.get((p["name"], i), 0) <= ts]
        if p.get("model_filter"):
            ids = [i for i in ids if re.search(p["model_filter"], i, re.I)]
        for pat in p.get("model_prefer", []):
            for i in ids:
                if re.search(pat, i, re.I):
                    return i
        return p.get("model") or None

    def status(self):
        with self.lock:
            ts = self.now()
            rows = []
            for p in self.providers():
                s = self.s(p["name"])
                cool = max(0, int(self.ready_at(p, ts) - ts))
                rows.append({"name": p["name"], "key_set": self.usable(p), "local": bool(p.get("local")),
                             "trains_on_prompts": bool(p.get("trains_on_prompts")),
                             "state": "no key" if not self.usable(p) else ("cooling" if cool else "ready"),
                             "retry_in_s": cool, "last": s.get("reason", ""), "ok": s.get("ok", 0), "today": s["day_hits"]})
            return {"providers": rows, "usage_today": dict(self.usage), "budget_left_msg": self.budget_left(),
                    "allow_training_tiers": self.env.get("AI_ALLOW_TRAINING_TIERS") == "1",
                    "local_only": self.env.get("AI_LOCAL_ONLY") == "1", "events": list(self.events), "now": ts}

    def save(self):
        if not self.state_path:
            return
        try:
            os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
            tmp = self.state_path + ".tmp"
            json.dump({"st": self.st, "usage": self.usage}, open(tmp, "w", encoding="utf-8"))
            os.replace(tmp, self.state_path)
        except OSError:
            pass


# ------------------------------------------------------------------ network side
def _opener(url):
    return urllib.request.build_opener(urllib.request.ProxyHandler({})) if LOOPBACK.match(url) else urllib.request.build_opener()


def list_models(pool, p):
    ts = pool.now()
    c = pool.models.get(p["name"])
    if c and ts - c[0] < 6 * 3600:
        return c[1]
    req = urllib.request.Request(pool.url(p) + "/models", headers=_headers(pool, p))
    try:
        with _opener(req.full_url).open(req, timeout=20) as r:
            ids = [m["id"] for m in json.load(r).get("data", [])]
    except Exception:
        ids = c[1] if c else []
    pool.models[p["name"]] = (ts, ids)
    return ids


def _headers(pool, p):
    h = {"Content-Type": "application/json", "User-Agent": "local-code-ai-gateway/1"}
    if pool.key(p):
        h["Authorization"] = "Bearer " + pool.key(p)
    return h


def log(line):
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
    except OSError:
        pass


def forward(pool, body, mode, local_only, max_wait, sleep=time.sleep):
    """Try providers until one answers. Returns (resp, provider, model) with an OPEN urllib response, or raises GatewayError."""
    deadline = pool.now() + max_wait
    tried = []
    forced = None
    if mode and ":" in mode and mode.split(":", 1)[0] in {p["name"] for p in pool.providers()}:
        forced = mode.split(":", 1)
    while True:
        why = pool.budget_left()
        if why:
            raise GatewayError(429, why + " - stopping on purpose (no paid spill-over)", 0, tried)
        tried_names = {t[0] for t in tried}
        if tried and not forced and not [c for c in pool.candidates(mode, local_only) if c["name"] not in tried_names]:
            cooling = any(pool.ready_at(c, pool.now()) > pool.now() for c in pool.candidates(mode, local_only))
            if not cooling:   # nobody is merely rate-limited: the request itself is the problem
                detail = ", ".join(f"{n}: {r}" for n, r in tried)
                raise GatewayError(502, f"every provider failed this request ({detail})", 0, tried)
            tried, tried_names = [], set()   # rate-limited everywhere: fall through to the wait-or-429 logic
        if forced:
            p = next(x for x in pool.providers() if x["name"] == forced[0])
            ready = pool.ready_at(p, pool.now())
            wait = max(0.0, ready - pool.now())
            p = p if wait == 0 and not tried else None
            if tried and wait == 0:
                raise GatewayError(502, f"{forced[0]} failed this request ({tried[-1][1]})", 0, tried)
        else:
            p, wait = pool.pick(mode, local_only, exclude=tried_names)
        if p is None:
            if wait is None:
                raise GatewayError(503, "no usable provider: set at least one API key env var (see config/providers.json) or run Ollama", 0, tried)
            if pool.now() + wait <= deadline:
                log(f"all providers cooling; waiting {wait:.0f}s")
                sleep(wait + 0.5)
                tried = []
                continue
            raise GatewayError(429, "all providers are rate-limited right now", int(wait) + 1, tried)
        model = forced[1] if forced else pool.choose_model(p, list_models(pool, p))
        if not model:
            pool.fail(p, 400, body="no model")
            tried.append((p["name"], "no matching model"))
            continue
        payload = dict(body, model=model)
        req = urllib.request.Request(pool.url(p) + "/chat/completions", data=json.dumps(payload).encode(), headers=_headers(pool, p), method="POST")
        pool.note_attempt(p)
        t0 = time.time()
        try:
            limit = os.environ.get("AI_LOCAL_TIMEOUT", "1800") if p.get("local") else os.environ.get("AI_UPSTREAM_TIMEOUT", "600")
            resp = _opener(req.full_url).open(req, timeout=float(limit))
            log(f"{p['name']} {model} 200 first-byte {time.time() - t0:.1f}s")
            return resp, p, model
        except urllib.error.HTTPError as e:
            txt = e.read()[:600].decode("utf-8", "replace")
            ra = e.headers.get("Retry-After")
            ra = int(float(ra)) if ra and re.match(r"^\d+(\.\d+)?$", ra) else None
            reason = pool.fail(p, e.code, ra, txt)
            if e.code == 404:
                pool.mark_bad_model(p, model)
            log(f"{p['name']} {model} {e.code} -> {reason}")
            tried.append((p["name"], reason))
        except Exception as e:  # timeout, DNS, refused
            reason = pool.fail(p, 0)
            log(f"{p['name']} {model} error {type(e).__name__} -> {reason}")
            tried.append((p["name"], reason))


class GatewayError(Exception):
    def __init__(self, status, msg, retry_after, tried):
        super().__init__(msg)
        self.status, self.msg, self.retry_after, self.tried = status, msg, retry_after, tried


# ------------------------------------------------------------------ OpenAI Responses API <-> chat/completions
def _text_of(content):
    """Responses content (string or list of input_text/output_text/text parts) -> plain text."""
    if isinstance(content, str):
        return content
    out = []
    for part in content or []:
        if isinstance(part, str):
            out.append(part)
        elif isinstance(part, dict) and isinstance(part.get("text"), str):
            out.append(part["text"])
    return "".join(out)


def responses_to_chat(req):
    """Translate a Responses API request body into a /chat/completions body (non-streaming; stream is handled by the caller)."""
    msgs = []
    if req.get("instructions"):
        msgs.append({"role": "system", "content": _text_of(req["instructions"])})
    inp = req.get("input")
    if isinstance(inp, str):
        msgs.append({"role": "user", "content": inp})
    for it in inp if isinstance(inp, list) else []:
        if not isinstance(it, dict):
            continue
        t = it.get("type") or ("message" if "role" in it else "")
        if t == "message":
            role = it.get("role", "user")
            role = "system" if role == "developer" else role
            msgs.append({"role": role, "content": _text_of(it.get("content"))})
        elif t == "function_call":
            call = {"id": it.get("call_id") or it.get("id") or "call_" + secrets.token_hex(6), "type": "function",
                    "function": {"name": it.get("name", ""), "arguments": it.get("arguments") or "{}"}}
            if msgs and msgs[-1]["role"] == "assistant" and msgs[-1].get("tool_calls"):
                msgs[-1]["tool_calls"].append(call)
            else:
                msgs.append({"role": "assistant", "content": None, "tool_calls": [call]})
        elif t == "function_call_output":
            out = it.get("output")
            msgs.append({"role": "tool", "tool_call_id": it.get("call_id", ""),
                         "content": out if isinstance(out, str) else json.dumps(out)})
        # reasoning / web_search_call / other item types have no chat equivalent: dropped
    body = {"messages": msgs, "stream": False}
    tools = [{"type": "function", "function": {k: v for k, v in (("name", t.get("name")), ("description", t.get("description")),
                                                                 ("parameters", t.get("parameters"))) if v is not None}}
             for t in req.get("tools") or [] if isinstance(t, dict) and t.get("type") == "function" and t.get("name")]
    if tools:
        body["tools"] = tools
        tc = req.get("tool_choice")
        if tc in ("auto", "none", "required"):
            body["tool_choice"] = tc
        elif isinstance(tc, dict) and tc.get("type") == "function" and tc.get("name"):
            body["tool_choice"] = {"type": "function", "function": {"name": tc["name"]}}
    if req.get("max_output_tokens"):
        body["max_tokens"] = int(req["max_output_tokens"])
    for k in ("temperature", "top_p"):
        if req.get(k) is not None:
            body[k] = req[k]
    return body


def chat_to_response(chat, model, rid=None, created=None):
    """Translate a (non-streaming) chat completion into a Responses API response object."""
    rid = rid or "resp_" + secrets.token_hex(12)
    msg = ((chat.get("choices") or [{}])[0].get("message")) or {}
    output = []
    text = msg.get("content")
    if isinstance(text, str) and text:
        output.append({"id": "msg_" + secrets.token_hex(8), "type": "message", "status": "completed", "role": "assistant",
                       "content": [{"type": "output_text", "text": text, "annotations": []}]})
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        cid = tc.get("id") or "call_" + secrets.token_hex(6)
        output.append({"id": "fc_" + secrets.token_hex(8), "type": "function_call", "status": "completed", "call_id": cid,
                       "name": fn.get("name", ""), "arguments": fn.get("arguments") or "{}"})
    u = chat.get("usage") or {}
    inp, out = int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0)
    return {"id": rid, "object": "response", "created_at": int(created or time.time()), "status": "completed", "model": model,
            "output": output, "error": None, "incomplete_details": None,
            "usage": {"input_tokens": inp, "input_tokens_details": {"cached_tokens": 0}, "output_tokens": out,
                      "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": int(u.get("total_tokens") or inp + out)}}


def response_sse(resp):
    """Yield (event_name, data_dict) for a completed response object, in the order Codex expects."""
    seq = [0]

    def ev(name, **d):
        d = {"type": name, "sequence_number": seq[0], **d}
        seq[0] += 1
        return name, d

    shell = dict(resp, status="in_progress", output=[], usage=None)
    yield ev("response.created", response=shell)
    yield ev("response.in_progress", response=shell)
    for i, item in enumerate(resp["output"]):
        if item["type"] == "message":
            part = item["content"][0]
            yield ev("response.output_item.added", output_index=i, item=dict(item, status="in_progress", content=[]))
            yield ev("response.content_part.added", item_id=item["id"], output_index=i, content_index=0,
                     part={"type": "output_text", "text": "", "annotations": []})
            yield ev("response.output_text.delta", item_id=item["id"], output_index=i, content_index=0, delta=part["text"])
            yield ev("response.output_text.done", item_id=item["id"], output_index=i, content_index=0, text=part["text"])
            yield ev("response.content_part.done", item_id=item["id"], output_index=i, content_index=0, part=part)
        else:
            yield ev("response.output_item.added", output_index=i, item=dict(item, status="in_progress", arguments=""))
            yield ev("response.function_call_arguments.delta", item_id=item["id"], output_index=i, delta=item["arguments"])
            yield ev("response.function_call_arguments.done", item_id=item["id"], output_index=i, arguments=item["arguments"])
        yield ev("response.output_item.done", output_index=i, item=item)
    yield ev("response.completed", response=resp)


# ------------------------------------------------------------------ streaming translators + Anthropic Messages API
def digest(chunk):
    """One chat.completion(.chunk) -> (text, [tool-call dicts], finish_reason, usage)."""
    ch = (chunk.get("choices") or [{}])[0] or {}
    d = ch.get("delta") or ch.get("message") or {}
    tcs = []
    for pos, tc in enumerate(d.get("tool_calls") or []):
        fn = tc.get("function") or {}
        tcs.append({"index": tc.get("index", pos), "id": tc.get("id") or "", "name": fn.get("name") or "", "args": fn.get("arguments") or ""})
    return d.get("content") or "", tcs, ch.get("finish_reason"), chunk.get("usage") or None


def chat_to_chunk(chat):
    """A whole (non-streaming) chat reply expressed as one stream chunk, so buffered replies reuse the streaming translators."""
    ch = (chat.get("choices") or [{}])[0] or {}
    m = ch.get("message") or {}
    delta = {"content": m.get("content") or ""}
    if m.get("tool_calls"):
        delta["tool_calls"] = [dict(tc, index=i) for i, tc in enumerate(m["tool_calls"])]
    return {"choices": [{"delta": delta, "finish_reason": ch.get("finish_reason") or ("tool_calls" if m.get("tool_calls") else "stop")}],
            "usage": chat.get("usage")}


_TC_TAG = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.S)
_TC_FENCE = re.compile(r"```(?:json|tool_call)?\s*(\{.*?\}|\[.*?\])\s*```", re.S)


def _as_calls(obj, names):
    """A parsed JSON value -> list of (name, args-dict) if it is one or more calls to the offered tools, else None."""
    items = obj if isinstance(obj, list) else [obj]
    out = []
    for it in items:
        if not isinstance(it, dict):
            return None
        if "function" in it and isinstance(it["function"], dict):   # {"type":"function","function":{...}}
            it = it["function"]
        name = it.get("name") or it.get("tool") or it.get("tool_name")
        args = it.get("arguments", it.get("parameters", it.get("args", it.get("input", {}))))
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                return None
        if name not in names or not isinstance(args, dict):
            return None
        out.append((name, args))
    return out or None


def recover_tool_calls(chat, tools):
    """Small local models (qwen2.5-coder via Ollama, measured 2026-12-16) often print a tool call as JSON text instead of a
    structured tool_call, so agents see plain text and edit nothing. When tools were offered and the reply has no tool_calls,
    turn text that is clearly a call to an offered tool into a real tool_call. Returns True if it changed `chat`."""
    names = {(t.get("function") or {}).get("name") or t.get("name") for t in (tools or []) if isinstance(t, dict)}
    names.discard(None)
    if not names:
        return False
    ch = (chat.get("choices") or [{}])[0] or {}
    m = ch.get("message") or {}
    text = m.get("content")
    if m.get("tool_calls") or not isinstance(text, str) or not text.strip():
        return False
    calls, rest = [], text
    for rx in (_TC_TAG, _TC_FENCE):
        for mt in rx.finditer(text):
            try:
                c = _as_calls(json.loads(mt.group(1)), names)
            except ValueError:
                c = None
            if c:
                calls += c
                rest = rest.replace(mt.group(0), "")
        if calls:
            break
    if not calls:
        s = text.strip()
        if s[:1] in "{[":
            try:
                c = _as_calls(json.loads(s), names)
            except ValueError:
                c = None
            if c:
                calls, rest = c, ""
    if not calls:
        return False
    m["tool_calls"] = [{"id": f"call_{int(time.time() * 1000)}_{i}", "type": "function",
                        "function": {"name": n, "arguments": json.dumps(a)}} for i, (n, a) in enumerate(calls)]
    m["content"] = rest.strip() or None
    m.setdefault("role", "assistant")
    ch["message"], ch["finish_reason"] = m, "tool_calls"
    return True


def debug_dump(tools, chat):
    """AI_GW_DEBUG=<file>: append offered tool names + the (repaired) reply, for diagnosing agents. Local file only, off by default."""
    path = os.environ.get("AI_GW_DEBUG")
    if not path:
        return
    names = [(t.get("function") or {}).get("name") for t in tools or [] if isinstance(t, dict)]
    msg = ((chat.get("choices") or [{}])[0] or {}).get("message") or {}
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"t": time.strftime("%H:%M:%S"), "tools": names, "reply": msg}) + "\n")


def _call_summary(chat):
    m = ((chat.get("choices") or [{}])[0] or {}).get("message") or {}
    out = []
    for tc in m.get("tool_calls") or []:
        fn = tc.get("function") or {}
        try:
            keys = sorted(json.loads(fn.get("arguments") or "{}"))
        except ValueError:
            keys = ["?"]
        out.append(f"{fn.get('name')}({','.join(keys)})")
    return " ".join(out)


def iter_chat_sse(resp):
    """Yield parsed chat chunks from an open upstream SSE response, as they arrive."""
    for raw in resp:
        line = raw.decode("utf-8", "replace").strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            return
        try:
            yield json.loads(data)
        except ValueError:
            continue


class _Stream:
    """Shared state: tool-call slots (an upstream index maps to one slot; a new id on the same index starts a new slot)."""

    def __init__(self):
        self.usage, self.finish, self.slots, self._map = {}, None, [], {}

    def _tool(self, tc):
        slot = self._map.get(tc["index"])
        if slot is not None and tc["id"] and slot["id"] and tc["id"] != slot["id"]:
            slot = None
        new = slot is None
        if new:
            slot = {"id": tc["id"] or "call_" + secrets.token_hex(6), "name": tc["name"], "args": ""}
            self._map[tc["index"]] = slot
            self.slots.append(slot)
        elif tc["name"] and not slot["name"]:
            slot["name"] = tc["name"]
        return slot, new

    def tokens(self):
        return int(self.usage.get("total_tokens") or 0)


class RespStream(_Stream):
    """chat chunks -> Responses API SSE events."""

    def __init__(self, model):
        super().__init__()
        self.model, self.rid, self.created = model, "resp_" + secrets.token_hex(12), int(time.time())
        self.seq, self.order, self.text = 0, [], None

    def ev(self, name, **d):
        d = {"type": name, "sequence_number": self.seq, **d}
        self.seq += 1
        return name, d

    def _shell(self, **kw):
        return {"id": self.rid, "object": "response", "created_at": self.created, "status": "in_progress", "model": self.model,
                "output": [], "error": None, "incomplete_details": None, "usage": None, **kw}

    def start(self):
        return [self.ev("response.created", response=self._shell()), self.ev("response.in_progress", response=self._shell())]

    def feed(self, chunk):
        text, tcs, fin, usage = digest(chunk)
        out = []
        if usage:
            self.usage = usage
        if fin:
            self.finish = fin
        if text:
            if self.text is None:
                self.text = {"id": "msg_" + secrets.token_hex(8), "idx": len(self.order), "text": ""}
                self.order.append(("text", self.text))
                out.append(self.ev("response.output_item.added", output_index=self.text["idx"], item={
                    "id": self.text["id"], "type": "message", "status": "in_progress", "role": "assistant", "content": []}))
                out.append(self.ev("response.content_part.added", item_id=self.text["id"], output_index=self.text["idx"], content_index=0,
                                   part={"type": "output_text", "text": "", "annotations": []}))
            self.text["text"] += text
            out.append(self.ev("response.output_text.delta", item_id=self.text["id"], output_index=self.text["idx"], content_index=0, delta=text))
        for tc in tcs:
            slot, new = self._tool(tc)
            if new:
                slot.update(idx=len(self.order), item_id="fc_" + secrets.token_hex(8))
                self.order.append(("tool", slot))
                out.append(self.ev("response.output_item.added", output_index=slot["idx"], item={
                    "id": slot["item_id"], "type": "function_call", "status": "in_progress", "call_id": slot["id"], "name": slot["name"], "arguments": ""}))
            if tc["args"]:
                slot["args"] += tc["args"]
                out.append(self.ev("response.function_call_arguments.delta", item_id=slot["item_id"], output_index=slot["idx"], delta=tc["args"]))
        return out

    def end(self):
        out, items = [], []
        for kind, o in self.order:
            if kind == "text":
                part = {"type": "output_text", "text": o["text"], "annotations": []}
                item = {"id": o["id"], "type": "message", "status": "completed", "role": "assistant", "content": [part]}
                out += [self.ev("response.output_text.done", item_id=o["id"], output_index=o["idx"], content_index=0, text=o["text"]),
                        self.ev("response.content_part.done", item_id=o["id"], output_index=o["idx"], content_index=0, part=part)]
            else:
                args = o["args"] or "{}"
                item = {"id": o["item_id"], "type": "function_call", "status": "completed", "call_id": o["id"], "name": o["name"], "arguments": args}
                out.append(self.ev("response.function_call_arguments.done", item_id=o["item_id"], output_index=o["idx"], arguments=args))
            out.append(self.ev("response.output_item.done", output_index=o["idx"], item=item))
            items.append(item)
        u = self.usage
        i, o_ = int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0)
        usage = {"input_tokens": i, "input_tokens_details": {"cached_tokens": 0}, "output_tokens": o_,
                 "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": int(u.get("total_tokens") or i + o_)}
        out.append(self.ev("response.completed", response=self._shell(status="completed", output=items, usage=usage)))
        return out


STOP_REASONS = {"stop": "end_turn", "length": "max_tokens", "tool_calls": "tool_use", "function_call": "tool_use", "content_filter": "end_turn"}


def _stop_reason(finish, has_tools):
    return "tool_use" if has_tools and finish in (None, "stop", "tool_calls") else STOP_REASONS.get(finish, "end_turn")


class AnthStream(_Stream):
    """chat chunks -> Anthropic Messages SSE events (one content block open at a time)."""

    def __init__(self, model):
        super().__init__()
        self.model, self.mid = model, "msg_" + secrets.token_hex(12)
        self.n, self.cur = 0, None     # blocks opened so far; the open block: ("text",) or ("tool", slot)

    def start(self):
        return [("message_start", {"type": "message_start", "message": {
            "id": self.mid, "type": "message", "role": "assistant", "model": self.model, "content": [], "stop_reason": None,
            "stop_sequence": None, "usage": {"input_tokens": 0, "output_tokens": 0}}})]

    def _close(self):
        out = []
        if self.cur:
            if self.cur[0] == "tool" and not self.cur[1]["args"]:
                out.append(("content_block_delta", {"type": "content_block_delta", "index": self.n - 1,
                                                    "delta": {"type": "input_json_delta", "partial_json": "{}"}}))
            out.append(("content_block_stop", {"type": "content_block_stop", "index": self.n - 1}))
            self.cur = None
        return out

    def feed(self, chunk):
        text, tcs, fin, usage = digest(chunk)
        out = []
        if usage:
            self.usage = usage
        if fin:
            self.finish = fin
        if text:
            if not self.cur or self.cur[0] != "text":
                out += self._close()
                out.append(("content_block_start", {"type": "content_block_start", "index": self.n, "content_block": {"type": "text", "text": ""}}))
                self.n += 1
                self.cur = ("text",)
            out.append(("content_block_delta", {"type": "content_block_delta", "index": self.n - 1, "delta": {"type": "text_delta", "text": text}}))
        for tc in tcs:
            slot, new = self._tool(tc)
            if new:
                out += self._close()
                out.append(("content_block_start", {"type": "content_block_start", "index": self.n, "content_block": {
                    "type": "tool_use", "id": slot["id"], "name": slot["name"], "input": {}}}))
                self.n += 1
                self.cur = ("tool", slot)
            if tc["args"] and self.cur and self.cur[0] == "tool" and self.cur[1] is slot:
                slot["args"] += tc["args"]
                out.append(("content_block_delta", {"type": "content_block_delta", "index": self.n - 1,
                                                    "delta": {"type": "input_json_delta", "partial_json": tc["args"]}}))
        return out

    def end(self):
        out = self._close()
        if not self.n:   # Anthropic clients expect at least one block
            out += [("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
                    ("content_block_stop", {"type": "content_block_stop", "index": 0})]
        u = self.usage
        out.append(("message_delta", {"type": "message_delta", "delta": {"stop_reason": _stop_reason(self.finish, bool(self.slots)), "stop_sequence": None},
                                      "usage": {"input_tokens": int(u.get("prompt_tokens") or 0), "output_tokens": int(u.get("completion_tokens") or 0)}}))
        out.append(("message_stop", {"type": "message_stop"}))
        return out


def _blocks_text(content):
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text")


def messages_to_chat(req):
    """Translate an Anthropic Messages request into a /chat/completions body (stream flag left to the caller)."""
    msgs = []
    sysm = _blocks_text(req.get("system"))
    if sysm:
        msgs.append({"role": "system", "content": sysm})
    for m in req.get("messages") or []:
        c = m.get("content")
        if isinstance(c, str):
            msgs.append({"role": m.get("role", "user"), "content": c})
            continue
        blocks = [b for b in c or [] if isinstance(b, dict)]
        if m.get("role") == "assistant":
            calls = [{"id": b.get("id") or "call_" + secrets.token_hex(6), "type": "function",
                      "function": {"name": b.get("name", ""), "arguments": json.dumps(b.get("input") or {})}}
                     for b in blocks if b.get("type") == "tool_use"]
            msg = {"role": "assistant", "content": _blocks_text(blocks) or (None if calls else "")}
            if calls:
                msg["tool_calls"] = calls
            msgs.append(msg)
        else:
            for b in blocks:       # tool results first: they answer the assistant's previous tool calls
                if b.get("type") == "tool_result":
                    msgs.append({"role": "tool", "tool_call_id": b.get("tool_use_id", ""), "content": _blocks_text(b.get("content"))})
            text = _blocks_text(blocks)
            if text or not any(b.get("type") == "tool_result" for b in blocks):
                msgs.append({"role": "user", "content": text})
    body = {"messages": msgs, "stream": False}
    tools = [{"type": "function", "function": {k: v for k, v in (("name", t.get("name")), ("description", t.get("description")),
                                                                 ("parameters", t.get("input_schema"))) if v is not None}}
             for t in req.get("tools") or [] if isinstance(t, dict) and t.get("name") and t.get("type") in (None, "custom")]
    if tools:
        body["tools"] = tools
        tc = req.get("tool_choice") or {}
        kind = tc.get("type") if isinstance(tc, dict) else tc
        if kind == "auto":
            body["tool_choice"] = "auto"
        elif kind == "any":
            body["tool_choice"] = "required"
        elif kind == "none":
            body["tool_choice"] = "none"
        elif kind == "tool" and tc.get("name"):
            body["tool_choice"] = {"type": "function", "function": {"name": tc["name"]}}
    if req.get("max_tokens"):
        body["max_tokens"] = int(req["max_tokens"])
    if req.get("stop_sequences"):
        body["stop"] = list(req["stop_sequences"])[:4]
    for k in ("temperature", "top_p"):
        if req.get(k) is not None:
            body[k] = req[k]
    return body


def chat_to_message(chat, model):
    """A (non-streaming) chat completion -> Anthropic Messages response object."""
    ch = (chat.get("choices") or [{}])[0] or {}
    m = ch.get("message") or {}
    content = [{"type": "text", "text": m["content"]}] if isinstance(m.get("content"), str) and m["content"] else []
    for tc in m.get("tool_calls") or []:
        fn = tc.get("function") or {}
        try:
            inp = json.loads(fn.get("arguments") or "{}")
        except ValueError:
            inp = {}
        content.append({"type": "tool_use", "id": tc.get("id") or "toolu_" + secrets.token_hex(6), "name": fn.get("name", ""), "input": inp})
    if not content:
        content = [{"type": "text", "text": ""}]
    u = chat.get("usage") or {}
    return {"id": "msg_" + secrets.token_hex(12), "type": "message", "role": "assistant", "model": model, "content": content,
            "stop_reason": _stop_reason(ch.get("finish_reason"), bool(m.get("tool_calls"))), "stop_sequence": None,
            "usage": {"input_tokens": int(u.get("prompt_tokens") or 0), "output_tokens": int(u.get("completion_tokens") or 0)}}


def estimate_tokens(req):
    return max(1, len(json.dumps({k: req.get(k) for k in ("system", "messages", "tools")}, ensure_ascii=False)) // 4)


# ------------------------------------------------------------------ http server
POOL = None
TOKEN = ""
PORT = 8787


class H(BaseHTTPRequestHandler):
    server_version = "LocalCodeAIGateway/1"

    def log_message(self, *a):
        pass

    def _json(self, code, obj, extra=None):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(data)

    def _drain(self):
        """Read an unwanted request body so the client sees our 401/403 instead of a connection reset."""
        try:
            self.rfile.read(min(int(self.headers.get("Content-Length", "0")), 1 << 20))
        except Exception:
            pass

    def _ok(self):
        if self.headers.get("Host", "") not in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
            self._drain()
            self._json(403, {"error": {"message": "bad Host header"}})
            return False
        auth = self.headers.get("Authorization", "") or self.headers.get("x-api-key", "")   # x-api-key: Anthropic SDK style
        if not (hmac.compare_digest(auth, "Bearer " + TOKEN) or hmac.compare_digest(auth, TOKEN)):
            self._drain()
            self._json(401, {"error": {"message": "missing/wrong gateway key (see run\\gateway-key.txt)"}})
            return False
        return True

    def do_GET(self):
        if not self._ok():
            return
        if self.path.startswith("/v1/models"):
            ids = ("auto", "local", "cloud")   # OpenAI list shape + the Anthropic fields Claude Code reads
            return self._json(200, {"object": "list", "has_more": False, "first_id": ids[0], "last_id": ids[-1],
                                    "data": [{"id": m, "object": "model", "owned_by": "gateway", "type": "model", "display_name": m,
                                              "created_at": "2025-01-01T00:00:00Z"} for m in ids]})
        if self.path.startswith("/status"):
            return self._json(200, POOL.status())
        self._json(404, {"error": {"message": "not found"}})

    def _err(self, anthropic, code, msg, extra=None, tried=None):
        if anthropic:
            kind = {429: "rate_limit_error", 401: "authentication_error", 400: "invalid_request_error", 404: "not_found_error"}.get(code, "api_error")
            return self._json(code, {"type": "error", "error": {"type": kind, "message": msg}}, extra)
        return self._json(code, {"error": {"message": msg, **({"tried": tried} if tried is not None else {})}}, extra)

    def _sse(self, name, data):
        self.wfile.write(f"event: {name}\ndata: {json.dumps(data)}\n\n".encode())
        self.wfile.flush()

    def _respond_translated(self, resp, p, model, want_stream, api, client_model, tools=None):
        """Answer a Responses / Messages request from the upstream chat reply: JSON, or SSE translated chunk by chunk."""
        hdr = {"X-AI-Provider": p["name"], "X-AI-Model": model}
        live = want_stream and "event-stream" in (resp.headers.get("Content-Type") or "")
        chat = None
        if not live:       # buffered: non-stream client, or upstream ignored stream=true
            try:
                chat = json.loads(resp.read())
            except Exception as e:
                log(f"{p['name']} bad/short reply for {api}: {type(e).__name__}")
                POOL.fail(p, 0)
                return self._err(api == "messages", 502, f"upstream {p['name']} sent an unreadable reply")
            finally:
                resp.close()
            if recover_tool_calls(chat, tools):
                log(f"{p['name']} {model}: tool call recovered from text: {_call_summary(chat)}")
            debug_dump(tools, chat)
            if not want_stream:
                POOL.ok(p, (chat.get("usage") or {}).get("total_tokens") or 0)
                return self._json(200, chat_to_message(chat, client_model) if api == "messages" else chat_to_response(chat, model), hdr)
        tr = AnthStream(client_model) if api == "messages" else RespStream(model)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        for k, v in hdr.items():
            self.send_header(k, v)
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            for e in tr.start():
                self._sse(*e)
            for chunk in (iter_chat_sse(resp) if live else [chat_to_chunk(chat)]):
                for e in tr.feed(chunk):
                    self._sse(*e)
            for e in tr.end():
                self._sse(*e)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            log(f"{p['name']} stream broke: {type(e).__name__}")
            POOL.fail(p, 0)
            return
        finally:
            resp.close()
        POOL.ok(p, tr.tokens())

    def _respond_chat_buffered(self, resp, p, model, want_stream, tools):
        """/v1/chat/completions with tools: read the whole upstream reply, repair a text tool call, then answer as JSON or replay as SSE."""
        try:
            chat = json.loads(resp.read())
        except Exception as e:
            log(f"{p['name']} bad/short reply for chat: {type(e).__name__}")
            POOL.fail(p, 0)
            return self._err(False, 502, f"upstream {p['name']} sent an unreadable reply")
        finally:
            resp.close()
        if recover_tool_calls(chat, tools):
            log(f"{p['name']} {model}: tool call recovered from text: {_call_summary(chat)}")
        debug_dump(tools, chat)
        POOL.ok(p, (chat.get("usage") or {}).get("total_tokens") or 0)
        hdr = {"X-AI-Provider": p["name"], "X-AI-Model": model}
        if not want_stream:
            return self._json(200, chat, hdr)
        c = chat_to_chunk(chat)
        c.update({"id": chat.get("id", "chatcmpl-gw"), "object": "chat.completion.chunk",
                  "created": chat.get("created", int(time.time())), "model": chat.get("model", model)})
        c["choices"][0]["index"] = 0
        d = c["choices"][0]["delta"]
        d["role"] = "assistant"
        if d.get("tool_calls") and not d.get("content"):
            d["content"] = None
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        for k, v in hdr.items():
            self.send_header(k, v)
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(b"data: " + json.dumps(c).encode() + b"\n\ndata: [DONE]\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self):
        if not self._ok():
            return
        path = self.path.split("?", 1)[0]
        api = {"/v1/chat/completions": "chat", "/v1/responses": "responses", "/v1/messages": "messages",
               "/v1/messages/count_tokens": "count"}.get(path)
        anth = api in ("messages", "count")
        if not api:
            return self._err(False, 404, "only /v1/chat/completions, /v1/responses and /v1/messages are supported")
        try:
            n = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(n) or b"{}")
            if not isinstance(body, dict):
                raise ValueError("body must be a JSON object")
        except Exception:
            return self._err(anth, 400, "bad JSON")
        if api == "count":
            return self._json(200, {"input_tokens": estimate_tokens(body)})
        want_stream = bool(body.get("stream"))
        client_model = body.get("model")
        if api != "chat":
            body = (responses_to_chat if api == "responses" else messages_to_chat)(body)
            body["model"] = client_model
            if want_stream:      # ask upstream to stream too, so we can translate chunk by chunk
                body["stream"], body["stream_options"] = True, {"include_usage": True}
        tools = body.get("tools")
        if tools and os.environ.get("AI_TOOL_RECOVERY", "1") != "0":
            # buffer tool requests so a tool call printed as text can be repaired before the client sees it
            body["stream"] = False
            body.pop("stream_options", None)
        mode = str(body.get("model") or "auto")
        if mode not in ("auto", "local", "cloud") and ":" not in mode:
            mode = "auto"     # e.g. claude-sonnet-4-5 sent by an Anthropic client
        max_wait = float(self.headers.get("X-AI-Max-Wait", POOL.cfg.get("max_wait_seconds_default", 120)))
        local_only = self.headers.get("X-AI-Local-Only") == "1"
        try:
            resp, p, model = forward(POOL, body, mode, local_only, max_wait)
        except GatewayError as e:
            extra = {"Retry-After": e.retry_after} if e.retry_after else {}
            return self._err(anth, e.status, e.msg, extra, e.tried)
        if api != "chat":
            return self._respond_translated(resp, p, model, want_stream, api, client_model or model, tools)
        if tools and not body.get("stream"):
            return self._respond_chat_buffered(resp, p, model, want_stream, tools)
        self.send_response(200)
        self.send_header("Content-Type", resp.headers.get("Content-Type", "application/json"))
        self.send_header("X-AI-Provider", p["name"])
        self.send_header("X-AI-Model", model)
        self.send_header("Connection", "close")
        self.end_headers()
        total = 0
        tail = b""
        try:
            while True:
                chunk = resp.read1(4096) if hasattr(resp, "read1") else resp.read(4096)
                if not chunk:
                    break
                total += len(chunk)
                tail = (tail + chunk)[-4000:]
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            log(f"{p['name']} stream broke: {type(e).__name__}")
            POOL.fail(p, 0)
        finally:
            resp.close()
        m = re.findall(rb'"total_tokens"\s*:\s*(\d+)', tail)
        POOL.ok(p, int(m[-1]) if m else total // 4)   # token count if the provider reported one, else a rough estimate


def load_token():
    t = os.environ.get("AI_GATEWAY_KEY", "")
    if t:
        return t
    f = os.path.join(RUN, "gateway-key.txt")
    os.makedirs(RUN, exist_ok=True)
    if os.path.exists(f):
        return open(f).read().strip()
    t = "lc-" + secrets.token_urlsafe(24)
    open(f, "w").write(t)
    return t


def main():
    global POOL, TOKEN, PORT
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--config", default=os.path.join(ROOT, "config", "providers.json"))
    ap.add_argument("--probe", action="store_true", help="list the models each keyed provider offers, then exit")
    a = ap.parse_args()
    PORT = a.port
    cfg = json.load(open(a.config, encoding="utf-8"))
    POOL = Pool(cfg, state_path=os.path.join(RUN, "gateway-state.json"))
    if a.probe:
        for p in POOL.providers():
            if not POOL.usable(p):
                print(f"- {p['name']}: no key ({p.get('key_env')} not set)")
                continue
            ids = list_models(POOL, p)
            print(f"- {p['name']}: {len(ids)} models; would pick: {POOL.choose_model(p, ids)}")
            print("    " + ", ".join(ids[:25]) + (" ..." if len(ids) > 25 else ""))
        return
    TOKEN = load_token()
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    print(f"gateway on http://127.0.0.1:{PORT}/v1   key file: {os.path.join(RUN, 'gateway-key.txt')}", flush=True)
    for r in POOL.status()["providers"]:
        print(f"  {r['name']:16} {r['state']}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
