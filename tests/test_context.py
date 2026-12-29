import io
import tarfile

from app.context.chunks import chunk_file
from app.context.indexer import RepoIndexer, iter_repo_chunks
from app.context.retriever import ContextRetriever
from app.context.symbols import called_symbols
from app.github.client import GitHubClient
from app.review.diff import FilePatch
from app.store import MemoryStore
from tests.fakes import FakeEmbedder, github_api

import httpx

PY_SOURCE = '''import os


def get_orders(user_id):
    rows = db.query(user_id)
    if not rows:
        return []
    return rows


class Cart:
    def __init__(self):
        self.items = []

    @property
    def total(self):
        return sum(i.price for i in self.items)
'''

JS_SOURCE = """export async function fetchUser(id) {
  const res = await fetch(`/users/${id}`);
  return res.json();
}

const formatName = (user) => {
  return user.first + ' ' + user.last;
};

class Session {
  constructor() {}
}
"""


def make_tarball(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for path, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(f"monisha-shop-abc123/{path}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_python_chunks_by_function_and_class():
    chunks = {c.symbol: c for c in chunk_file("shop/db.py", PY_SOURCE)}
    assert set(chunks) == {"get_orders", "Cart", "__init__", "total"}
    g = chunks["get_orders"]
    assert (g.start_line, g.end_line) == (4, 8)
    assert "return []" in g.content
    assert chunks["total"].start_line == 15


def test_js_chunks_by_regex():
    chunks = {c.symbol: c for c in chunk_file("web/api.js", JS_SOURCE)}
    assert {"fetchUser", "formatName", "Session"} <= set(chunks)
    assert chunks["fetchUser"].start_line == 1


def test_broken_python_falls_back_to_regex_and_windows():
    assert [c.symbol for c in chunk_file("x.py", "def ok(:\n    pass\n")] == ["ok"]
    windows = chunk_file("data.txt", "\n".join(f"line {i}" for i in range(130)))
    assert [c.start_line for c in windows] == [1, 61, 121]


def test_called_symbols_from_added_lines():
    patch = "@@ -1,2 +1,4 @@\n def checkout(cart):\n-    pass\n+    orders = get_orders(cart.user_id)\n+    if len(orders) > 0: send_receipt(orders)\n+    def helper(): pass\n+    helper()"
    assert called_symbols([FilePatch("a.py", "modified", patch)]) == ["get_orders", "send_receipt"]


def test_iter_repo_chunks_reads_code_and_skips_junk():
    tar = make_tarball({
        "shop/db.py": PY_SOURCE,
        "web/api.js": JS_SOURCE,
        "README.md": "# hi",
        "node_modules/lib/index.js": "function x() {}",
    })
    paths = {c.path for c in iter_repo_chunks(tar)}
    assert paths == {"shop/db.py", "web/api.js"}


def test_indexer_indexes_once_per_commit_and_retriever_finds_symbols():
    store = MemoryStore()
    handler, calls = github_api(tarball=make_tarball({"shop/db.py": PY_SOURCE}))
    gh = GitHubClient("t", http=httpx.Client(base_url="https://api.github.com", transport=httpx.MockTransport(handler)))

    indexer = RepoIndexer(store)
    assert indexer.ensure_index(gh, "monisha/shop") is True
    assert indexer.ensure_index(gh, "monisha/shop") is False
    assert sum(1 for _, p, _ in calls if p.endswith("/tarball/mainsha")) == 1

    patch = "@@ -1 +1,2 @@\n x = 1\n+orders = get_orders(uid)"
    found = ContextRetriever(store).retrieve("monisha/shop", [FilePatch("shop/view.py", "modified", patch)])
    assert [c.symbol for c in found] == ["get_orders"]


def test_retriever_uses_embeddings_and_respects_budget():
    store = MemoryStore()
    embedder = FakeEmbedder(["payment", "refund", "user"])
    chunks = chunk_file("pay.py", "def refund(p):\n    return payment.refund(p)\n\ndef user_name(u):\n    return u.name\n")
    for c in chunks:
        c.embedding = embedder.embed([c.content])[0]
    store.replace_chunks("r", "sha", chunks)

    patch = "@@ -1 +1,2 @@\n a\n+total = payment + refund_amount"
    found = ContextRetriever(store, embedder, top_k=1).retrieve("r", [FilePatch("x.py", "modified", patch)])
    assert [c.symbol for c in found] == ["refund"]

    tiny = ContextRetriever(store, embedder, max_chars=5).retrieve("r", [FilePatch("x.py", "modified", patch)])
    assert tiny == []
