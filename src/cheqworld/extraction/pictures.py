"""Picture understanding for photos and videos (Omar 15 Dec 2026; design:
docs/superpowers/specs/2026-12-15-picture-model-design.md).

A photo or video of just the scene (a landslide, heavy rain) has no words, so no category: the
report filter would hold it as "no hazard". SigLIP 2 (`google/siglip2-base-patch16-224`, Apache
2.0, rev 75de2d55, run on the CPU from Local-Tools/models/siglip2-base-patch16-224; nothing is
downloaded here) compares the picture with the descriptions in config/picture_model.yaml. A
video gives up to `max_frames` frames spread through the clip; the label seen in most frames
wins. A hazard counts only when it wins with at least `sure_threshold` (measured: docs/MODELS.md).

Help only: the result is a category suggestion and a chip for the moderator. It never verifies,
publishes or pushes anything by itself; the original file is always kept.
"""

import logging
import threading
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from cheqworld.config import Settings
from cheqworld.core.enums import ReportType
from cheqworld.schemas.records import MediaRef
from cheqworld.storage.local import resolve_media_path

log = logging.getLogger(__name__)

METHOD = "picture_model"
MODEL_NAME = "google/siglip2-base-patch16-224 @75de2d55"
PHOTO_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".heic"}   # .heic: iPhone (15 Dec 2026)


def open_heic_too() -> None:
    """Let Pillow open iPhone .heic photos (pillow-heif, free, BSD; in the `ml` packages)."""
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
    except ImportError:
        log.warning("pillow-heif not installed: .heic photos cannot be read")
VIDEO_SUFFIXES = {".mp4", ".mov", ".3gp", ".webm"}


@dataclass(frozen=True)
class PictureConfig:
    version: str
    sure_threshold: float
    max_frames: int
    normal_label: str
    prompts: dict[str, list[str]]


def load_picture_config(config_dir: Path) -> PictureConfig:
    raw = yaml.safe_load((config_dir / "picture_model.yaml").read_text(encoding="utf-8"))
    return PictureConfig(version=str(raw["version"]), sure_threshold=float(raw["sure_threshold"]),
                         max_frames=int(raw["max_frames"]), normal_label=str(raw["normal_label"]),
                         prompts={k: [str(p) for p in v] for k, v in raw["prompts"].items()})


def class_scores(prompt_probs: list[float], owners: list[str]) -> dict[str, float]:
    """Probabilities of all descriptions (they add up to 1) -> one total per label."""
    out: dict[str, float] = {}
    for label, p in zip(owners, prompt_probs, strict=True):
        out[label] = out.get(label, 0.0) + float(p)
    return out


def decide(frames: list[dict[str, float]], cfg: PictureConfig) -> dict[str, Any]:
    """Per-picture label totals -> the result stored with the event. The label that wins most
    pictures wins (a tie: the higher mean); its score is the mean over the pictures it won."""
    winners = [max(f, key=f.get) for f in frames]
    counts = Counter(winners)
    mean = {k: sum(f.get(k, 0.0) for f in frames) / len(frames) for k in frames[0]}
    label = max(counts, key=lambda k: (counts[k], mean.get(k, 0.0)))
    won = [f[label] for f, w in zip(frames, winners, strict=True) if w == label]
    score = sum(won) / len(won)
    top = sorted(mean.items(), key=lambda kv: -kv[1])[:3]
    return {"label": label, "score": round(score, 3), "frames": len(frames),
            "sure": label != cfg.normal_label and score >= cfg.sure_threshold,
            "top": [{"label": k, "score": round(v, 3)} for k, v in top],
            "model": MODEL_NAME, "version": cfg.version}


def frame_indices(total: int, n: int) -> list[int]:
    """At most n frame numbers, spread evenly over 0..total-1 (the middle of each part)."""
    if total <= 0:
        return []
    if total <= n:
        return list(range(total))
    return [int((i + 0.5) * total / n) for i in range(n)]


def _to_image(frame):
    return frame.to_image()


def video_frames(path: Path, max_frames: int):
    """Up to `max_frames` pictures from a video, spread through the whole clip (PyAV). Only the
    chosen frames become pictures (review C1: a long clip held as pictures needs many GB)."""
    import av

    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        total = stream.frames or sum(1 for p in container.demux(stream) if p.size)
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        wanted = set(frame_indices(total, max_frames))
        out = []
        for i, frame in enumerate(container.decode(stream)):
            if i in wanted:
                out.append(_to_image(frame))
                if len(out) == len(wanted):
                    break
    return out


def images_for(media: MediaRef, media_root: Path, cfg: PictureConfig) -> list:
    """The pictures to look at: a photo itself, or frames of a video; nothing for other files."""
    from PIL import Image, ImageOps

    path = resolve_media_path(media_root, media.stored_path)
    suffix = path.suffix.lower()
    if media.kind == ReportType.PHOTO and suffix in PHOTO_SUFFIXES:
        if suffix == ".heic":
            open_heic_too()
        with Image.open(path) as im:
            im.draft("RGB", (1024, 1024))        # JPEG: decode small (bounded memory)
            im = ImageOps.exif_transpose(im)     # phone photos the right way up
            im.thumbnail((1024, 1024))           # the model looks at 224 x 224 anyway
            return [im.convert("RGB")]
    if media.kind == ReportType.VIDEO and suffix in VIDEO_SUFFIXES:
        return [im.convert("RGB") for im in video_frames(path, cfg.max_frames)]
    return []


class SiglipPictures:
    """SigLIP 2 on the CPU: description features are worked out once, then each picture is one
    image pass (about 0.05 s on the Mac)."""

    def __init__(self, model_dir: Path, cfg: PictureConfig):
        import torch
        from transformers import AutoModel, AutoProcessor

        self._torch = torch
        self.model = AutoModel.from_pretrained(str(model_dir)).eval()
        self.proc = AutoProcessor.from_pretrained(str(model_dir))
        self.owners = [label for label, ps in cfg.prompts.items() for _ in ps]
        texts = [p for ps in cfg.prompts.values() for p in ps]
        with torch.no_grad():
            tin = self.proc(text=texts, padding="max_length", max_length=64, return_tensors="pt")
            feats = self.model.get_text_features(**tin)
            feats = getattr(feats, "pooler_output", feats)
            self.text = feats / feats.norm(dim=-1, keepdim=True)

    def scores(self, images: list) -> list[dict[str, float]]:
        torch = self._torch
        with torch.no_grad():
            feats = self.model.get_image_features(**self.proc(images=images, return_tensors="pt"))
            feats = getattr(feats, "pooler_output", feats)
            feats = feats / feats.norm(dim=-1, keepdim=True)
            logits = feats @ self.text.T * self.model.logit_scale.exp() + self.model.logit_bias
            probs = torch.softmax(logits, dim=-1).tolist()
        return [class_scores(p, self.owners) for p in probs]


def evaluate(rows: list[tuple[str, str, float]], thresholds: list[float],
             normal: str) -> dict[str, Any]:
    """(correct label, model label, model score) per picture -> how good each sure level is:
    flagged = hazard labels at or above it; right = flagged and correct; normal_flagged = normal
    pictures wrongly flagged (`cheqworld eval-pictures`, docs/MODELS.md)."""
    per_label: dict[str, dict[str, int]] = {}
    for gold, label, _ in rows:
        d = per_label.setdefault(gold, {"photos": 0, "top1_correct": 0})
        d["photos"] += 1
        d["top1_correct"] += gold == label
    hazards = sum(gold != normal for gold, _, _ in rows)
    out: dict[str, Any] = {"photos": len(rows),
                           "top1_correct": sum(g == lbl for g, lbl, _ in rows),
                           "per_label": per_label, "thresholds": {}}
    for th in thresholds:
        flagged = [(g, lbl) for g, lbl, s in rows if lbl != normal and s >= th]
        right = sum(g == lbl for g, lbl in flagged)
        out["thresholds"][f"{th:g}"] = {
            "flagged": len(flagged), "right": right,
            "precision": round(right / len(flagged), 3) if flagged else None,
            "hazards_found": right, "hazards": hazards,
            "normal_flagged": sum(g == normal for g, _ in flagged)}
    return out


_lock = threading.Lock()
_cache: dict[str, Any] = {}


def get_picture_model(settings: Settings) -> SiglipPictures | None:
    """The shared model if PICTURE_MODEL_ENABLED and its files are present, else None. A model
    that fails to load is remembered as None (logged once): reports go on as before (review I3,
    like the text model)."""
    if not settings.picture_model_enabled:
        return None
    path = settings.picture_model_path
    if not (path / "model.safetensors").exists():
        log.warning("Picture model switched on but not found in %s; photos handled as before",
                    path)
        return None
    key = str(path)
    with _lock:
        if key not in _cache:
            try:
                _cache[key] = SiglipPictures(path, load_picture_config(settings.config_dir))
                log.info("Picture model loaded: %s", MODEL_NAME)
            except Exception:  # noqa: BLE001 - a broken model must never stop reports
                log.exception("Picture model could not be loaded; photos handled as before")
                _cache[key] = None
    return _cache[key]


def analyse_pictures(media: list[MediaRef], media_root: Path,
                     settings: Settings) -> dict[str, Any] | None:
    """The first photo or video of a report -> its result, or None (off, no picture, failure:
    the report is then handled exactly as before)."""
    if not settings.picture_model_enabled:
        return None
    if not any(m.kind in (ReportType.PHOTO, ReportType.VIDEO) for m in media):
        return None   # no picture: the 1.5 GB model is not even loaded
    try:
        model = get_picture_model(settings)
        if model is None:
            return None
        cfg = load_picture_config(settings.config_dir)
    except Exception:  # noqa: BLE001 - never stop a report
        log.exception("Picture model unavailable; photos handled as before")
        return None
    for m in media:
        try:
            images = images_for(m, media_root, cfg)
            if not images:
                continue
            with _lock:   # one at a time: the model is shared and CPU-heavy
                frames = model.scores(images)
            return decide(frames, cfg)
        except Exception:  # noqa: BLE001 - an odd file must never stop the report
            log.exception("Picture model failed on %s; trying the next file", m.stored_path)
    return None
