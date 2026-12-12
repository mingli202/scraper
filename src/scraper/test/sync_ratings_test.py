import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from scraper import sync_ratings
from scraper.models import LecLab, ParsedPdf, Rating, Section


class FakeConvex(sync_ratings.Convex):
    def __init__(self, known: list[dict[str, str | None]]):
        super().__init__(Path("."), prod=False)
        self.known = known
        self.calls: list[tuple[str, dict[str, Any] | None]] = []

    def run(self, function: str, args: dict[str, Any] | None = None) -> Any:
        self.calls.append((function, args))
        if function == "ratings/queries:getKnownPidsPage":
            assert args is not None
            opts = args["paginationOpts"]
            start = int(opts["cursor"] or 0)
            end = start + opts["numItems"]
            return {
                "page": self.known[start:end],
                "isDone": end >= len(self.known),
                "continueCursor": str(end),
            }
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


def test_table_pids_are_read_page_by_page(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(sync_ratings, "KNOWN_PIDS_PAGE_SIZE", 2)
    known: list[dict[str, str | None]] = [
        {"prof": f"Prof, {i}", "pId": str(i)} for i in range(5)
    ]
    convex = FakeConvex(known)

    assert sync_ratings.get_table_pids(convex) == known
    cursors = [(args or {})["paginationOpts"]["cursor"] for _, args in convex.calls]
    assert cursors == [None, "2", "4"]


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


@pytest.mark.parametrize(("stdout", "result"), [("", None), ("\n", None), ("[]\n", [])])
def test_run_parses_the_cli_output(
    monkeypatch: pytest.MonkeyPatch, stdout: str, result: Any
):
    def fake_run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        assert cmd[:4] == ["bunx", "convex", "run", "fn"]
        return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(sync_ratings.subprocess, "run", fake_run)

    assert sync_ratings.Convex(Path("."), prod=False).run("fn") == result


def test_pdf_profs_are_the_unique_profs_of_the_parsed_pdf(
    monkeypatch: pytest.MonkeyPatch,
):
    def section(id: str, *profs: str) -> Section:
        return Section(
            id=id,
            code="420-110-AB",
            section=id,
            leclabs=[LecLab(prof=p) for p in profs],
        )

    parsed = ParsedPdf(
        semester="WINTER 2027",
        sections_by_id={
            "1": section("1", "Bérubé, Amélie", "Doe, Jane"),
            "2": section("2", "Doe, Jane", ""),
        },
    )
    monkeypatch.setattr(sync_ratings.lib, "the_entire_loop", lambda _: parsed)

    profs = sync_ratings.get_pdf_profs(Path("new.pdf"))

    assert sorted(profs) == ["Bérubé, Amélie", "Doe, Jane"]
