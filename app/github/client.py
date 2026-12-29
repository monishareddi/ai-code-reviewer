import logging

import httpx

from app.github.auth import GITHUB_API

log = logging.getLogger(__name__)


class GitHubError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(f"GitHub API {status}: {message}")
        self.status = status


class GitHubClient:
    def __init__(self, token: str, base_url: str = GITHUB_API, http: httpx.Client | None = None):
        self.http = http or httpx.Client(base_url=base_url, timeout=30, follow_redirects=True)
        self.headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        headers = {**self.headers, **kwargs.pop("headers", {})}
        resp = self.http.request(method, path, headers=headers, **kwargs)
        if resp.status_code >= 400:
            raise GitHubError(resp.status_code, resp.text[:300])
        return resp

    def get_pull(self, repo: str, number: int) -> dict:
        return self._request("GET", f"/repos/{repo}/pulls/{number}").json()

    def list_pull_files(self, repo: str, number: int, limit: int = 300) -> list[dict]:
        files: list[dict] = []
        page = 1
        while len(files) < limit:
            batch = self._request(
                "GET", f"/repos/{repo}/pulls/{number}/files", params={"per_page": 100, "page": page}
            ).json()
            files.extend(batch)
            if len(batch) < 100:
                break
            page += 1
        return files[:limit]

    def get_repo(self, repo: str) -> dict:
        return self._request("GET", f"/repos/{repo}").json()

    def get_commit_sha(self, repo: str, ref: str) -> str:
        return self._request("GET", f"/repos/{repo}/commits/{ref}").json()["sha"]

    def download_tarball(self, repo: str, ref: str) -> bytes:
        return self._request("GET", f"/repos/{repo}/tarball/{ref}").content

    def create_review(self, repo: str, number: int, commit_id: str, body: str, comments: list[dict]) -> dict:
        payload = {"commit_id": commit_id, "body": body, "event": "COMMENT", "comments": comments}
        try:
            return self._request("POST", f"/repos/{repo}/pulls/{number}/reviews", json=payload).json()
        except GitHubError as e:
            if e.status != 422 or not comments:
                raise
            log.warning("line comments rejected for %s#%s, posting them in the review body", repo, number)
            inline = "\n\n".join(f"**`{c['path']}` line {c['line']}**\n\n{c['body']}" for c in comments)
            payload = {"commit_id": commit_id, "body": f"{body}\n\n---\n\n{inline}", "event": "COMMENT"}
            return self._request("POST", f"/repos/{repo}/pulls/{number}/reviews", json=payload).json()
