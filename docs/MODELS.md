# Models (optional, pretrained only)

Register: [`config/model_register.yaml`](../config/model_register.yaml). Status:
`GET /v1/models`.

## Rules

- **No training, fine-tuning or automatic updates.** Moderator outcomes are saved in
  `evaluation_examples` only to *measure* pretrained models.
- Nothing is downloaded by code. A model loads only when `approved: true` and
  `downloaded: true`, its weights exist in `Local-Tools/models/<local_dir>`, and an adapter has
  been added after approval.
- Output is advisory: it may add a suggestion, but it can never verify an incident, publish
  anything, or remove a review requirement. Original evidence is always kept.

## Where a model adds value (everything else is ordinary code)

| Task | Proposed model (not downloaded) | Fallback in use now |
|---|---|---|
| Similar reports with different wording | `intfloat/multilingual-e5-small` | Exact hash + trigram Jaccard |
| Hazard category from multilingual text | `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli` (zero-shot) | English/Hindi keyword rules |
| Voice notes / video audio | `Systran/faster-whisper-small` (only if voice input is enabled) | Original audio sent to moderators |
| OCR | Tesseract (software, `hin`+`eng` data) | Original image sent to moderators |

Licence, languages and hardware figures in the register are preliminary. Each will be verified
from the official model card when you approve that specific model.

## Integration points

`src/cheqworld/models_ai/register.py` defines the `EmbeddingModel`, `CategorySuggester` and
`SpeechToText` protocols. `get_embedding_model()` and `get_category_suggester()` return `None`
until an approved adapter is added.
