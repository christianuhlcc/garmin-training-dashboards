"""Logbook: the training dashboards (Garmin + strength note) as text, from the .md twin of each page.

Reads <logbook_dir>/<page>.md and year-<year>.md, written by garmin-dashboards/src/render_md.py on every server rebuild (3x a day and
after every upload), so answers use the same numbers the dashboards show.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError  # its text reaches Claude; other exceptions are masked
from mcp.types import ToolAnnotations

from pmcp.sources import Source

PAGES = {
    "next": "Next workout: exercises with sets, reps and weights for the next split day, the reason for each, last time, and a light version.",
    "index": "Overview: readiness today (verdict, factors, next session), what needs attention, weekly summary of the last 12 weeks.",
    "strength": "Strength: progression status per lift (progressing / flat / regressing / rebuilding / restart / new) with the last 4 top sets "
                "and e1RM, weekly hard sets per muscle, the muscle map, sessions of the last 28 days, personal records.",
    "health": "Health: HRV, resting HR, sleep, stress, body battery, respiration vs personal baseline; last 14 days; sleep need and debt; "
              "weight; VO2 max; steps; illness log.",
    "cycling": "Cycling: fitness (CTL), weekly volume and load vs recent range, intensity distribution, power and eFTP, best efforts, "
               "segments, long rides, year totals.",
    "reviews": "Weekly AI reviews of finished weeks: headline, summary, ratings, highlights, concerns, recommendations.",
    "map": "Map: where rides happened (counts by ride type only).",
}
Page = Literal["next", "index", "strength", "health", "cycling", "reviews", "map"]

INSTRUCTIONS = (
    "logbook: Christian's personal training log (Garmin watch data, a hand-written strength log, weekly reviews). "
    "Before answering anything about his workouts, lifts, sets, cycling, sleep, recovery, readiness, weight or how a week went, "
    "read the relevant logbook page(s) with logbook_read_page: what to train next, with sets and weights: read 'next' first; 'index' for today and the big picture, 'strength' for lifts, "
    "'health' for recovery and sleep, 'cycling' for rides, 'reviews' for past weeks. For a whole year, a month or any period longer "
    "than the last 4 weeks (year in review, totals, every strength session with its date) use logbook_read_year. Quote numbers from the page; "
    "each page states the date its data runs through."
)


def source(config: dict) -> Source:
    root = Path(config.get("logbook_dir", "/srv/garmin/site"))

    def read(page: str) -> str:
        if page not in PAGES:
            raise ToolError(f"unknown page {page!r}; one of: {', '.join(PAGES)}")
        f = root / f"{page}.md"
        if not f.is_file():
            raise ToolError(f"{page}.md is not built yet (the dashboards rebuild after the next sync)")
        return f.read_text(encoding="utf-8")

    def years() -> list[int]:
        return sorted(int(m.group(1)) for f in root.glob("year-*.md") if (m := re.fullmatch(r"year-(\d{4})\.md", f.name)))

    def data_through(f: Path) -> str | None:
        m = re.search(r"^- Data through: ([0-9-]+)", f.read_text(encoding="utf-8")[:2000], re.M)
        return m.group(1) if m else None

    def register(mcp: MCPServer) -> None:
        ro = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

        @mcp.tool(name="logbook_list_pages", title="List logbook pages", annotations=ro)
        def list_pages() -> str:
            """List the training logbook pages and years, what each contains, and the date its data runs through."""
            lines = []
            for p, what in PAGES.items():
                f = root / f"{p}.md"
                through = data_through(f) if f.is_file() else None
                lines.append(f"- {p}: {what} (data through {through or 'not built yet'})")
            if ys := years():
                lines.append(f"- years (logbook_read_year): {', '.join(map(str, ys))} "
                             f"(data through {data_through(root / f'year-{ys[-1]}.md') or 'unknown'})")
            return "\n".join(lines)

        @mcp.tool(name="logbook_read_page", title="Read a logbook page", annotations=ro)
        def read_page(page: Page) -> str:
            """Read one training logbook page as Markdown: the same numbers and status words as the dashboard.

            page: next (the next workout with sets and weights), index (today + overview), strength, health, cycling, reviews or map.
            """
            return read(page)

        @mcp.tool(name="logbook_read_year", title="Read a logbook year", annotations=ro)
        def read_year(year: int) -> str:
            """Read one calendar year of training as Markdown: strength totals per month, every strength session (date,
            source notebook or garmin, minutes, heart rate, hard sets, tonnage), a summary per exercise, and cycling per month.

            Use it for questions about a year, a month or any period longer than the last 4 weeks.
            year: four digits, e.g. 2026.
            """
            if year not in (ys := years()):
                raise ToolError(f"no data for year {year}; available: {', '.join(map(str, ys)) or 'none built yet'}")
            return (root / f"year-{year}.md").read_text(encoding="utf-8")

    return Source(name="logbook", scope="logbook:read", instructions=INSTRUCTIONS, register=register)
