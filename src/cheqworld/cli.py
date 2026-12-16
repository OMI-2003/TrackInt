"""Command-line tools:  cheqworld <command> --help"""

import argparse
import asyncio
import json
import logging
import signal
from collections import Counter
from datetime import datetime
from pathlib import Path

from cheqworld.auth import hash_key
from cheqworld.config import PROJECT_ROOT, get_settings
from cheqworld.config_files import load_sources, load_taxonomy
from cheqworld.db import create_engine
from cheqworld.ingestion.pipeline import PipelineContext
from cheqworld.jobs.worker import drain, run_forever


def alembic_config(database_url: str | None = None):
    from alembic.config import Config

    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    if database_url:
        cfg.attributes["database_url"] = database_url
    return cfg


def configure_logging(fmt: str) -> None:
    """Show our own INFO messages. HTTP libraries log warnings only: their INFO lines contain the
    full request URL, and some providers put secrets in it (the FIRMS MAP_KEY is part of its URL).
    """
    logging.basicConfig(level=logging.INFO, format=fmt)
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)


async def _with_ctx(fn):
    settings = get_settings()
    engine = create_engine(settings)
    try:
        ctx = PipelineContext(engine=engine, settings=settings,
                              taxonomy=load_taxonomy(settings.config_dir))
        return await fn(ctx)
    finally:
        await engine.dispose()


def openapi_json() -> str:
    """The API reference as JSON, independent of local settings (same output on every machine)."""
    from cheqworld.config import Settings
    from cheqworld.main import create_app

    spec = create_app(Settings(_env_file=None)).openapi()
    return json.dumps(spec, indent=2, ensure_ascii=False)


def _ask_new_password() -> str:
    """Typed twice, never echoed. CHEQWORLD_NEW_PASSWORD is read instead when set (tests)."""
    import getpass
    import os

    if pw := os.environ.get("CHEQWORLD_NEW_PASSWORD"):
        return pw
    first = getpass.getpass("New password (12+ characters, not shown): ")
    if first != getpass.getpass("Type it again: "):
        raise SystemExit("The two passwords are different; nothing was changed.")
    return first


def _staff_command(args) -> None:
    from cheqworld import staff
    from cheqworld.auth import Actor
    from cheqworld.core import audit
    from cheqworld.core.enums import Role

    cli_actor = Actor(id="cli", role=Role.SYSTEM, kind="system")
    password = _ask_new_password() if args.command in {
        "create-staff", "reset-staff-password"} else None

    async def run(ctx):
        async with ctx.engine.begin() as conn:
            if args.command == "list-staff":
                return await staff.list_users(conn)
            if args.command == "create-staff":
                user = await staff.create_user(conn, args.username, args.display_name,
                                               args.role, password)
                await audit.record(conn, cli_actor, "staff.created", "staff_user",
                                   user["username"], role=user["role"])
                return user
            if args.command == "reset-staff-password":
                await staff.set_password(conn, args.username, password)
                await audit.record(conn, cli_actor, "staff.password_reset", "staff_user",
                                   args.username.strip().lower())
                return {"reset": True, "username": args.username.strip().lower()}
            user = await staff.update_user(conn, args.username, is_active=args.state == "on")
            await audit.record(conn, cli_actor, "staff.updated", "staff_user",
                               user["username"], is_active=str(args.state == "on"))
            return user

    try:
        result = asyncio.run(_with_ctx(run))
    except staff.StaffError as exc:
        raise SystemExit(f"{args.command} failed - {exc}") from None
    except LookupError:
        raise SystemExit(f"{args.command} failed - no account '{args.username}'") from None
    print(json.dumps(result, indent=2, default=str))


def _demo_command(args, settings) -> None:
    from cheqworld import demo, mock_seed

    try:
        if args.demo_command == "start":
            demo.start(settings)
        elif args.demo_command == "stop":
            demo.stop(settings, keep_database=args.keep_database)
        elif args.demo_command == "check":
            checks = demo.run_checks(settings)
            demo.print_checks(checks)
            if any(c.status == demo.FAIL for c in checks):
                raise SystemExit(1)
        elif args.demo_command == "remove-samples":
            result = asyncio.run(_with_ctx(lambda ctx: mock_seed.clear(ctx.engine,
                                                                       settings.media_dir)))
            print(json.dumps(result, indent=2))
            print("All MOCK sample data removed. Real data was not touched.")
        else:  # load-samples
            if not settings.mock_mode:
                raise SystemExit("Refusing to load sample data while MOCK_MODE=false.")

            async def fresh(ctx):
                removed = await mock_seed.clear(ctx.engine, settings.media_dir)
                loaded = await mock_seed.seed(ctx, with_incidents=not args.no_incidents)
                return {"old_samples_removed": removed, "loaded": loaded}

            print(json.dumps(asyncio.run(_with_ctx(fresh)), indent=2))
            print("Sample data loaded (all marked MOCK). Files are read by the background "
                  "worker in about a minute; `cheqworld demo check` shows the queue.")
    except demo.DemoError as exc:
        raise SystemExit(f"demo {args.demo_command}: {exc}") from None


def main() -> None:
    parser = argparse.ArgumentParser(prog="cheqworld")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("hash-key", help="Print the SHA-256 hash for an API key (for API_KEYS)")
    p.add_argument("key")
    sub.add_parser("migrate", help="Apply database migrations (alembic upgrade head)")
    sub.add_parser("setup", help="Teammate setup on a fresh clone: .env with your own secret, "
                                 "database, tables, map data (docs/TEAMMATE_SETUP.md)")
    sub.add_parser("download-models", help="Download the approved AI model files (2.1 GB, "
                                           "checked by SHA-256) into Local-Tools/models")
    p = sub.add_parser("demo", help="Local demo on this computer: start, check, stop, sample "
                                    "data (docs/DEMO.md)")
    demo_sub = p.add_subparsers(dest="demo_command", required=True)
    demo_sub.add_parser("start", help="Start database, map routing, API and worker; then check")
    demo_sub.add_parser("check", help="Show what is working (reads only local things)")
    d = demo_sub.add_parser("stop", help="Stop worker and API, then database and map routing")
    d.add_argument("--keep-database", action="store_true",
                   help="Leave the database and map routing running")
    d = demo_sub.add_parser("load-samples", help="Replace the MOCK sample data with a fresh set "
                                                 "(real data is never touched)")
    d.add_argument("--no-incidents", action="store_true",
                   help="Only reports: no sample incidents (review them yourself)")
    demo_sub.add_parser("remove-samples", help="Delete all MOCK sample data")
    sub.add_parser("seed-mock", help="Load clearly-labelled MOCK places, facilities and reports")
    sub.add_parser("clear-mock", help="Delete all MOCK records (is_mock=true)")
    p = sub.add_parser("import-geojson", help="Import OSM-derived GeoJSON (facilities + places)")
    p.add_argument("path", type=Path)
    p.add_argument("--data-as-of", type=datetime.fromisoformat, default=None,
                   help="Time the OSM data is valid up to, e.g. 2026-11-12T21:13:18+00:00")
    p = sub.add_parser("import-boundaries",
                       help="Replace state/district boundaries from OSM GeoJSON (osmium export)")
    p.add_argument("path", type=Path)
    p.add_argument("--data-as-of", type=datetime.fromisoformat, default=None,
                   help="Time the OSM data is valid up to (osmium fileinfo), e.g. "
                        "2026-11-12T21:13:18+00:00")
    p = sub.add_parser("create-staff", help="Add a moderator or admin account (asks for the "
                                            "password; nothing is printed)")
    p.add_argument("username")
    p.add_argument("--role", choices=["moderator", "admin"], default="moderator")
    p.add_argument("--display-name", default="")
    p = sub.add_parser("reset-staff-password",
                       help="Set a new password for an account (asks for it) and end its logins")
    p.add_argument("username")
    p = sub.add_parser("set-staff-active", help="Switch an account on or off")
    p.add_argument("username")
    p.add_argument("state", choices=["on", "off"])
    sub.add_parser("list-staff", help="List moderator/admin accounts (never shows passwords)")
    p = sub.add_parser("eval-categories",
                       help="Measure keyword rules and the category model on a labelled test set")
    p.add_argument("--file", type=Path,
                   default=PROJECT_ROOT / "tests" / "fixtures" / "eval" / "category_eval_v1.jsonl")
    p.add_argument("--thresholds", default="0.5,0.6,0.7,0.8,0.9")
    p = sub.add_parser("eval-screening",
                       help="Measure the report filter on the labelled sample reports")
    p.add_argument("--file", type=Path,
                   default=PROJECT_ROOT / "tests" / "fixtures" / "screening_examples.yaml")
    p.add_argument("--no-model", action="store_true", help="Word rules only (no AI questions)")
    p = sub.add_parser("eval-pictures",
                       help="Measure the picture model on labelled photos / videos (labels.json)")
    p.add_argument("--dir", type=Path, help="Folder with labels.json (default: "
                   "Local-Tools/eval/pictures-commons)")
    p.add_argument("--thresholds", default="0.5,0.6,0.7,0.8,0.9")
    sub.add_parser("export-openapi",
                   help="Write docs/openapi.json (the API reference for the frontend team)")
    sub.add_parser("eval-same-event",
                   help="Measure 'possibly the same event' links on labelled report pairs")
    p = sub.add_parser("push-test", help="Send a clearly labelled TEST push to the devices "
                                         "signed up for a district (needs FCM_ENABLED)")
    p.add_argument("--district", required=True, help="District name, or 'all'")
    p = sub.add_parser("run-connector", help="Run one connector once")
    p.add_argument("source_id")
    p.add_argument("--mock", action="store_true", help="Use bundled mock fixtures (no network)")
    p = sub.add_parser("worker", help="Run the background worker (processes queued reports)")
    p.add_argument("--drain", action="store_true",
                   help="Process everything that is ready now, then exit")

    args = parser.parse_args()
    settings = get_settings()

    if args.command == "hash-key":
        print(hash_key(args.key))
        return
    if args.command in {"setup", "download-models"}:
        from cheqworld import teammate

        try:
            if args.command == "setup":
                teammate.setup(settings)
            else:
                print(json.dumps(teammate.download_models(settings.models_dir), indent=2))
        except teammate.SetupError as exc:
            raise SystemExit(f"{args.command} stopped - {exc}") from None
        return
    if args.command == "migrate":
        from alembic import command

        command.upgrade(alembic_config(settings.database_url), "head")
        print("Database migrated to head.")
        return
    if args.command in {"seed-mock", "clear-mock"}:
        from cheqworld import mock_seed

        if args.command == "seed-mock" and not settings.mock_mode:
            raise SystemExit("Refusing to seed mock data while MOCK_MODE=false.")
        fn = mock_seed.seed if args.command == "seed-mock" \
            else (lambda ctx: mock_seed.clear(ctx.engine, settings.media_dir))
        print(json.dumps(asyncio.run(_with_ctx(fn)), indent=2))
        return
    if args.command == "demo":
        _demo_command(args, settings)
        return
    if args.command == "import-geojson":
        from cheqworld.geo.osm_import import import_geojson

        try:
            from cheqworld.config_files import load_place_rules

            result = asyncio.run(_with_ctx(lambda ctx: import_geojson(
                ctx.engine, args.path, args.data_as_of,
                load_place_rules(ctx.settings.config_dir))))
        except (OSError, ValueError) as exc:
            raise SystemExit(f"import-geojson failed - {exc}") from None
        print(json.dumps(result, indent=2))
        return
    if args.command == "import-boundaries":
        from cheqworld.geo.boundaries import import_boundaries

        try:
            result = asyncio.run(_with_ctx(lambda ctx: import_boundaries(
                ctx.engine, args.path, args.data_as_of)))
        except (OSError, ValueError) as exc:
            raise SystemExit(f"import-boundaries failed - {exc}") from None
        print(json.dumps(result, indent=2))
        return
    if args.command in {"create-staff", "reset-staff-password", "set-staff-active",
                        "list-staff"}:
        _staff_command(args)
        return
    if args.command == "eval-categories":
        from cheqworld.classification.evaluate import evaluate, load_rows
        from cheqworld.classification.zero_shot import get_category_model

        rows = load_rows(args.file)
        model = get_category_model(settings.model_copy(update={"category_model_enabled": True}))
        scores = [model.scores(r["text"]) for r in rows] if model else None
        thresholds = [float(t) for t in args.thresholds.split(",")]
        print(json.dumps(evaluate(rows, load_taxonomy(settings.config_dir), scores, thresholds),
                         indent=2, ensure_ascii=False))
        return
    if args.command == "eval-pictures":
        from cheqworld.core.enums import ReportType
        from cheqworld.extraction import pictures as pic
        from cheqworld.schemas.records import MediaRef

        folder = args.dir or settings.local_tools_dir / "eval" / "pictures-commons"
        labels = {k: v for k, v in json.loads((folder / "labels.json").read_text()).items()
                  if not k.startswith("_")}
        on = settings.model_copy(update={"picture_model_enabled": True})
        model, cfg = pic.get_picture_model(on), pic.load_picture_config(settings.config_dir)
        if model is None:
            raise SystemExit(f"Picture model not found in {on.picture_model_path}")
        rows, misses = [], []
        for name, gold in labels.items():
            kind = ReportType.VIDEO if Path(name).suffix.lower() in pic.VIDEO_SUFFIXES \
                else ReportType.PHOTO
            media = MediaRef(kind=kind, stored_path=name, sha256="-", size_bytes=0)
            result = pic.decide(model.scores(pic.images_for(media, folder, cfg)), cfg)
            rows.append((gold, result["label"], result["score"]))
            if gold != result["label"]:
                misses.append(f"{name}: {gold} -> {result['label']} {result['score']}")
        thresholds = [float(t) for t in args.thresholds.split(",")]
        print(json.dumps({**pic.evaluate(rows, thresholds, cfg.normal_label),
                          "sure_threshold": cfg.sure_threshold, "model": pic.MODEL_NAME,
                          "descriptions": cfg.version, "misses": misses}, indent=2))
        return
    if args.command == "eval-screening":
        import yaml

        from cheqworld.classification.zero_shot import get_category_model
        from cheqworld.config_files import load_screening
        from cheqworld.screening.service import evaluate as evaluate_screening

        examples = yaml.safe_load(args.file.read_text(encoding="utf-8"))["examples"]
        model = None if args.no_model else get_category_model(
            settings.model_copy(update={"category_model_enabled": True}))
        print(json.dumps(evaluate_screening(load_screening(settings.config_dir),
                                            load_taxonomy(settings.config_dir), examples, model),
                         indent=2, ensure_ascii=False))
        return
    if args.command == "export-openapi":
        path = PROJECT_ROOT / "docs" / "openapi.json"
        path.write_text(openapi_json() + "\n", encoding="utf-8")
        print(f"Wrote {path}")
        return
    if args.command == "eval-same-event":
        from cheqworld.classification.evaluate import evaluate_same_event, load_rows
        from cheqworld.classification.keywords import suggest_categories
        from cheqworld.classification.zero_shot import get_category_model, merge_model_suggestion

        taxonomy = load_taxonomy(settings.config_dir)
        model = get_category_model(settings)  # used if CATEGORY_MODEL_ENABLED, as in the pipeline

        def categories(text: str) -> set[str]:
            cats = suggest_categories(text, taxonomy)
            if model:
                cats = merge_model_suggestion(cats, model.scores(text), taxonomy,
                                              settings.category_model_threshold)
            return {c.label for c in cats} - {taxonomy.fallback}

        folder = PROJECT_ROOT / "tests" / "fixtures" / "eval"
        print(json.dumps({name: evaluate_same_event(load_rows(folder / name), categories)
                          for name in ("similar_pairs_v1.jsonl",
                                       "similar_pairs_v2_holdout.jsonl")}, indent=2))
        return
    if args.command == "push-test":
        from cheqworld.notifications.deliver import push_test
        from cheqworld.notifications.push import get_sender

        sender = get_sender(settings)
        if sender is None:
            raise SystemExit("Push is not set up: needs FCM_ENABLED=true, FIREBASE_PROJECT_ID "
                             "and the key file in Local-Tools/secrets (docs/SETUP.md).")

        async def go(ctx):
            try:
                return await push_test(ctx.engine, settings, args.district, sender)
            finally:
                await sender.aclose()

        try:
            print(json.dumps(asyncio.run(_with_ctx(go)), indent=2))
        except ValueError as exc:
            raise SystemExit(f"push-test: {exc}") from None
        return
    if args.command == "run-connector":
        import httpx

        from cheqworld.connectors.base import ConnectorError
        from cheqworld.jobs.runner import ConnectorNotRunnable, run_connector

        configure_logging("%(message)s")  # shows e.g. GDELT's "kept X of Y"
        registry = load_sources(settings.config_dir)
        try:
            result = asyncio.run(_with_ctx(lambda ctx: run_connector(
                ctx, registry, args.source_id, mock=args.mock, triggered_by="cli")))
        except (ConnectorNotRunnable, ConnectorError, httpx.HTTPError, ValueError) as exc:
            # Already recorded in the jobs/sources tables; show one clear line, not a traceback.
            raise SystemExit(f"{args.source_id}: run failed - {exc}") from None
        print(json.dumps(result, indent=2, default=str))
        return
    if args.command == "worker":
        configure_logging("%(asctime)s %(levelname)s %(name)s: %(message)s")
        if args.drain:
            jobs = asyncio.run(_with_ctx(drain))
            counts = Counter(j["status"] for j in jobs)
            print(json.dumps({"processed": len(jobs), **counts}, indent=2))
        else:
            asyncio.run(_with_ctx(_run_until_signal))


async def _run_until_signal(ctx: PipelineContext) -> None:
    """Run the worker until Ctrl+C or SIGTERM; the job in progress finishes first."""
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    await run_forever(ctx, stop=stop)


if __name__ == "__main__":
    main()
