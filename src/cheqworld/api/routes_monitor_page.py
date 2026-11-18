"""The built-in monitoring page (approved by Omar 18 Nov 2026): GET /monitor.

A static shell with no data: an admin logs in on the page (normal login), and the page then
reads GET /v1/admin/monitor every 60 s. The login token stays in the page's memory only.
"""

from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter(include_in_schema=False)
PAGE = Path(__file__).resolve().parents[1] / "monitoring" / "page.html"


@lru_cache(maxsize=1)
def _page() -> str:
    return PAGE.read_text(encoding="utf-8")


@router.get("/monitor", response_class=HTMLResponse)
async def monitor_page() -> HTMLResponse:
    return HTMLResponse(_page(), headers={"Cache-Control": "no-store",
                                          "X-Frame-Options": "DENY"})
