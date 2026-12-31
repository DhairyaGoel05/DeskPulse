"""Actual authenticated HTTP and disposable databases. The Windows service is a fake."""

from dataclasses import replace
from unittest.mock import Mock
import json
import pytest

from pulse import hub, telemetry, windows, workflow, uplink
from pulse.store import now, token
from pulse.uplink import Publisher
from test_central_review import central as central
from test_fleet_fixes import ops as ops, quiet, closing_payload, observe


@pytest.fixture
def clock(monkeypatch):
    tick = [now()]
    for m in (uplink, hub):
        monkeypatch.setattr(m, "time", Mock(time=lambda: tick[0]))
    monkeypatch.setattr(workflow, "now", lambda: tick[0])
    return tick


def start_review(ops, central, clock, monkeypatch, choice):
    db, c, sender = central
    pub = ops.publisher = Publisher(ops.store, sender, ops.central_decision)
    start = Mock(return_value="Start requested")
    check = Mock(return_value=True)
    monkeypatch.setattr(windows.SearchStart, "start", start)
    monkeypatch.setattr(windows.SearchStart, "verify", check)

    def scan():
        data, h = telemetry.synth("approval", clock[0])
        monkeypatch.setattr(telemetry, "capture", lambda: (data[-1], h))
        cases = ops.window(ops.store.get("alias"), "live", "windows", data, h)["cases"]
        assert pub.enqueue(data[-1])
        return cases[0]

    cid = scan()
    assert pub.drain()
    r = c.get("/v1/overview").json()["reviews"][0]
    vote = {k: r[k] for k in ("device", "episode", "expires", "request_id")} | dict(
        action="start_search", decision=choice
    )
    assert c.post("/v1/decision", json=vote).status_code == 200
    clock[0] += 60
    assert scan() == cid
    return pub, scan, cid, vote, start, check


@pytest.mark.parametrize("choice", ["approve", "reject"])
def test_lost_reply_retries_same_buffered_snapshot(
    ops, central, clock, monkeypatch, choice
):
    db, c, sender = central
    pub, scan, cid, vote, start, check = start_review(
        ops, central, clock, monkeypatch, choice
    )
    submit = sender.submit
    offers = []

    def drop_once(report):
        decision = submit(report)
        offers.append(decision)
        if len(offers) == 1:
            raise ConnectionResetError("server committed, response lost")
        return decision

    monkeypatch.setattr(sender, "submit", drop_once)
    with pytest.raises(ConnectionResetError):
        pub.drain()
    assert not start.called
    assert ops.store.case(cid)["status"] == "approval"
    queued = hub.Report.model_validate_json(
        ops.store.rows("SELECT body FROM fleet_buffer")[0]["body"]
    )
    assert c.get("/v1/overview").json()["reviews"][0]["choice"] == choice
    assert c.post("/v1/decision", json=vote).status_code == 409
    assert pub.drain() and not pub.drain()
    assert [v.model_dump() for v in offers] == [vote, vote]
    assert start.call_count == int(choice == "approve")
    assert check.call_count == int(choice == "approve") * 2
    assert len(ops.store.rows("SELECT * FROM claims")) == int(choice == "approve")
    assert ops.store.case(cid)["status"] == (
        "recovered" if choice == "approve" else "review"
    )
    assert not c.get("/v1/overview").json()["reviews"]
    assert submit(queued) is None
    assert sender.confirm(offers[0])
    history = db.view(clock[0], device=sender.device)["events"]
    assert sum(e["event"] == "Device confirmed decision receipt" for e in history) == 1
    with pytest.raises(ValueError):
        ops.central_decision(offers[0])
    assert start.call_count <= 1


def test_dropped_reply_then_fresh_reports_do_not_extend_or_change_vote(
    ops, central, clock, monkeypatch
):
    db, c, sender = central
    pub, scan, cid, vote, start, check = start_review(
        ops, central, clock, monkeypatch, "approve"
    )
    original = hub.Report.model_validate_json(
        ops.store.rows("SELECT body FROM fleet_buffer")[0]["body"]
    )
    assert sender.submit(original).model_dump() == vote
    # An offered decision is still in flight. Only a fresh and complete report can pick it up.
    for i in range(3):
        clock[0] += 60
        assert scan() == cid
    assert pub.drain()
    assert not start.called
    while pub.drain():
        pass
    assert start.call_count == 1 and check.call_count == 2
    assert len(ops.store.rows("SELECT * FROM claims")) == 1
    assert not c.get("/v1/overview").json()["reviews"]


@pytest.mark.parametrize(
    "change", ["freeze", "revoked", "partial", "expired", "different"]
)
def test_outstanding_delivery_cannot_override_new_safety_evidence(
    ops, central, clock, monkeypatch, change
):
    db, c, sender = central
    pub, scan, cid, vote, start, check = start_review(
        ops, central, clock, monkeypatch, "approve"
    )
    p = hub.Report.model_validate_json(
        ops.store.rows("SELECT body FROM fleet_buffer")[0]["body"]
    )
    decision = sender.submit(p)
    assert decision.model_dump() == vote
    if change == "freeze":
        ops.store.set("freeze", "1")
        pub.drain()
        assert ops.store.case(cid)["status"] == "review"
    elif change == "revoked":
        db.revoke(sender.device)
        with pytest.raises(OSError):
            pub.drain()
    elif change == "expired":
        clock[0] = vote["expires"]
        assert sender.submit(p) is None
        assert not c.get("/v1/overview").json()["reviews"]
    else:
        next_p = p.model_copy(update={"seq": p.seq + 1})
        if change == "partial":
            different = next_p.model_copy(update=dict(partial=True, review=None))
        else:
            different = next_p.model_copy(
                update={"review": p.review.model_copy(update={"request_id": token()})}
            )
        assert sender.submit(different) is None
        assert sender.submit(p.model_copy(update={"seq": p.seq + 2})) is None
    assert (
        not start.called
        and not check.called
        and not ops.store.rows("SELECT * FROM claims")
    )


def test_lost_endpoint_receipt_retries_after_restart_no_second_repair(
    ops, central, clock, monkeypatch
):
    db, c, sender = central
    pub, scan, cid, vote, start, check = start_review(
        ops, central, clock, monkeypatch, "approve"
    )
    original = sender.confirm
    monkeypatch.setattr(sender, "confirm", Mock(side_effect=TimeoutError()))
    assert pub.drain()
    assert start.call_count == 1 and check.call_count == 2
    assert c.get("/v1/overview").json()["reviews"][0]["choice"] == "approve"
    assert len(ops.store.rows("SELECT * FROM fleet_decision_outbox")) == 1
    clock[0] += 6
    monkeypatch.setattr(sender, "confirm", original)
    restarted = Publisher(ops.store, sender, ops.central_decision)
    restarted.drain()
    assert not c.get("/v1/overview").json()["reviews"]
    assert not ops.store.rows("SELECT * FROM fleet_decision_outbox")
    assert len(ops.store.rows("SELECT * FROM claims")) == start.call_count == 1


def test_forged_early_or_wrong_delivery_receipt_rejected(
    ops, central, clock, monkeypatch
):
    db, c, sender = central
    pub, scan, cid, vote, start, check = start_review(
        ops, central, clock, monkeypatch, "approve"
    )
    auth = {"Authorization": "Bearer " + sender.token}
    url = "/v1/review-receipts"
    assert c.post(url, json=vote, headers=auth).status_code == 409
    p = hub.Report(
        **json.loads(ops.store.rows("SELECT body FROM fleet_buffer")[0]["body"])
    )
    assert sender.submit(p)
    assert c.post(url, json=vote).status_code == 403
    for bad in (
        dict(decision="reject"),
        dict(expires=vote["expires"] + 1),
        dict(request_id=token()),
    ):
        assert c.post(url, json=vote | bad, headers=auth).status_code == 409
    assert pub.drain() and start.call_count == 1


def held_ticket(ops, central, clock):
    db, c, sender = central
    pub = ops.publisher = Publisher(ops.store, sender)
    quiet(ops, "burst", clock[0] - 260000)
    s = telemetry.synth("healthy", clock[0])[0][-1]
    assert pub.enqueue(s)
    p = hub.Report.model_validate_json(
        ops.store.rows("SELECT body FROM fleet_buffer")[0]["body"]
    )
    assert pub.drain()
    ticket = c.get("/v1/overview").json()["tickets"][0]
    return pub, s, p, ticket


def test_quiet_ticket_makes_four_reports_per_hour(ops, central, clock):
    db, c, sender = central
    pub, s, p, ticket = held_ticket(ops, central, clock)
    sent = [0]
    for minute in range(1, 60):
        clock[0] += 60
        if pub.enqueue(replace(s, t=clock[0])):
            sent.append(minute)
            assert pub.drain()
    assert sent == [0, 15, 30, 45]
    with db.tx() as q:
        assert (
            q(
                "SELECT seq FROM fleet_devices WHERE device=?", (sender.device,)
            ).fetchone()["seq"]
            == 4
        )
    assert ops.store.rows("SELECT status FROM requests")[0]["status"] == "Open"


def test_between_heartbeats_request_requires_new_reading_and_receipt(
    ops, central, clock
):
    db, c, sender = central
    pub, s, p, ticket = held_ticket(ops, central, clock)
    clock[0] += 420
    assert not pub.enqueue(replace(s, t=clock[0]))
    pending = c.get("/v1/overview").json()["tickets"][0]
    assert not pending["fresh"] and pending["can_queue"]
    assert c.post("/v1/tickets/close", json=closing_payload(ticket)).status_code == 200
    assert sender.notice.ready.wait(2)
    assert ops.store.rows("SELECT status FROM requests")[0]["status"] == "Open"
    clock[0] += 60
    assert pub.enqueue(replace(s, t=clock[0])) and pub.drain()
    assert ops.store.rows("SELECT status FROM requests")[0]["status"] == "Closed"
    clock[0] += 60
    assert pub.enqueue(replace(s, t=clock[0])) and pub.drain()
    assert not c.get("/v1/overview").json()["tickets"]


def test_between_heartbeats_recurrence_cancels_queued_close(ops, central, clock):
    db, c, sender = central
    pub, s, p, ticket = held_ticket(ops, central, clock)
    clock[0] += 600
    assert c.post("/v1/tickets/close", json=closing_payload(ticket)).status_code == 200
    assert sender.notice.ready.wait(2)
    clock[0] += 60
    _, fresh = observe(ops, "burst", clock[0])
    assert pub.enqueue(fresh) and pub.drain()
    assert ops.store.rows("SELECT status FROM requests")[0]["status"] == "Open"
    assert not c.get("/v1/overview").json()["tickets"]


def test_no_close_on_duplicate_or_very_stale_offer(ops, central, clock):
    db, c, sender = central
    pub, s, p, ticket = held_ticket(ops, central, clock)
    assert c.post("/v1/tickets/close", json=closing_payload(ticket)).status_code == 200
    assert sender.submit(p) is None
    clock[0] += 1100
    assert c.post("/v1/tickets/close", json=closing_payload(ticket)).status_code == 409
    assert ops.store.rows("SELECT status FROM requests")[0]["status"] == "Open"


def test_lost_notice_falls_back_to_full_heartbeat(ops, central, clock):
    db, c, sender = central
    pub, s, p, ticket = held_ticket(ops, central, clock)
    sender.close_notice()
    clock[0] += 300
    assert c.post("/v1/tickets/close", json=closing_payload(ticket)).status_code == 200
    clock[0] += 600
    assert pub.enqueue(replace(s, t=clock[0])) and pub.drain()
    assert ops.store.rows("SELECT status FROM requests")[0]["status"] == "Closed"


@pytest.mark.parametrize("change", [{"app": 1}, {"partial": ("System",)}])
def test_newer_negative_evidence_vetoes_response_in_flight(ops, central, clock, change):
    db, c, sender = central
    pub, s, p, ticket = held_ticket(ops, central, clock)
    clock[0] += 300
    assert c.post("/v1/tickets/close", json=closing_payload(ticket)).status_code == 200
    assert sender.notice.ready.wait(2)
    clock[0] += 60
    assert pub.enqueue(replace(s, t=clock[0]))
    clock[0] += 60
    assert pub.enqueue(replace(s, t=clock[0], **change))
    assert pub.drain() and pub.drain()
    assert ops.store.rows("SELECT status FROM requests")[0]["status"] == "Open"
    assert not ops.store.rows("SELECT * FROM fleet_close_receipts")
