"""
Scrapes the ratings on this machine and saves them in the convex ratings table,
the same way an admin upload with "Update ratings" does, but without the
backend's time limit.

Uses the convex cli of the next-schedule-maker project, so you must be logged
in to convex there.

To publish a new pdf with fresh ratings, run this with `--pdf` first, then
upload the pdf: the upload attaches the ratings from the table.
"""

import json
import logging
import subprocess
from pathlib import Path
from typing import Annotated, Any

import requests
import typer
from pydantic import TypeAdapter

from scraper import lib, util
from scraper.files import Files
from scraper.models import Rating, Section
from scraper.scraper import scrape_known_and_new

logger = logging.getLogger(__name__)

DEFAULT_CONVEX_DIR = Path(__file__).parents[3] / "next-schedule-maker"
UPSERT_BATCH_SIZE = 200
KNOWN_PIDS_PAGE_SIZE = 500


class Convex:
    def __init__(self, convex_dir: Path, prod: bool):
        self.convex_dir = convex_dir
        self.prod = prod

    def run(self, function: str, args: dict[str, Any] | None = None) -> Any:
        """
        Runs the given convex function and returns its result
        """
        cmd = ["bunx", "convex", "run", function, json.dumps(args or {})]
        if self.prod:
            cmd.append("--prod")

        res = subprocess.run(
            cmd, cwd=self.convex_dir, capture_output=True, text=True, check=False
        )
        if res.returncode != 0:
            raise RuntimeError(f"convex run {function} failed:\n{res.stderr}")

        # functions returning nothing (like mutations) print nothing
        if res.stdout.strip() == "":
            return None
        return json.loads(res.stdout)


def get_known_pids(
    convex: Convex, local_pids_path: Path | None
) -> dict[str, str | None]:
    """
    The pid of every prof in the ratings table. A prof without a pid there
    falls back to its pid in the local pids file, if given.
    """
    pids: dict[str, str | None] = {}

    if local_pids_path is not None and local_pids_path.exists():
        pids.update(util.get_saved_pids(local_pids_path))
        logger.info(f"{len(pids)} pids in {local_pids_path}")

    known = get_table_pids(convex)
    logger.info(f"{len(known)} profs in the ratings table")

    for row in known:
        prof, pid = row["prof"], row["pId"]
        if pid is not None or prof not in pids:
            pids[prof] = pid

    return pids


def get_table_pids(convex: Convex) -> list[dict[str, str | None]]:
    """
    The prof and pid of every rating in the ratings table, one page at a time
    """
    rows: list[dict[str, str | None]] = []
    cursor: str | None = None

    while True:
        result = convex.run(
            "ratings/queries:getKnownPidsPage",
            {"paginationOpts": {"numItems": KNOWN_PIDS_PAGE_SIZE, "cursor": cursor}},
        )
        rows.extend(result["page"])
        if result["isDone"]:
            return rows
        cursor = result["continueCursor"]


def get_pdf_profs(pdf_path: Path) -> list[str]:
    """
    The profs of the given schedule of classes pdf, parsed like the backend
    parses uploads so the names match
    """
    parsed = lib.the_entire_loop(pdf_path)
    profs = util.get_professors_from_sections(list(parsed.sections_by_id.values()))
    logger.info(f"{len(profs)} profs in {pdf_path.name} ({parsed.semester})")
    return profs


def get_official_profs(convex: Convex) -> list[str]:
    """
    The profs of the latest official upload
    """
    official = convex.run("uploads/queries:getLatestOfficialUploadData")
    if official is None:
        logger.info("no official upload")
        return []

    res = requests.get(official["storageUrl"], timeout=60)
    res.raise_for_status()
    sections = TypeAdapter(dict[str, Section]).validate_json(res.content)

    profs = util.get_professors_from_sections(list(sections.values()))
    logger.info(f"{len(profs)} profs in the official upload {official['displayName']}")
    return profs


def save_ratings(convex: Convex, ratings: list[Rating]):
    """
    Upserts the given ratings into the ratings table, in batches to keep the
    cli arguments small
    """
    for i in range(0, len(ratings), UPSERT_BATCH_SIZE):
        batch = ratings[i : i + UPSERT_BATCH_SIZE]
        _ = convex.run(
            "ratings/mutations:upsertRatings",
            {"ratings": [r.model_dump(mode="json", by_alias=True) for r in batch]},
        )
        logger.info(f"saved {i + len(batch)}/{len(ratings)} ratings")


def _main(
    prod: Annotated[
        bool, typer.Option(help="Use the prod convex deployment instead of dev")
    ] = False,
    convex_dir: Annotated[
        Path, typer.Option(help="The next-schedule-maker project")
    ] = DEFAULT_CONVEX_DIR,
    local_pids: Annotated[
        bool,
        typer.Option(
            help="Fill in pids missing from the ratings table with the local pids.json"
        ),
    ] = True,
    pdf: Annotated[
        Path | None,
        typer.Option(
            help="Also scrape the profs of this pdf, e.g. one you're about to upload",
            exists=True,
            dir_okay=False,
        ),
    ] = None,
    official: Annotated[
        bool, typer.Option(help="Also scrape the profs of the latest official upload")
    ] = True,
    workers: Annotated[int, typer.Option(help="Profs scraped at once")] = 16,
    dry_run: Annotated[
        bool, typer.Option(help="Scrape without saving to the ratings table")
    ] = False,
):
    """
    Scrape the ratings of every known prof (and of the profs of the given pdf
    and of the latest official upload) and save them in the convex ratings table
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    # parse first, so a bad pdf fails before anything slow
    pdf_profs = get_pdf_profs(pdf) if pdf is not None else []

    convex = Convex(convex_dir, prod)
    logger.info(f"using the {'prod' if prod else 'dev'} deployment")

    pids = get_known_pids(convex, Files(mkdir=False).pids_path if local_pids else None)
    profs = pdf_profs + (get_official_profs(convex) if official else [])

    ratings = scrape_known_and_new(pids, profs, max_workers=workers)
    n_found = sum(1 for r in ratings if r.pId is not None)
    logger.info(f"scraped {len(ratings)} ratings, {n_found} with a pid")

    if dry_run:
        logger.info("dry run, nothing saved")
        return

    save_ratings(convex, ratings)


def main():
    typer.run(_main)


if __name__ == "__main__":
    main()
