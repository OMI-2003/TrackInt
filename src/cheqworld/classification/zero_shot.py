"""Zero-shot, multi-label category suggestions with a pretrained NLI model (step 8B).

Model: MoritzLaurer/mDeBERTa-v3-base-mnli-xnli (MIT), files in
Local-Tools/models/mdeberta-v3-base-mnli-xnli; loaded from disk only (never downloaded here).
For each taxonomy category the model judges whether the report entails "The report describes
<category description>." and returns P(entailment) against P(contradiction). Categories are
scored independently, so a report can get several (multi-label).

Advisory only: suggestions are labelled as model output, never remove keyword categories and
never change review requirements. If the model cannot load, the pipeline works as before.
"""

import logging
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from cheqworld.config import Settings

log = logging.getLogger(__name__)

MODEL_NAME = "MoritzLaurer/mDeBERTa-v3-base-mnli-xnli@8adb042"
_lock = threading.Lock()


@lru_cache(maxsize=4)
def load_hypotheses(config_dir: Path) -> tuple[str, dict[str, str]]:
    data = yaml.safe_load((config_dir / "zero_shot.yaml").read_text(encoding="utf-8"))
    return data["template"], dict(data["descriptions"])


class ZeroShotCategories:
    def __init__(self, model_dir: Path, template: str, descriptions: dict[str, str]):
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        self._torch = torch
        self.tokenizer = AutoTokenizer.from_pretrained(model_dir, local_files_only=True)
        # mDeBERTa does not support FP16 inference: load as float32 on the CPU.
        self.model = AutoModelForSequenceClassification.from_pretrained(
            model_dir, local_files_only=True, dtype=torch.float32).eval()
        ids = self.model.config.label2id
        self._ent, self._con = ids["entailment"], ids["contradiction"]
        self.template, self.descriptions = template, descriptions

    def scores(self, text: str, max_chars: int = 2000) -> dict[str, float]:
        labels = list(self.descriptions)
        hyps = [self.template.format(self.descriptions[k]) for k in labels]
        torch = self._torch
        with _lock, torch.no_grad():  # one inference at a time; the model is shared
            enc = self.tokenizer([text[:max_chars]] * len(hyps), hyps, return_tensors="pt",
                                 padding=True, truncation="only_first", max_length=256)
            logits = self.model(**enc).logits
            probs = torch.softmax(logits[:, [self._con, self._ent]], dim=1)[:, 1]
        return {k: round(float(p), 4) for k, p in zip(labels, probs, strict=True)}


    def ask(self, text: str, questions: dict[str, str], max_chars: int = 2000) -> dict[str, float]:
        """Yes/no questions as full sentences (report filter, approved 19 Nov 2026): the same
        entailment-vs-contradiction score as `scores`, for arbitrary hypotheses."""
        keys = list(questions)
        torch = self._torch
        with _lock, torch.no_grad():
            enc = self.tokenizer([text[:max_chars]] * len(keys), [questions[k] for k in keys],
                                 return_tensors="pt", padding=True, truncation="only_first",
                                 max_length=256)
            logits = self.model(**enc).logits
            probs = torch.softmax(logits[:, [self._con, self._ent]], dim=1)[:, 1]
        return {k: round(float(p), 4) for k, p in zip(keys, probs, strict=True)}


def merge_model_suggestion(keyword_cats: list, scores: dict[str, float], taxonomy,
                           threshold: float) -> list:
    """Add the model's single best category if it scores >= threshold and the keyword rules did
    not already find it. Measured best on the held-out test set (docs/MODELS.md): adding only
    the top label keeps precision high; adding every label above the threshold does not."""
    from cheqworld.schemas.records import CategorySuggestion

    if not scores:
        return keyword_cats
    label, best = max(scores.items(), key=lambda kv: kv[1])
    have = {c.label for c in keyword_cats}
    if best < threshold or label in have:
        return keyword_cats
    group = next((c.group for c in taxonomy.categories if c.id == label), None)
    suggestion = CategorySuggestion(label=label, group=group, score=round(best, 3),
                                    method="model", model_version=MODEL_NAME)
    real = [c for c in keyword_cats if c.label != taxonomy.fallback]
    return [*real, suggestion]  # a model label replaces the "other" fallback


_cache: dict[str, Any] = {}


def get_category_model(settings: Settings) -> ZeroShotCategories | None:
    """The shared model if CATEGORY_MODEL_ENABLED and its files are present, else None."""
    if not settings.category_model_enabled:
        return None
    key = str(settings.category_model_path)
    if key not in _cache:
        try:
            template, descriptions = load_hypotheses(settings.config_dir)
            _cache[key] = ZeroShotCategories(settings.category_model_path, template,
                                             descriptions)
            log.info("Category model loaded: %s", MODEL_NAME)
        except Exception:  # noqa: BLE001 - a missing/broken model must not stop the pipeline
            log.exception("Category model could not be loaded; keyword rules only")
            _cache[key] = None
    return _cache[key]
