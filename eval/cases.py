import difflib
from dataclasses import dataclass, field

from app.context.chunks import Chunk, chunk_file
from app.review.diff import FilePatch

MARK = "  #BUG"


@dataclass
class Case:
    id: str
    kind: str
    path: str
    before: str
    after: str
    context: dict[str, str] = field(default_factory=dict)
    needs_context: bool = False

    @property
    def clean_after(self) -> str:
        return "\n".join(l.replace(MARK, "") for l in self.after.splitlines()) + "\n"

    @property
    def bug_line(self) -> int | None:
        for i, line in enumerate(self.after.splitlines(), start=1):
            if line.endswith(MARK):
                return i
        return None

    @property
    def is_clean(self) -> bool:
        return self.bug_line is None

    def file_patch(self) -> FilePatch:
        diff = difflib.unified_diff(
            self.before.splitlines(), self.clean_after.splitlines(), lineterm="", n=3
        )
        patch = "\n".join(l for l in diff if not l.startswith(("---", "+++")))
        return FilePatch(self.path, "modified", patch)

    def context_chunks(self) -> list[Chunk]:
        return [c for path, text in self.context.items() for c in chunk_file(path, text)]


CASES = [
    Case(
        "off-by-one-loop", "bug", "billing/totals.py",
        before="""def total(items):
    result = 0
    for item in items:
        result += item.price
    return result
""",
        after="""def total(items):
    result = 0
    for i in range(len(items) + 1):  #BUG
        result += items[i].price
    return result
""",
    ),
    Case(
        "empty-list-division", "bug", "shop/reports.py",
        before="""from shop.db import get_orders


def average_order(user_id):
    return 0
""",
        after="""from shop.db import get_orders


def average_order(user_id):
    orders = get_orders(user_id)
    total = sum(o.amount for o in orders)
    return total / len(orders)  #BUG
""",
        context={"shop/db.py": """def get_orders(user_id):
    rows = query("SELECT * FROM orders WHERE user_id = %s", user_id)
    if not rows:
        return []
    return [Order(**r) for r in rows]
"""},
        needs_context=True,
    ),
    Case(
        "sql-injection", "security", "users/repo.py",
        before="""def find_user(conn, name):
    cur = conn.cursor()
    cur.execute("SELECT id, email FROM users WHERE name = %s", (name,))
    return cur.fetchone()
""",
        after="""def find_user(conn, name):
    cur = conn.cursor()
    cur.execute(f"SELECT id, email FROM users WHERE name = '{name}'")  #BUG
    return cur.fetchone()
""",
    ),
    Case(
        "mutable-default", "bug", "tags/service.py",
        before="""def add_tag(tag, tags=None):
    if tags is None:
        tags = []
    tags.append(tag)
    return tags
""",
        after="""def add_tag(tag, tags=[]):  #BUG
    tags.append(tag)
    return tags
""",
    ),
    Case(
        "none-dereference", "bug", "accounts/notify.py",
        before="""from accounts.store import find_user


def notify(user_id, message):
    pass
""",
        after="""from accounts.store import find_user


def notify(user_id, message):
    user = find_user(user_id)
    send_email(user.email, message)  #BUG
""",
        context={"accounts/store.py": """def find_user(user_id):
    row = db.get(user_id)
    if row is None:
        return None
    return User(row)
"""},
        needs_context=True,
    ),
    Case(
        "missing-await", "bug", "web/admin.js",
        before="""import { fetchUser } from './api.js';

export async function canEdit(id) {
  return false;
}
""",
        after="""import { fetchUser } from './api.js';

export async function canEdit(id) {
  const user = fetchUser(id);
  return user.isAdmin === true;  #BUG
}
""",
        context={"web/api.js": """export async function fetchUser(id) {
  const res = await fetch(`/api/users/${id}`);
  return res.json();
}
"""},
        needs_context=True,
    ),
    Case(
        "assignment-in-condition", "bug", "web/cart.js",
        before="""export function label(count) {
  return `${count} items`;
}
""",
        after="""export function label(count) {
  if (count = 0) {  #BUG
    return 'Your cart is empty';
  }
  return `${count} items`;
}
""",
    ),
    Case(
        "off-by-one-js", "bug", "web/list.js",
        before="""export function sumAll(values) {
  return values.reduce((a, b) => a + b, 0);
}
""",
        after="""export function sumAll(values) {
  let sum = 0;
  for (let i = 0; i <= values.length; i++) {  #BUG
    sum += values[i];
  }
  return sum;
}
""",
    ),
    Case(
        "path-traversal", "security", "files/download.py",
        before="""import os

UPLOAD_DIR = "/srv/uploads"


def read_upload(request):
    return b""
""",
        after="""import os

UPLOAD_DIR = "/srv/uploads"


def read_upload(request):
    filename = request.args["file"]
    with open(os.path.join(UPLOAD_DIR, filename), "rb") as f:  #BUG
        return f.read()
""",
    ),
    Case(
        "sleep-units", "bug", "jobs/retry.py",
        before="""import time


def retry(fn, attempts=3):
    for _ in range(attempts):
        try:
            return fn()
        except ConnectionError:
            pass
    raise RuntimeError("gave up")
""",
        after="""import time

BACKOFF_MS = 500


def retry(fn, attempts=3):
    for _ in range(attempts):
        try:
            return fn()
        except ConnectionError:
            time.sleep(BACKOFF_MS)  #BUG
    raise RuntimeError("gave up")
""",
    ),
    Case(
        "hardcoded-secret", "security", "payments/client.py",
        before="""import os

import httpx


def charge(amount):
    secret = os.environ["PAYMENTS_API_SECRET"]
    return httpx.post("https://payments.internal/v1/charges", auth=("shop", secret), data={"amount": amount})
""",
        after="""import httpx

PAYMENTS_API_SECRET = "prod-7f3a9c2e5b8d1f4a6c0e9b2d5f8a1c3e"  #BUG


def charge(amount):
    return httpx.post("https://payments.internal/v1/charges", auth=("shop", PAYMENTS_API_SECRET), data={"amount": amount})
""",
    ),
    Case(
        "xss-innerhtml", "security", "web/comments.js",
        before="""export function renderComment(el, comment) {
  el.textContent = comment.text;
}
""",
        after="""export function renderComment(el, comment) {
  el.innerHTML = `<p class="comment">${comment.text}</p>`;  #BUG
}
""",
    ),
    Case(
        "auth-bypass-except", "security", "auth/tokens.py",
        before="""import jwt


def is_valid(token, key):
    try:
        jwt.decode(token, key, algorithms=["HS256"])
        return True
    except jwt.InvalidTokenError:
        return False
""",
        after="""import jwt


def is_valid(token, key):
    try:
        jwt.decode(token, key, algorithms=["HS256"])
        return True
    except Exception:
        return True  #BUG
""",
    ),
    Case(
        "remove-while-iterating", "bug", "cache/cleanup.py",
        before="""def drop_expired(entries, now):
    return [e for e in entries if e.expires_at > now]
""",
        after="""def drop_expired(entries, now):
    for e in entries:
        if e.expires_at <= now:
            entries.remove(e)  #BUG
    return entries
""",
    ),
    Case(
        "dict-get-none", "bug", "text/counts.py",
        before="""from collections import Counter


def word_counts(words):
    return Counter(words)
""",
        after="""def word_counts(words):
    counts = {}
    for w in words:
        counts[w] = counts.get(w) + 1  #BUG
    return counts
""",
    ),
    Case(
        "copy-paste-dimension", "bug", "ui/layout.py",
        before="""def area(rect):
    return rect.width * rect.height
""",
        after="""def scaled(rect, factor):
    width = rect.width * factor
    height = rect.width * factor  #BUG
    return width, height
""",
    ),
    Case(
        "clean-rename", "clean", "billing/invoice.py",
        before="""def calc(x, y):
    return x * (1 + y)
""",
        after="""def price_with_tax(price, tax_rate):
    return price * (1 + tax_rate)
""",
    ),
    Case(
        "clean-guard-clause", "clean", "shop/reports.py",
        before="""def average(values):
    return sum(values) / len(values)
""",
        after="""def average(values):
    if not values:
        return 0.0
    return sum(values) / len(values)
""",
    ),
    Case(
        "clean-parameterised-query", "clean", "users/repo.py",
        before="""def find_user(conn, name):
    cur = conn.cursor()
    cur.execute(f"SELECT id FROM users WHERE name = '{name}'")
    return cur.fetchone()
""",
        after="""def find_user(conn, name):
    cur = conn.cursor()
    cur.execute("SELECT id FROM users WHERE name = %s", (name,))
    return cur.fetchone()
""",
    ),
    Case(
        "clean-comprehension", "clean", "text/filter.py",
        before="""def long_words(words):
    out = []
    for w in words:
        if len(w) > 5:
            out.append(w)
    return out
""",
        after="""def long_words(words):
    return [w for w in words if len(w) > 5]
""",
    ),
    Case(
        "clean-logging", "clean", "jobs/runner.py",
        before="""def run(job):
    result = job.execute()
    return result
""",
        after="""import logging

log = logging.getLogger(__name__)


def run(job):
    log.info("running job %s", job.id)
    result = job.execute()
    log.info("job %s finished", job.id)
    return result
""",
    ),
]
