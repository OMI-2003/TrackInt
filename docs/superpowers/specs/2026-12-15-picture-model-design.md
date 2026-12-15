# Picture understanding for photos and videos (design, 15 Dec 2026)

## Why
Omar (15 Dec 2026): reporters will often send only a photo or a short video of the scene (a
landslide, heavy rain) with no words or speech. Today such a report has no text, so no category:
the report filter holds it (`held_no_hazard`) and it never reaches the map until the moderator
releases it. "This level is to be managed": the scene itself must be recognised.

## Approved
- Free model only (Omar: "only if its free go ahead and download it"): **SigLIP 2 base**
  (`google/siglip2-base-patch16-224`, Apache 2.0, rev 75de2d55, 1.5 GB) in
  `Local-Tools/models/siglip2-base-patch16-224`, runs on the Mac CPU. Pillow (image library) added
  to the `ml` dependency group.
- Test set: both - freely licensed Wikimedia Commons photos collected by Claude (kept in
  `Local-Tools/`, never in Git, with author + licence) and Omar's real Uttarakhand photos/videos.
- Order: picture model first, then the 4 small media fixes.

## How it works
1. **Zero-shot**: SigLIP 2 scores a picture against short English descriptions, several per
   hazard (e.g. landslide: "a landslide with rocks and mud blocking a mountain road"), plus
   "normal scene" descriptions (street, people, selfie, document, room, landscape). Descriptions
   live in `config/picture_model.yaml` (a new hazard = new lines there, no code).
2. **Photo**: one picture. **Video**: up to 8 frames spread evenly through the clip (PyAV, already
   installed); the hazard seen in most frames wins, its score = mean over those frames.
3. **Sure vs unsure**: the top hazard counts only if its score is at least `sure_threshold`
   (set from the test set, aiming at high precision) and above every "normal scene" score.
   - **Sure** -> its category joins the report's categories with method `picture_model` (like the
     text model's suggestion), so the report is no longer held as "no hazard" and shows as
     UNVERIFIED like any report. Review rules (priority, high impact) keep using keyword
     categories only, as for the text model.
   - **Unsure** -> nothing is added; the moderator sees a chip "Picture AI unsure: flood 55%?".
4. Result stored in `event.extra.picture_model` (`model`, `top` 3 labels with scores, `frames`,
   `sure`) and `processing.model_versions.picture`; shown on moderator cards as a chip
   "Picture AI: Landslide 86%". Help only: never verifies, publishes or pushes by itself.
5. Switch `PICTURE_MODEL_ENABLED` (off by default; on in the demo `.env` after measuring);
   missing model files -> skipped, report handled as today.

## After review (15 Dec 2026, Omar "Careful")
- Photo only (only the picture names the hazard): shown only with timing LIVE / PRE from the
  reporter, as `flag_picture_only` (never pushes alone, never a witness, "Please check: photo
  only"); otherwise `held_picture_time`. The filter's hazard exemption uses text categories only.
- Video: only the chosen frames are converted (memory); a model that fails to load is skipped.
- Photos: EXIF orientation, decoded at most 1024 px. Coverage gap: iPhone .heic (next step).

## Not in this step
Sound model (rain / thunder / rushing water: separate question later), photo GPS / time hints,
.heic photos, longer recordings, Hindi spelling (the 4 small fixes, next).

## Tests (first)
Fake model (no download needed in CI): sure photo -> category added + not held; unsure -> not
added + chip data; normal scene wins -> nothing added; video frames vote; model off / files
missing -> unchanged behaviour; config loads; frame sampling picks <= 8 evenly spaced frames.
Measurement on the real test set is a separate script (`cheqworld eval-pictures`), results in
`docs/MODELS.md`.
