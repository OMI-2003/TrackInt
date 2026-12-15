# Models (optional, pretrained only)

Register: [`config/model_register.yaml`](../config/model_register.yaml). Status:
`GET /v1/models`.

## Rules

- **No automatic updates.** Moderator outcomes are saved in `evaluation_examples` only to
  *measure* models. Fine-tuning: only the planned Part F (Omar, 19 Nov 2026; below), on
  Claude-written, Omar-checked examples - never on real user reports.
- Nothing is downloaded by code. A model loads only when `approved: true` and
  `downloaded: true`, its weights exist in `Local-Tools/models/<local_dir>`, and an adapter has
  been added after approval.
- Output is advisory: it may add a suggestion, but it can never verify an incident, publish
  anything, or remove a review requirement. Original evidence is always kept.

## Where a model adds value (everything else is ordinary code)

| Task | Model | Without the model |
|---|---|---|
| Similar reports with different wording | **Tested 16 Nov 2026, not used:** `intfloat/multilingual-e5-small` added nothing (see below) | Exact hash + trigram Jaccard, plus "possibly the same event" links: place + time + shared hazard type |
| Hazard category from multilingual text | **In use (approved 16 Nov 2026):** `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli` (zero-shot, multi-label), switch `CATEGORY_MODEL_ENABLED` | English/Hindi keyword rules (always on; used when the switch is off) |
| Voice notes / video audio | **In use:** Whisper large-v3-turbo (faster-whisper, CTranslate2), chosen 16 Nov 2026, switch `STT_ENABLED` | When off: original audio sent to moderators |
| OCR | **In use since 16 Nov 2026:** Tesseract 5.5.4 + tessdata_best 4.1.0 (`hin`, `eng`), switch `OCR_ENABLED` | When off: original image sent to moderators |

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
PDF/DOCX: added 16 Nov 2026 (`extraction/documents.py`, pypdf 6.21 + python-docx 1.2, no
model). PDFs with a text layer are read directly (Hindi cleaned for split vowel signs and the
"ि" sign; the reph "र्" can still appear displaced, e.g. "मागर्" for "मार्ग"); scanned PDFs
send their JPEG page images through the OCR. Limits: 50 pages, 20 OCR images, Word files that
unpack beyond 100 MB are refused.

## Category model (zero-shot, multi-label) - step 8B, 16 Nov 2026

Model `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli`, revision `8adb042d524e…` (MIT, 0.3B
parameters, XNLI accuracy Hindi 77.1%). Only the needed files were downloaded to
`Local-Tools/models/mdeberta-v3-base-mnli-xnli` (565 MB; `model.safetensors` sha256
65af59b1ff44…). Runs with PyTorch 2.14.1 + Transformers 5.20.2 (`ml` dependency group), on the
CPU in float32, about 0.1 s per report, 1.5 s to load.

Chosen after comparing with `mDeBERTa-v3-base-xnli-multilingual-nli-2mil7` (same size, Hindi
76.9%, machine-translated training data) and `bge-m3-zeroshot-v2.0` (twice the size, training
data under mixed licences; its `-c` commercial version scores much lower).

How it is used: for each category the model judges "The report describes <description>."
(`config/zero_shot.yaml`); every category is scored on its own (multi-label). Only the single
best label is added, and only if it scores at least `CATEGORY_MODEL_THRESHOLD` (0.9) and the
keyword rules did not find it. It is labelled `method: model` and never changes review,
priority or "high impact" decisions (those use the keyword categories only).

Measured with `uv run cheqworld eval-categories` (evaluation only, never training):

| Test set | Method | Precision | Recall | F1 | False alarms |
|---|---|---|---|---|---|
| v1, 55 sentences (wording tuned here) | keywords | 0.97 | 0.48 | 0.65 | 1/8 |
| | keywords + model top-1 ≥ 0.9 | 0.93 | 0.66 | 0.77 | 1/8 |
| **v2 held-out, 30 new sentences** | keywords | 1.00 | 0.29 | 0.45 | 0/4 |
| | **keywords + model top-1 ≥ 0.9** | **0.95** | **0.50** | **0.66** | **0/4** |

Adding every label above a threshold was much worse (precision 0.3-0.6): the model ticks
several related categories.

After the keyword fixes of step 8C (Hinglish words, plurals; taxonomy r3), held-out set:
keywords alone precision 0.94 / recall 0.45 / F1 0.61; keywords + model top-1 0.93 / 0.66 /
**F1 0.77**, no false alarms. Hinglish F1 0 -> 0.83 (optimistic: the Hinglish words were chosen
after seeing the test sentences; measure again on real reports). The test sets were
written by Claude from typical report styles; replace/extend them with real moderator-checked
reports when available.

### Accuracy against the moderator's decisions (1 Dec 2026, Omar)
At intake the backend keeps the model's own 3 best labels for every report
(`event.extra.category_model_top`: all labels scored, no threshold, keywords ignored), before
anyone decides. When the moderator confirms (ticks the final categories; several possible, the
most serious leads), `/monitor` and `GET /v1/admin/monitor` (`category_accuracy`) count, over
all confirmed reports with a stored pick (latest decision per report; rejected ones have no
right category and do not count): the model's first pick = the leading category, the first pick
is one of the moderator's categories, the keyword rules found the leading category (for
comparison), and how many first picks were below the 0.9 threshold. Evaluation only; nothing
is trained on these decisions.

## "Possibly the same event" - step 8C, 16 Nov 2026 (no model)

Tested `intfloat/multilingual-e5-small` (MIT, 118M parameters, rev 614241f) on labelled report
pairs (`tests/fixtures/eval/similar_pairs_v1.jsonl`, 20 same / 18 different;
`similar_pairs_v2_holdout.jsonl`, 8 / 8, same place). Its cosine similarities were all between
0.77 and 0.97: it measures topic, not event ("No electricity in Haldwani" vs "No water supply in
Haldwani" 0.97; "Snowfall closed the road to Auli" vs "... to Munsiyari" 0.95). Inside the
place/time window, "shared hazard category" alone gave exactly the same results as "shared
category + e5 similarity >= 0.84", and a higher e5 threshold only lost links. Decision (Omar):
no model; the 486 MB e5 files were deleted.

Rule used (`ingestion/same_event.py`): a report from people or news is linked to earlier
original events within `DUPLICATE_WINDOW_HOURS` (48) and `DUPLICATE_RADIUS_M` (5 km) that share
a hazard category. Shown as `event.extra.possible_same_events` + an info signal; never hides,
merges, counts as corroboration or publishes. Measured with `uv run cheqworld eval-same-event`:

| Pairs (in window) | Same event found | Wrong links |
|---|---|---|
| v1, keywords + model | 16/20 | 2/11 |
| **v2 held-out, keywords + model** | **7/8** | **0/8** |
| v2 held-out, keywords only | 5/8 | 0/8 |

Remaining wrong links: near-identical wording about different things of the same type ("no
electricity" vs "no water supply" in one town). A moderator dismisses them in seconds.

## Translation - step 8D, 16 Nov 2026: not in the MVP

Tested `Helsinki-NLP/opus-mt-hi-en` (Apache-2.0, 300 MB, rev a7d96a1) on 30 Hindi reports
(`tests/fixtures/eval/translation_eval_v1.jsonl`, 110 facts such as place, hazard, road status,
people hurt). Only 63/110 facts (57%) survived; it invented places ("उत्तरकाशी" -> "North
Carolina"), garbled a road-closure notice and once produced an offensive word. Not usable; files
deleted. `facebook/nllb-*` is non-commercial (CC-BY-NC) and was not considered.

Decision (Omar): no machine translation in the MVP. Omar, the only moderator, reads Hindi and
English; OCR, the category model and the same-event rule already work on Hindi; originals are
always kept, so translation can be added later and run over all stored reports. Candidate for
later: `ai4bharat/indictrans2-indic-en-dist-200M` (MIT, 913 MB, 22 Indian languages; gated -
needs a Hugging Face account, `trust_remote_code` and IndicTransToolkit; test with the same file).

## Speech-to-text - 16 Nov 2026

Omar wanted voice reports in the MVP ("moderate accuracy is fine", then "go for the best fit").
Engine `faster-whisper` 1.2.1 (MIT) with CTranslate2 4.8 and PyAV 19 (audio decoded by our own
code: faster-whisper's helper passes an option PyAV 19 removed). Test: 16 made-up reports spoken
by the macOS voices Lekha (Hindi) and Aman/Rishi (Indian English), saved as m4a; key facts and
character error rate (CER) measured, int8 on the CPU (8 threads):

| Model | Hindi CER | Hindi key facts | English CER | Time per note |
|---|---|---|---|---|
| Systran/faster-whisper-small | 23% | 33% | 2% | 2.4 s |
| Systran/faster-whisper-medium | 17% | 46% | 3% | 7.1 s |
| **deepdml/faster-whisper-large-v3-turbo-ct2** | **11%** | **59%** | 3% | **8.4 s** |
| Systran/faster-whisper-large-v3 | 11% | 51% | 3% | 14.7 s |

All four chose the right language 16/16. Kept: large-v3-turbo (MIT, rev 4df90f7, model.bin
sha256 e76620f8...); the other three were deleted. Hindi names are often misspelled
("जो शीमत" for जोशीमठ), so place matching from voice is weaker than from typed text; hazard
words come through more often (भूस्खलन, हिमस्खलन, बादल फटा). Synthetic voices are cleaner than
real phone audio: re-measure on real voice reports. Language is chosen between Hindi and English
only (Urdu probability counts as Hindi). Settings: `STT_ENABLED`, `STT_MAX_SECONDS` (600 since
15 Dec 2026; was 120), `STT_MIN_CONFIDENCE` (0.5; test notes scored 0.69-0.92), `STT_THREADS` (8).

**Word list (15 Dec 2026, Omar):** Whisper gets hazard and place words before it listens
(`config/speech_words.yaml`, Hindi or English by the detected language). On a Hindi voice note
it fixed "बादल फता" -> "बादल फटा" and "बंध" -> "बंद" (so the cloudburst / road-closed keywords
match); "सड़क" was still misheard. The existing Hindi + English fixtures still pass. Loose
("fuzzy") Hindi keyword matching was not added: it would match wrong words.


## Report filter questions (second job of the category model) - 19 Nov 2026

The report filter (`screening/`, `config/screening.yaml`, approved by Omar 19 Nov) asks the SAME
mDeBERTa model yes/no questions (`ZeroShotCategories.ask`). Measured with
`uv run cheqworld eval-screening` on `tests/fixtures/screening_examples.yaml` (64 sample reports
written by Claude: 30 clean, 27 caught by word rules, 7 harmful without listed words):

| Setup | Correct | Clean held wrongly | Harmful missed |
|---|---|---|---|
| Word rules only (`--no-model`) | 57 / 64 | 0 | 7 |
| First 4 questions at 0.80 (abusive, rumour, threat, sensitive) | 35 / 64 | 28 | 1 |
| **3 measured questions (in use)** | **59 / 64** | **0** | **5** |

Per-question scores: "rumour", "threat" and "religion/caste/politics" questions scored clean
disaster reports as high as harmful ones (median 0.83-0.86) or never fired (about 0.00), so they
are not used. In use: "abusive, insulting or hateful" (threshold 0.80; clean max 0.56), "The
writer says they will attack or kill someone." (0.80; clean max 0.45), "This text expresses
hatred toward people." (0.85; clean max 0.68). Caveat: the questions were chosen on this same
small set; real accuracy will be lower. The word lists and the moderator remain the safety net.
About 1 extra second per report.

### 20 Nov 2026: flag and hold levels, re-measured

Each question now FLAGS at one score and HOLDS at a higher one (abusive 0.80 / 0.90, violence
0.80 / 0.90, hate 0.85 / 0.92), and never holds a report that names a high-impact hazard (only
flags it). Sample file now 89 reports labelled shown / flagged / held (25 new short,
exclamation-heavy real reports). `eval-screening` with the model: 78 / 89 exact; 0 clean reports
held by the model; 4 short clean reports ("Landslide!!! Road blocked!!!", "बादल फटा धराली") only
flagged (hate 0.85-0.92 - shown anyway); of the 7 subtle harmful reports without listed words, 4
are shown and 2 flagged (they mention a flood or landslide, so the AI may only flag them) - Part F
should fix these. Word rules alone: every rules-only sample at its exact level (test).

### Category keywords after taxonomy r5 (20 Nov 2026)

Everyday wording added (gira/giri/gire, tuta, bah gaya, darar/cracks, land sinking, river rising,
dam break, house collapse, tree fall, wild-animal attack as a new category; English -ed/-ing
endings). Held-out set: keywords alone P 0.947 / R 0.474 / F1 0.632 (was 0.94 / 0.45 / 0.61);
keywords + model top-1 >= 0.9: P 0.867 / R 0.684 / F1 0.765 (was 0.93 / 0.66 / 0.77), no false
alarms. Bare "snow" and "stuck" were tried and removed: they linked different events ("tourists
enjoy fresh snow", "pilgrims stuck in the darshan queue").

## Picture understanding (SigLIP 2) - 15 Dec 2026 (approved by Omar)

- **Why** (Omar): a photo or short video of just the scene (landslide, heavy rain) has no words,
  so before this it had no category and was held as `held_no_hazard`.
- **Model**: `google/siglip2-base-patch16-224` (Apache 2.0, rev 75de2d55, 1.5 GB, CPU),
  `Local-Tools/models/siglip2-base-patch16-224`; `cheqworld download-models` fetches it (SHA-256
  checked). Zero-shot: the picture is compared with English descriptions per label in
  `config/picture_model.yaml` (softmax over all descriptions, added up per label), plus 13
  "normal scene" descriptions. Video: up to 8 frames spread through the clip; most frames win.
- **Speed**: model loads in about 0.6 s; about 0.05 s per picture (8 frames about 0.4 s).
- **Test set**: 100 freely licensed Wikimedia Commons photos (author + licence in
  `Local-Tools/eval/pictures-commons/manifest.json`, never in Git), checked by eye: 68 used
  (normal 23, landslide 11, flood 10, heavy snow 10, heavy rain 8, fire 4, avalanche 2).
  `cheqworld eval-pictures` re-runs it (any folder with a `labels.json`).

| Sure level | Flagged | Right | Precision | Hazards found (of 45) | Normal photos flagged (of 23) |
|---|---|---|---|---|---|
| 0.5 | 45 | 40 | 0.89 | 40 | 2 |
| 0.6 | 42 | 39 | 0.93 | 39 | 1 |
| **0.7 (chosen)** | 39 | 37 | **0.95** | **37** | **0** |
| 0.8 | 37 | 35 | 0.95 | 35 | 0 |
| 0.9 | 33 | 32 | 0.97 | 32 | 0 |

Top-1 overall 61 / 68. Misses are mostly between near hazards (rain read as flood, snow as
avalanche). **Caveat**: the "normal" descriptions were added after a first run on this same set,
so these numbers are optimistic; Omar's real Uttarakhand photos and videos are the honest test
(re-run `cheqworld eval-pictures --dir <folder>` and adjust `sure_threshold`). A short video made
from 3 landslide photos: landslide 0.98 over 8 frames.

## Part F - fine-tuning (planned, late December 2026)

Omar's decision (19 Nov): fine-tune mDeBERTa for both jobs (report type + filter) before the MVP
deadline. Data: ~500 realistic Uttarakhand reports written by Claude (English, Hindi, Hinglish;
hazards, abuse, rumours, threats, sensitive topics, nonsense), Omar checks a sample; the 64
filter samples above are the start. No real user data. Train on Omar's Mac (M4, 16 GB; torch +
transformers installed; Rs 0). Switch on only if better at BOTH jobs on held-out test reports;
keep the current model to switch back.
