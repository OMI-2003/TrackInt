"""Built-in pages (Part E, approved by Omar 20 Nov 2026): GET /moderator and GET /demo; GET /flow
(11 Dec 2026) walks the whole chain - sources, report, processing, moderator, reward, public
map, forecast, journey - with real API calls.

Static shells with no data, like /monitor: the browser loads the page, then reads the /v1 API.
The login token stays in the page's memory only. Every reply carries strict security headers:
no caching, no framing, and a content policy that allows only this backend, the pinned map
library on cdnjs, Google Fonts and OpenStreetMap map tiles.
"""

from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter(include_in_schema=False)
PAGES = Path(__file__).resolve().parents[1] / "web"

CSP = ("default-src 'self'; "
       "script-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com; "
       "style-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com "
       "https://fonts.googleapis.com; "
       "font-src https://fonts.gstatic.com; "
       "img-src 'self' data: blob: https://*.tile.openstreetmap.org; "
       "media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
       "form-action 'self'")
SECURITY_HEADERS = {"Cache-Control": "no-store", "X-Frame-Options": "DENY",
                    "Content-Security-Policy": CSP,
                    "Referrer-Policy": "strict-origin-when-cross-origin",
                    "X-Content-Type-Options": "nosniff"}


@lru_cache(maxsize=4)
def _page(name: str) -> str:
    return (PAGES / name).read_text(encoding="utf-8")


def page_response(name: str) -> HTMLResponse:
    return HTMLResponse(_page(name), headers=SECURITY_HEADERS)


@router.get("/moderator", response_class=HTMLResponse)
async def moderator_page() -> HTMLResponse:
    return page_response("moderator.html")


@router.get("/demo", response_class=HTMLResponse)
async def demo_page() -> HTMLResponse:
    return page_response("demo.html")


@router.get("/flow", response_class=HTMLResponse)
async def flow_page() -> HTMLResponse:
    return page_response("flow.html")
