import json

import httpx

from app.llm.base import Completion


class FakeLLM:
    model = "fake-model"

    def __init__(self, responses=None, tokens=(100, 20)):
        self.responses = list(responses or [])
        self.tokens = tokens
        self.prompts: list[tuple[str, str]] = []

    def complete(self, system: str, prompt: str) -> Completion:
        self.prompts.append((system, prompt))
        item = self.responses.pop(0) if self.responses else {"summary": "Looks fine.", "comments": []}
        text = item if isinstance(item, str) else json.dumps(item)
        return Completion(text, *self.tokens)


class FakeEnqueuer:
    def __init__(self):
        self.jobs = []

    def enqueue_review(self, req):
        self.jobs.append(req)
        return f"job-{len(self.jobs)}"


class FakeEmbedder:
    def __init__(self, vocab):
        self.vocab = vocab

    def embed(self, texts):
        return [[float(t.count(w)) for w in self.vocab] for t in texts]


PATCH = """@@ -1,4 +1,5 @@
 def average(orders):
-    total = sum(o.amount for o in orders)
+    total = 0
+    for o in orders:
+        total += o.amount
     return total / len(orders)"""


def github_api(files=None, head_sha="abc123", state="open", review_status=200, tarball=b""):
    calls = []

    def handler(request: httpx.Request):
        calls.append((request.method, request.url.path, request.content))
        path = request.url.path
        if request.method == "GET" and path.endswith("/pulls/7"):
            return httpx.Response(200, json={"state": state, "head": {"sha": head_sha}})
        if request.method == "GET" and path.endswith("/pulls/7/files"):
            return httpx.Response(200, json=files if files is not None else [
                {"filename": "shop/stats.py", "status": "modified", "patch": PATCH}
            ])
        if request.method == "POST" and path.endswith("/pulls/7/reviews"):
            body = json.loads(request.content)
            if review_status == 422 and body.get("comments"):
                return httpx.Response(422, json={"message": "Unprocessable"})
            return httpx.Response(200, json={"id": 1})
        if request.method == "GET" and path == "/repos/monisha/shop":
            return httpx.Response(200, json={"default_branch": "main"})
        if request.method == "GET" and path == "/repos/monisha/shop/commits/main":
            return httpx.Response(200, json={"sha": "mainsha"})
        if request.method == "GET" and path == "/repos/monisha/shop/tarball/mainsha":
            return httpx.Response(200, content=tarball)
        return httpx.Response(404, json={"message": f"not mocked: {request.method} {path}"})

    return handler, calls
