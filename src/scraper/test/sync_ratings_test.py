import json
from pathlib import Path
from typing import Any

import pytest

from scraper import sync_ratings
from scraper.models import Rating


class FakeConvex(sync_ratings.Convex):
    def __init__(self, known: list[dict[str, str | None]]):
        super().__init__(Path("."), prod=False)
        self.known = known
        self.calls: list[tuple[str, dict[str, Any] | None]] = []

    def run(self, function: str, args: dict[str, Any] | None = None) -> Any:
        self.calls.append((function, args))
        if function == "ratings/queries:getKnownPids":
            return self.known
        return None


def test_known_pids_fall_back_to_the_local_pids(tmp_path: Path):
    local = tmp_path / "pids.json"
    _ = local.write_text(
        json.dumps({"Bérubé, Amélie": "1", "Gone, Glen": "2", "Local, Lou": "3"})
    )
    convex = FakeConvex(
        [
            {"prof": "Bérubé, Amélie", "pId": "10"},
            {"prof": "Gone, Glen", "pId": None},
            {"prof": "Table, Tim", "pId": None},
        ]
    )

    assert sync_ratings.get_known_pids(convex, local) == {
        "Bérubé, Amélie": "10",
        "Gone, Glen": "2",
        "Local, Lou": "3",
        "Table, Tim": None,
    }
    assert sync_ratings.get_known_pids(convex, None) == {
        "Bérubé, Amélie": "10",
        "Gone, Glen": None,
        "Table, Tim": None,
    }


def test_save_ratings_upserts_in_batches(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(sync_ratings, "UPSERT_BATCH_SIZE", 2)
    convex = FakeConvex([])
    ratings = [Rating(prof=f"Prof, {i}", pId=str(i)) for i in range(5)]

    sync_ratings.save_ratings(convex, ratings)

    assert [f for f, _ in convex.calls] == ["ratings/mutations:upsertRatings"] * 3
    sent = [r for _, args in convex.calls for r in (args or {})["ratings"]]
    assert sent == [r.model_dump(mode="json", by_alias=True) for r in ratings]
    assert sent[0] == {
        "prof": "Prof, 0",
        "score": 0,
        "avg": 0,
        "nRating": 0,
        "takeAgain": 0,
        "difficulty": 0,
        "status": "foundn't",
        "pId": "0",
    }
