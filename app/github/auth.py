import threading
import time
from pathlib import Path

import httpx
import jwt

GITHUB_API = "https://api.github.com"
TOKEN_TTL = 55 * 60


def make_app_jwt(app_id: str, private_key: str) -> str:
    now = int(time.time())
    payload = {"iat": now - 60, "exp": now + 9 * 60, "iss": app_id}
    return jwt.encode(payload, private_key, algorithm="RS256")


class InstallationTokenProvider:
    def __init__(self, app_id: str, private_key_path: str, http: httpx.Client | None = None):
        self.app_id = app_id
        self.private_key_path = private_key_path
        self.http = http or httpx.Client(base_url=GITHUB_API, timeout=10)
        self._tokens: dict[int, tuple[str, float]] = {}
        self._lock = threading.Lock()

    def get_token(self, installation_id: int) -> str:
        with self._lock:
            cached = self._tokens.get(installation_id)
            if cached and cached[1] > time.time():
                return cached[0]

            app_jwt = make_app_jwt(self.app_id, Path(self.private_key_path).read_text())
            resp = self.http.post(
                f"/app/installations/{installation_id}/access_tokens",
                headers={
                    "Authorization": f"Bearer {app_jwt}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
            )
            resp.raise_for_status()

            token = resp.json()["token"]
            self._tokens[installation_id] = (token, time.time() + TOKEN_TTL)
            return token
