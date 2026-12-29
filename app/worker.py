import logging
from functools import lru_cache

from app.config import get_settings
from app.context.indexer import RepoIndexer
from app.context.retriever import ContextRetriever
from app.github.auth import InstallationTokenProvider
from app.github.client import GitHubClient
from app.llm import make_llm
from app.llm.embeddings import make_embedder
from app.review.service import ReviewService
from app.store import get_store
from app.webhooks import ReviewRequest

_handler = logging.StreamHandler()
_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
_app_log = logging.getLogger("app")
if not _app_log.handlers:
    _app_log.addHandler(_handler)
    _app_log.setLevel(get_settings().log_level)
    _app_log.propagate = False


@lru_cache
def token_provider() -> InstallationTokenProvider:
    s = get_settings()
    return InstallationTokenProvider(
        s.github_app_id, s.github_private_key_path, private_key=s.github_private_key, base_url=s.github_api_url
    )


def build_service(installation_id: int) -> ReviewService:
    settings = get_settings()
    store = get_store()
    embedder = make_embedder(settings)
    gh = GitHubClient(token_provider().get_token(installation_id), settings.github_api_url)
    return ReviewService(
        gh=gh,
        llm=make_llm(settings),
        store=store,
        settings=settings,
        retriever=ContextRetriever(store, embedder, settings.context_chars),
        indexer=RepoIndexer(store, embedder),
    )


def run_review(request: dict) -> dict:
    req = ReviewRequest(**request)
    return build_service(req.installation_id).run(req)
