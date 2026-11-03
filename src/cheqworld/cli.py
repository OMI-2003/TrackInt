"""Command-line tools:  cheqworld <command> --help"""

import argparse
import asyncio
import json
from pathlib import Path

from cheqworld.auth import hash_key
from cheqworld.config import get_settings
from cheqworld.config_files import load_sources, load_taxonomy
from cheqworld.db import create_client, ensure_indexes
from cheqworld.ingestion.pipeline import PipelineContext


async def _with_db(fn):
    settings = get_settings()
    client = create_client(settings)
    try:
        db = client[settings.mongodb_db]
        await ensure_indexes(db)
        ctx = PipelineContext(db=db, settings=settings, taxonomy=load_taxonomy(settings.config_dir))
        return await fn(db, ctx)
    finally:
        await client.close()


def main() -> None:
    parser = argparse.ArgumentParser(prog="cheqworld")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("hash-key", help="Print the SHA-256 hash for an API key (for API_KEYS)")
    p.add_argument("key")
    sub.add_parser("ensure-indexes", help="Create MongoDB indexes")
    sub.add_parser("seed-mock", help="Load clearly-labelled MOCK places, facilities and reports")
    sub.add_parser("clear-mock", help="Delete all MOCK records (is_mock=true)")
    p = sub.add_parser("import-geojson", help="Import OSM-derived GeoJSON (facilities + places)")
    p.add_argument("path", type=Path)
    p = sub.add_parser("run-connector", help="Run one connector once")
    p.add_argument("source_id")
    p.add_argument("--mock", action="store_true", help="Use bundled mock fixtures (no network)")

    args = parser.parse_args()
    settings = get_settings()

    if args.command == "hash-key":
        print(hash_key(args.key))
        return
    if args.command == "ensure-indexes":
        asyncio.run(_with_db(lambda db, ctx: asyncio.sleep(0)))
        print("Indexes ensured.")
        return
    if args.command in {"seed-mock", "clear-mock"}:
        from cheqworld import mock_seed

        if args.command == "seed-mock" and not settings.mock_mode:
            raise SystemExit("Refusing to seed mock data while MOCK_MODE=false.")
        fn = mock_seed.seed if args.command == "seed-mock" else (lambda db, ctx: mock_seed.clear(db))
        print(json.dumps(asyncio.run(_with_db(fn)), indent=2))
        return
    if args.command == "import-geojson":
        from cheqworld.geo.osm_import import import_geojson

        result = asyncio.run(_with_db(lambda db, ctx: import_geojson(db, args.path)))
        print(json.dumps(result, indent=2))
        return
    if args.command == "run-connector":
        from cheqworld.jobs.runner import run_connector

        registry = load_sources(settings.config_dir)
        result = asyncio.run(_with_db(lambda db, ctx: run_connector(
            ctx, registry, args.source_id, mock=args.mock, triggered_by="cli")))
        print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
