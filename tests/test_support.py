"""Support center acceptance checks. No real system changes or network dispatch."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pulse import support, telemetry
from pulse.delivery import deliver
from pulse.intake import assistant, Choice
from pulse.portal import Ticket, Edit, contacts
from pulse.store import now, Store
from pulse.web import create_app
from pulse.workflow import Operations


def nonce():
    return uuid4().hex


def ticket(**extra):
    return {
        "description": "My microphone does not work in Teams",
        "nonce": nonce(),
    } | extra


def api(client, path="home", who="emp", data=None, expected=200):
    result = client.request(
        "GET" if data is None else "POST",
        "/api/support/" + path,
        headers={"x-desk-key": who},
        json=data,
    )
    assert result.status_code == expected, (path, result.text[:160])
    return result.json()


@pytest.fixture
def pilot(tmp_path):
    with closing(Operations(tmp_path)) as ops:
        app = create_app(
            ops,
            "it",
            run_worker=False,
            employees={"emp": "local", "another": "secondary"},
        )
        with TestClient(app, base_url="http://127.0.0.1:8765") as client:
            yield ops, client


def mutation(client, path, action, who="it", text="", expected=200, **fields):
    data = {
        "nonce": nonce(),
        "action": action,
        "revision": api(client, path, who)["revision"],
        "text": text,
        **fields,
    }
    return api(client, path, who, data, expected)


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        ("My headset audio drops on a Teams call", "audio"),
        ("VPN connected but intranet is unavailable", "network"),
        ("My SharePoint folder says access denied", "access"),
        ("I am locked out of my account", "account"),
        ("I need Visio for a presentation", "software"),
        ("Laptop has a cracked display", "hardware"),
        ("The laptop is very slow and freezing", "performance"),
        ("Windows Search is hanging", "search"),
        ("Excel produces an incorrect report", "app"),
        ("I received a suspicious password reset email", "security"),
        ("Something unusual happened at work", "general"),
    ],
)
def test_reviewed_advice_never_opens_tickets(pilot, description, expected):
    ops, c = pilot
    reply = api(c, "ask", data={"description": description})
    assert (
        reply["category"] == expected
        and reply["reference"] == "HELP-" + expected.upper()
    )
    if expected == "security":
        assert not reply["question"] and "official security" in reply["advice"]
    else:
        result = api(
            c,
            "ask",
            data={"description": description, "follow": "no", "previous": expected},
        )
        assert not result["question"] and result["category"] == expected
        if expected == "access":
            assert result["requires_request"]
    assert not api(c)["tickets"] and not ops.store.rows("select * from claims")


def test_advisory_model_cannot_receive_employee_text_or_choose_an_unrelated_action():
    adviser = Mock(enabled=True)
    adviser.call.return_value = (Choice(category="software"), None)
    graph = assistant(adviser)
    args = {"text": "My microphone failed in Teams at project Northfield"}
    result = graph.invoke(args)["response"]
    assert result["category"] == "audio"
    payload = adviser.call.call_args.args[1]
    assert set(payload) == {"ranked_categories"} and "Northfield" not in str(payload)
    adviser.call.side_effect = TimeoutError()
    assert graph.invoke(args)["response"]["engine"] == "Local fallback"
    assert (
        graph.invoke({**args, "follow": "yes", "previous": "audio"})["response"][
            "category"
        ]
        == "audio"
    )
    assert (
        graph.invoke(
            {
                "text": "stolen laptop and microphone",
                "follow": "yes",
                "previous": "audio",
            }
        )["response"]["category"]
        == "security"
    )
    assert adviser.call.call_count == 2


def test_no_measurements_no_chat_and_no_ai_are_required(pilot):
    ops, c = pilot
    assert not api(c)["device"]
    for _ in range(12):
        api(c, "ask", data={"description": "Screen broken"})
    api(c, "ask", data={"description": "Screen broken"}, expected=409)
    row = api(c, "tickets", data=ticket(impact="blocked"))
    assert row["ref"].startswith("INC-")
    t = api(c, "tickets/" + row["ref"])
    assert t["priority"] == "P2" and not t["snapshot"] and t["delivery"] == "Local only"
    assert t["team"] == "Collaboration support" and "owner" not in t
    assert not ops.store.rows("select * from outbox")
    assert (
        api(c, "match", data={"description": "Microphone in Teams"})[0]["ref"]
        == t["ref"]
    )


def test_sessions_enforce_role_owner_and_source(pilot):
    _, c = pilot
    api(c, who="missing", expected=401)
    assert c.get("/api/overview", headers={"x-desk-key": "emp"}).status_code == 403
    assert (
        c.post(
            "/api/freeze", headers={"x-desk-key": "emp"}, json={"value": False}
        ).status_code
        == 403
    )
    api(c, "tickets", "it", ticket(), 403)
    api(c, "tickets", data=ticket(owner="secondary"), expected=422)
    path = "tickets/" + api(c, "tickets", data=ticket())["ref"]
    assert not api(c, who="another")["tickets"]
    api(c, path, "another", expected=404)
    api(
        c,
        path,
        "another",
        {"revision": 1, "nonce": nonce(), "action": "comment", "text": "hi"},
        404,
    )
    mutation(c, path, "resolve", "emp", "Approve now", 403)
    mutation(c, path, "confirm", "it", expected=403)
    assert not api(c, "match", "another", {"description": "microphone"})
    assert api(c, "tickets", "another", ticket())["ref"] != path.split("/")[1]


def test_public_reply_private_note_confirmation_and_reopening(pilot):
    _, c = pilot
    path = "tickets/" + api(c, "tickets", data=ticket())["ref"]
    first = api(c, path)
    api(c, path + "/seen", data={"seq": first["history"][-1]["seq"]})
    mutation(c, path, "assign", team="Desktop support")
    mutation(c, path, "note", text="Technician private details")
    assert "Technician private details" not in json.dumps(api(c, path))
    assert "Technician private details" in json.dumps(api(c, path, "it"))
    assert api(c, path)["replied"] is None
    hidden = api(c, path, "it")["history"][-1]["seq"]
    api(c, path + "/seen", data={"seq": hidden}, expected=409)
    mutation(c, path, "wait", text="Is the input meter moving?")
    assert api(c)["tickets"][0]["unread"]
    assert api(c, path)["status"] == "Waiting" and api(c, path)["replied"]
    mutation(c, path, "comment", "emp", "It works in Windows")
    assert api(c, path)["status"] == "In progress"
    mutation(c, path, "confirm", "emp", expected=409)
    mutation(c, path, "resolve", text="Check the new input")
    assert mutation(c, path, "confirm", "emp")["status"] == "Closed"
    assert mutation(c, path, "rate", "emp", rating=5)["rating"] == 5
    mutation(c, path, "rate", "emp", rating=2, expected=409)
    opened = mutation(c, path, "reopen", "emp", "Issue has recurred")
    assert (
        opened["status"] == "Open"
        and opened["rating"] is None
        and not opened["replied"]
    )
    assert api(c)["tickets"][0]["reopens"] == 1


def test_same_click_and_conflicting_edits(pilot):
    _, c = pilot
    entry = ticket()
    first = api(c, "tickets", data=entry)
    assert api(c, "tickets", data=entry) == {"ref": first["ref"], "duplicate": True}
    path = "tickets/" + first["ref"]
    reply = {"nonce": nonce(), "revision": 1, "action": "comment", "text": "An update"}
    api(c, path, data=reply)
    assert api(c, path, data=reply)["revision"] == 2
    api(c, path, data={**reply, "nonce": nonce()}, expected=409)
    assert len(api(c, path)["history"]) == 2


def test_concurrent_retries_raise_impact_and_persist(tmp_path):
    store = Store(tmp_path)
    stamp = now()

    def send(_):
        return support.create(store, "local", Ticket(**ticket(impact="minor")), stamp)

    with ThreadPoolExecutor(6) as pool:
        replies = list(pool.map(send, range(16)))
    assert (
        len({r["ref"] for r in replies}) == 1
        and sum(not r["duplicate"] for r in replies) == 1
    )
    request = Ticket(
        **ticket(impact="blocked", description=ticket()["description"].upper() + "!")
    )
    key = support.create(store, "local", request, stamp + 30)["ref"]
    reopened_store = Store(tmp_path)
    t = support.describe(reopened_store, "local", key, stamp + 31)
    assert t["priority"] == "P2" and t["reply_due"] == stamp + 930
    assert len(t["history"]) == 2
    assert support.create(reopened_store, "local", request, stamp + 40)["duplicate"]
    assert len(support.listing(reopened_store, None, stamp + 40)) == 1
    assert send(17)["duplicate"]
    assert support.describe(store, None, key, stamp + 41)["priority"] == "P2"


def test_different_resource_names_do_not_merge(pilot):
    _, c = pilot
    for name in ["A/B", "A+B"]:
        assert not api(c, "tickets", data=ticket(description="Need access to " + name))[
            "duplicate"
        ]


@pytest.mark.parametrize("decision", ["approve", "deny"])
def test_service_decision_separate_from_fulfillment(pilot, decision):
    ops, c = pilot
    api(c, "tickets", data=ticket(kind="service"), expected=409)
    path = (
        "tickets/"
        + api(
            c,
            "tickets",
            data=ticket(
                kind="service",
                service="access",
                description="Need SharePoint to review plans",
            ),
        )["ref"]
    )
    assert path.startswith("tickets/REQ-")
    assert api(c, path)["priority"] == "P4" and api(c, path)["approval"] == "Pending"
    mutation(c, path, "approve", "emp", "Attempts self approval", 403)
    mutation(c, path, "resolve", text="Cannot skip", expected=409)
    d = mutation(c, path, decision, text="Owner decision reviewed")
    assert d["approval"] == ("Approved" if decision == "approve" else "Denied")
    if decision == "approve":
        assert d["status"] == "In progress"
        mutation(c, path, "resolve", text="Confirmed by authorized staff")
    assert (
        mutation(c, path, "reopen", "emp", "Please review the decision")["approval"]
        == "Pending"
    )
    assert not ops.store.rows("select * from claims")


def test_callback_and_security_route(pilot):
    _, c = pilot
    r = api(
        c, "tickets", data=ticket(kind="callback", window="Afternoon", origin="contact")
    )
    cb = api(c, "tickets/" + r["ref"])
    assert "Afternoon" in cb["title"] and cb["team"] == "Service desk"
    sec = api(
        c,
        "tickets",
        data=ticket(
            kind="callback", description="My laptop was stolen", impact="minor"
        ),
    )
    urgent = api(c, "tickets/" + sec["ref"])
    assert urgent["team"] == "Security operations" and urgent["priority"] == "P2"


def test_sla_sweep_once_per_deadline_and_after_restart(tmp_path):
    store = Store(tmp_path)
    t = now()
    ref = support.create(store, "local", Ticket(**ticket(impact="blocked")), t)["ref"]
    assert support.sweep(store, t + 899) == 0
    assert support.sweep(Store(tmp_path), t + 900) == 1
    assert support.sweep(store, t + 901) == 0
    record = support.describe(store, None, ref, t + 902)
    assert record["team"] == "Service lead" and record["sla"] == "Response overdue"
    support.change(
        store,
        None,
        ref,
        Edit(
            nonce=nonce(),
            revision=record["revision"],
            action="reply",
            text="Working on this",
        ),
        t + 903,
    )
    assert support.sweep(store, t + 7199) == 0
    assert support.sweep(store, t + 7200) == 1
    assert support.sweep(store, t + 7201) == 0
    record = support.describe(store, None, ref, t + 7300)
    assert record["escalation"] == 2 and record["sla"] == "Resolution overdue"
    support.change(
        store,
        None,
        ref,
        Edit(
            nonce=nonce(),
            revision=record["revision"],
            action="resolve",
            text="Please review",
        ),
        t + 7400,
    )
    assert support.sweep(store, t + 7600) == 0


def test_voluntary_snapshot_is_fresh_and_minimized(pilot):
    ops, c = pilot
    alias = ops.store.get("alias")
    for age in [400, 5]:
        rows, _ = telemetry.synth("healthy", now() - age)
        ops.store.record(alias, asdict(rows[-1]))
        if age == 400:
            assert api(c)["device"]["stale"]
            api(c, "tickets", data=ticket(attach=True), expected=409)
    assert api(c, who="another")["device"] is None
    row = api(c, "tickets", data=ticket(attach=True))
    snapshot = api(c, "tickets/" + row["ref"])["snapshot"]
    assert (
        set(snapshot) == {"t", "ram", "cpu", "free", "service", "partial", "stale"}
        and not snapshot["stale"]
    )
    assert not api(
        c,
        "tickets/"
        + api(c, "tickets", data=ticket(description="Keyboard broken"))["ref"],
    )["snapshot"]


def test_real_pipeline_bridges_only_the_current_live_alias(pilot):
    ops, c = pilot
    alias = ops.store.get("alias")

    def ingest(dev, scenario):
        return ops.window(dev, "live", "windows", *telemetry.synth(scenario, now()))[
            "cases"
        ][0]

    ops.demo("critical")
    ingest("OTHER-DEVICE", "forecast")
    assert not api(c, who="it")["tickets"]
    case = ingest(alias, "forecast")
    rows = api(c)["tickets"]
    assert len(rows) == 1 and rows[0]["priority"] == "P3"
    path = "tickets/" + rows[0]["ref"]
    assert "monitor_id" not in api(c, path)
    assert api(c, path, "it")["monitor_id"] == case
    assert api(c, path)["origin"] == "monitor"
    assert not api(c, who="another")["tickets"]
    mutation(c, path, "resolve", text="Please check disk space again")
    mutation(c, path, "confirm", "emp")
    assert ingest(alias, "critical") == case
    assert ingest(alias, "critical") == case
    record = api(c, path)
    assert len(api(c)["tickets"]) == 1 and record["priority"] == "P2"
    assert record["status"] == "Open" and not record["replied"]
    assert sum(e["event"] == "Priority raised" for e in record["history"]) == 1


@pytest.mark.parametrize(
    "secret",
    [
        "password is abcDEF!",
        "My OTP 4251",
        "here is https://test.invalid/?secret=one",
        "bearer test_token",
        "api key: abcdef",
        "PIN = 4321",
    ],
)
def test_reject_sensitive_intake_without_echo_or_write(pilot, secret):
    ops, c = pilot
    for path, data in [
        ("tickets", ticket(description=secret)),
        ("ask", {"description": secret}),
        ("match", {"description": secret}),
    ]:
        assert secret not in json.dumps(api(c, path, data=data, expected=409))
    assert not ops.store.rows("select * from requests")


def test_optional_contacts_are_validated(monkeypatch):
    monkeypatch.setenv("DESKPULSE_HELP_PORTAL", "https://person:key@example.invalid")
    monkeypatch.setenv("DESKPULSE_HELP_PHONE", "+1 (555) 0100")
    monkeypatch.setenv(
        "DESKPULSE_HELP_EMAIL", "test@example.invalid?bcc=another@example.invalid"
    )
    assert contacts() == {"phone": "+1 (555) 0100"}
    monkeypatch.setenv("DESKPULSE_HELP_PORTAL", "https://it.example.invalid/help")
    assert "portal" in contacts()


def test_external_consent_scope_and_retry(pilot):
    ops, c = pilot
    api(c, "tickets", data=ticket(external=True), expected=409)
    store = ops.store
    support.create(
        store,
        "local",
        Ticket(**ticket(description="Private local update")),
        now(),
        dispatch=True,
    )
    assert not store.rows("select * from outbox")
    entry = Ticket(**ticket(external=True))
    ref = support.create(store, "local", entry, now(), dispatch=True)["ref"]
    mutation(c, "tickets/" + ref, "note", text="Internal words for IT")
    assert support.create(store, "local", entry, now(), dispatch=True)["duplicate"]
    outgoing = store.rows("select * from outbox")
    assert len(outgoing) == 1 and "Internal words" not in outgoing[0]["payload"]
    payload = json.loads(outgoing[0]["payload"])
    assert (
        payload["schema"] == 3
        and payload["mode"] == "support"
        and payload["observed"] is None
    )
    gateway = Mock(mode="support", side_effect=[TimeoutError(), "HD-123"])
    t = now()
    with store.db() as db:
        assert deliver(db, Mock(mode="live"), t) == 0
        assert deliver(db, gateway, t) == 1
        assert deliver(db, gateway, t + 10) == 0
        assert deliver(db, gateway, t + 60) == 1
        assert deliver(db, gateway, t + 7200) == 0
    assert gateway.call_args_list[0] == gateway.call_args_list[1]
    assert api(c, "tickets/" + ref)["delivery"] == "HD-123"


def test_showcase_is_disposable_and_separated_from_live_controls(tmp_path):
    from pulse import showcase

    with closing(Operations(tmp_path)) as ops:
        showcase.seed(ops)
        with pytest.raises(ValueError):
            create_app(ops, "it", auto_monitor=True)
        with TestClient(
            create_app(ops, "it", employees={"emp": "local"}, run_worker=False),
            base_url="http://127.0.0.1:8765",
        ) as c:
            sample = api(c)
            assert (
                sample["showcase"] and not sample["monitor"] and not sample["windows"]
            )
            assert not sample["contact"] and len(sample["tickets"]) == 4
            assert any(row["sla"] == "Response overdue" for row in sample["tickets"])
            previous = next(r for r in sample["tickets"] if r["origin"] == "monitor")
            assert previous["priority"] == "P3"
            for route, body in [("watch", {"value": True}), ("scan", {})]:
                assert (
                    c.post(
                        "/api/" + route, headers={"x-desk-key": "it"}, json=body
                    ).status_code
                    == 409
                )
            endpoint = "/api/showcase/disk"
            assert (
                c.post(endpoint, headers={"x-desk-key": "emp"}, json={}).status_code
                == 403
            )
            for _ in range(2):
                assert (
                    c.post(endpoint, headers={"x-desk-key": "it"}, json={}).status_code
                    == 200
                )
            assert len(api(c)["tickets"]) == 4
            after = api(c, "tickets/" + previous["ref"])
            assert after["priority"] == "P2" and after["delivery"].startswith("LAB-")
            assert not ops.store.rows("select * from outbox where mode!='demo'")
            assert not ops.store.rows("select * from claims")


def test_normal_workspace_rejects_showcase(pilot):
    ops, c = pilot
    assert (
        c.post("/api/showcase/disk", headers={"x-desk-key": "it"}, json={}).status_code
        == 403
    )
    assert not ops.store.rows("select * from observations")
    assert not api(c)["tickets"]


def test_security_report_from_catalog_has_no_fulfillment_path(pilot):
    ops, c = pilot
    row = api(
        c,
        "tickets",
        data=ticket(
            kind="service",
            service="hardware",
            description="My laptop was stolen. Need a replacement.",
        ),
    )
    path = "tickets/" + row["ref"]
    t = api(c, path)
    assert (
        row["ref"].startswith("INC-")
        and t["category"] == "security"
        and t["priority"] == "P2"
    )
    assert t["approval"] == "N/A"
    mutation(c, path, "approve", text="Cannot grant anything here", expected=409)
    assert not ops.store.rows("select * from claims")


def test_worker_collects_and_escalates_without_browser_input(tmp_path, monkeypatch):
    from pulse.web import Worker

    # Simulate one scheduled tick with a storage warning. No network or Windows API.
    with closing(Operations(tmp_path)) as ops:
        rows, health = telemetry.synth("storage", now())
        monkeypatch.setattr(telemetry, "capture", lambda: (rows[-1], health))
        worker = Worker(ops)
        worker.watching = True
        monkeypatch.setattr(worker.stop, "wait", Mock(side_effect=[False, True]))
        worker.run()
        cases = support.listing(ops.store, "local", now())
        assert len(cases) == 1 and cases[0]["origin"] == "monitor"
        assert cases[0]["priority"] == "P2" and cases[0]["team"] == "Storage support"
        assert len(ops.store.history(ops.store.get("alias"))) == 1
        assert not ops.store.rows("select * from claims")


def test_conflicting_session_keys_fail_closed(pilot):
    ops, _ = pilot
    with pytest.raises(ValueError):
        create_app(ops, "same", employees={"same": "local"})


def test_it_escalation_has_audit_and_does_not_acknowledge(pilot):
    _, c = pilot
    path = "tickets/" + api(c, "tickets", data=ticket())["ref"]
    t = mutation(c, path, "escalate")
    assert t["team"] == "Service lead" and t["priority"] == "P2" and not t["replied"]
    assert t["history"][-1]["event"] == "Escalated"
    mutation(c, path, "escalate", expected=409)
