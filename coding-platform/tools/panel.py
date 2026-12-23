"""Panel: several models answer a question on their own, then the platform checks where they agree, makes them
challenge each other, and writes one answer that says how sure it is.

Flow (each step is skipped when the time budget or the available models do not allow it):
  1. answer    every member answers alone, without seeing the others (a failed call is dropped, never counted)
  2. compare   the lead member groups the answers by their main claim; models of the same family count as ONE view
  3. challenge disagreement -> one round where each member sees the others and corrects or defends;
               agreement (or only one family) -> the lead member argues the agreed answer is wrong and says what would prove it
  4. combine   the lead member writes the final answer; the platform (not a model) sets how sure it is:
               high   = two or more families agree and the challenge did not break it
               medium = a majority of families agree, or agreement but the challenge raised a real doubt
               low    = no majority, or only one family answered (then it is one opinion, said plainly)

Pure logic with an injected `call(member, messages) -> str` so it is testable without models. tools/server.py wires
it to Ollama and the gateway and streams the events to the UI.
"""
import json
import re
import time

FAMILIES = ("qwen", "llama", "deepseek", "mistral", "mixtral", "codestral", "gemma", "glm", "kimi", "gpt-oss", "gpt",
            "phi", "granite", "minimax", "nemotron", "command", "hermes", "olmo", "starcoder")

ANSWER_RX = re.compile(r"^\s*[*_#>\s]*ANSWER[*_\s]*:[*_\s]*(.+?)[*_\s]*$", re.I | re.M)


def family(model):
    """Model family from its name: 'qwen2.5-coder:7b' -> 'qwen', 'groq / gpt-oss-120b' -> 'gpt-oss'. Unknown -> the name."""
    m = (model or "").lower().split("/")[-1].strip()
    for f in FAMILIES:
        if f in m:
            return f
    return m.split(":")[0] or "unknown"


def short_answer(text):
    """The ANSWER: line a member was asked to start with (else its first non-empty line)."""
    m = ANSWER_RX.search(text or "")
    if m:
        return m.group(1).strip()
    return next((ln.strip() for ln in (text or "").splitlines() if ln.strip()), "")


def _norm(s):
    return re.sub(r"[^a-z0-9.+\-]+", " ", (s or "").lower()).strip()


SOLVE = ("Answer the question on your own. Start with one line 'ANSWER: <the short answer>'. Then explain in at most "
         "120 words. If you are not sure, say exactly what you are unsure about. Do not invent facts about the code.")

GROUP = ("Several assistants answered the same question. Group them by their MAIN answer (ignore wording and extra "
         "detail). Reply with JSON only, no prose: {\"groups\": [[\"A\",\"C\"],[\"B\"]], \"disagreements\": [\"one short "
         "line per real point of disagreement\"], \"critical\": true|false}. 'critical' means at least one answer would "
         "lead the user to a wrong result. Answers whose short answers state different values are never in the same group.")

DEBATE = ("Other assistants answered the same question; their answers are below. Check them and your own answer for "
          "mistakes. Change your answer only if you find a real error. Start with 'ANSWER: <the short answer>', then "
          "say in at most 100 words what you checked and what changed.")

DOUBT = ("The answers below agree. Assume the agreed answer is WRONG. Give the strongest counterargument and the "
         "concrete check that would settle it (a test, a command, a line of code to read). Be honest: if the "
         "counterargument is weak, say so. End with exactly one line: 'VERDICT: holds' or 'VERDICT: fails'.")

COMBINE = ("Write the final answer for the user from the panel's work below. Start with 'ANSWER: <the short answer>'. "
           "Then explain in at most 200 words, using the strongest reasoning from the members. If members still "
           "disagree, give the leading answer and the main alternative, and say what would settle it. Do not mention "
           "the panel, members or the bracketed letters; speak directly to the user.")


def _letters(n):
    return [chr(ord("A") + i) for i in range(n)]


def _parse_json(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except ValueError:
        return None


def agreement(answers, groups=None):
    """answers: [{'label','family','answer'}]. groups: lists of labels with the same main answer (from the lead
    member), else grouped by exact normalised ANSWER line. Returns (share of families in the biggest group,
    labels of that group, number of distinct families). Families count once, so two Qwen sizes are one view."""
    fam_of = {a["label"]: a["family"] for a in answers}
    if not groups:
        by = {}
        for a in answers:
            by.setdefault(_norm(short_answer(a["answer"])), []).append(a["label"])
        groups = list(by.values())
    groups = [[g for g in grp if g in fam_of] for grp in groups if isinstance(grp, list)]
    text_of = {a["label"]: a["answer"] for a in answers}
    groups = [sub for grp in groups for sub in _split(grp, text_of)]   # a model's grouping never overrides a clear mismatch
    covered = {g for grp in groups for g in grp}
    groups += [[a["label"]] for a in answers if a["label"] not in covered]       # an answer the lead forgot is its own group
    fams = {a["family"] for a in answers}
    best = max(groups, key=lambda grp: (len({fam_of[g] for g in grp}), len(grp)), default=[])
    share = len({fam_of[g] for g in best}) / len(fams) if fams else 0.0
    return round(share, 2), best, len(fams)


def _stated(text):
    """(short answer, True if the member wrote an ANSWER: line)."""
    m = ANSWER_RX.search(text or "")
    return (_norm(m.group(1)), True) if m else (_norm(short_answer(text)), False)


def _contains(hay, needle):
    return bool(needle) and re.search(r"(?<![a-z0-9.\-])" + re.escape(needle) + r"(?![a-z0-9]|\.[0-9])", hay) is not None


def _claim(text):
    """The claim free text ends on, before any reasoning: 'Evaluates to 1, because 3 / -2 ...' -> 'evaluates to 1'.
    Reasoning and restated questions repeat other numbers, so only the end of the first sentence counts."""
    first = next((ln for ln in (text or "").splitlines() if ln.strip()), "")
    first = re.split(r"\.(?:\s|$)", first, maxsplit=1)[0]
    return _norm(re.split(r"\b(?:because|since)\b", first, maxsplit=1, flags=re.I)[0])


def same_claim(a, b):
    """False when two answers clearly say different things, True when they clearly say the same, None when only
    a model can tell (both are free text). Two short stated answers agree only if one contains the other ('2' is
    not in '2.5'); free text agrees with a stated answer only if its first claim ENDS with it ('prints 2' yes;
    'the integer division of 3 by -2, which is 1' does not confirm '-2')."""
    (sa, ka), (sb, kb) = _stated(a), _stated(b)
    if sa == sb:
        return True
    if ka and kb:
        if len(sa) <= 60 and len(sb) <= 60:
            return _contains(sa, sb) or _contains(sb, sa)
        return None
    if ka or kb:
        stated, claim = (sa, _claim(b)) if ka else (sb, _claim(a))
        if len(stated) > 60:
            return None
        return claim == stated or claim.endswith(" " + stated)
    return None


def _split(group, text_of):
    """Split a group the lead model made wherever two members clearly disagree (same_claim is False)."""
    subs = []
    for g in group:
        for sub in subs:
            if all(same_claim(text_of[g], text_of[o]) is not False for o in sub):
                sub.append(g)
                break
        else:
            subs.append([g])
    return subs


def confidence(share, n_families, doubt_holds, unclear=0):
    """How sure the final answer is, from rules the user can read (no model self-rating). `unclear` = members that
    never stated a short answer: they still count against agreement, and the reason says so instead of 'disagree'."""
    if unclear and share < 0.8:
        return "low", (f"{unclear} of {n_families} models did not give a clear answer, so nothing confirms this one"
                       if n_families - unclear <= 1 else f"{unclear} model(s) did not give a clear answer and the rest disagree")
    if n_families < 2:
        return "low", "only one model family answered, so this is a single opinion"
    if share >= 0.8 and doubt_holds is not False:
        return "high", f"all {n_families} model families agree" + (" and the challenge did not break it" if doubt_holds else "")
    if share >= 0.8:
        return "medium", "the models agree, but the challenge raised a real doubt"
    if share > 0.5:
        return "medium", "most model families agree; one disagrees"
    return "low", "the models disagree; the answer below gives the main alternative"


def run(question, members, call, emit=lambda e: None, context="", budget_s=300, clock=time.monotonic):
    """members: [{'id','model','family'?, 'strength'}]; the strongest is the lead (compares and writes the answer).
    call(member, messages) -> text (raise on failure). emit(event) gets progress events. Returns the result dict."""
    t0 = clock()
    members = sorted(members, key=lambda m: -m.get("strength", 0))
    for m in members:
        m.setdefault("family", family(m["model"]))
    lead = members[0] if members else None
    spent = []                                     # seconds per call, to decide whether another round fits

    def ask(m, system, user):
        s = clock()
        try:
            out = call(m, [{"role": "system", "content": system}, {"role": "user", "content": user}])
        finally:
            spent.append(clock() - s)
        return out or ""

    def fits(calls):
        avg = sum(spent) / len(spent) if spent else 30
        return clock() - t0 + avg * (calls + 1) <= budget_s         # +1 keeps room for the final answer

    q = question if not context else f"{question}\n\nRelevant code from the repository:\n{context}"
    emit({"stage": "answer", "members": [{"id": m["id"], "model": m["model"], "family": m["family"]} for m in members]})
    answers = []
    for m, label in zip(members, _letters(len(members))):
        if answers and not fits(1):
            emit({"stage": "skip", "member": m["id"], "why": "time budget"})
            continue
        try:
            text = ask(m, SOLVE, q)
        except Exception as e:                    # a failed call is dropped: it must not look like agreement
            emit({"stage": "failed", "member": m["id"], "error": str(e)[:200]})
            continue
        answers.append({"label": label, "id": m["id"], "model": m["model"], "family": m["family"], "answer": text})
        emit({"stage": "answered", "member": m["id"], "model": m["model"], "label": label, "answer": text,
              "short": short_answer(text)})
    if not answers:
        emit({"stage": "error", "error": "no model answered"})
        return {"ok": False, "error": "no model answered", "answers": []}
    lead = next(m for m in members if m["id"] in {a["id"] for a in answers})

    def compare(rows):
        groups, dis, critical = None, [], False
        if len({a["family"] for a in rows}) > 1 and fits(1):
            listing = "\n\n".join(f"[{a['label']}] short answer: {short_answer(a['answer'])[:200]}\n{a['answer'][:1500]}" for a in rows)
            try:
                j = _parse_json(ask(lead, GROUP, f"Question: {question}\n\n{listing}")) or {}
                groups, dis, critical = j.get("groups"), [str(d) for d in j.get("disagreements") or []][:5], bool(j.get("critical"))
            except Exception:
                pass
        share, best, nf = agreement(rows, groups)
        ev = {"stage": "compare", "agreement": share, "leading": best, "families": nf, "disagreements": dis, "critical": critical}
        emit(ev)
        return ev

    cmp_ = compare(answers)
    doubt, rounds = None, 1
    if (cmp_["agreement"] < 0.8 or cmp_["critical"]) and len(answers) > 1 and fits(len(answers) + 1):
        emit({"stage": "debate"})
        revised = []
        for a in answers:
            m = next(x for x in members if x["id"] == a["id"])
            others = "\n\n".join(f"[{o['label']}]\n{o['answer'][:1200]}" for o in answers if o is not a)
            try:
                text = ask(m, DEBATE, f"Question: {q}\n\nYour answer:\n{a['answer'][:1500]}\n\nOther answers:\n{others}")
                revised.append(dict(a, answer=text))
                emit({"stage": "revised", "member": a["id"], "label": a["label"], "answer": text, "short": short_answer(text)})
            except Exception as e:
                revised.append(a)
                emit({"stage": "failed", "member": a["id"], "error": str(e)[:200]})
        answers, rounds = revised, 2
        cmp_ = compare(answers)
    if cmp_["agreement"] >= 0.8 and fits(1):
        lead_ans = next(a for a in answers if a["label"] in cmp_["leading"])
        try:
            text = ask(lead, DOUBT, f"Question: {q}\n\nAgreed answer:\n{lead_ans['answer'][:1500]}")
            v = re.search(r"VERDICT:\s*(holds|fails)", text, re.I)
            doubt = {"text": text, "holds": (v.group(1).lower() == "holds") if v else None}
            emit({"stage": "doubt", "text": text, "holds": doubt["holds"]})
        except Exception as e:
            emit({"stage": "failed", "member": lead["id"], "error": str(e)[:200]})

    unclear = sum(1 for a in answers if not ANSWER_RX.search(a["answer"] or ""))
    level, why = confidence(cmp_["agreement"], cmp_["families"], doubt["holds"] if doubt else None, unclear)
    work = "\n\n".join(f"[{a['label']} — {a['family']}]\n{a['answer'][:1500]}" for a in answers)
    extra = ""
    if cmp_["disagreements"]:
        extra += "\n\nOpen disagreements:\n- " + "\n- ".join(cmp_["disagreements"])
    if doubt:
        extra += "\n\nChallenge to the agreed answer:\n" + doubt["text"][:1200]
    if len(answers) == 1:
        final = answers[0]["answer"]
    else:
        try:
            final = ask(lead, COMBINE, f"Question: {q}\n\nAnswers:\n{work}{extra}")
        except Exception as e:
            emit({"stage": "failed", "member": lead["id"], "error": str(e)[:200]})
            final = next(a for a in answers if a["label"] in cmp_["leading"])["answer"]
    final = re.sub(r"\[[A-Z](?:\s*[—-][^\]\n]{0,40})?\]", "another model", final)   # the user never saw the letters
    res = {"ok": True, "answer": final, "short": short_answer(final), "confidence": level, "why": why,
           "agreement": cmp_["agreement"], "families": cmp_["families"], "disagreements": cmp_["disagreements"],
           "doubt": doubt, "rounds": rounds, "calls": len(spent), "seconds": round(clock() - t0, 1),
           "answers": [{k: a[k] for k in ("label", "id", "model", "family")} | {"short": short_answer(a["answer"])} for a in answers]}
    emit({"stage": "final", **res})
    return res
