"""Logbook: the training dashboards (Garmin + strength note) as text, from the .md twin of each page.

Reads <logbook_dir>/<page>.md, written by garmin-dashboards/src/render_md.py on every server rebuild (3x a day and
after every upload), so answers use the same numbers the dashboards show.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from pmcp.sources import Source

PAGES = {
    "index": "Overview: readiness today (verdict, factors, next session), what needs attention, weekly summary of the last 12 weeks.",
    "strength": "Strength: progression status per lift (progressing / flat / regressing / rebuilding / restart / new) with the last 4 top sets "
                "and e1RM, weekly hard sets per muscle, the muscle map, sessions of the last 28 days, personal records.",
    "health": "Health: HRV, resting HR, sleep, stress, body battery, respiration vs personal baseline; last 14 days; sleep need and debt; "
              "weight; VO2 max; steps.",
    "cycling": "Cycling: fitness (CTL), weekly volume and load vs recent range, intensity distribution, power and eFTP, best efforts, "
               "segments, long rides, year totals.",
    "reviews": "Weekly AI reviews of finished weeks: headline, summary, ratings, highlights, concerns, recommendations.",
    "map": "Map: where rides happened (counts by ride type only).",
}
Page = Literal["index", "strength", "health", "cycling", "reviews", "map"]

INSTRUCTIONS = (
    "logbook: Christian's personal training log (Garmin watch data, a hand-written strength log, weekly reviews). "
    "Before answering anything about his workouts, lifts, sets, cycling, sleep, recovery, readiness, weight or how a week went, "
    "read the relevant logbook page(s) with logbook_read_page: 'index' for today and the big picture, 'strength' for lifts, "
    "'health' for recovery and sleep, 'cycling' for rides, 'reviews' for past weeks. Quote numbers from the page; "
    "each page states the date its data runs through."
)


def source(config: dict) -> Source:
    root = Path(config.get("logbook_dir", "/srv/garmin/site"))

    def read(page: str) -> str:
        if page not in PAGES:
            raise ValueError(f"unknown page {page!r}; one of: {', '.join(PAGES)}")
        f = root / f"{page}.md"
        if not f.is_file():
            raise ValueError(f"{page}.md is not built yet (the dashboards rebuild after the next sync)")
        return f.read_text(encoding="utf-8")

    def register(mcp: MCPServer) -> None:
        ro = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

        @mcp.tool(name="logbook_list_pages", title="List logbook pages", annotations=ro)
        def list_pages() -> str:
            """List the training logbook pages, what each contains, and the date its data runs through."""
            lines = []
            for p, what in PAGES.items():
                f = root / f"{p}.md"
                through = None
                if f.is_file():
                    m = re.search(r"^- Data through: ([0-9-]+)", f.read_text(encoding="utf-8")[:2000], re.M)
                    through = m.group(1) if m else None
                lines.append(f"- {p}: {what} (data through {through or 'not built yet'})")
            return "\n".join(lines)

        @mcp.tool(name="logbook_read_page", title="Read a logbook page", annotations=ro)
        def read_page(page: Page) -> str:
            """Read one training logbook page as Markdown: the same numbers and status words as the dashboard.

            page: index (today + overview), strength, health, cycling, reviews or map.
            """
            return read(page)

    return Source(name="logbook", scope="logbook:read", instructions=INSTRUCTIONS, register=register)
