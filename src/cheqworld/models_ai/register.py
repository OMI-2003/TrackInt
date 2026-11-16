"""Model register + optional integration points for APPROVED pretrained models.

Rules (enforced here):
- Pretrained weights only; no training, fine-tuning or automatic updates.
- A model is loadable only if `approved: true`, `downloaded: true` in config/model_register.yaml
  AND its weights exist under Local-Tools/models/<local_dir>. Nothing is downloaded by code.
- Outputs are advisory: they may add suggestions, never verify or lower review requirements.
"""

from pathlib import Path
from typing import Any, Protocol

from cheqworld.config import Settings


class EmbeddingModel(Protocol):
    version: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class CategorySuggester(Protocol):
    version: str

    def suggest(self, text: str, labels: list[str]) -> list[tuple[str, float]]: ...


class SpeechToText(Protocol):
    version: str

    def transcribe(self, audio_path: Path) -> tuple[str, str | None, float | None]: ...


def model_status(entry: dict[str, Any], settings: Settings) -> dict[str, Any]:
    weights = settings.models_dir / entry.get("local_dir", "__missing__")
    weights_present = weights.is_dir() and any(weights.iterdir())
    usable = bool(entry.get("approved") and entry.get("downloaded") and weights_present)
    reason = (
        "ready" if usable
        else "not approved" if not entry.get("approved")
        else "not downloaded" if not entry.get("downloaded") or not weights_present
        else "unknown"
    )
    return {
        **{k: entry.get(k) for k in ("task", "purpose", "model_id", "modality", "languages",
                                     "licence", "hardware", "limitations", "advisory_only")},
        "approved": bool(entry.get("approved")),
        "downloaded": bool(entry.get("downloaded")),
        "weights_present": weights_present,
        "usable": usable,
        "status": reason,
        # adapters are added only after a model is approved
        "loader_implemented": bool(entry.get("loader_implemented", False)),
    }


def get_embedding_model(settings: Settings, register: list[dict]) -> EmbeddingModel | None:
    """Returns None until a specific model is approved, downloaded and an adapter added."""
    return None


def get_category_suggester(settings: Settings, register: list[dict]) -> CategorySuggester | None:
    return None
