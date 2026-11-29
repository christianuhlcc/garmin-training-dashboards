"""Markdown twins of the pages (src/render_md): status words match the UI, and the numbers match the payloads."""

import json
import re
from pathlib import Path

import pytest

from src import render_md
from src.build_site import PAGES

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"


def test_status_words_match_the_ui():
    js = (ROOT / "site" / "static" / "app.js").read_text()
    block = js[js.index("D.STATUS = {"): js.index("};", js.index("D.STATUS = {"))]
    ui = dict(re.findall(r'(?:^|[\s{,])"?(\w[\w ]*?)"?:\s*\["[^"]*",\s*"([^"]+)"\]', block))
    assert ui and ui == render_md.STATUS


def test_every_page_has_a_renderer():
    assert set(PAGES) == set(render_md.RENDER)


def test_cells_are_table_safe():
    assert render_md.cell(None) == "–"
    assert render_md.cell("a | b\nc") == "a / b c"
    assert render_md.cell(7.0) == "7" and render_md.cell(69.7) == "69.7"
    assert render_md._clock(-61) == "22:59" and render_md._clock(415) == "06:55"


built = pytest.mark.skipif(not (BUILD / "site" / "strength.md").exists(), reason="run make all first")


def _payload(name):
    return json.loads((BUILD / "data" / f"{name}.json").read_text())


@built
def test_md_written_for_every_page_and_small():
    for page in PAGES:
        f = BUILD / "site" / f"{page}.md"
        assert f.exists(), page
        assert f.stat().st_size < 30_000, page


@built
def test_strength_md_matches_payload():
    md, s = (BUILD / "site" / "strength.md").read_text(), _payload("strength")
    for p in s["progression"]:
        assert re.search(rf"^\| {re.escape(p['exercise'])} \| {re.escape(render_md.STATUS[p['status']])} \|", md, re.M), p["exercise"]
    k = s["kpis"][0]
    assert f"| {k['label']} | {render_md.cell(k['value'])} {k['unit']} |" in md


@built
def test_index_md_matches_payload():
    md, i = (BUILD / "site" / "index.md").read_text(), _payload("index")
    st = i["strength"]
    assert f"{st['sessions_week']} of {st['target_sessions']} sessions this week" in md
    rd = i["health"]["readiness"]
    assert (("Done" if rd.get("done") else rd["label"]) + "**") in md
