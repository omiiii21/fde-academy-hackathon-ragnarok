"""Every synthetic case through the real pipeline, in order (follow-ups depend on the previous turn)."""
from __future__ import annotations

import pytest

import ask_harness

CASE_IDS = [c["id"] for c in ask_harness.load_cases()]


@pytest.fixture(scope="module")
def results(world, tmp_path_factory):
    svc = ask_harness.build_service(world, tmp_path_factory.mktemp("harness"))
    out = {r.id: r for r in ask_harness.run_cases(svc, ask_harness.load_cases())}
    svc.db.close()
    return out


@pytest.mark.parametrize("case_id", CASE_IDS)
def test_case(results, case_id):
    r = results[case_id]
    assert r.passed, {"failed": [k for k, v in r.checks.items() if not v], "got": (r.disposition, r.value, r.sources),
                      "expected": r.expected}


def test_fixture_covers_the_golden_set_categories(cases):
    categories = {c["category"] for c in cases}
    assert {"payout", "access", "missing_or_ambiguous", "version_boundary", "contradictory_or_extraction",
            "date_or_scope"} <= categories
    assert all(c["reviewer"].startswith("synthetic-fixture") for c in cases), "fixtures must not pose as human-labelled"


def test_fake_model_mode_runs_offline_and_matches(world, tmp_path):
    planner = ask_harness.make_model_planner("fake", allow_remote=False)
    svc = ask_harness.build_service(world, tmp_path, planner)
    results = ask_harness.run_cases(svc, ask_harness.load_cases())
    summary = ask_harness.summarize(results)
    assert summary["passed"] == summary["cases"]
    assert summary["planner_fallbacks"] == 0 and summary["prompt_tokens"] > 0
    assert summary["reported_cost"] is None  # the fake reports no cost, and none is invented
    sent = " ".join(m["content"] for call in planner.adapter.provider.calls for m in call["messages"])
    assert "CL-26-" not in sent and "CU-99" not in sent and "@example.test" not in sent


def test_remote_modes_refuse_without_every_gate(monkeypatch):
    with pytest.raises(SystemExit):
        ask_harness.make_model_planner("glm", allow_remote=True)  # env gate missing
    monkeypatch.setenv("ASK_ALLOW_REMOTE_MODEL", "1")
    with pytest.raises(SystemExit):
        ask_harness.make_model_planner("glm", allow_remote=False)  # flag missing
    with pytest.raises(SystemExit):
        ask_harness.make_model_planner("minimax", allow_remote=True)  # model ID missing


def test_cli_rules_mode_exit_code(tmp_path, capsys):
    out = tmp_path / "rules.jsonl"
    assert ask_harness.main(["--out", str(out)]) == 0
    assert len(out.read_text().splitlines()) == len(CASE_IDS)
