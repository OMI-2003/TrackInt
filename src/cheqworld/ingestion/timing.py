"""PRE / LIVE / POST / UNCLEAR event-timing classification (ordinary rules, no ML).

Strong signals: provider validity fields (CAP onset/expires), claimed event time, reporter's
own choice. Weak signals: tense/time words in the text. Conflicting strong signals -> UNCLEAR.
UNCLEAR items always go to moderator review.
"""

import re
from datetime import datetime, timedelta

from cheqworld.core.enums import EventTiming
from cheqworld.core.text import nfc
from cheqworld.schemas.common import Timestamps
from cheqworld.schemas.records import TimingResult

FUTURE_TOLERANCE = timedelta(minutes=15)

CUES: dict[EventTiming, dict[str, list[str]]] = {
    EventTiming.PRE: {
        "en": ["forecast", "expected", "likely", "predicted", "warning for", "alert for",
               "tomorrow", "next 24 hours", "next 48 hours", "coming days", "advisory for"],
        "hi": ["पूर्वानुमान", "संभावना", "आशंका", "अगले 24", "अगले 48", "आने वाले"],
    },
    EventTiming.LIVE: {
        "en": ["right now", "currently", "ongoing", "happening", "is blocked", "are stuck",
               "stranded", "trapped", "at the moment", "now"],
        "hi": ["अभी", "इस समय", "जारी है", "फंसे हुए", "फँसे हुए", "बंद है"],
    },
    EventTiming.POST: {
        "en": ["yesterday", "last week", "last month", "last year", "was blocked", "reopened",
               "has been cleared", "restored", "anniversary", "aftermath"],
        "hi": ["पिछले", "बीते", "हुआ था", "बहाल", "खुल गया", "खोल दिया"],
    },
}


def text_cues(text: str) -> dict[EventTiming, list[str]]:
    text = nfc(text)
    lowered = text.casefold()
    found: dict[EventTiming, list[str]] = {}
    for timing, langs in CUES.items():
        hits = [t for t in langs["en"] if re.search(r"\b" + re.escape(t) + r"\b", lowered)]
        hits += [t for t in langs["hi"] if nfc(t) in text]
        if hits:
            found[timing] = hits
    return found


def _from_timestamps(
    ts: Timestamps, now: datetime, live_window: timedelta, post_after: timedelta
) -> tuple[EventTiming | None, str, str]:
    """Return (timing or None, reason, confidence)."""
    if ts.expires_at and ts.expires_at < now:
        return EventTiming.POST, "provider expiry time has passed", "high"
    if ts.onset_at and ts.onset_at > now + FUTURE_TOLERANCE:
        return EventTiming.PRE, "provider onset time is in the future", "high"
    if ts.onset_at or ts.effective_at:
        start = ts.onset_at or ts.effective_at
        if start <= now + FUTURE_TOLERANCE and (ts.expires_at is None or now <= ts.expires_at):
            return EventTiming.LIVE, "within provider validity window", "high"
    if ts.event_time_end and ts.event_time_end < now:
        return EventTiming.POST, "claimed event end time has passed", "medium"
    if ts.event_time:
        delta = now - ts.event_time
        if delta < -FUTURE_TOLERANCE:
            return EventTiming.PRE, "claimed event time is in the future", "medium"
        if delta <= live_window:
            return EventTiming.LIVE, f"claimed event time within last {live_window}", "medium"
        if delta >= post_after:
            return EventTiming.POST, f"claimed event time older than {post_after}", "medium"
        return None, "claimed event time falls between live and post windows", "low"
    return None, "no event or validity time available", "low"


def classify_timing(
    *,
    timestamps: Timestamps,
    text: str,
    reporter_hint: EventTiming | None,
    now: datetime,
    live_window_hours: float,
    post_after_hours: float,
) -> TimingResult:
    reasons: list[str] = []
    ts_timing, ts_reason, ts_conf = _from_timestamps(
        timestamps, now, timedelta(hours=live_window_hours), timedelta(hours=post_after_hours)
    )
    reasons.append(f"timestamps: {ts_reason}")

    hint = reporter_hint if reporter_hint and reporter_hint != EventTiming.UNCLEAR else None
    if hint:
        reasons.append(f"reporter selected {hint}")

    strong = {t for t in (ts_timing, hint) if t}
    if len(strong) > 1:
        reasons.append("conflict between timestamps and reporter selection")
        return TimingResult(classification=EventTiming.UNCLEAR, confidence="low", reasons=reasons)
    if len(strong) == 1:
        timing = strong.pop()
        confidence = ts_conf if timing == ts_timing else "medium"
        cues = text_cues(text)
        if cues and timing not in cues:
            reasons.append(f"note: text wording suggests {sorted(str(c) for c in cues)}")
        return TimingResult(classification=timing, confidence=confidence, reasons=reasons)

    cues = text_cues(text)
    if len(cues) == 1:
        timing, terms = next(iter(cues.items()))
        reasons.append(f"text cues only: {terms}")
        return TimingResult(classification=timing, confidence="low", reasons=reasons)
    if len(cues) > 1:
        reasons.append(f"conflicting text cues: {dict((str(k), v) for k, v in cues.items())}")
    else:
        reasons.append("no timing cues in text")
    return TimingResult(classification=EventTiming.UNCLEAR, confidence="low", reasons=reasons)
