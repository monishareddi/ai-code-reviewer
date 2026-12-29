import json

import httpx

from app.config import Settings
from app.llm.base import Completion, LLMError

DEFAULT_MODELS = {
    "anthropic": "claude-sonnet-5-5",
    "gemini": "gemini-3.8-flash",
    "github": "openai/gpt-4.1-mini",
}

GITHUB_MODELS_URL = "https://models.github.ai/inference"
OLLAMA_URL = "http://localhost:11434/v1"

TIMEOUT = httpx.Timeout(180, connect=10)


REDIRECTS = {301, 302, 303, 307, 308}


def _post(http: httpx.Client, url: str, **kwargs) -> httpx.Response:
    resp = http.post(url, **kwargs)
    for _ in range(3):
        location = resp.headers.get("location")
        if resp.status_code not in REDIRECTS or not location:
            break
        url = str(resp.url.join(location))
        resp = http.post(url, **kwargs)
    return resp


def _check(provider: str, resp: httpx.Response) -> dict:
    if resp.status_code >= 400:
        raise LLMError(f"{provider} API error {resp.status_code}: {resp.text[:300]}")
    try:
        return resp.json()
    except ValueError:
        body = resp.text[:300] or "(empty body)"
        raise LLMError(f"{provider} API returned non-JSON, status {resp.status_code}: {body}") from None


class AnthropicLLM:
    default_base = "https://api.anthropic.com/v1"

    def __init__(
        self, api_key: str, model: str, max_tokens: int = 4096, http: httpx.Client | None = None, base_url: str = ""
    ):
        self.url = f"{(base_url or self.default_base).rstrip('/')}/messages"
        self.api_key = api_key
        self.model = model
        self.max_tokens = max_tokens
        self.http = http or httpx.Client(timeout=TIMEOUT)

    def complete(self, system: str, prompt: str) -> Completion:
        resp = _post(
            self.http,
            self.url,
            headers={
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": self.model,
                "max_tokens": self.max_tokens,
                "system": system,
                "messages": [{"role": "user", "content": prompt}],
            },
        )
        data = _check("anthropic", resp)
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        usage = data.get("usage") or {}
        return Completion(text, usage.get("input_tokens", 0), usage.get("output_tokens", 0))


class OpenAILLM:
    default_base = "https://api.openai.com/v1"

    def __init__(
        self,
        api_key: str,
        model: str,
        http: httpx.Client | None = None,
        base_url: str = "",
        extra_headers: dict | None = None,
    ):
        self.url = f"{(base_url or self.default_base).rstrip('/')}/chat/completions"
        self.headers = {"Authorization": f"Bearer {api_key}", **(extra_headers or {})}
        self.api_key = api_key
        self.model = model
        self.http = http or httpx.Client(timeout=TIMEOUT)

    def complete(self, system: str, prompt: str) -> Completion:
        resp = _post(
            self.http,
            self.url,
            headers=self.headers,
            json={
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ],
                "response_format": {"type": "json_object"},
            },
        )
        if resp.status_code == 400 and "response_format" in resp.text:
            payload = json.loads(resp.request.content)
            payload.pop("response_format", None)
            resp = _post(self.http, self.url, headers=self.headers, json=payload)
        data = _check("openai", resp)
        choices = data.get("choices") or [{}]
        text = (choices[0].get("message") or {}).get("content") or ""
        usage = data.get("usage") or {}
        return Completion(text, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))


class GeminiLLM:
    default_base = "https://generativelanguage.googleapis.com/v1beta"

    def __init__(
        self, api_key: str, model: str, max_tokens: int = 4096, http: httpx.Client | None = None, base_url: str = ""
    ):
        self.base = f"{(base_url or self.default_base).rstrip('/')}/models"
        self.api_key = api_key
        self.model = model
        self.max_tokens = max_tokens
        self.http = http or httpx.Client(timeout=TIMEOUT)

    def complete(self, system: str, prompt: str) -> Completion:
        resp = _post(
            self.http,
            f"{self.base}/{self.model}:generateContent",
            headers={"x-goog-api-key": self.api_key},
            json={
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {
                    "responseMimeType": "application/json",
                    "maxOutputTokens": self.max_tokens,
                },
            },
        )
        data = _check("gemini", resp)
        candidates = data.get("candidates") or [{}]
        parts = (candidates[0].get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts)
        usage = data.get("usageMetadata") or {}
        return Completion(text, usage.get("promptTokenCount", 0), usage.get("candidatesTokenCount", 0))


def make_llm(settings: Settings, http: httpx.Client | None = None):
    provider = settings.llm_provider.strip().lower()
    if http is None:
        http = httpx.Client(timeout=httpx.Timeout(settings.llm_timeout_seconds, connect=10))

    if provider == "ollama":
        if not settings.llm_model:
            raise ValueError("set LLM_MODEL to a model from `ollama list`, for example qwen2.5-coder:7b")
        return OpenAILLM(settings.llm_api_key or "ollama", settings.llm_model, http, settings.llm_base_url or OLLAMA_URL)

    if not settings.llm_api_key:
        raise ValueError("LLM_API_KEY is not set")

    model = settings.llm_model or DEFAULT_MODELS.get(provider, "")
    if not model:
        raise ValueError(f"set LLM_MODEL for provider '{provider}'")

    if provider == "anthropic":
        return AnthropicLLM(settings.llm_api_key, model, settings.llm_max_output_tokens, http, settings.llm_base_url)
    if provider == "openai":
        return OpenAILLM(settings.llm_api_key, model, http, settings.llm_base_url)
    if provider == "github":
        return OpenAILLM(
            settings.llm_api_key, model, http, settings.llm_base_url or GITHUB_MODELS_URL,
            extra_headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"},
        )
    if provider == "gemini":
        return GeminiLLM(settings.llm_api_key, model, settings.llm_max_output_tokens, http, settings.llm_base_url)
    raise ValueError(f"unknown LLM_PROVIDER '{settings.llm_provider}' (use anthropic, openai, gemini, github or ollama)")
