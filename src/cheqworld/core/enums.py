from enum import StrEnum


class ReportType(StrEnum):
    TEXT = "text"
    PHOTO = "photo"
    VOICE = "voice"
    VIDEO = "video"
    DOCUMENT = "document"
    FEED_ITEM = "feed_item"  # produced by connectors, never by public submissions


class SourceType(StrEnum):
    OFFICIAL_AGENCY = "official_agency"
    RECOGNIZED_ORG = "recognized_org"
    PUBLISHER = "publisher"
    SATELLITE = "satellite"
    USER_REPORT = "user_report"
    UNVERIFIED_SOCIAL = "unverified_social"


class EventTiming(StrEnum):
    PRE = "PRE"          # expected future event
    LIVE = "LIVE"        # happening now
    POST = "POST"        # historical / ended
    UNCLEAR = "UNCLEAR"  # always routed to moderator review


class LifecycleState(StrEnum):
    CANDIDATE = "candidate"
    PRELIMINARY = "preliminary"
    VERIFIED = "verified"
    UPDATED = "updated"
    CORRECTED = "corrected"
    RESOLVED = "resolved"
    EXPIRED = "expired"
    RETRACTED = "retracted"


ACTIVE_STATES = {
    LifecycleState.PRELIMINARY,
    LifecycleState.VERIFIED,
    LifecycleState.UPDATED,
    LifecycleState.CORRECTED,
}

# Hard rule 2: only present and future calamities are public (feed, alert page, risk, route
# hazards, pushes). Past events (POST) are never published; they may feed history later.
PUBLIC_TIMINGS = (EventTiming.PRE.value, EventTiming.LIVE.value)


class ReviewStatus(StrEnum):
    PENDING = "pending"
    IN_REVIEW = "in_review"
    NEEDS_INFO = "needs_info"
    DONE = "done"


class ReviewDecision(StrEnum):
    CREATE_INCIDENT = "create_incident"
    LINK_TO_INCIDENT = "link_to_incident"
    ACKNOWLEDGE = "acknowledge"   # reviewed, no incident needed (e.g. context only)
    REJECT = "reject"
    NEEDS_INFO = "needs_info"


class ConnectorState(StrEnum):
    NOT_IMPLEMENTED = "not_implemented"
    DISABLED = "disabled"
    MISCONFIGURED = "misconfigured"
    TERMS_NOT_ACCEPTED = "terms_not_accepted"   # gated / non-commercial licence, not accepted
    CONFIGURED_UNVERIFIED = "configured_unverified"
    LIVE_VERIFIED = "live_verified"
    ERROR = "error"


class Freshness(StrEnum):
    FRESH = "fresh"
    STALE = "stale"
    UNAVAILABLE = "unavailable"
    NEVER_FETCHED = "never_fetched"
    NOT_APPLICABLE = "not_applicable"


class AlertKind(StrEnum):
    OFFICIAL_WARNING = "official_warning"
    SATELLITE_DETECTION = "satellite_detection"
    MODERATED_INCIDENT = "moderated_incident"
    UNVERIFIED_REPORT = "unverified_report"   # fast alert, before moderator review
    API_SUGGESTION = "api_suggestion"         # an API item before moderator review (2 Dec 2026)


class Role(StrEnum):
    ADMIN = "admin"
    MODERATOR = "moderator"
    SYSTEM = "system"


class JobStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
