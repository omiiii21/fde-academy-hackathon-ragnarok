"""Each versioned handbook doc matches its code spec, so a behaviour change can't ship without a doc bump."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from handbooks.registry import HANDBOOKS
from planner import OUTPUT_SCHEMA, PROMPT_VERSION
from routeplan import TOPICS_BY_INTENT

DOCS = Path(__file__).resolve().parents[1] / "docs" / "app"


def front_matter(path: Path) -> dict[str, str]:
    block = re.match(r"---\n(.*?)\n---\n", path.read_text(encoding="utf-8"), re.S)
    assert block, f"{path.name} has no front matter"
    return dict(line.split(": ", 1) for line in block.group(1).splitlines())


@pytest.mark.parametrize("hb", HANDBOOKS, ids=lambda h: h.spec.id)
def test_doc_matches_spec(hb):
    meta = front_matter(DOCS / "handbooks" / f"{hb.spec.id}.md")
    assert meta["version"] == hb.spec.version
    assert meta["intents"] == "[" + ", ".join(hb.spec.intents) + "]"
    assert meta["roles"] == "[" + ", ".join(hb.spec.allowed_roles) + "]"


def test_every_intent_has_exactly_one_handbook():
    intents = [i for hb in HANDBOOKS for i in hb.spec.intents]
    assert sorted(intents) == sorted(TOPICS_BY_INTENT)


def test_routeplan_doc_names_current_prompt_and_schema():
    text = (DOCS / "ROUTEPLAN.md").read_text(encoding="utf-8")
    assert PROMPT_VERSION in text
    assert all(intent in text for intent in OUTPUT_SCHEMA["properties"]["intent"]["enum"])
