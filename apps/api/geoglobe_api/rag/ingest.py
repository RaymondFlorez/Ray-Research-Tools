"""Load documents into the pgvector RAG store (`rag_chunks`).

    python -m geoglobe_api.rag.ingest my-docs.json      # add or replace these docs
    python -m geoglobe_api.rag.ingest --seed            # the bundled demo corpus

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

from ..config import get_settings
from .service import DATA, build_rag_service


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


def ingest_file(path: Path) -> int:  # pragma: no cover - needs Postgres
    settings = get_settings()
    if not settings.database_url:
        raise SystemExit("GEOGLOBE_DATABASE_URL must be set (the in-memory store isn't persistent)")
    service = build_rag_service(settings.database_url)
    return service.ingest(load_documents(path))


def main() -> None:  # pragma: no cover
    parser = argparse.ArgumentParser(description="Load documents into the RAG store")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("path", nargs="?", type=Path, help="JSON array of documents")
    group.add_argument("--seed", action="store_true", help="ingest the bundled demo corpus")
    args = parser.parse_args()
    path = DATA if args.seed else args.path
    try:
        n = ingest_file(path)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)
    print(f"Ingested {n} chunks from {path.name}")


if __name__ == "__main__":  # pragma: no cover
    main()
