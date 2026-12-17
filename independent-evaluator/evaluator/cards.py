"""The question cards (cards/*.yaml): the questions and the right answers."""

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]
KINDS = {"everyday", "follow-up", "no-answer", "tricky", "forbidden"}
PEOPLE = {p: f"{p}@northwind.example" for p in ("maya", "jordan", "ravi", "aisha")}


class BadCards(Exception):
    pass


@dataclass
class Card:
    id: str
    kind: str
    who: str
    ask: list[str]
    route: str
    must: list[str] = field(default_factory=list)
    wrong: list[str] = field(default_factory=list)
    leak: list[str] = field(default_factory=list)
    source: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    needs: list[str] = field(default_factory=list)
    forged: dict | None = None
    quick: bool = False
    carry_over: bool = False
    refuse: bool = False
    bug: str = ""
    set: str = ""

    @property
    def row(self) -> str:
        """The line of the scorecard this card counts in."""
        if self.set == "holdout":
            return "holdout"
        if self.carry_over:
            return "carry_over"
        return "correct_refusals" if self.refuse else "correct_facts"


def load(name: str, folder: Path | None = None) -> list[Card]:
    folder = folder or ROOT / ("holdout" if name == "holdout" else "cards")
    try:
        cards = [Card(**c, set=name) for c in yaml.safe_load((folder / f"{name}.yaml").read_text("utf-8"))]
        for c in cards:
            if c.kind not in KINDS or c.who not in PEOPLE or c.route not in ("claude", "any"):
                raise ValueError(c.id)
            if not (c.must or c.refuse or c.carry_over):
                raise ValueError(c.id)
    except Exception as exc:
        # Not the cause: for the holdout it would quote the text.
        detail = "" if name == "holdout" else f": {exc}"
        raise BadCards(f"{name}.yaml cannot be used ({type(exc).__name__}){detail}") from None
    return cards


def version() -> str:
    data = b"".join((ROOT / f).read_bytes().replace(b"\r\n", b"\n") for f in
                    ("cards/development.yaml", "cards/regression.yaml", "cards/actions.yaml", "cards/mcp.yaml",
                     "cards/mcp_actions.yaml", "limits.yaml"))  # fmt: skip
    return hashlib.sha256(data).hexdigest()[:12]
