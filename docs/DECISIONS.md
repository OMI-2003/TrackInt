# Decisions log

## Approved (3 Nov 2026)

1. **Database:** MongoDB only. Geospatial queries use 2dsphere indexes. No PostgreSQL/PostGIS.
2. **Backend:** Python 3.12 + FastAPI.
3. **Structure:** `Project-Code/` (Git) and `Local-Tools/` (local-only). Confidential documents
   and secrets stay out of Git.
4. **Free-first:** no billing or paid plans. Unconfirmed or paid providers stay disabled or
   mocked.
5. **No training/fine-tuning.** Optional pretrained-model interfaces only; no weight download
   without approval.
6. **Storage/jobs:** local disk for media; a simple asyncio scheduler with MongoDB job records.
   No Redis, Kafka or Kubernetes.
7. **Event timing:** PRE / LIVE / POST / UNCLEAR. UNCLEAR goes to moderator review. Nearby help,
   facilities and routes are separate response features.
8. **Publishing:** moderator review for community, uncertain and high-impact items. Official
   items are shown only with source and warning labels, and only if use is permitted. Nothing
   is verified by API or model alone. Stale or unavailable sources are shown explicitly.
9. **Scope:** backend API only; supports five report types (text, photo, voice, video,
   document).
10. **Sources:** best free source per task. NASA FIRMS is used only for satellite fire
    detections. No scraping without confirmed permission.

## Implementation choices made within those decisions

- PyMongo's native async client (`AsyncMongoClient`); Motor is not used.
- String UUIDs for `_id`, to keep the JSON simple.
- Moderator/admin authentication uses API keys stored as SHA-256 hashes in `API_KEYS`. This is
  enough for a local MVP; replace it with proper user accounts before any public deployment.
- Event times submitted without a timezone are assumed to be Asia/Kolkata, and the item is
  flagged for review.
- Language identification uses a script heuristic with low confidence; moderators see the
  original text.
- PDF/DOCX parsing, OCR and speech-to-text are deferred, because they need extra packages or
  models.
- Uploaded media is stored unchanged, which keeps EXIF/location metadata. Moderator-only access
  is enforced. Stripping metadata for any public display is an open item.

## Open items (need a decision or approval)

- Production-use and redistribution confirmation for SACHET; IMD, USDMA, PWD, CWC and GSI
  access.
- Rate limiting and spam/abuse controls on `POST /v1/reports` (P1).
- Data retention periods and DPDP Act review for reporter data and media.
- Which budget document governs, before any paid service is considered.
