"""Data sources. Each module exposes SOURCE: a Source that adds its tools to the server.

To add one (e.g. calendar, finances): write pmcp/sources/<name>.py with a Source whose tools are named
`<name>_<verb>`, add it to ALL, and give it a scope `<name>:read` so a token can be limited to it later.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from mcp.server.mcpserver import MCPServer


@dataclass(frozen=True)
class Source:
    name: str                       # tool prefix and scope prefix
    scope: str                      # OAuth scope that grants it, e.g. "logbook:read"
    instructions: str               # one paragraph for the server instructions
    register: Callable[[MCPServer], None]


def all_sources(config: dict) -> list[Source]:
    from pmcp.sources import logbook
    return [logbook.source(config)]
