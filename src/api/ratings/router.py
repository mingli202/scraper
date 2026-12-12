import hmac
import os
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException

from scraper import scraper
from scraper.models import ConfiguredBaseModel, Rating

RATINGS_SCRAPE_WORKERS = int(os.environ.get("RATINGS_SCRAPE_WORKERS", str(16)))

router = APIRouter(prefix="/ratings", tags=["Ratings"])


class ScrapeRatingsRequest(ConfiguredBaseModel):
    pids: dict[str, str | None]
    """the known pid (or None) of every prof already rated"""
    profs: list[str]
    """new profs, e.g. from a freshly parsed pdf"""


def _check_secret(secret: str | None):
    """
    Scraping sends a request to ratemyprofessors per prof, so only callers
    holding RATINGS_SCRAPE_SECRET may trigger it
    """
    expected = os.environ.get("RATINGS_SCRAPE_SECRET")
    if not expected:
        raise HTTPException(status_code=503, detail="Ratings scraping is disabled")
    if secret is None or not hmac.compare_digest(secret, expected):
        raise HTTPException(status_code=401, detail="Invalid scrape secret")


@router.post("/scrape")
def scrape_ratings(
    body: ScrapeRatingsRequest,
    x_scrape_secret: Annotated[str | None, Header()] = None,
) -> list[Rating]:
    """
    Scrapes the ratings of every known prof and of the new ones.
    Profs whose scraping failed are left out.
    """
    _check_secret(x_scrape_secret)

    return scraper.scrape_known_and_new(
        body.pids, body.profs, max_workers=RATINGS_SCRAPE_WORKERS
    )
