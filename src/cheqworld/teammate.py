"""Teammate setup (Omar 26 Nov 2026): a fresh clone gets a working backend.

`cheqworld setup` makes `.env` (with the teammate's OWN new secret), starts the database, creates
the tables on a NEW database, and imports the open map data shipped in `seed-data/osm/`.
`cheqworld download-models` fetches exactly the model files Omar uses (pinned versions, checked
by SHA-256). Omar's database and secrets are never shared (docs/TEAMMATE_SETUP.md).
"""

import asyncio
import gzip
import hashlib
import secrets
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from cheqworld import demo
from cheqworld.config import PROJECT_ROOT, Settings
from cheqworld.db import create_engine
from cheqworld.db import tables as t


class SetupError(Exception):
    """A step failed; the message says what to do."""


# ------------------------------------------------------------------------------------ .env

SECRET_KEY = "INTAKE_HASH_SECRET"


def ensure_env(root: Path, models_dir: Path | None = None) -> list[str]:
    """`.env` from `.env.example` when missing, with a new random sender-hash secret. An existing
    `.env` is never overwritten; only an empty or missing secret is filled. Secrets are never
    printed; a new `.env` is readable by you only."""
    env, example = root / ".env", root / ".env.example"
    models_dir = models_dir or root.parent / "Local-Tools" / "models"
    if not env.exists():
        lines = _new_env_values(example.read_text(encoding="utf-8").splitlines(), models_dir)
        env.write_text(_fill_secret(lines), encoding="utf-8")
        env.chmod(0o600)
        msg = [".env created from .env.example with your own new secret; the owner's live "
               "feeds are switched on (add nasa_firms once you have your own FIRMS_MAP_KEY)"]
        if "OCR_ENABLED=false" in lines:
            msg.append("photo reading switched off until Tesseract is installed and "
                       "`cheqworld download-models` has run (docs/TEAMMATE_SETUP.md)")
        return msg
    lines = env.read_text(encoding="utf-8").splitlines()
    if not any(_is_secret(line) and _value(line) for line in lines):
        env.write_text(_fill_secret(lines), encoding="utf-8")
        return [".env kept; the empty sender-hash secret was filled"]
    return [".env already there (not changed)"]


def _is_secret(line: str) -> bool:
    return line.split("=", 1)[0].strip() == SECRET_KEY and "=" in line


def _value(line: str) -> str:
    return line.split("=", 1)[1].strip().strip("'\"")


# The owner's live feeds (no keys, no secrets). nasa_firms needs the teammate's own free key,
# so it is added by hand together with FIRMS_MAP_KEY (it would fail every poll without one).
NEW_ENV_VALUES = {
    "SOURCES_ENABLED": "usgs_earthquakes,gdelt,sachet",
    "SACHET_FEED_URL": "https://sachet.ndma.gov.in/cap_public_website/rss/rss_uttarakhand.xml",
}


def _new_env_values(lines: list[str], models_dir: Path) -> list[str]:
    tessdata = models_dir / "tessdata"
    ocr = bool(shutil.which("tesseract")) and all(
        (tessdata / f"{lang}.traineddata").is_file() for lang in ("hin", "eng"))
    values = {**NEW_ENV_VALUES, "OCR_ENABLED": "true" if ocr else "false"}
    out = []
    for line in lines:
        key = line.split("=", 1)[0].strip()
        out.append(f"{key}={values[key]}" if key in values and "=" in line else line)
    return out


def _fill_secret(lines: list[str]) -> str:
    new = secrets.token_urlsafe(32)
    out = [f"{SECRET_KEY}={new}" if _is_secret(line) and not _value(line) else line
           for line in lines]
    if not any(_is_secret(line) for line in out):
        out.append(f"{SECRET_KEY}={new}")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------------------- models

@dataclass(frozen=True)
class ModelFile:
    path: str      # relative to the models folder (Local-Tools/models)
    url: str       # pinned revision
    size: int
    sha256: str


_MDEBERTA = ("https://huggingface.co/MoritzLaurer/mDeBERTa-v3-base-mnli-xnli/resolve/"
             "8adb042d524ecd5c26d3e3ba0e3fbcf7e2d0864c/")
_WHISPER = ("https://huggingface.co/deepdml/faster-whisper-large-v3-turbo-ct2/resolve/"
            "4df90f75321148c3a29a9e2351b7ddf8f5b115a8/")
_TESS = "https://github.com/tesseract-ocr/tessdata_best/raw/4.1.0/"
_SIGLIP = ("https://huggingface.co/google/siglip2-base-patch16-224/resolve/"
           "75de2d55ec2d0b4efc50b3e9ad70dba96a7b2fa2/")

# Sizes and SHA-256 of the files on Omar's Mac (checked 26 Nov 2026; docs/MODELS.md).
MODEL_FILES: tuple[ModelFile, ...] = tuple(ModelFile(f"{folder}/{name}", base + name, size, sha)
                                           for folder, base, name, size, sha in (
    ("mdeberta-v3-base-mnli-xnli", _MDEBERTA, "added_tokens.json", 23,
     "fb697283833d25e2c711f1bc37730ecd8b20f4bd5f015db1d84aefe0adc9155a"),
    ("mdeberta-v3-base-mnli-xnli", _MDEBERTA, "config.json", 1066,
     "4e4430c95100d613df80fa01276f231931e1b535557cf62fbb3cc50323e50cca"),
    ("mdeberta-v3-base-mnli-xnli", _MDEBERTA, "model.safetensors", 557652046,
     "65af59b1ff4450b09ecbf13ca35c840dbf038b26ff8e10e5ea89ca724828ed1e"),
    ("mdeberta-v3-base-mnli-xnli", _MDEBERTA, "special_tokens_map.json", 286,
     "9463f61e1b109a8eb4688b829260d7c6b1e6dff04c98ff7269bb89e2b92369b9"),
    ("mdeberta-v3-base-mnli-xnli", _MDEBERTA, "spm.model", 4305025,
     "13c8d666d62a7bc4ac8f040aab68e942c861f93303156cc28f5c7e885d86d6e3"),
    ("mdeberta-v3-base-mnli-xnli", _MDEBERTA, "tokenizer.json", 16331396,
     "3aca3ce69a0a35aeb144a52c4f1d41c4246b8785f8f398315cc8fb6b24057810"),
    ("mdeberta-v3-base-mnli-xnli", _MDEBERTA, "tokenizer_config.json", 1256,
     "df9fd3a4482cc4a866788244824573fab8e74dadd1609d4f0e5997f9e96921dc"),
    ("faster-whisper-large-v3-turbo", _WHISPER, "config.json", 2263,
     "b0253ea6c0d3bea6b1e19e91a02acfd3b53f4467362efcb5a3e6b16c9b3a9b7e"),
    ("faster-whisper-large-v3-turbo", _WHISPER, "model.bin", 1617884929,
     "e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da"),
    ("faster-whisper-large-v3-turbo", _WHISPER, "preprocessor_config.json", 340,
     "7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711"),
    ("faster-whisper-large-v3-turbo", _WHISPER, "tokenizer.json", 2710337,
     "297b13372ac43916285644fb9687add3cc62ee2a1adb60da3dc25cc94c1871fd"),
    ("faster-whisper-large-v3-turbo", _WHISPER, "vocabulary.json", 1068114,
     "c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1"),
    ("tessdata", _TESS, "eng.traineddata", 15400601,
     "8280aed0782fe27257a68ea10fe7ef324ca0f8d85bd2fd145d1c2b560bcb66ba"),
    ("tessdata", _TESS, "hin.traineddata", 11895564,
     "bd2e65a2184af08a167b0be2439e91fa5edbc4394399ca2f692b843ae26e78d6"),
    # Picture understanding (15 Dec 2026), Apache 2.0, checked on Omar's Mac 15 Dec 2026.
    ("siglip2-base-patch16-224", _SIGLIP, "config.json", 253,
     "fe8b5fe6d5734360678fd71c11c21e1ea3364bd8598d34295d9206335973ffd7"),
    ("siglip2-base-patch16-224", _SIGLIP, "model.safetensors", 1500800904,
     "612923381c76ec5a9bed335d1c48827e3f2e506ac31b044b63b2031fadee6a0b"),
    ("siglip2-base-patch16-224", _SIGLIP, "preprocessor_config.json", 394,
     "9b36b57ebaf20f09bf4c22100ccc21877ea6bfe5aead0c00c59f8af8ccefacfc"),
    ("siglip2-base-patch16-224", _SIGLIP, "special_tokens_map.json", 636,
     "baec30ea10906f16adb8c18af7a34023002c1746542612b8b41c9f09e1351351"),
    ("siglip2-base-patch16-224", _SIGLIP, "tokenizer.json", 34363039,
     "cb9140fae3ac5122c972d37adf83e1248471a38147ad76f8215c8872c6fd8322"),
    ("siglip2-base-patch16-224", _SIGLIP, "tokenizer.model", 4241003,
     "61a7b147390c64585d6c3543dd6fc636906c9af3865a5548f27f31aee1d4c8e2"),
    ("siglip2-base-patch16-224", _SIGLIP, "tokenizer_config.json", 47164,
     "14afe629fe4959b9e0d51e1852b8d9f7ad074f90a1a7125a4fcdd17f06e78fc8"),
))


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download_models(models_dir: Path, *, client: httpx.Client | None = None,
                    say: Callable[[str], None] = print) -> dict[str, int]:
    """Fetch every missing or wrong model file; a file is kept only when size and SHA-256
    match. Interrupted downloads leave only a `.part` file, never a half file."""
    own = client is None
    client = client or httpx.Client(follow_redirects=True, timeout=httpx.Timeout(60, read=300))
    counts = {"downloaded": 0, "present": 0}
    try:
        for f in MODEL_FILES:
            dest = models_dir / f.path
            if dest.is_file() and dest.stat().st_size == f.size and _sha256(dest) == f.sha256:
                counts["present"] += 1
                continue
            say(f"downloading {f.path} ({f.size / 1e6:.0f} MB) ...")
            dest.unlink(missing_ok=True)        # a wrong old file never stays
            dest.parent.mkdir(parents=True, exist_ok=True)
            part = dest.with_name(dest.name + ".part")
            h, got = hashlib.sha256(), 0
            try:
                with client.stream("GET", f.url) as res, part.open("wb") as out:
                    res.raise_for_status()
                    for chunk in res.iter_bytes(1 << 20):
                        got += len(chunk)
                        if got > f.size:
                            break               # more than the approved file: stop early
                        h.update(chunk)
                        out.write(chunk)
            except httpx.HTTPError as exc:
                part.unlink(missing_ok=True)
                raise SetupError(f"{f.path}: download failed ({exc}). Check the internet "
                                 "connection and run `cheqworld download-models` again.") from exc
            except BaseException:
                part.unlink(missing_ok=True)    # Ctrl-C, full disk: no half file left
                raise
            if got != f.size or h.hexdigest() != f.sha256:
                part.unlink(missing_ok=True)
                raise SetupError(f"{f.path}: checksum does not match the approved file; it was "
                                 "deleted. Run `cheqworld download-models` again; if it repeats, "
                                 "tell the backend owner.")
            part.replace(dest)
            counts["downloaded"] += 1
    finally:
        if own:
            client.close()
    return counts


# -------------------------------------------------------------------------------- map data

OSM_DIR = PROJECT_ROOT / "seed-data" / "osm"
OSM_AS_OF = datetime(2026, 11, 12, 21, 13, 18, tzinfo=UTC)


async def import_map_data_if_empty(engine, *, boundaries: Path, places: Path) -> list[str]:
    """District boundaries, then places + facilities, from the repo's OpenStreetMap files, only
    when the database has none (re-running setup never imports twice)."""
    from cheqworld.geo.boundaries import import_boundaries
    from cheqworld.geo.osm_import import import_geojson

    async with engine.connect() as conn:
        n_bounds = (await conn.execute(select(func.count()).select_from(t.admin_boundaries))
                    ).scalar_one()
        n_places = (await conn.execute(select(func.count()).select_from(t.places))).scalar_one()
    msgs = []
    for label, count, gz_path, importer in (
            ("district boundaries", n_bounds, boundaries, import_boundaries),
            ("place names and facilities", n_places, places, import_geojson)):
        if count:
            msgs.append(f"{label}: already in the database")
            continue
        with tempfile.TemporaryDirectory() as tmp:
            plain = Path(tmp) / gz_path.name.removesuffix(".gz")
            with gzip.open(gz_path, "rb") as src, plain.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            await importer(engine, plain, OSM_AS_OF)
        msgs.append(f"{label}: imported (OpenStreetMap, data as of 12 Nov 2026)")
    return msgs


# ----------------------------------------------------------------------------------- setup

def current_revision(settings: Settings) -> str | None:
    """The applied migration, or None for a brand-new database (no tables, maybe no PostGIS
    yet: the first migration creates it)."""
    from sqlalchemy import text

    async def go():
        engine = create_engine(settings)
        try:
            async with engine.connect() as conn:
                exists = (await conn.execute(text(
                    "SELECT to_regclass('public.alembic_version') IS NOT NULL"))).scalar_one()
                if not exists:
                    return None
                return (await conn.execute(text("SELECT version_num FROM alembic_version"))
                        ).scalar_one_or_none()
        finally:
            await engine.dispose()
    return asyncio.run(go())



def wait_for_revision(settings: Settings, seconds: float = 90) -> str | None:
    """`current_revision`, retried while a brand-new database is still starting (it can report
    healthy before it accepts connections)."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            return current_revision(settings)
        except (OSError, SQLAlchemyError) as exc:
            if time.monotonic() >= deadline:
                raise SetupError("The database does not accept connections. Is another "
                                 "PostgreSQL using port 5432? Check Docker Desktop, then run "
                                 "`cheqworld setup` again.") from exc
            time.sleep(2)


def setup(settings: Settings, say: Callable[[str], None] = print) -> None:
    """The steps a teammate runs once (safe to run again)."""
    say("1/4 Settings (.env) ...")
    for m in ensure_env(PROJECT_ROOT, settings.models_dir):
        say("    " + m)
    if not demo.docker_running():
        raise SetupError("Docker Desktop is not running. Open it (on Windows: with WSL "
                         "integration switched on), wait until it is ready, then run "
                         "`cheqworld setup` again.")
    settings = Settings()   # read the .env that may have just been made

    say("2/4 Database ...")
    if demo.container_state(demo.POSTGRES) != "healthy":
        if demo._run(["docker", "compose", "up", "-d", "postgres"]).returncode != 0:
            raise SetupError("Could not start the database container (docker compose up -d "
                             "postgres).")
        if not demo._wait(lambda: demo.container_state(demo.POSTGRES) == "healthy", 120, 2):
            raise SetupError("The database did not become ready within 2 minutes.")
    from cheqworld.main import migration_head

    current, head = wait_for_revision(settings), migration_head()
    if current is None:
        from alembic import command

        from cheqworld.cli import alembic_config
        command.upgrade(alembic_config(settings.database_url), "head")
        say(f"    new database: tables created (migration {head})")
    elif current != head:
        raise SetupError(f"Your database is at migration {current}, the code expects {head}. "
                         "Make a backup, then run `cheqworld migrate` (never done "
                         "automatically on a database with data).")
    else:
        say(f"    ready (migration {current})")

    say("3/4 Map data (district boundaries, places, facilities) ...")

    async def map_data():
        engine = create_engine(settings)
        try:
            msgs = await import_map_data_if_empty(
                engine, boundaries=OSM_DIR / "boundaries.geojsonseq.gz",
                places=OSM_DIR / "facilities-places.geojson.gz")
            async with engine.connect() as conn:
                staff = (await conn.execute(select(func.count()).select_from(t.staff_users))
                         ).scalar_one()
            return msgs, staff
        finally:
            await engine.dispose()
    try:
        msgs, staff = asyncio.run(map_data())
    except (OSError, ValueError) as exc:
        raise SetupError(f"Map data import failed ({exc}). The files are in "
                         "seed-data/osm/; run `git pull` and try again.") from exc
    for m in msgs:
        say("    " + m)

    say("4/4 What is left for you:")
    if not staff:
        say("    - your own admin login: cheqworld create-staff <your-name> --role admin")
    missing = [f.path for f in MODEL_FILES if not (settings.models_dir / f.path).is_file()]
    if missing:
        say("    - AI models (optional, 2.1 GB): cheqworld download-models; OCR also needs "
            "Tesseract (docs/TEAMMATE_SETUP.md)")
    say("    - NASA fires (optional): your own free FIRMS_MAP_KEY in .env, then add nasa_firms "
        "to SOURCES_ENABLED")
    say("    - then: cheqworld demo start")
