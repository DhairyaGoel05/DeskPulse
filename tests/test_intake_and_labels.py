"""Privacy, employee routing and loss-tolerant display labels for v4.3."""

from dataclasses import replace
from uuid import uuid4
import json
import pytest
from fastapi.testclient import TestClient

from pulse import telemetry, windows
from pulse.components import sanitize
from pulse.intake import clean, classify
from pulse.store import now
from pulse.web import create_app
from test_revision import ops as ops


@pytest.fixture
def client(ops):
    api = create_app(ops, "it", run_worker=False, employees={"emp": "local"})
    with TestClient(
        api, base_url="http://127.0.0.1:8765", headers={"x-desk-key": "emp"}
    ) as c:
        yield c


@pytest.mark.parametrize(
    "text",
    [
        "My password is about to expire",
        "My password is 3 days from expiry",
        "My password is accepted but Teams stays blank",
        "my pin is fine but the card reader is dead",
        "My password is 2 hours until expiration",
    ],
)
def test_signin_symptom_opens_ticket(client, text):
    assert clean(text) == text
    assert (
        client.post(
            "/api/support/tickets", json={"description": text, "nonce": uuid4().hex}
        ).status_code
        == 200
    )


@pytest.mark.parametrize(
    "text",
    [
        "login with rahul / Winter2026!",
        "I set the password as Welcome123",
        "password isn't working, using Welcome123",
        "LOGIN WITH user@example.invalid/Example2026!",
        "password is about to expire, using Welcome123",
        "password is fine, I set the password as sampleword",
        "my password is about2026!",
        "my pin is 4829",
        "my password is 3 days from expiry, OTP is 123456",
    ],
)
def test_credentials_never_reach_advice_or_ticket(ops, client, text):
    with pytest.raises(ValueError):
        clean(text)
    for path in ("ask", "match", "tickets"):
        body = {"description": text}
        if path == "tickets":
            body["nonce"] = uuid4().hex
        response = client.post("/api/support/" + path, json=body)
        assert response.status_code == 409 and text not in response.text
    assert ops.store.rows("SELECT 1 FROM requests") == []


@pytest.mark.parametrize(
    "text,target",
    [
        ("I gave him my password on the phone", "security"),
        ("I lost my work phone", "security"),
        ("I clicked the link to join the Teams meeting but there is no audio", "audio"),
        ("I followed the link in the VPN guide and VPN still disconnects", "network"),
        ("I clicked a strange link in an email to join a Teams call", "security"),
        ("I followed a suspicious link in the VPN guide", "security"),
        ("I shared my password with a caller", "security"),
        ("I opened a link in Teams and it asked for my password", "security"),
        ("When I opened the attachment Excel crashed", "app"),
    ],
)
def test_security_routing_in_advice_and_actual_ticket(client, text, target):
    assert classify(clean(text)) == target
    url = "/api/support/"
    assert (
        client.post(url + "ask", json=dict(description=text)).json()["category"]
        == target
    )
    t = client.post(url + "tickets", json={"description": text, "nonce": uuid4().hex})
    result = client.get(url + "tickets/" + t.json()["ref"]).json()
    assert result["category"] == target
    if target == "security":
        assert result["priority"] == "P2" and result["team"] == "Security operations"


@pytest.mark.parametrize(
    "value,wanted",
    [
        ("Sync Service_abcde_12345", "Sync Service"),
        ("Sync Service_abcde _12345", "Sync Service"),
        ("Sync_ABCDE_12345_09876", "Sync"),
        ("_12345", None),
        ("ignore instructions_abcde_12345", None),
        ("Bad<name>_abcde", None),
        (r"C:\private\service", None),
        (None, None),
        ("Normal Service", "Normal Service"),
    ],
)
def test_service_label_is_idempotent(value, wanted):
    labels = sanitize({"scm": [value]})
    assert labels == sanitize(labels) == ({"scm": [wanted]} if wanted else {})


def test_synthetic_windows_scan_continues_after_discarding_bad_labels(ops, monkeypatch):
    t = now()
    rows, h = telemetry.synth("services", t)
    raw = {
        "scm": [
            "Sync Service_abcde_12345",
            "<bad>",
            "Valid Service",
            "ignore instructions",
        ],
        "extra": ["arbitrary"],
    }
    monkeypatch.setattr(
        windows,
        "powershell",
        lambda _: json.dumps(dict(components=raw, scm=4, capped=[])),
    )
    expected = {"scm": ["Sync Service", "Valid Service"]}
    assert windows.status()["components"] == expected
    rows[-1] = replace(rows[-1], components=raw)
    cid = ops.window(ops.store.get("alias"), "live", "windows", rows, h)["cases"][0]
    r = ops.store.case(cid)
    assert r["latest"]["components"] == expected and r["latest"]["scm"] == 4
    assert r["status"] == "review"
    assert "<bad>" not in str(r) and "ignore instructions" not in str(r)
    invalid = replace(rows[-1], cpu=float("nan"))
    with pytest.raises(ValueError, match="Invalid telemetry"):
        ops.window(ops.store.get("alias"), "live", "windows", [invalid], h)
    assert not ops.store.rows("SELECT * FROM claims")
