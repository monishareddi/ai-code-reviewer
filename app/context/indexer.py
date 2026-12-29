import io
import logging
import tarfile
from collections.abc import Iterator

from app.context.chunks import Chunk, chunk_file, is_code_file
from app.llm.embeddings import Embedder
from app.review.filters import skip_reason

log = logging.getLogger(__name__)


def iter_repo_chunks(tarball: bytes, max_files: int = 2000, max_file_bytes: int = 200_000) -> Iterator[Chunk]:
    count = 0
    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:*") as tar:
        for member in tar:
            if not member.isfile() or member.size > max_file_bytes:
                continue
            path = member.name.split("/", 1)[1] if "/" in member.name else member.name
            if not is_code_file(path) or skip_reason(path, 0, 1):
                continue
            fh = tar.extractfile(member)
            if fh is None:
                continue
            text = fh.read().decode("utf-8", errors="ignore")
            yield from chunk_file(path, text)
            count += 1
            if count >= max_files:
                log.info("stopped indexing after %d files", max_files)
                return


class RepoIndexer:
    def __init__(self, store, embedder: Embedder | None = None):
        self.store = store
        self.embedder = embedder

    def ensure_index(self, gh, repo: str) -> bool:
        branch = gh.get_repo(repo)["default_branch"]
        sha = gh.get_commit_sha(repo, branch)
        if self.store.get_index_ref(repo) == sha:
            return False

        chunks = list(iter_repo_chunks(gh.download_tarball(repo, sha)))
        if self.embedder and chunks:
            vectors = self.embedder.embed([c.content[:4000] for c in chunks])
            for c, v in zip(chunks, vectors):
                c.embedding = v

        self.store.replace_chunks(repo, sha, chunks)
        log.info("indexed %s at %s: %d chunks", repo, sha[:7], len(chunks))
        return True
