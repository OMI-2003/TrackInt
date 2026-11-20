# Report filter fixes + Hold/Flag levels - short design

Status: DRAFT for Omar's approval (20 Nov 2026). Built on `feature/part-a-foundations` before the
merge, after the final whole-branch review of Part A + the report filter ("ready with fixes").

## Intent and why

The final review found two leaks of the filter's core promise ("a held report is never public or
pushed"), a failure mode where a broken filter silently loses reports, and many everyday
Uttarakhand reports held by mistake ("Sikh pilgrims stuck near Hemkund Sahib", "polling party
stranded", "please share: road blocked"). Omar wants the full flow complete now with rules only;
model training stays Part F (late December).

## Omar's decisions (20 Nov 2026)

- **Hindi texts of Part A: approved** (all 51).
- **A1** - religion / caste / community / politics words hold a report only together with a
  blame or conflict word; doubtful reports go to the moderator to decide.
- **B1** - sender history counts only rejections marked *fake* or *abusive*; a confirmed report
  from the same sender clears it.
- **C1** - fix all review items 1-8 and filter improvements 1-9 on this branch before merge.
- **Two levels: HOLD and FLAG.**
  - HOLD (as today): not shown, never pushed, waits in the queue; the moderator decides.
  - FLAG (new): shown at once as UNVERIFIED like a clean report; the moderator's queue gets
    "please check" with the reason and the matched word, and flagged tasks sort near the top.

## Approaches for FLAG (Omar took Claude's pick, 1)

1. **Shown normally + private "please check" note (chosen).** No public change, no frontend
   work, no stigma label. A flagged report never triggers a push on its own and never counts as
   the second witness.
2. Shown with a public "being checked" label - more frontend work and new Hindi texts; a label
   next to e.g. a Sikh-pilgrims report could look like suspicion of the community.
3. Short wait (15 min) then shown - delays real emergencies; with one moderator the wait often
   passes unnoticed, so little safety for the delay.

## Design

### 1. Leak fixes (review Critical 1-2)
- `fast_alerts/gate.py clean_witness()`: a report with any `held_*` or `flag_*` reason is never a
  witness. Test: held fire report from A + clean fire report from B nearby -> no push, the held
  report is not a group member.
- Quick confirm (`review/unverified.py`, `review/service.py`): no title given -> the system title
  (`alert_title`: hazard + place), never raw reporter text; summary uses `public_text` only when
  the text is not hidden; any fallback text goes through `clean_public_text`; held members are
  skipped as the source of title/summary. Tests: hide-then-confirm; phone number never in title.

### 2. Fail safe (review Important 3)
- Screening errors are caught: the report is held with `held_filter_error` and still reaches the
  queue (logged). `screening.yaml` is loaded and checked when the API and worker start and in
  `demo check` (a broken file is a clear error, not silently lost reports).

### 3. Hold vs flag rules (A1 + improvements 1, 3, 6, 11)
Reason codes carry the matched entry: `held_sensitive:dharm`, `flag_sensitive:sikh`.
- **abuse** words -> HOLD (unchanged), with the list fixes in section 5.
- **sensitive** split into three lists in `screening.yaml`:
  - `identity` (religion, caste, community, party, election words): alone -> FLAG;
  - `conflict` (blame/conflict words: "ki wajah se", "ne kiya", "because of", "दोषी", "bahari",
    "bhagao", "attack"...): identity + conflict in the same report -> HOLD;
  - `always_hold` (communal-violence terms: danga/दंगा, sampradayik, love jihad, land jihad,
    ghuspaithiye...) -> HOLD on their own.
- **rumour_threat** split: `threat` ("maar dunga", "kill you"...) and `rumour` ("pakki khabar",
  "before it gets deleted", "viral message") -> HOLD; `chain` ("please share", "share karo",
  "sabko bhejo", "forward this") -> FLAG alone, HOLD only together with a rumour word.
- **model questions**: each has `flag_at` and `hold_at` in config. A score at/above `hold_at`
  holds, except when the report has a high-impact hazard keyword (flood, landslide, cloudburst,
  fire, accident...) - then it only flags. Between `flag_at` and `hold_at` -> FLAG. Starting
  values: abusive flag 0.80 / hold 0.90, violence flag 0.80 / hold 0.90, hate flag 0.85 / hold
  0.92; re-measured on a NEW set of ~25 short real-style reports ("Landslide!!! Road
  blocked!!!", "Bear attacked a woman") added to the sample file, not only the 64 they were
  tuned on.
- Flagged reports: create/join the public group as normal; never push alone; never a witness.

### 4. Moderator workflow (improvements 2, 7)
- Queue: new filter `flagged=only|exclude` (like `held=`); flagged tasks sort right after
  urgent ones; reasons shown with the matched word.
- **Release** action `POST /v1/review/tasks/{task_id}/release` (moderator): removes the hold
  reasons (kept in the audit log), adds `released_by_moderator`, then the report creates/joins
  the public UNVERIFIED group as a clean report would. A released report does not push by
  itself (the moderator confirms if it deserves a push). Release on a non-held task -> 409.
- Held tasks are never auto-closed (`queue_tools.auto_close_noise` excludes `held_*`).

### 5. Fewer false holds (review Important 5-6, improvements 4, 5, 8; minor 9, 11)
- Word list fixes: whole-word for `साला`/`साली`/`चमार`/`धर्म`; allow list adds सालाना, धर्मस्थल,
  धर्मार्थ, धर्मेंद्र; Latin allow list (e.g. "b.c. khanduri"); surnames/ordinary words (thakur,
  rajput, dharam, sikh, religious, election) move to `identity` (flag only); `pakistani`,
  `outsiders` move to `identity`.
- `!` look-alike mapping only inside a word (`shit!` still matches).
- Taxonomy: Hinglish endings for stem keywords (gira/giri/gire, tuta/toota/tooti, phata/phati,
  -ed/-ing in English) and missing everyday hazards: house collapse (ghar gir, makaan dhah),
  cracks/subsidence (darar, दरार, dhansna, land sinking), river rising (paani badh, jalstar),
  tree fall, wildlife attack (bhalu, guldar, tendua, bear, leopard, attacked).
- Nonsense: digits count toward the minimum; a report with a high-impact hazard keyword is never
  "nonsense" ("बादल फटा धराली", "Landslide NH-58" pass).

### 6. Copies and campaigns (improvement 8)
- A report marked as a copy (`duplicate_of`) of a held report is held too: `held_copy`.
- 3 or more near-identical texts from different senders within 10 minutes -> the 3rd onwards
  `held_campaign` (forwarded messages, not independent witnesses). Numbers in config.

### 7. Sender history (B1, improvement 9, review Important 7)
- Reject gets an optional `reject_reason`: `fake | abusive | outside_area | old | duplicate |
  other` (stored on the event; added to migration 0011, which is not applied anywhere yet).
- Only `fake` and `abusive` rejections count; only rejections newer than the sender's last
  confirmed report (create/link incident) count. Threshold stays 2 in 30 days.

### 8. Other review items
- Public text cleaning: phones matched by shape (mobile with/without +91, landline with STD
  code, Aadhaar 4-4-4) so two numbers side by side are both removed; number plates only with
  real state codes, so "19 Nov 2026", "10 am 2026", "NH 58 km 1234" stay.
- Partners re-checked under `district_lock` (two first reports at the same moment -> one group).
- Migration 0011: check constraint on `fast_alerts.severity`; existing incidents get severity
  from their categories (spec said so).
- Remove the unused `cancelled`/`hidden` timeline texts or document them; fix stale docstrings
  and spec layer list.

## Non-goals
- No model training or new model download (Part F).
- No public "being checked" label; no change to the public API shape (only moderator API grows).

## Left to the builder
Exact conflict-word list (Omar reads `screening.yaml` once after this change), campaign
similarity measure (reuse the existing near-duplicate check), test layout, doc updates
(API.md, DATA_FLOW.md, MODELS.md, DECISIONS.md, openapi.json; FRONTEND_GUIDE only if the
public API changes - it should not).
