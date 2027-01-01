"""Seed the PostGIS `earthquakes` table from the bundled GeoJSON.

Usage (with a running PostGIS from infra/docker-compose):
    GEOGLOBE_DATABASE_URL=postgresql+psycopg://geoglobe:geoglobe@localhost:5432/geoglobe \\
        python -m geoglobe_api.seed
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from sqlalchemy import create_engine, text

from .config import admin_settings

DATA = Path(__file__).parent / "data" / "earthquakes.geojson"


def seed() -> int:
    settings = admin_settings()  # writes: owner connection
    if not settings.database_url:
        raise SystemExit("GEOGLOBE_DATABASE_URL must be set to seed PostGIS")

    fc = json.loads(DATA.read_text())
    engine = create_engine(settings.database_url)
    inserted = 0
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE earthquakes"))
        for f in fc["features"]:
            if f.get("geometry", {}).get("type") != "Point":
                continue
            lng, lat = f["geometry"]["coordinates"][0], f["geometry"]["coordinates"][1]
            p = f["properties"]
            conn.execute(
                text(
                    "INSERT INTO earthquakes (id, geom, mag, depth, place, time) "
                    "VALUES (:id, ST_SetSRID(ST_MakePoint(:lng, :lat), 4326), "
                    ":mag, :depth, :place, :time)"
                ),
                {
                    "id": p.get("id"),
                    "lng": lng,
                    "lat": lat,
                    "mag": p.get("mag"),
                    "depth": p.get("depth"),
                    "place": p.get("place"),
                    "time": p.get("time"),
                },
            )
            inserted += 1
    print(f"Seeded {inserted} earthquakes")

    # The demo RAG corpus goes into pgvector alongside the demo dataset.
    from .rag.ingest import ingest_file
    from .rag.service import DATA as RAG_DOCS, RagUnavailable

    try:
        print(f"Seeded {ingest_file(RAG_DOCS)} RAG chunks")
    except RagUnavailable as exc:
        # The corpus was built by another embedder (e.g. upgrading from hashing to the
        # semantic model). Seeding runs on every Compose start, inside the migrate step,
        # so failing here would keep the API down. Re-embedding is the operator's call.
        print(f"Skipped RAG seeding: {exc}", file=sys.stderr)
    return inserted


if __name__ == "__main__":
    seed()
