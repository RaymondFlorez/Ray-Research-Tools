"""Load documents into the pgvector RAG store (`rag_chunks`).

    python -m geoglobe_api.rag.ingest my-docs.json      # add or replace these docs
    python -m geoglobe_api.rag.ingest --seed            # the bundled demo corpus
    python -m geoglobe_api.rag.ingest --reindex         # re-embed the stored corpus with
                                                        # the configured embedder

The input is a JSON array of documents:

    [{"id": "tohoku-2011", "title": "2011 Tōhoku earthquake",
      "longitude": 142.37, "latitude": 38.32, "text": "..."}]

Ids are stable keys: re-ingesting a document replaces all of its chunks. Long texts are
split by paragraph, then by length. Every document needs a location, because results are
pinned to the globe and can be filtered to the current view.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from ..config import admin_settings
from .service import DATA, RagUnavailable, build_rag_service


class Document(BaseModel):
    id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    text: str = Field(min_length=1)
    longitude: float = Field(ge=-180, le=180)
    latitude: float = Field(ge=-90, le=90)


_DOCS = TypeAdapter(list[Document])


def load_documents(path: Path) -> list[dict]:
    """Parse and validate a documents file; raises ValueError with a readable message."""
    try:
        docs = _DOCS.validate_json(path.read_bytes())
    except ValidationError as exc:
        raise ValueError(f"{path}: invalid documents file:\n{exc}") from exc
    ids = [d.id for d in docs]
    if len(ids) != len(set(ids)):
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        raise ValueError(f"{path}: duplicate document ids: {dupes}")
    return [d.model_dump() for d in docs]


def _service(reindex: bool = False):  # pragma: no cover - needs Postgres
    settings = admin_settings()  # writes: owner connection
    if not settings.database_url:
        raise SystemExit("GEOGLOBE_DATABASE_URL must be set (the in-memory store isn't persistent)")
    return build_rag_service(settings, reindex=reindex)


def ingest_file(path: Path, reindex: bool = False) -> int:  # pragma: no cover - needs Postgres
    return _service(reindex).ingest(load_documents(path))


def main() -> None:  # pragma: no cover
    parser = argparse.ArgumentParser(description="Load documents into the RAG store")
    parser.add_argument("path", nargs="?", type=Path, help="JSON array of documents")
    parser.add_argument("--seed", action="store_true", help="ingest the bundled demo corpus")
    parser.add_argument(
        "--reindex",
        action="store_true",
        help="re-embed every stored chunk with the configured embedder (after switching models)",
    )
    args = parser.parse_args()
    if args.path and args.seed:
        parser.error("give a path or --seed, not both")
    if not (args.path or args.seed or args.reindex):
        parser.error("nothing to do: give a path, --seed or --reindex")
    try:
        service = _service(reindex=args.reindex)
        if args.reindex:
            print(f"Corpus embedded with {service.embedder.name} ({service.embedder.dim}-d)")
        path = DATA if args.seed else args.path
        if path:
            n = service.ingest(load_documents(path))
            print(f"Ingested {n} chunks from {path.name} with {service.embedder.name}")
    except (ValueError, RagUnavailable) as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":  # pragma: no cover
    main()
