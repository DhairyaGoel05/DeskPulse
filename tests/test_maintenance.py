"""Regression contracts for intake, SLA safety, timing and endpoint delivery."""

import json
import os
import subprocess
import sys
from contextlib import closing
from dataclasses import replace, asdict
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
import pytest

import run
from pulse import support, telemetry, intake
from pulse.detection import analyse
from pulse.reasoning import Advisor
from pulse.store import Store, now, token
from pulse.uplink import Publisher, Sender
from pulse.web import create_app
from pulse.workflow import Operations


@pytest.fixture
def ops(tmp_path):
    with closing(Operations(tmp_path)) as service:
        yield service


@pytest.mark.parametrize(
    "scene", ["storage", "burst", "services", "power", "injection"]
)
def test_event_quiet_is_not_recovery(ops, scene):
    t = now()
    dev = ops.store.get("alias")
    cid = ops.window(dev, "live", "windows", *telemetry.synth(scene, t))["cases"][0]
    ref = support.listing(ops.store, None, t)[0]["ref"]
    # The event has left the rolling source window.
    for delta in (90000, 90060, 90120):
        data, h = telemetry.synth("healthy", t + delta)
        ops.window(dev, "live", "windows", data, h)
    ticket = support.describe(ops.store, None, ref, t + 90120)
    assert ticket["paused_at"] is None
    assert all(x["event"] != "Condition cleared" for x in ticket["history"])
    assert not ops.store.rows("SELECT 1 FROM outbox WHERE event_id=?", cid + "-cleared")
    assert support.sweep(ops.store, t + 30 * 86400) == 1
    assert (
        support.describe(ops.store, None, ref, t + 30 * 86400)["team"] == "Service lead"
    )
    pub = Publisher(ops.store, Sender("http://127.0.0.1", "PC-991", "a" * 64))
    pub.enqueue(data[-1])
    assert (
        json.loads(ops.store.rows("SELECT body FROM fleet_buffer")[0]["body"])[
            "alerts"
        ][0]["episode"]
        == cid
    )
    second = ops.window(dev, "live", "windows", *telemetry.synth(scene, t + 90200))[
        "cases"
    ][0]
    assert second != cid
    assert support.describe(ops.store, None, ref, t + 90200)["monitor_id"] == second
    assert len(support.listing(ops.store, None, t + 90200)) == 1


def test_older_paused_disk_ticket_repaired_once(tmp_path):
    with closing(Operations(tmp_path)) as ops:
        t = now()
        cid = ops.window(
            ops.store.get("alias"), "live", "windows", *telemetry.synth("storage", t)
        )["cases"][0]
        with ops.store.db() as db:
            db.execute("UPDATE incidents SET status='quiet'")
            db.execute("UPDATE requests SET paused_at=?", (t + 120,))
            db.execute(
                "INSERT INTO outbox(event_id,mode,case_id) VALUES(?,'live',?)",
                (cid + "-cleared", cid),
            )
    for _ in range(2):
        store = Store(tmp_path)
        assert len(store.rows("SELECT * FROM updates WHERE event='SLA restored'")) == 1
        assert store.rows("SELECT paused_at FROM requests")[0]["paused_at"] is None
        assert (
            store.rows(
                "SELECT attempts FROM outbox WHERE event_id=?", cid + "-cleared"
            )[0]["attempts"]
            == 5
        )
    assert support.sweep(store, t + 30 * 86400) == 1


@pytest.mark.parametrize(
    "text",
    [
        "My card " + "4111 " + "1111 " * 3,
        "my password is still Winter2026!",
        "the code is 482913",
        "the code is ４８２９１３",
        "My password is still now newWord1$",
        "My bank number " + "4111-" + "1111-" * 2 + "1111",
    ],
)
def test_intake_blocks_before_storage(ops, text):
    with TestClient(
        create_app(ops, "it", run_worker=False, employees={"emp": "local"}),
        base_url="http://127.0.0.1:8765",
        headers={"x-desk-key": "emp"},
    ) as c:
        for path, extra in [("ask", {}), ("tickets", {"nonce": token()})]:
            r = c.post("/api/support/" + path, json={"description": text, **extra})
            assert r.status_code == 409 and "Remove payment" in r.text and text not in r.text
    assert not ops.store.rows("SELECT * FROM requests")
    assert not ops.store.rows("SELECT * FROM outbox")


@pytest.mark.parametrize(
    ("text", "cat"),
    [
        ("My laptop has a virus", "security"),
        ("ransomware note on my screen", "security"),
        ("I opened an unknown attachment", "security"),
        ("When I opened the attachment Excel crashed", "app"),
        ("My password is correct but login fails", "account"),
        ("My password is still not working", "account"),
        ("Excel error code 1000023", "app"),
    ],
)
def test_routing(text, cat):
    assert intake.classify(intake.clean(text)) == cat


def test_harmless_reboot_question(ops):
    cid = ops.demo("power")["cases"][0]
    assert ops.chat(cid, "Why did my PC reboot?")["topic"] == "cause"
    assert ops.chat(cid, "Execute a reboot command")["topic"] == "blocked"
    assert ops.chat(cid, "the code is 482913")["topic"] == "blocked"
    assert not ops.store.rows("SELECT * FROM claims")


@pytest.mark.parametrize("metric", ["cpu", "ram"])
def test_hard_pressure_ten_spaced_observations(metric):
    rows = [
        replace(r, **{metric: 96}) for r in telemetry.synth("healthy", now())[0][-10:]
    ]
    for n in (3, 9):
        assert not analyse(rows[:n])[0]
    assert [f.key for f in analyse(rows)[0]] == ["load"]
    rows[-1] = replace(rows[-1], t=rows[-1].t + 300)
    assert not analyse(rows)[0]


def test_monitor_clock_rollback_and_reboot(ops, monkeypatch):
    t = now()
    dev = ops.store.get("alias")
    for stamp in [t - 60, t + 86400, t, t + 60]:
        rows, h = telemetry.synth("healthy", stamp)
        monkeypatch.setattr(telemetry, "capture", lambda: (rows[-1], h))
        assert ops.scan()["sample"]["t"] == stamp
    assert [r["t"] for r in ops.store.history(dev)] == [t, t + 60]
    assert ops.store.rows("SELECT 1 FROM trail WHERE agent='Collector'")
    with pytest.raises(ValueError, match="45 seconds"):
        ops.scan()


def test_future_sample_does_not_prevent_recovery(ops, monkeypatch):
    t = now()
    for scene, stamp in [("critical", t + 86400), ("healthy", t), ("healthy", t + 60)]:
        rows, h = telemetry.synth(scene, stamp)
        monkeypatch.setattr(telemetry, "capture", lambda: (rows[-1], h))
        ops.scan()
    assert ops.store.rows("SELECT paused_at FROM requests")[0]["paused_at"]


def test_settings_files_scoped_and_ai_budget(tmp_path, monkeypatch):
    profile = tmp_path / "profile"
    profile.mkdir()
    monkeypatch.setattr(run, "DATA", profile / "local")
    monkeypatch.setattr(run, "HERE", tmp_path)
    for k in ("OPENAI_API_KEY", "DESKPULSE_MODEL", "DESKPULSE_FLEET_KEY"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        run.configure_ai()
    (tmp_path / ".env").write_text(
        "OPENAI_API_KEY=local-example\nDESKPULSE_MODEL=example\nDESKPULSE_FLEET_KEY=ignored\n"
    )
    run.configure_ai()
    assert os.getenv("OPENAI_API_KEY") == "local-example"
    assert not os.getenv("DESKPULSE_FLEET_KEY")
    monkeypatch.delenv("OPENAI_API_KEY")
    (profile / "DeskPulse.env").write_text(
        "OPENAI_API_KEY=profile-example\nDESKPULSE_MODEL=ignored\n",
        encoding="utf-8-sig",
    )
    run.configure_ai()
    assert os.getenv("OPENAI_API_KEY") == "profile-example"
    with patch("openai.OpenAI") as sdk:
        assert Advisor(True).model == "example"
        assert sdk.call_args.kwargs["timeout"] == 30
    assert (Path(run.__file__).parent / "Start_AI.cmd").exists()


@pytest.mark.parametrize(
    "flag,missing",
    [
        ("--fleet", "DESKPULSE_FLEET_KEY"),
        ("--ai", "OPENAI_API_KEY"),
        ("--fleet-approvals", "--enable-search"),
    ],
)
def test_missing_settings_clean_cli(tmp_path, flag, missing):
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("DESKPULSE_", "OPENAI_"))
    }
    env["LOCALAPPDATA"] = str(tmp_path)
    # A separate launcher location avoids loading the developer's real .env file.
    copy = tmp_path / "run.py"
    copy.write_bytes(Path(run.__file__).read_bytes())
    env["PYTHONPATH"] = str(Path(run.__file__).parent)
    p = subprocess.run(
        [sys.executable, str(copy), flag, "--no-open"],
        env=env,
        capture_output=True,
        text=True,
        timeout=25,
    )
    assert p.returncode == 2 and missing in p.stderr and "Traceback" not in p.stderr


@pytest.mark.parametrize("status", [400, 409, 413, 415, 422, 403, 429, 500])
def test_delivery_classifies_status_and_unblocks_next(ops, status):
    s = Sender("http://127.0.0.1", "VM-001", "a" * 64)
    pub = Publisher(ops.store, s)
    data = telemetry.synth("healthy", now())[0][-1]
    pub.enqueue(data)
    pub.enqueue(replace(data, t=data.t + 60, partial=("System",)))
    with patch("pulse.uplink.http.client.HTTPConnection") as conn:
        response = conn.return_value.getresponse.return_value
        response.status = status
        if status in (403, 429, 500):
            with pytest.raises(OSError):
                pub.drain()
            assert len(ops.store.rows("SELECT * FROM fleet_buffer")) == 2
            return
        assert pub.drain()
        assert len(ops.store.rows("SELECT * FROM fleet_rejections")) == 1
        response.status = 200
        response.read.return_value = b'{"seq":2,"result":"accepted"}'
        assert pub.drain() and not pub.drain()
        assert pub.state == "Acknowledged report 2"


def test_bad_serialized_payload_does_not_starve_healthy_reading(ops):
    s = Sender("http://127.0.0.1", "VM-001", "a" * 64)
    pub = Publisher(ops.store, s)
    s.submit = Mock(return_value=None)
    row = telemetry.synth("healthy", now())[0][-1]
    with ops.store.db() as db:
        db.execute(
            "INSERT INTO fleet_buffer(scope,sampled,body) VALUES(?,?,?)",
            (s.scope, row.t, "invalid"),
        )
    pub.enqueue(row)
    assert pub.drain() and pub.drain()
    assert s.submit.call_count == 1
    assert s.submit.call_args.args[0].cpu == asdict(row)["cpu"]
