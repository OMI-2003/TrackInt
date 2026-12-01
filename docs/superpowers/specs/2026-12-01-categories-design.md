# Categories on the moderator page, with multiple categories (1 Dec 2026)

Asked by Omar on 30 Nov ("classify the reports into categories in the moderator page");
direction approved on 1 Dec ("both are approved, go ahead"): (A) see and sort by category and
(B) make sure the category is right before it goes public. His addition: "categories need to be
right, but reports can have multiple categories, so handle that too."

## Why
Every report already gets suggested categories (keyword rules EN/HI/Hinglish + the zero-shot
model), but the moderator page barely shows them: task cards show none, group cards only the
hazard in the title, and the moderator cannot change a category: the AI's guess is what gets
published. A real report often has more than one ("landslide blocked the road", "cloudburst,
flood, bridge washed away").

## What exists (checked in the code)
- `config/taxonomy.yaml`: 17 categories, each in one of 8 topics (topic names EN/HI), plus the
  fallback `other`. Category names EN/HI: `config/alert_rules.yaml` → `fast_alerts.hazard_names`
  (all 18 present). Seriousness: `severity.defaults` (high: landslide, flood, cloudburst,
  snow_avalanche, earthquake, fire, accident, medical_emergency, wildlife_attack, dam_break;
  moderate: heavy_rain, thunderstorm_lightning, road_blockage, infrastructure_outage, crime,
  protest, fog; low: other).
- Reports: `event_categories` rows (position, label, score, method keyword/model).
- Incidents: `categories` text[] (already a list). Public `topic` = topic of the most serious
  category (`alerts/severity.main_category`); `default_title` uses the FIRST non-`other` one
  (inconsistent when the list is not ordered by seriousness).
- UNVERIFIED groups (`fast_alerts`): one `hazard` (main category at creation) and `topic`.
- Confirm APIs (`/v1/review/unverified/{id}/confirm`, `/v1/review/tasks/{id}/confirm`) take
  `categories`; the page sends the AI's suggestions unchanged. A group confirm that REUSES an
  existing incident ignores `categories`. Reports linked into a confirmed group store the AI's
  categories as "moderator categories" in `evaluation_examples` (wrong for measuring the model).
- Public `/v1/alerts?topic=` matches only the main topic.

## Goals
1. Every card on the moderator page shows its categories as chips (the leading one first).
2. A topic filter above the list (All + the 8 topics, with counts for the open tab); a card is
   shown under a topic when ANY of its categories is in that topic.
3. Confirm forms (group and single report) let the moderator tick the right categories,
   pre-ticked with the current ones; what is ticked is what the public sees.
4. Multiple categories everywhere: ticked together, stored together, shown together.
5. "Change category" before confirming (on an UNVERIFIED alert, which is already public) and
   after (on a live confirmed alert).
6. New categories later = config only (taxonomy.yaml + hazard_names + severity defaults); the
   page builds its lists from the API, never from a hard-coded list.

## Non-goals
- No change to the AI model or the keyword lists; no new categories now.
- No Hindi on the moderator page (moderator-only; Omar reads both). Public texts stay EN + HI.
- No per-category end times or push texts.

## Anti-goals (a failure even if it works)
- A serious hazard hidden behind a mild one (e.g. public topic "Traffic" for a landslide).
- The AI's guess silently overriding what the moderator ticked.
- A category list that has to be edited in the page code when a category is added.

## Approaches
- **A. Tick all that apply; the most serious one leads (picked by Claude; Omar handed over the
  how).** The leading category = the existing `main_category` rule (most serious by
  `severity.defaults`; ties keep the order of the list). It decides the system title, the icon
  and the public topic. Fewest taps, consistent with the severity rules, a serious hazard can
  never hide behind a mild one.
- B. The moderator picks a "main" plus extras. More control, one more decision per confirm, and
  a mild main could hide a serious extra (anti-goal 1).
- C. One category only. Ruled out by Omar's "multiple categories".

## Design

### Rules (one helper used everywhere a list is stored or returned)
`order_categories(rules, taxonomy, ids) -> list[str]`: drop duplicates; `other` only when it is
the only one; leading category (main_category) first, the rest in taxonomy order.
`check_categories(taxonomy, ids)`: 1 to 4 ids, every id known (taxonomy or `other`), else 422
with a plain message ("Choose at least one category", "At most 4 categories", "Unknown category
'x'"). Max 4 (e.g. cloudburst + flood + landslide + road blocked) is Claude's call.

### Database (migration 0013, back up the demo DB first)
`fast_alerts.categories text[] NULL`, `fast_alerts.categories_by_moderator boolean NOT NULL
DEFAULT false`, `fast_alerts.pushed_hazard text NULL`. NULL categories (old rows) = `[hazard]`.
`hazard` and `topic` always follow the leading category of `categories`.

### Who may change a group's categories (builder check, Claude's calls)
- **Until a moderator sets them, the reports add up:** at creation `categories` = the report's
  suggestions (ordered); each joining report's suggestions are added (ordered, at most 4: the
  least serious drop off), so "UNVERIFIED: Road blocked" becomes "UNVERIFIED: Landslide" when a
  later report says landslide (anti-goal 1). `hazard`/`topic` follow; severity only goes up
  (today's join rule).
- **Once a moderator sets them** ("Change category" or confirm), `categories_by_moderator` =
  true and nothing automatic changes them again (anti-goal 2): joining reports stay members,
  the push gate never rewrites `hazard`. The gate still pushes such a group only when its push
  type is one of the moderator's categories.
- **Push follow-ups name what people were warned about:** when a group is pushed,
  `pushed_hazard` = the hazard in that push; CONFIRMED / CANCELLED follow-ups use
  `pushed_hazard` (else `hazard`), so a CANCELLED always matches the UNVERIFIED warning people
  got. (Push is off until going online; the open push question for Mark as over / Take down is
  separate.)
- **The reporter's topic stays an exception (Part A rule kept):** a group whose only category is
  `other` keeps the topic the reporter chose in the app. Every topic filter (moderator page and
  public `/v1/alerts?topic=`) matches an item when its own `topic` or any of its categories'
  topics is the chosen one.
- Detail screens show "set by moderator" from `categories_by_moderator` (groups) and from the
  confirm (incidents: the moderator always confirms the categories).

### API
- `GET /v1/categories` (public): `{topics: [{id, names: {en, hi}}], categories: [{id, topic,
  names: {en, hi}, level}], fallback: "other", max_per_item: 4}` — from the config files.
- Moderator lists carry `categories` (ordered ids): `/v1/review/tasks` (each task: its report's
  suggested categories; also in grouped mode), `/v1/review/unverified` (each group),
  `/v1/review/now` (inside the group/task card), `/v1/review/live` (each live alert).
- Confirm (group and task): `categories` checked and ordered. Group confirm uses them for a new
  incident AND for a reused one (stored on the incident, system title rewritten); the group's
  `categories/hazard/topic` follow; every report of the group gets the moderator's categories in
  `evaluation_examples`. Omitted `categories` = today's behaviour.
- `POST /v1/review/unverified/{id}/categories` `{categories}` (moderator): only for groups not
  confirmed or cancelled. Sets `categories`, `hazard` (leading), `topic`, and the suggested
  severity again with the same rule as at creation (`suggest_for_report` on the categories and
  the group's words). Audit `unverified.categories_changed` (old → new). No push. The public
  UNVERIFIED item changes at once.
- `POST /v1/incidents/{id}/details` gains `categories`: stored ordered; the title is rewritten
  only if it is still the system title of the old categories (a typed title stays); counts as
  activity for the 24 h end (updated_at). Audit includes old → new.
- Public `/v1/alerts?topic=x`: an item matches when any of its `categories` is in topic x
  (`topic` on the item stays the leading one). UNVERIFIED items' `categories` = the group's.
- `default_title` uses the leading category (consistent with the topic).

### Moderator page
- After login, load `/v1/categories` once; names in English.
- Chips on every card (Now, Alerts, Held, Flagged, Other, Background, Confirmed): leading
  category bold, then the others; the topic name small. Background/official items show the
  categories they have (fire, earthquake, …).
- Topic filter row under the tabs: All (n) · Weather (n) · Landslide & earthquake (n) · Fire ·
  Traffic · Infrastructure · Health & rescue · Security & unrest · Other. Kept across refreshes
  and tab switches; part of the "did the list change" key; an empty result says "Nothing here
  for this topic".
- One category picker used by every form: checkboxes grouped by topic, pre-ticked; a live line
  "Leads: Landslide (the most serious)"; at least 1, at most 4 (5th tick refused with a note).
- Confirm forms (group + task) contain the picker; "Change category" button on Alerts-tab group
  cards and Confirmed-tab live cards opens the picker in a form with Cancel.
- Detail screens list the categories with "suggested by AI / keywords" or "set by moderator".

### The AI model categorizes first, so its accuracy can be checked (Omar, 1 Dec 2026)
Omar: "an unverified report should already use the ML model for categorization; then I change
the ticks and confirm — I want it to categorize before I update, to check the model accuracy."
Today the model (mDeBERTa zero-shot, on in the demo) already scores every report at intake, but
only its best label at >= 0.9 is kept, and only when the keyword rules did not find it too; the
moderator's choice is stored against the MIX of keyword + model suggestions.
- **At intake, keep the model's own opinion for every report:** `event.extra.category_model_top`
  = its 3 best labels with scores (all labels scored, no threshold, keywords ignored). Only while
  the model is on; reports from before have none. No database change (JSON field).
- **Pre-ticks stay as today** (keyword rules + the model's best label when >= 90% sure): what the
  backend has always suggested. Claude's call: a low-confidence model label is shown but not
  ticked, so a hurried confirm never publishes a 40%-sure guess.
- **The moderator sees the model's pick on every report card and in every picker:** "AI model:
  Flood 62%" (its best label and confidence), marked "not ticked: below 90%" when unsure.
- **Accuracy check:** the moderator's final categories are already stored per report
  (`evaluation_examples`); with `category_model_top` next to them the backend computes, over all
  confirmed reports that have a model opinion (MOCK only in MOCK_MODE): the model's first pick
  is your leading category (n of N, %), is one of your categories (n of N, %), the keyword rules
  found your leading category (n of N, % — for comparison), and how many the model was unsure
  about (< 90%). Shown on `/monitor` ("Category model vs your decisions", all time) and in
  `GET /v1/monitor` (admin), so Omar can watch it grow as he decides. Rejected reports do not
  count (no right category to compare with).

### Docs
FRONTEND_GUIDE (categories endpoint, multi-category items, topic filter), API.md, openapi.json,
DECISIONS, DEMO_SCRIPT (a step for changing a category), MODELS.md (how the accuracy is counted).

## Left to the builder
Chip colours and icons, exact wording of notes and toasts, where the filter row sits.
