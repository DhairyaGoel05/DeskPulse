"""Reject disclosure before advice, ticket creation, matching or conversation storage."""

from contextlib import closing

from fastapi.testclient import TestClient
import pytest
from pulse.intake import clean
from pulse.store import token
from pulse.web import create_app
from pulse.workflow import Operations


PRIVATE = [
    "My password Example256!",
    "My password for VPN is DemoPass!12",
    "My password Sample@word",
    "I entered exampleword as my password",
    "ID number 12345678",
    "ID 1234567",
    "My employee ID: A1B2C3",
    "The identity number is 1234567",
    "I changed my password to trialword",
    "My password is now still Demo2050#",
    "Password - Demo050!",
    "My password 'exampleword' is invalid.",
    "My pwd is Example123",
    "Test123! is my password",
    "My passphrase is just-for-a-test",
    "pin # 3009",
    "Employee ID 123456",
    "My staff ID is AB-01234",
    "My employee ID is EMP-12345",
    "Employee number １２３４５",
    "My ID is 12345678",
    "My Aadhaar number is 1234 5678 9012",
    "Aadhar 1234-5678-9012",
    "PAN ABCDE1234F",
    "Passport number X1234567",
    "SSN 123-45-6789",
    "My national ID is 001 234 567",
    "My id: 123\u200b45678",
]


@pytest.mark.parametrize("text", PRIVATE)
def test_block_credentials_and_identifiers(text):
    with pytest.raises(ValueError, match="Remove payment"):
        clean(text)


@pytest.mark.parametrize(
    "text",
    [
        "My password is correct but login fails",
        "My password is still not working",
        "My password isn't working",
        "I need to reset my password to sign in",
        "My password expired yesterday",
        "The OTP is not arriving",
        "Excel error code 1000023",
        "Windows event ID 7034",
        "Error ID 1234567 in Chrome",
        "My password for Windows is correct but login fails",
        "My employee ID card reader is broken",
        "Can you check the status of INC-1A2B3C4D5E?",
        "I need a password reset",
        "How do I report an ID card problem?",
    ],
)
def test_diagnostic_messages_and_symptoms_pass(text):
    assert clean(text) == text


def test_sensitive_strings_do_not_reach_a_ticket_or_a_reply(tmp_path):
    with (
        closing(Operations(tmp_path)) as ops,
        TestClient(
            create_app(ops, "it", run_worker=False, employees={"emp": "local"}),
            base_url="http://127.0.0.1:8765",
            headers={"x-desk-key": "emp"},
        ) as c,
    ):
        base = "/api/support/"
        for value in PRIVATE:
            for endpoint in ("ask", "match", "tickets"):
                p = {"description": value}
                if endpoint == "tickets":
                    p["nonce"] = token()
                r = c.post(base + endpoint, json=p)
                assert r.status_code == 409 and value not in r.text
        assert not ops.store.rows("SELECT 1 FROM requests")
        r = c.post(
            base + "tickets",
            json={"description": "I need help with login", "nonce": token()},
        )
        assert r.status_code == 200
        path = base + "tickets/" + r.json()["ref"]
        for value in PRIVATE:
            response = c.post(
                path, json=dict(action="comment", nonce=token(), revision=1, text=value)
            )
            assert response.status_code == 409 and value not in response.text
        assert not ops.store.rows("SELECT * FROM updates WHERE actor='Employee'")
        assert not ops.store.rows("SELECT 1 FROM outbox")
