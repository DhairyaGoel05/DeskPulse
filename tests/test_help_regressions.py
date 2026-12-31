"""Employee reports must take the same safe path in advice and direct entry."""

from contextlib import closing
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pulse.intake import clean
from pulse.web import create_app
from pulse.workflow import Operations


@pytest.fixture
def support_api(tmp_path):
    with closing(Operations(tmp_path)) as ops:
        app = create_app(ops, "it", run_worker=False, employees={"emp": "local"})
        with TestClient(
            app, base_url="http://127.0.0.1:8765", headers={"x-desk-key": "emp"}
        ) as client:
            yield ops, client


ROOT = "/api/support/"


def create(client, text, **other):
    payload = {"description": text, "nonce": uuid4().hex, **other}
    response = client.post(ROOT + "tickets", json=payload)
    assert response.status_code == 200
    path = ROOT + "tickets/" + response.json()["ref"]
    return path, client.get(path).json()


@pytest.mark.parametrize(
    "text",
    [
        "Login using Teams is slow",
        "Login using Teams is slow.",
        "Login using Teams is slow on my laptop",
    ],
)
def test_teams_login_is_a_reportable_symptom(support_api, text):
    _, client = support_api
    assert clean(text) == text
    for action in ["ask", "match"]:
        r = client.post(ROOT + action, json={"description": text})
        assert r.status_code == 200
        if action == "ask":
            assert r.json()["category"] == "account"
    _, ticket = create(client, text)
    assert ticket["team"] == "Identity services"
    assert ticket["category"] == "account"


@pytest.mark.parametrize(
    "text",
    [
        "Tried Welcome123 as password",
        "I tried 'exampleword' as my password.",
        "Tried 0091 as the PIN",
        "Trying Demo-789 as a passphrase",
        "Used Trial000 as my password",
        "Welcome123 as password",
        "Login using Teams is slow. Tried Welcome123 as password",
        "Login using Teams is slow. My password is Trial567!",
    ],
)
def test_block_reversed_credentials_before_any_write(support_api, text):
    ops, client = support_api
    with pytest.raises(ValueError, match="Remove payment"):
        clean(text)
    for action in ["ask", "match", "tickets"]:
        body = {"description": text}
        if action == "tickets":
            body.update(nonce=uuid4().hex, external=True)
        r = client.post(ROOT + action, json=body)
        assert r.status_code == 409 and "Remove payment" in r.text
        assert text not in r.text
    assert not ops.store.rows("SELECT 1 FROM requests")
    assert not ops.store.rows("SELECT 1 FROM outbox")
    path, ticket = create(client, "Login using Teams is slow")
    r = client.post(
        path,
        json={
            "action": "comment",
            "nonce": uuid4().hex,
            "text": text,
            "revision": ticket["revision"],
        },
    )
    assert r.status_code == 409 and text not in r.text
    assert not ops.store.rows("SELECT 1 FROM updates WHERE actor='Employee'")
    assert text not in client.get(path).text


@pytest.mark.parametrize(
    "text",
    [
        "My phone is lost",
        "My phone is lost.",
        "My mobile was lost on the train",
        "My smartphone has been misplaced",
        "My phone went missing yesterday",
        "My phone is missing",
        "My company phone is lost and I need VPN access",
    ],
)
def test_security_owns_reports_of_a_lost_device(support_api, text):
    _, client = support_api
    r = client.post(ROOT + "ask", json={"description": text})
    assert r.status_code == 200 and r.json()["category"] == "security"
    for entry in [{}, {"kind": "callback"}, {"kind": "service", "service": "hardware"}]:
        _, ticket = create(client, text, **entry)
        assert (ticket["category"], ticket["team"], ticket["priority"]) == (
            "security",
            "Security operations",
            "P2",
        )


@pytest.mark.parametrize(
    "text",
    [
        "My phone lost Wi-Fi during a meeting",
        "My phone is missing Teams notifications",
        "I lost audio on my phone",
        "My phone has lost the VPN connection",
    ],
)
def test_phone_connectivity_is_not_a_lost_device(support_api, text):
    _, client = support_api
    assert (
        client.post(ROOT + "ask", json={"description": text}).json()["category"]
        != "security"
    )
    assert create(client, text)[1]["team"] != "Security operations"
