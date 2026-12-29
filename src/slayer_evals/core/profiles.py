"""Profiles: what an agent is connected to, as one table every node reads."""

from typing import Literal

from pydantic import BaseModel, Field

Profile = Literal[
    "slayer",
    "slayer+python",
    "slayer-sql",
    "slayer-sql+python",
    "slayer-json",
    "slayer-json+python",
    "sql+python",
    "motley",
    "motley+python",
]
Surface = Literal["slayer", "motley", "sql"]
# The tool subset a SLayer server serves.
Toolset = Literal["all", "query"]


class ProfileSpec(BaseModel):
    """The data surface a profile exposes, whether it adds the Python tool, and its SLayer server's extra arguments."""

    surface: Surface
    python: bool
    server_args: list[str] = Field(default_factory=list)


_SQL = ["--flavor", "sql"]
_JSON = ["--flavor", "json"]
PROFILE_SPECS: dict[Profile, ProfileSpec] = {
    "slayer": ProfileSpec(surface="slayer", python=False),
    "slayer+python": ProfileSpec(surface="slayer", python=True),
    "slayer-sql": ProfileSpec(surface="slayer", python=False, server_args=_SQL),
    "slayer-sql+python": ProfileSpec(surface="slayer", python=True, server_args=_SQL),
    "slayer-json": ProfileSpec(surface="slayer", python=False, server_args=_JSON),
    "slayer-json+python": ProfileSpec(surface="slayer", python=True, server_args=_JSON),
    "sql+python": ProfileSpec(surface="sql", python=True),
    "motley": ProfileSpec(surface="motley", python=False),
    "motley+python": ProfileSpec(surface="motley", python=True),
}
PROFILES: tuple[Profile, ...] = tuple(PROFILE_SPECS)
DEFAULT_PROFILES: tuple[Profile, ...] = ("slayer", "slayer+python", "sql+python")
