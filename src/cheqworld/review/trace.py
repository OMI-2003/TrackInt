"""'Behind the scenes' for one report (Part E, Omar 20 Nov 2026): the steps the backend took and
what came out of each, built only from what is already stored (nothing is re-run or written).
Moderators only: it shows internal details (filter words, exact place, AI scores)."""

from datetime import timedelta, timezone
from typing import Any

from sqlalchemy import select

from cheqworld.alerts.service import feed_display_reason
from cheqworld.alerts.severity import suggest_for_report
from cheqworld.config import Settings
from cheqworld.config_files import AlertRules
from cheqworld.db import Conn, repo
from cheqworld.db import tables as t
from cheqworld.fast_alerts.groups import public_counts
from cheqworld.screening.rules import flag_reasons, held_reasons

FILE_METHODS = {"ocr_tesseract": "photo text read (OCR, Hindi + English)",
                "pdf_text": "PDF text read", "pdf_ocr": "scanned PDF read (OCR)",
                "docx_text": "Word text read", "stt_whisper": "speech turned into text"}
LANGUAGES = {"hi": "Hindi", "en": "English", "mul": "several languages"}
IST = timezone(timedelta(hours=5, minutes=30))
TIMING_WORDS = {"LIVE": "happening now", "PRE": "expected", "POST": "over",
                "UNCLEAR": "not clear"}
PLACE_METHODS = {"submitted_gps": "phone GPS", "gazetteer": "place name in the text",
                 "feed": "position from the source", "feed_area": "area from the source",
                 "moderator": "set by a moderator", "none": "no place"}


SOURCE_TIMES = {"provider expiry time has passed": "the source's expiry time has passed",
                "provider onset time is in the future": "the source says it starts later",
                "within provider validity window": "inside the source's valid time"}


def _timing_reason(reasons: list[str], feed: bool = False) -> str:
    """The deciding reason in plain words (the first one is often a technical note)."""
    for r in reasons:
        if r.startswith("reporter selected "):
            chosen = r.removeprefix("reporter selected ")
            return f"the reporter chose '{TIMING_WORDS.get(chosen, chosen)}'"
        if r.startswith("text cues only: "):
            return "words in the text: " + r.removeprefix("text cues only: ")
        if r.startswith("conflict"):
            return "the reporter's choice and the dates disagree"
    for r in reasons:
        if r.removeprefix("timestamps: ") in SOURCE_TIMES:
            return SOURCE_TIMES[r.removeprefix("timestamps: ")]
    for r in reasons:
        if not r.startswith(("timestamps:", "note:")):
            return r
    return "time sent by the source" if feed else "dates sent with the report"
FALLBACK = "other"
FEED_SHOWN = {   # API suggestions (2 Dec 2026)
    "official_warning": "on the map as an API suggestion (official warning)",
    "satellite_fire": "on the map as an API suggestion (satellite fire, not ground-confirmed)",
    "earthquake": "on the map as an API suggestion (earthquake)",
    "disaster_alert": "on the map as an API suggestion (international disaster alert)",
    "news": "on the map as an API suggestion (news mention, its words never shown)"}


def _step(key: str, ok: bool | None, title: str, detail: str) -> dict[str, Any]:
    return {"key": key, "ok": ok, "title": title, "detail": detail}


def _words(reason: str) -> str:
    """held_abuse:chutiya -> "abuse - 'chutiya'"; held_sensitive:sikh+ki wajah se ->
    "sensitive - 'sikh' + 'ki wajah se'"."""
    code, _, word = reason.partition(":")
    kind = code.split("_", 1)[1].replace("_", " ")
    if not word:
        return kind
    return kind + " - " + " + ".join(f"'{w}'" for w in word.split("+"))


def _files(event) -> dict[str, Any] | None:
    read = [m for m in event.media if m.extraction]
    if not event.media:
        return None
    parts, ok = [], True
    for m in event.media:
        ex = m.extraction
        if ex is None:
            parts.append(f"{m.kind}: kept, not read")
            continue
        label = FILE_METHODS.get(ex.method or "", ex.method or "read")
        parts.append(f"{m.kind}: {label} ({ex.status.replace('_', ' ')})")
        ok = ok and ex.status in ("ok", "low_confidence")
    return _step("files_read", ok and bool(read), "Read the attached files", "; ".join(parts))


async def build_trace(conn: Conn, settings: Settings, rules: AlertRules,
                      report_id: str) -> dict[str, Any] | None:
    raw = await repo.get_raw_item(conn, report_id)
    if raw is None:
        return None
    from cheqworld.alerts.service import suggestion_kind

    feed_kind = suggestion_kind(rules, raw.source.id, raw.source.type) \
        if str(raw.source.type) != "user_report" else None
    is_feed = str(raw.source.type) != "user_report"   # any outside source, not only auto-display
    kinds = (f"item from {raw.source.name}" if is_feed else
             ", ".join(sorted({str(m.kind) for m in raw.media})) or str(raw.report_type))
    steps = [_step("saved", True, "Saved the original",
                   f"{kinds}, received {raw.timestamps.received_at.astimezone(IST):%d %b %H:%M} "
                   "IST; kept unchanged as evidence")]
    event_id = await repo.event_id_for_raw_item(conn, report_id)
    if event_id is None:
        return {"report_id": report_id, "event_id": None, "processing": True, "steps": steps}
    ev = await repo.get_event(conn, event_id)

    if files := _files(ev):
        steps.append(files)
    lang = ev.text.language or {}
    name = LANGUAGES.get(lang.get("code"), lang.get("code") or "unknown")
    steps.append(_step("language", None, "Language", name))
    timing = ev.timing
    when = TIMING_WORDS.get(str(timing.classification), str(timing.classification))
    steps.append(_step("timing", str(timing.classification) != "UNCLEAR", "Timing",
                       f"{when} - {_timing_reason(timing.reasons, is_feed)}"))

    scores = ev.extra.get("category_model_scores") or {}
    found = [c for c in ev.categories if c.label != FALLBACK]
    if found:
        def ai(label: str) -> str:
            if label not in scores:
                return ""
            score = scores[label]
            return (f" - AI agrees {score:.2f}" if score >= settings.category_model_threshold
                    else f" - AI not sure ({score:.2f})")
        hazard = "; ".join(f"{c.label} ({c.method.replace('_', ' ')}){ai(c.label)}"
                           for c in found)
    else:
        hazard = "no hazard found"
    steps.append(_step("hazard", bool(found), "Hazard type", hazard))

    loc = ev.location
    border = {"inside": "inside Uttarakhand", "outside": "outside Uttarakhand",
              "near_border": "near the border"}.get(loc.border_check, "not checked")
    names = [c.name for c in loc.candidates[:1]]
    where = ", ".join(names + ([loc.district] if loc.district else [])) or "no place"
    # Review 15 Dec 2026: a place taken from the photo's own GPS says so (not "phone GPS").
    from_photo = (ev.extra.get("photo_meta") or {}).get("location_used")
    method_word = "the photo's own GPS" if from_photo else PLACE_METHODS.get(loc.method, loc.method)
    steps.append(_step("place", {"inside": True, "outside": False}.get(loc.border_check),
                       "Place and border check",
                       f"{method_word}: {where}, {border}"
                       + (f", {'position' if is_feed else 'GPS'} accuracy {loc.accuracy_m:g} m"
                          if loc.accuracy_m else "")))

    held, flagged = held_reasons(ev.review.reasons), flag_reasons(ev.review.reasons)
    if is_feed:
        steps.append(_step("filter", None, "Report filter",
                           "not used: only citizen reports are checked"))
    elif not settings.screening_enabled:
        steps.append(_step("filter", None, "Report filter", "switched off"))
    elif held:
        steps.append(_step("filter", False, "Report filter",
                           "held: " + "; ".join(_words(r) for r in held)))
    elif flagged:
        steps.append(_step("filter", None, "Report filter",
                           "flagged, please check: " + "; ".join(_words(r) for r in flagged)))
    else:
        steps.append(_step("filter", True, "Report filter", "passed all checks"))

    same = ev.extra.get("possible_same_events") or []
    if ev.duplicate.duplicate_of:
        dup = f"copy of an earlier report ({str(ev.duplicate.method).replace('_', ' ')})"
    elif same:
        dup = f"possibly the same event as {len(same)} earlier report(s)"
    else:
        dup = "a new event"
    steps.append(_step("duplicate", None, "Duplicates and same event", dup))

    if feed_kind is not None:   # the same level the public pin shows (alerts/items.py)
        from cheqworld.alerts.items import suggestion_item
        from cheqworld.config_files import load_taxonomy

        level = suggestion_item(ev, rules, load_taxonomy(settings.config_dir),
                                None)["severity"]["level"]
    else:
        level = suggest_for_report(rules, [c.label for c in ev.categories], ev.text.analysis_text)
    steps.append(_step("severity", None, "Severity", f"{level} (suggested by the rules)"))

    if feed_kind is not None:   # every API item: the suggestion rules decide (2 Dec 2026)
        reason = await feed_display_reason(conn, settings, rules, event_id)
        steps.append(_step("shown", reason is None, "Shown to the public",
                           FEED_SHOWN.get(feed_kind, "on the map") if reason is None
                           else reason))
    if is_feed:
        steps.append(_step("push", False, "Push notification",
                           "no push: only citizen-report alerts can push today"))
        return {"report_id": report_id, "event_id": event_id, "processing": False,
                "steps": steps}

    fa, fe = t.fast_alerts, t.fast_alert_events
    group = (await conn.execute(select(fa).join(fe, fe.c.fast_alert_id == fa.c.id)
                                .where(fe.c.event_id == event_id))).mappings().first()
    if group is not None:
        reports, _people = await public_counts(conn, group["id"])
        state = {"confirmed": "confirmed by a moderator", "expired": "hidden after 6 h",
                 "cancelled": "rejected"}.get(group["status"], "on the map as UNVERIFIED")
        steps.append(_step("shown", group["status"] in ("active", "confirmed"),
                           "Shown to the public",
                           f"{state} ({reports} report{'' if reports == 1 else 's'})"))
    elif held:
        steps.append(_step("shown", False, "Shown to the public",
                           "not shown: held for the moderator"))
    elif not settings.unverified_display_enabled:
        steps.append(_step("shown", False, "Shown to the public",
                           "not shown: 'show at once' is switched off"))
    else:
        steps.append(_step("shown", False, "Shown to the public",
                           "not shown: no usable place or time (the moderator decides)"))

    steps.append(await _push_step(conn, settings, rules, group, held or flagged,
                                  [c.label for c in found]))
    return {"report_id": report_id, "event_id": event_id, "processing": False, "steps": steps}


async def _push_step(conn: Conn, settings: Settings, rules: AlertRules, group,
                     filtered: list[str], labels: list[str]) -> dict[str, Any]:
    title = "Push notification"
    if group is not None:
        n = t.notifications
        sent = (await conn.execute(
            select(n.c.created_at, n.c.status).where(n.c.fast_alert_id == group["id"])
            .order_by(n.c.created_at).limit(1))).first()
        if sent is not None:
            return _step("push", True, title,
                         f"UNVERIFIED push at {sent.created_at:%H:%M} UTC to "
                         f"{group['district']} ({sent.status.replace('_', ' ')})")
    if not settings.fast_alerts_enabled:
        return _step("push", False, title, "no push: fast alerts are switched off")
    if filtered:
        return _step("push", False, title, "no push: held or flagged by the report filter")
    two = [h for h in rules.fast_alerts["two_report_types"] if h in labels]
    if two:
        return _step("push", False, title, f"no push yet: needs a second person ({two[0]})")
    return _step("push", False, title,
                 "no push: an early push needs phone GPS, 'happening now' and AI agreement")
