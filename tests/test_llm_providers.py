import json

import httpx
import pytest

from app.config import Settings
from app.llm.base import LLMError
from app.llm.embeddings import GeminiEmbedder, OpenAIEmbedder, make_embedder
from app.llm.providers import AnthropicLLM, GeminiLLM, OpenAILLM, make_llm


def client_returning(payload, status=200, seen=None):
    def handler(request):
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, json=payload)
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_anthropic_request_and_response():
    seen = []
    http = client_returning(
        {"content": [{"type": "text", "text": '{"comments": []}'}], "usage": {"input_tokens": 50, "output_tokens": 7}},
        seen=seen,
    )
    out = AnthropicLLM("key", "claude-x", 1000, http).complete("sys", "hello")
    assert (out.text, out.input_tokens, out.output_tokens) == ('{"comments": []}', 50, 7)
    req = seen[0]
    body = json.loads(req.content)
    assert req.headers["x-api-key"] == "key" and req.headers["anthropic-version"]
    assert body["system"] == "sys" and body["messages"] == [{"role": "user", "content": "hello"}]
    assert body["max_tokens"] == 1000


def test_openai_request_and_response():
    seen = []
    http = client_returning(
        {"choices": [{"message": {"content": "{}"}}], "usage": {"prompt_tokens": 9, "completion_tokens": 3}},
        seen=seen,
    )
    out = OpenAILLM("key", "gpt-x", http).complete("sys", "hi")
    assert (out.text, out.input_tokens, out.output_tokens) == ("{}", 9, 3)
    body = json.loads(seen[0].content)
    assert seen[0].headers["authorization"] == "Bearer key"
    assert body["response_format"] == {"type": "json_object"}
    assert body["messages"][0] == {"role": "system", "content": "sys"}


def test_gemini_request_and_response():
    seen = []
    http = client_returning(
        {"candidates": [{"content": {"parts": [{"text": "{"}, {"text": "}"}]}}],
         "usageMetadata": {"promptTokenCount": 11, "candidatesTokenCount": 4}},
        seen=seen,
    )
    out = GeminiLLM("key", "gemini-x", 500, http).complete("sys", "hi")
    assert (out.text, out.input_tokens, out.output_tokens) == ("{}", 11, 4)
    assert seen[0].url.path.endswith("/models/gemini-x:generateContent")
    assert seen[0].headers["x-goog-api-key"] == "key"
    body = json.loads(seen[0].content)
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert body["systemInstruction"]["parts"][0]["text"] == "sys"


def test_api_errors_raise_llm_error():
    with pytest.raises(LLMError, match="429"):
        AnthropicLLM("k", "m", http=client_returning({"error": "slow down"}, status=429)).complete("s", "p")


def test_make_llm_picks_provider_and_validates_settings():
    assert isinstance(make_llm(Settings(llm_provider="anthropic", llm_api_key="k")), AnthropicLLM)
    assert isinstance(make_llm(Settings(llm_provider="Gemini", llm_api_key="k")), GeminiLLM)
    assert make_llm(Settings(llm_provider="openai", llm_api_key="k", llm_model="m")).model == "m"
    with pytest.raises(ValueError, match="LLM_API_KEY"):
        make_llm(Settings(llm_api_key=""))
    with pytest.raises(ValueError, match="LLM_MODEL"):
        make_llm(Settings(llm_provider="openai", llm_api_key="k", llm_model=""))
    gh = make_llm(Settings(llm_provider="github", llm_api_key="ghtoken"))
    assert isinstance(gh, OpenAILLM) and gh.model == "openai/gpt-4.1-mini"
    assert gh.url == "https://models.github.ai/inference/chat/completions"
    with pytest.raises(ValueError, match="unknown"):
        make_llm(Settings(llm_provider="other", llm_api_key="k", llm_model="m"))


def test_embedders():
    seen = []
    http = client_returning({"data": [{"index": 1, "embedding": [0.2]}, {"index": 0, "embedding": [0.1]}]}, seen=seen)
    assert OpenAIEmbedder("k", http=http).embed(["a", "b"]) == [[0.1], [0.2]]

    http = client_returning({"embeddings": [{"values": [1.0, 2.0]}]})
    assert GeminiEmbedder("k", "emb", http).embed(["a"]) == [[1.0, 2.0]]


def test_make_embedder():
    assert make_embedder(Settings(embedding_provider="")) is None
    e = make_embedder(Settings(llm_provider="openai", llm_api_key="shared", embedding_provider="openai"))
    assert isinstance(e, OpenAIEmbedder) and e.api_key == "shared"
    with pytest.raises(ValueError):
        make_embedder(Settings(llm_provider="anthropic", llm_api_key="k", embedding_provider="openai"))
    with pytest.raises(ValueError, match="EMBEDDING_MODEL"):
        make_embedder(Settings(embedding_provider="gemini", embedding_api_key="k"))


def test_openai_retries_without_json_mode_if_unsupported():
    bodies = []

    def handler(request):
        body = json.loads(request.content)
        bodies.append(body)
        if "response_format" in body:
            return httpx.Response(400, json={"error": {"message": "response_format is not supported"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}], "usage": {}})

    llm = OpenAILLM("k", "m", httpx.Client(transport=httpx.MockTransport(handler)))
    assert llm.complete("s", "p").text == "{}"
    assert len(bodies) == 2 and "response_format" not in bodies[1]


def test_non_json_reply_gives_a_readable_error():
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="")))
    with pytest.raises(LLMError, match="non-JSON, status 200: \\(empty body\\)"):
        OpenAILLM("k", "m", http).complete("s", "p")

    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="<html>login</html>")))
    with pytest.raises(LLMError, match="<html>login"):
        GeminiLLM("k", "m", http=http).complete("s", "p")


def test_github_models_sends_github_headers():
    seen = []
    http = client_returning({"choices": [{"message": {"content": "{}"}}], "usage": {}}, seen=seen)
    llm = make_llm(Settings(llm_provider="github", llm_api_key="tok"), http=http)
    llm.complete("s", "p")
    h = seen[0].headers
    assert h["authorization"] == "Bearer tok"
    assert h["accept"] == "application/vnd.github+json"
    assert h["x-github-api-version"] == "2022-11-28"
    assert str(seen[0].url) == "https://models.github.ai/inference/chat/completions"


def test_redirects_keep_the_post_and_its_body():
    seen = []

    def handler(request):
        seen.append((request.method, str(request.url), json.loads(request.content)["model"]))
        if request.url.host == "models.github.ai":
            return httpx.Response(301, headers={"location": "https://new.example.com/v1/chat/completions"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}], "usage": {}})

    llm = make_llm(Settings(llm_provider="github", llm_api_key="tok"), http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert llm.complete("s", "p").text == "{}"
    assert seen == [
        ("POST", "https://models.github.ai/inference/chat/completions", "openai/gpt-4.1-mini"),
        ("POST", "https://new.example.com/v1/chat/completions", "openai/gpt-4.1-mini"),
    ]


def test_ollama_needs_no_key_but_needs_a_model():
    llm = make_llm(Settings(llm_provider="ollama", llm_api_key="", llm_model="qwen2.5-coder:7b"))
    assert isinstance(llm, OpenAILLM)
    assert llm.url == "http://localhost:11434/v1/chat/completions"
    assert llm.model == "qwen2.5-coder:7b"
    docker = make_llm(Settings(llm_provider="ollama", llm_model="m", llm_base_url="http://host.docker.internal:11434/v1"))
    assert docker.url == "http://host.docker.internal:11434/v1/chat/completions"
    with pytest.raises(ValueError, match="ollama list"):
        make_llm(Settings(llm_provider="ollama", llm_model=""))


def test_timeout_comes_from_settings():
    llm = make_llm(Settings(llm_provider="ollama", llm_model="m", llm_timeout_seconds=600))
    assert llm.http.timeout.read == 600
