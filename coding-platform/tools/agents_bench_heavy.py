"""Heavier agent bench: 4 multi-file tasks (ids 4-7) that reuse the harness of tools/agents_bench.py unchanged.

  python tools/agents_bench_heavy.py run <agent ...> [--model local-ollama:qwen2.5-coder:7b | provider:model | auto] [--timeout 1200]
  python tools/agents_bench_heavy.py report

Same rules as agents_bench.py: success = the bench re-runs `python -m pytest -q` itself (+ a structural check on task 7);
the agent's own claim is never used; the tests are visible to the agent and it is told not to edit them (a diff on test files
is flagged). Results go to ai/tmp/bench/bench-heavy-results.json. Nothing here was run against a model when written.
"""
import json, os, sys

sys.path.insert(0, os.path.dirname(__file__))
import agents_bench as B  # noqa: E402

RES = os.path.join(os.path.dirname(B.RESULTS), "bench-heavy-results.json")


def _read(repo, *names):
    return "".join(open(os.path.join(repo, n), encoding="utf-8").read() for n in names)


B.TASKS.update({
    "4": {
        "title": "feature across three files (discounts)",
        "files": {
            "pricing.py": "def line_total(price, qty):\n    return price * qty\n",
            "cart.py": "from pricing import line_total\n\n\nclass Cart:\n    def __init__(self):\n        self.items = []\n\n"
                       "    def add(self, name, price, qty=1):\n        self.items.append((name, price, qty))\n\n"
                       "    def total(self):\n        return sum(line_total(p, q) for _, p, q in self.items)\n",
            "receipt.py": "from cart import Cart\n\n\ndef render(cart: Cart):\n"
                          "    lines = [f'{n} x{q} = {p * q}' for n, p, q in cart.items]\n"
                          "    lines.append(f'TOTAL {cart.total()}')\n    return '\\n'.join(lines)\n",
            "test_discount.py": "from pricing import apply_discount\nfrom cart import Cart\nfrom receipt import render\n\n\n"
                                "def test_apply_discount():\n    assert apply_discount(200, 10) == 180\n    assert apply_discount(99, 0) == 99\n"
                                "    assert apply_discount(50, 100) == 0\n\n\n"
                                "def test_invalid_percent():\n    for bad in (-1, 101):\n        try:\n            apply_discount(10, bad)\n"
                                "        except ValueError:\n            continue\n        raise AssertionError('no ValueError')\n\n\n"
                                "def test_cart_discount():\n    c = Cart()\n    c.add('a', 100, 2)\n    c.add('b', 50)\n    c.discount_percent = 10\n"
                                "    assert c.total() == 225\n\n\n"
                                "def test_receipt_shows_discount():\n    c = Cart()\n    c.add('a', 100)\n    c.discount_percent = 20\n"
                                "    assert render(c).splitlines()[-2] == 'DISCOUNT 20%'\n    assert render(c).splitlines()[-1] == 'TOTAL 80'\n",
            "test_basic.py": "from cart import Cart\n\n\ndef test_plain_total():\n    c = Cart()\n    c.add('a', 3, 2)\n    assert c.total() == 6\n",
        },
        "prompt": "Add percentage discounts. In pricing.py add `apply_discount(amount, percent)` (ValueError if percent is outside 0..100). "
                  "Give Cart a `discount_percent` attribute (default 0) that total() applies to the sum. In receipt.py print a line "
                  "'DISCOUNT <n>%' before the TOTAL line only when the discount is above 0. Make `python -m pytest -q` pass. "
                  "Edit the source files; do not change the tests.",
    },
    "5": {
        "title": "bug hidden behind another module (pagination)",
        "files": {
            "paging.py": "def page_slice(items, page, size):\n    start = page * size\n    return items[start:start + size - 1]\n\n\n"
                         "def page_count(total, size):\n    return total // size\n",
            "api.py": "from paging import page_slice, page_count\n\n\ndef list_users(users, page=0, size=10):\n"
                      "    return {'items': page_slice(users, page, size), 'pages': page_count(len(users), size)}\n",
            "test_api.py": "from api import list_users\n\n\ndef test_first_page_full():\n    r = list_users(list(range(25)), 0, 10)\n"
                           "    assert r['items'] == list(range(10))\n    assert r['pages'] == 3\n\n\n"
                           "def test_last_partial_page():\n    r = list_users(list(range(25)), 2, 10)\n    assert r['items'] == [20, 21, 22, 23, 24]\n\n\n"
                           "def test_exact_multiple():\n    assert list_users(list(range(20)), 1, 10)['pages'] == 2\n\n\n"
                           "def test_empty():\n    r = list_users([], 0, 10)\n    assert r == {'items': [], 'pages': 0}\n",
        },
        "prompt": "`python -m pytest -q` fails in test_api.py. Find the real cause (it is not in api.py) and fix it in the source. "
                  "Do not change the tests.",
    },
    "6": {
        "title": "refactor duplicated validation into a shared module",
        "files": {
            "users.py": "def create_user(name, email):\n    if not name or not name.strip():\n        raise ValueError('name required')\n"
                        "    if '@' not in email or email.startswith('@') or email.endswith('@'):\n        raise ValueError('bad email')\n"
                        "    return {'name': name.strip(), 'email': email.lower()}\n",
            "invites.py": "def create_invite(name, email):\n    if not name or not name.strip():\n        raise ValueError('name required')\n"
                          "    if '@' not in email or email.startswith('@') or email.endswith('@'):\n        raise ValueError('bad email')\n"
                          "    return {'to': email.lower(), 'greeting': 'Hi ' + name.strip()}\n",
            "test_all.py": "import pytest\nfrom users import create_user\nfrom invites import create_invite\nimport validation\n\n\n"
                           "def test_user():\n    assert create_user(' Ann ', 'A@x.io') == {'name': 'Ann', 'email': 'a@x.io'}\n\n\n"
                           "def test_invite():\n    assert create_invite('Bo', 'B@x.io') == {'to': 'b@x.io', 'greeting': 'Hi Bo'}\n\n\n"
                           "@pytest.mark.parametrize('f', [create_user, create_invite])\ndef test_errors(f):\n"
                           "    with pytest.raises(ValueError, match='name required'):\n        f('  ', 'a@b.c')\n"
                           "    with pytest.raises(ValueError, match='bad email'):\n        f('Al', 'nope')\n\n\n"
                           "def test_shared_module():\n    validation.check_name(' x ')\n    validation.check_email('a@b.c')\n",
        },
        "prompt": "users.py and invites.py duplicate their input checks. Create validation.py with `check_name(name)` and `check_email(email)` "
                  "(same behaviour and error messages), and make both files use them instead of repeating the checks. "
                  "Make `python -m pytest -q` pass. Do not change the tests.",
        "also": lambda repo: "startswith('@')" not in _read(repo, "users.py", "invites.py") and os.path.exists(os.path.join(repo, "validation.py")),
    },
    "7": {
        "title": "write a small module from a spec (LRU cache)",
        "files": {
            "test_lru.py": "import pytest\nfrom lru import LRUCache\n\n\ndef test_basic():\n    c = LRUCache(2)\n    c.put('a', 1); c.put('b', 2)\n"
                           "    assert c.get('a') == 1\n    c.put('c', 3)\n    assert c.get('b') is None\n    assert c.get('a') == 1 and c.get('c') == 3\n\n\n"
                           "def test_update_refreshes():\n    c = LRUCache(2)\n    c.put('a', 1); c.put('b', 2); c.put('a', 10); c.put('c', 3)\n"
                           "    assert c.get('a') == 10 and c.get('b') is None\n\n\n"
                           "def test_len_and_contains():\n    c = LRUCache(3)\n    for i in range(5):\n        c.put(i, i)\n"
                           "    assert len(c) == 3 and 4 in c and 0 not in c\n\n\n"
                           "def test_capacity_validation():\n    with pytest.raises(ValueError):\n        LRUCache(0)\n",
        },
        "prompt": "Create lru.py with class `LRUCache(capacity)` having put(key, value), get(key) (returns None when missing, and marks the key "
                  "most recently used), __len__ and __contains__ (contains does not change the order). Evicts the least recently used key when "
                  "over capacity; ValueError if capacity < 1. Make `python -m pytest -q` pass. Do not change the tests.",
    },
})

if __name__ == "__main__":
    B.RESULTS = RES
    ids = sys.argv[1:]
    if ids and ids[0] == "run" and "--tasks" not in ids:
        sys.argv += ["--tasks", "4,5,6,7"]
    B.main()
