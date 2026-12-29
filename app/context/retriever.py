import logging

from app.context.chunks import Chunk
from app.context.symbols import called_symbols
from app.llm.embeddings import Embedder
from app.review.diff import FilePatch

log = logging.getLogger(__name__)


class ContextRetriever:
    def __init__(self, store, embedder: Embedder | None = None, max_chars: int = 12000, top_k: int = 4):
        self.store = store
        self.embedder = embedder
        self.max_chars = max_chars
        self.top_k = top_k

    def retrieve(self, repo: str, files: list[FilePatch]) -> list[Chunk]:
        candidates = self.store.find_chunks_by_symbols(repo, called_symbols(files), limit=20)

        if self.embedder:
            queries = [f.added_text()[:4000] for f in files if f.added_text().strip()][:5]
            if queries:
                try:
                    for vec in self.embedder.embed(queries):
                        candidates.extend(self.store.search_chunks(repo, vec, self.top_k))
                except Exception as e:
                    log.warning("embedding search failed, using symbol matches only: %s", e)

        picked: list[Chunk] = []
        seen: set[tuple[str, int]] = set()
        used = 0
        for c in candidates:
            key = (c.path, c.start_line)
            if key in seen:
                continue
            if used + len(c.content) > self.max_chars:
                continue
            seen.add(key)
            picked.append(c)
            used += len(c.content)
        return picked
