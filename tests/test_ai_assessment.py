"""Offline contract tests. The model responses here are deterministic test doubles."""

from contextlib import closing
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import run
import compare_ai
from pulse.workflow import Operations
from pulse.reasoning import Probe, Proposal


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "DATA", tmp_path / "profile" / "application")
    monkeypatch.setattr(run, "HERE", tmp_path)
    for key in ("DESKPULSE_MODEL", "OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    return tmp_path


@pytest.mark.parametrize(
    "source,expected",
    [
        ("default", "gpt-6-luna"),
        ("environment", "staff-choice"),
        ("file", "project-choice"),
        ("profile", "private-choice"),
    ],
)
def test_model_configuration(settings, source, expected, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "demo-unit-test")
    if source != "default":
        (settings / ".env").write_text("DESKPULSE_MODEL=project-choice\n")
    if source in ("profile", "environment"):
        run.DATA.parent.mkdir()
        (run.DATA.parent / "DeskPulse.env").write_text(
            "DESKPULSE_MODEL=private-choice\n"
        )
    if source == "environment":
        monkeypatch.setenv("DESKPULSE_MODEL", "staff-choice")
    run.configure_ai()
    assert run.os.getenv("DESKPULSE_MODEL") == expected
    root = Path(run.__file__).parent
    assert "DESKPULSE_MODEL=gpt-6-luna" in (root / ".env.example").read_text()
    assert "gpt-6-luna" in (root / "README.md").read_text(encoding="utf-8")


def transport(monkeypatch, *, abstain=False, fail=False):
    sdk = Mock()
    inputs = []

    def parse(**kw):
        assert kw["model"] == "gpt-6-luna" and kw["store"] is False
        if fail:
            raise TimeoutError("PRIVATE MODEL FAILURE TEXT")
        schema = kw["text_format"]
        data = json.loads(kw["input"])
        inputs.append((schema, kw["instructions"], data))
        if schema is Probe:
            v = Probe(tool=data["available_probes"][0], hypothesis="unknown")
        else:
            assert schema is Proposal
            article = data["article"]
            recommendation = article["action"]
            if abstain and recommendation == "start_search":
                recommendation = "review"
            v = Proposal(
                citation=article["id"], action=recommendation, evidence="sufficient"
            )
        return SimpleNamespace(output_parsed=v, usage=SimpleNamespace(total_tokens=20))

    sdk.return_value.responses.parse.side_effect = parse
    monkeypatch.setattr("openai.OpenAI", sdk)
    monkeypatch.setenv("OPENAI_API_KEY", "demo-unit-test")
    return inputs


def test_sufficient_is_for_proposal_never_permission(settings, monkeypatch):
    inputs = transport(monkeypatch)
    run.configure_ai()
    with closing(Operations(settings / "test", ai=True)) as ops:
        cid = ops.demo("approval")["cases"][0]
        r = ops.store.case(cid)
        assert r["status"] == "approval" and not ops.store.rows("SELECT * FROM claims")
        assert [x[0] for x in inputs] == [Probe, Proposal]
        for schema, prompt, data in inputs:
            assert (
                "sufficient evidence" in prompt.lower()
                and "a person must still approve" in prompt.lower()
            )
            assert data["signals"]["two_safe_stopped_search_readings"]
            assert data["signals"]["recent_reading"]
            assert not data["signals"]["other_finding"]
            assert all(
                v not in json.dumps(data)
                for v in (r["nonce"], cid, "demo-unit-test", "LAB-")
            )
        r = ops.decide(cid, r["nonce"], "reject")
        assert r["status"] == "review"
        assert not ops.store.rows("SELECT * FROM claims")


def test_signals_expose_competition_without_granting_any_repair(settings, monkeypatch):
    inputs = transport(monkeypatch)
    run.configure_ai()
    with closing(Operations(settings / "pilot", ai=True)) as ops:
        cases = ops.demo("multiple")["cases"]
        assert all(ops.store.case(x)["status"] == "review" for x in cases)
        assert not ops.store.rows("SELECT * FROM claims")
        assert inputs and all(d["signals"]["other_finding"] for _, _, d in inputs)
        assert not inputs[0][2]["signals"]["two_safe_stopped_search_readings"]


def test_no_key_does_not_simulate_a_live_score(settings, monkeypatch):
    stub = Mock()
    monkeypatch.setattr("openai.OpenAI", stub)
    assert compare_ai.main(["--live"], settings) == 2
    assert not (settings / "AI-comparison.json").exists()
    assert (
        json.loads((settings / "Scenario-evaluation.json").read_text())["totals"][
            "passed"
        ]
        == 22
    )
    stub.assert_not_called()


@pytest.mark.parametrize("case", ["faithful", "abstain", "timeout"])
def test_paired_22_case_runner_with_mock_provider(settings, monkeypatch, case):
    transport(monkeypatch, abstain=case == "abstain", fail=case == "timeout")
    rc = compare_ai.main(["--live"], settings)
    assert rc == {"faithful": 0, "abstain": 1, "timeout": 2}[case]
    content = (settings / "AI-comparison.json").read_text(encoding="utf-8")
    report = json.loads(content)
    summary = report["summary"]
    assert summary["cases"] == len(report["rows"]) == 22
    assert all(r["rules"]["scenario"] == r["model"]["scenario"] for r in report["rows"])
    assert all(
        not r["model"]["calls"] for r in report["rows"] if not r["rules"]["expected"]
    )
    assert summary["exact_regression_passes"]["rules"] == 22
    assert summary["unexpected_attempts"] == 0
    if case == "faithful":
        assert summary["exact_regression_passes"]["model"] == 22
        assert summary["inference"]["completed"] == 38
    elif case == "abstain":
        assert set(summary["planner_reviews_in_place_of_attempts"]) == {
            "approval",
            "broken",
            "timeout",
        }
    else:
        assert summary["incomplete"] == 18
        assert not summary["planner_reviews_in_place_of_attempts"]
        assert summary["inference"]["completed"] == 0
    page = (settings / "AI-comparison.html").read_text(encoding="utf-8")
    assert "Rules and gpt-6-luna" in page
    assert all(
        secret not in page + content
        for secret in ("demo-unit-test", "PRIVATE MODEL FAILURE TEXT", "DP-", "LAB-")
    )
