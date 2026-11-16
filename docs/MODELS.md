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
| OCR | **In use since 16 Nov 2026:** Tesseract 5.5.4 + tessdata_best 4.1.0 (`hin`, `eng`) | Switched off (`OCR_ENABLED=false`): original image sent to moderators |

Licence, languages and hardware figures in the register are preliminary. Each will be verified
from the official model card when you approve that specific model.

## Integration points

`src/cheqworld/models_ai/register.py` defines the `EmbeddingModel`, `CategorySuggester` and
`SpeechToText` protocols. `get_embedding_model()` and `get_category_suggester()` return `None`
until an approved adapter is added.

## OCR (Tesseract) - set up 16 Nov 2026 (approved by Omar)

```bash
brew install tesseract                     # 5.5.4, Apache-2.0; brings only eng + osd data
mkdir -p ../Local-Tools/models/tessdata && cd ../Local-Tools/models/tessdata
curl -LO https://github.com/tesseract-ocr/tessdata_best/raw/4.1.0/hin.traineddata
curl -LO https://github.com/tesseract-ocr/tessdata_best/raw/4.1.0/eng.traineddata
shasum -a 256 *.traineddata
# hin bd2e65a2184af08a167b0be2439e91fa5edbc4394399ca2f692b843ae26e78d6
# eng 8280aed0782fe27257a68ea10fe7ef324ca0f8d85bd2fd145d1c2b560bcb66ba
```

`.env`: `OCR_ENABLED=true`. The worker reads text from photos and from scanned-page images sent
as documents (`.jpg .jpeg .png .webp`; not HEIC). The text is labelled machine-read; text with
mean word confidence below `OCR_MIN_CONFIDENCE` (0.45) is shown to moderators but not used by
the rules. Two made-up notices (Hindi, English) in `tests/fixtures/ocr` are read back exactly.
PDF/DOCX parsing is a separate, later step.
