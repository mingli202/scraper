import pytest
from fastapi.testclient import TestClient

from api.app import app
from scraper import scraper
from scraper.models import Rating, Status

client = TestClient(app)

SECRET = "test-secret"
BODY = {"pids": {"Doe, Jane": "123", "Roe, Rick": None}, "profs": ["New, Nick"]}


@pytest.fixture(autouse=True)
def secret(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("RATINGS_SCRAPE_SECRET", SECRET)


def test_scrape_rejects_missing_or_wrong_secret():
    assert client.post("/ratings/scrape", json=BODY).status_code == 401
    res = client.post("/ratings/scrape", json=BODY, headers={"x-scrape-secret": "nope"})
    assert res.status_code == 401


def test_scrape_is_disabled_without_a_configured_secret(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.delenv("RATINGS_SCRAPE_SECRET")
    res = client.post("/ratings/scrape", json=BODY, headers={"x-scrape-secret": ""})
    assert res.status_code == 503


def test_scrape_rates_known_and_new_profs_skipping_failures(
    monkeypatch: pytest.MonkeyPatch,
):
    seen: list[tuple[str, str | None]] = []

    def fake_get_rating(prof: str, saved_pids: dict[str, str | None]) -> Rating:
        seen.append((prof, saved_pids.get(prof)))
        if prof == "Roe, Rick":
            raise ConnectionError("blocked")
        return Rating(prof=prof, pId=saved_pids.get(prof), status=Status.FOUND)

    monkeypatch.setattr(scraper, "get_rating", fake_get_rating)

    res = client.post(
        "/ratings/scrape",
        json={**BODY, "profs": ["New, Nick", "Doe, Jane", " "]},
        headers={"x-scrape-secret": SECRET},
    )

    assert res.status_code == 200
    assert sorted(seen) == [
        ("Doe, Jane", "123"),
        ("New, Nick", None),
        ("Roe, Rick", None),
    ]
    assert sorted((r["prof"], r["pId"]) for r in res.json()) == [
        ("Doe, Jane", "123"),
        ("New, Nick", None),
    ]
