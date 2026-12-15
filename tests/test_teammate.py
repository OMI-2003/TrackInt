"""Teammate setup (Omar 26 Nov 2026): a teammate's fresh clone gets a working backend with
`cheqworld setup` and `cheqworld download-models`, without Omar's data or secrets."""

import asyncio
import gzip
import hashlib
import json

import httpx
import pytest
from test_boundaries import FEATURES, OSM_POINTS, write_seq

from cheqworld import demo, teammate
from cheqworld.config import PROJECT_ROOT
from cheqworld.db import create_engine

EXAMPLE = ("APP_ENV=development\nINTAKE_HASH_SECRET=\nFIRMS_MAP_KEY=\nMOCK_MODE=true\n"
           "SOURCES_ENABLED=\nSACHET_FEED_URL=\nOCR_ENABLED=true\n")


def secret_of(text):
    return next(line.split("=", 1)[1] for line in text.splitlines()
                if line.startswith("INTAKE_HASH_SECRET="))


def test_env_made_from_the_example_with_a_new_secret(tmp_path):
    (tmp_path / ".env.example").write_text(EXAMPLE)
    msgs = teammate.ensure_env(tmp_path)
    text = (tmp_path / ".env").read_text()
    assert len(secret_of(text)) >= 40 and "MOCK_MODE=true" in text
    assert any("created" in m for m in msgs)
    assert secret_of(text) not in " ".join(msgs)          # never printed

    other = tmp_path / "b"
    other.mkdir()
    (other / ".env.example").write_text(EXAMPLE)
    teammate.ensure_env(other)
    assert secret_of((other / ".env").read_text()) != secret_of(text)


def test_new_env_polls_the_same_feeds_as_the_owner(tmp_path, monkeypatch):
    """Same live data sources as the owner (no differences); keys stay the teammate's own."""
    monkeypatch.setattr(teammate.shutil, "which", lambda name: None)   # no Tesseract here
    (tmp_path / ".env.example").write_text(EXAMPLE)
    teammate.ensure_env(tmp_path)
    lines = (tmp_path / ".env").read_text().splitlines()
    assert "SOURCES_ENABLED=usgs_earthquakes,gdelt,sachet" in lines
    assert "SACHET_FEED_URL=https://sachet.ndma.gov.in/cap_public_website/rss/rss_uttarakhand.xml" \
        in lines
    assert "OCR_ENABLED=false" in lines and "FIRMS_MAP_KEY=" in lines


def test_existing_env_is_never_overwritten(tmp_path):
    (tmp_path / ".env.example").write_text(EXAMPLE)
    mine = "INTAKE_HASH_SECRET=keepme-keepme\nFIRMS_MAP_KEY=abc\n"
    (tmp_path / ".env").write_text(mine)
    teammate.ensure_env(tmp_path)
    assert (tmp_path / ".env").read_text() == mine


def test_empty_secret_in_existing_env_is_filled_only(tmp_path):
    (tmp_path / ".env.example").write_text(EXAMPLE)
    (tmp_path / ".env").write_text("FIRMS_MAP_KEY=abc\nINTAKE_HASH_SECRET=\nMOCK_MODE=false\n")
    teammate.ensure_env(tmp_path)
    lines = (tmp_path / ".env").read_text().splitlines()
    assert lines[0] == "FIRMS_MAP_KEY=abc" and lines[2] == "MOCK_MODE=false"
    assert len(lines[1].split("=", 1)[1]) >= 40


# ---------------------------------------------------------------------------- models

def files(*pairs):
    return tuple(teammate.ModelFile(path=p, url=f"https://example.test/{p}", size=len(b),
                                    sha256=hashlib.sha256(b).hexdigest()) for p, b in pairs)


def client_serving(contents, calls):
    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, content=contents[request.url.path.lstrip("/")])
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_download_verifies_and_skips_what_is_already_there(tmp_path, monkeypatch):
    content = {"a/model.bin": b"weights" * 100, "b/vocab.json": b"{}"}
    monkeypatch.setattr(teammate, "MODEL_FILES", files(*content.items()))
    calls = []
    result = teammate.download_models(tmp_path, client=client_serving(content, calls),
                                      say=lambda m: None)
    assert result == {"downloaded": 2, "present": 0}
    assert (tmp_path / "a/model.bin").read_bytes() == content["a/model.bin"]
    calls.clear()
    again = teammate.download_models(tmp_path, client=client_serving(content, calls),
                                     say=lambda m: None)
    assert again == {"downloaded": 0, "present": 2} and calls == []


def test_wrong_file_is_deleted_and_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(teammate, "MODEL_FILES", files(("a/model.bin", b"the real weights")))
    bad = {"a/model.bin": b"something else!!"}
    with pytest.raises(teammate.SetupError, match="checksum"):
        teammate.download_models(tmp_path, client=client_serving(bad, []), say=lambda m: None)
    assert not any(p.is_file() for p in tmp_path.rglob("*"))


def test_manifest_matches_the_model_folders_the_backend_reads(settings):
    s = settings
    tops = {f.path.split("/")[0] for f in teammate.MODEL_FILES}
    assert tops == {s.stt_model_path.name, s.category_model_path.name, s.tessdata_path.name,
                    s.picture_model_path.name}           # picture model: 15 Dec 2026
    for f in teammate.MODEL_FILES:
        assert len(f.sha256) == 64 and f.size > 0 and f.url.startswith("https://")
        assert "/resolve/main/" not in f.url                  # pinned revisions only


# -------------------------------------------------------------------------- map data

def gz(path, text):
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        fh.write(text)
    return path


def test_map_data_imported_once(settings, tmp_path):
    seq = tmp_path / "b.geojsonseq"
    write_seq(seq, FEATURES)
    boundaries = gz(tmp_path / "b.geojsonseq.gz", seq.read_text(encoding="utf-8"))
    places = gz(tmp_path / "p.geojson.gz", json.dumps(OSM_POINTS))

    async def go():
        engine = create_engine(settings)
        try:
            first = await teammate.import_map_data_if_empty(engine, boundaries=boundaries,
                                                            places=places)
            second = await teammate.import_map_data_if_empty(engine, boundaries=boundaries,
                                                             places=places)
            return first, second
        finally:
            await engine.dispose()
    first, second = asyncio.run(go())
    assert any("imported" in m for m in first)
    assert all("already" in m for m in second)


def test_repo_ships_the_open_map_data():
    for name in ("boundaries.geojsonseq.gz", "facilities-places.geojson.gz"):
        path = PROJECT_ROOT / "seed-data" / "osm" / name
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            assert "{" in fh.read(200)
    assert "ODbL" in (PROJECT_ROOT / "seed-data" / "osm" / "NOTICE.md").read_text()


def test_setup_without_docker_explains(settings, monkeypatch, tmp_path):
    monkeypatch.setattr(teammate, "PROJECT_ROOT", tmp_path)
    (tmp_path / ".env.example").write_text(EXAMPLE)
    monkeypatch.setattr(demo, "docker_running", lambda: False)
    with pytest.raises(teammate.SetupError, match="Docker"):
        teammate.setup(settings)
    assert (tmp_path / ".env").exists()            # the .env step still happened


def test_cli_has_the_two_commands():
    import subprocess
    import sys
    out = subprocess.run([sys.executable, "-m", "cheqworld.cli", "--help"], capture_output=True,
                         text=True, timeout=60).stdout
    assert "setup" in out and "download-models" in out


def test_revision_of_a_brand_new_database_without_postgis(settings):
    """End-to-end trial 26 Nov: setup must not need PostGIS before the tables exist."""
    from dbutil import _url_for, create_fresh_database, drop_database, head_revision

    name = create_fresh_database()                       # empty: no extension, no tables
    try:
        fresh = settings.model_copy(update={"database_url": _url_for(name)})
        assert teammate.current_revision(fresh) is None
    finally:
        drop_database(name)
    assert teammate.current_revision(settings) == head_revision()


# ------------------------------------------------------------ final review 26 Nov fixes

def test_photo_reading_needs_the_language_files_too(tmp_path, monkeypatch):
    """Review I2: OCR reads Local-Tools/models/tessdata, filled only by download-models."""
    monkeypatch.setattr(teammate.shutil, "which", lambda name: "/usr/bin/tesseract")
    (tmp_path / ".env.example").write_text(EXAMPLE)
    models = tmp_path / "models"
    teammate.ensure_env(tmp_path, models_dir=models)
    assert "OCR_ENABLED=false" in (tmp_path / ".env").read_text().splitlines()

    (models / "tessdata").mkdir(parents=True)
    for lang in ("hin", "eng"):
        (models / "tessdata" / f"{lang}.traineddata").write_bytes(b"x")
    (tmp_path / ".env").unlink()
    teammate.ensure_env(tmp_path, models_dir=models)
    assert "OCR_ENABLED=true" in (tmp_path / ".env").read_text().splitlines()


def test_nasa_fires_need_your_own_key_first(tmp_path):
    """Review minor: FIRMS without a key fails every poll; it is switched on with the key."""
    (tmp_path / ".env.example").write_text(EXAMPLE)
    teammate.ensure_env(tmp_path)
    line = next(x for x in (tmp_path / ".env").read_text().splitlines()
                if x.startswith("SOURCES_ENABLED="))
    assert "nasa_firms" not in line and "sachet" in line


@pytest.mark.parametrize("existing", ["INTAKE_HASH_SECRET = \n", 'INTAKE_HASH_SECRET=""\n',
                                      "FIRMS_MAP_KEY=abc\n"])
def test_blank_quoted_or_missing_secret_is_filled(tmp_path, existing):
    (tmp_path / ".env.example").write_text(EXAMPLE)
    (tmp_path / ".env").write_text(existing)
    teammate.ensure_env(tmp_path)
    assert len(secret_of((tmp_path / ".env").read_text())) >= 40


def test_new_env_is_private_to_you(tmp_path):
    (tmp_path / ".env.example").write_text(EXAMPLE)
    teammate.ensure_env(tmp_path)
    assert (tmp_path / ".env").stat().st_mode & 0o077 == 0


class Broken(httpx.SyncByteStream):
    def __iter__(self):
        yield b"half"
        raise KeyboardInterrupt


def test_interrupted_download_leaves_no_half_file(tmp_path, monkeypatch):
    monkeypatch.setattr(teammate, "MODEL_FILES", files(("a/model.bin", b"the real weights")))
    (tmp_path / "a").mkdir()
    (tmp_path / "a/model.bin").write_bytes(b"old wrong file")
    client = httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, stream=Broken())))
    with pytest.raises(KeyboardInterrupt):
        teammate.download_models(tmp_path, client=client, say=lambda m: None)
    assert not any(p.is_file() for p in tmp_path.rglob("*"))   # no .part, wrong file gone


def test_setup_waits_for_a_database_that_is_still_starting(settings, monkeypatch):
    """Review I1: a brand-new database can answer 'healthy' before it accepts connections."""
    answers = iter([ConnectionResetError(), OSError("refused"), "0011"])

    def revision(s):
        a = next(answers)
        if isinstance(a, Exception):
            raise a
        return a
    monkeypatch.setattr(teammate, "current_revision", revision)
    monkeypatch.setattr(teammate.time, "sleep", lambda s: None)
    assert teammate.wait_for_revision(settings, seconds=10) == "0011"


def test_database_that_never_answers_gives_a_clear_message(settings, monkeypatch):
    def revision(s):
        raise OSError("refused")
    monkeypatch.setattr(teammate, "current_revision", revision)
    monkeypatch.setattr(teammate.time, "sleep", lambda s: None)
    with pytest.raises(teammate.SetupError, match="database"):
        teammate.wait_for_revision(settings, seconds=1)
