"""Citizen registration contract (s.2.1): password policy, duplicate email, rate limiting."""

import uuid

import pytest

pytestmark = pytest.mark.db


def _register(client, password="Str0ng!pass", email=None):
    return client.post(
        "/api/v1/auth/register",
        json={"email": email or f"{uuid.uuid4().hex[:10]}@example.in", "password": password, "full_name": "Ramesh Patel"},
    )


def _token_from_outbox(email: str) -> str:
    from app.services import email as email_service

    sent = [m for m in email_service.get_outbox() if m["to"] == email]
    assert sent, f"no verification email found in outbox for {email}"
    return sent[-1]["text"].split("verify-email?token=")[1].split()[0]


def test_register_creates_pending_verification_account_without_session(client, sql):
    r = _register(client)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["role"] == "NORMAL_USER"
    assert body["status"] == "PENDING_VERIFICATION"
    assert body["verification_required"] is True
    assert "access_token" not in body and "refresh_token" not in body
    row = sql.execute(
        "SELECT u.status, a.email_verification_token_hash, a.email_verification_expires_at "
        "FROM users u JOIN user_auth a ON a.user_id = u.user_id WHERE u.user_id = %s",
        (body["user_id"],),
    ).fetchone()
    assert row["status"] == "PENDING_VERIFICATION"
    assert row["email_verification_token_hash"] and len(row["email_verification_token_hash"]) == 64
    assert row["email_verification_expires_at"] is not None


@pytest.mark.parametrize("password", ["short1!", "nodigits!!", "nospecial12", "        "])
def test_weak_passwords_are_rejected(client, password):
    r = _register(client, password)
    assert r.status_code == 422 and r.json()["error"]["code"] == "WEAK_PASSWORD"


def test_duplicate_email_code(client):
    email = f"{uuid.uuid4().hex[:10]}@example.in"
    assert _register(client, email=email).status_code == 201
    r = _register(client, email=email)
    assert r.status_code == 409 and r.json()["error"]["code"] == "DUPLICATE_EMAIL"


def test_login_is_rate_limited(client, monkeypatch):
    from app import ratelimit

    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    ratelimit.reset()
    try:
        codes = [client.post("/api/v1/auth/login", json={"email": "nobody@example.in", "password": "x"}).status_code
                 for _ in range(22)]
    finally:
        ratelimit.reset()
    assert codes[:20] == [401] * 20 and codes[20:] == [429, 429]


def test_register_rate_limit_returns_429(client, monkeypatch):
    from app import ratelimit

    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    ratelimit.reset()
    try:
        codes = [_register(client).status_code for _ in range(12)]
    finally:
        ratelimit.reset()
    assert codes[:10] == [201] * 10 and codes[10:] == [429, 429]


def test_unverified_citizen_cannot_log_in_until_verified(client, sql):
    email = f"{uuid.uuid4().hex[:10]}@example.in"
    reg = _register(client, email=email)
    assert reg.status_code == 201
    user_id = reg.json()["user_id"]

    # Wrong password returns generic 401 so unverified status is not leaked without credentials.
    wrong = client.post("/api/v1/auth/login", json={"email": email, "password": "Wrong!Pass1"})
    assert wrong.status_code == 401 and wrong.json()["error"]["code"] == "INVALID_CREDENTIALS"

    # Correct password is blocked with EMAIL_NOT_VERIFIED until verified.
    blocked = client.post("/api/v1/auth/login", json={"email": email, "password": "Str0ng!pass"})
    assert blocked.status_code == 403 and blocked.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"

    token = _token_from_outbox(email)
    verified = client.post("/api/v1/auth/verify-email", json={"token": token})
    assert verified.status_code == 200, verified.text
    assert verified.json()["verified"] is True and verified.json()["status"] == "ACTIVE"

    audit_row = sql.execute(
        "SELECT result FROM audit_logs WHERE entity_id = %s AND action = 'EMAIL_VERIFIED'",
        (user_id,),
    ).fetchone()
    assert audit_row is not None and audit_row["result"] == "SUCCESS"

    login = client.post("/api/v1/auth/login", json={"email": email, "password": "Str0ng!pass"})
    assert login.status_code == 200 and login.json()["role"] == "NORMAL_USER"
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    denied = client.get("/api/v1/dm/incidents", headers=headers)
    assert denied.status_code == 403 and denied.json()["error"]["code"] == "ROLE_REQUIRED"


def test_register_writes_an_audit_entry_and_stores_a_hashed_password(client, sql):
    email = f"{uuid.uuid4().hex[:10]}@example.in"
    user_id = _register(client, email=email).json()["user_id"]
    audit_row = sql.execute(
        "SELECT result FROM audit_logs WHERE entity_id = %s AND action = 'CITIZEN_REGISTERED'", (user_id,)
    ).fetchone()
    assert audit_row["result"] == "SUCCESS"
    stored = sql.execute("SELECT password_hash FROM user_auth WHERE user_id = %s", (user_id,)).fetchone()
    assert stored["password_hash"].startswith("$argon2id$")


@pytest.mark.parametrize("email", ["not-an-email", "a@b", "two words@example.in"])
def test_invalid_email_is_rejected(client, email):
    assert _register(client, email=email).status_code == 422


def test_invalid_phone_is_rejected_and_valid_phone_accepted(client):
    base = {"password": "Str0ng!pass", "full_name": "Ramesh Patel"}
    bad = client.post("/api/v1/auth/register", json={**base, "email": f"{uuid.uuid4().hex[:10]}@example.in", "phone": "abc"})
    good = client.post(
        "/api/v1/auth/register", json={**base, "email": f"{uuid.uuid4().hex[:10]}@example.in", "phone": "+919876543210"}
    )
    assert bad.status_code == 422 and good.status_code == 201


def test_verification_link_contains_token_in_outbox(client):
    from app.services import email as email_service

    email = f"{uuid.uuid4().hex[:10]}@example.in"
    assert _register(client, email=email).status_code == 201
    sent = [m for m in email_service.get_outbox() if m["to"] == email]
    assert sent and "verify-email?token=" in sent[-1]["text"]
    assert sent[-1]["html"] and "verify-email?token=" in sent[-1]["html"]


def test_verify_email_rejects_invalid_expired_and_reused_tokens(client, sql):
    email = f"{uuid.uuid4().hex[:10]}@example.in"
    reg = client.post(
        "/api/v1/auth/signup",
        json={"email": email, "password": "Str0ng!pass", "full_name": "Kiran Patel"},
    )
    assert reg.status_code == 201
    user_id = reg.json()["user_id"]
    token = _token_from_outbox(email)

    bad = client.post("/api/v1/auth/verify-email", json={"token": "not-a-valid-token-value"})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "VERIFICATION_TOKEN_INVALID"

    # Expire the token and confirm rejection keeps status PENDING_VERIFICATION.
    sql.execute(
        "UPDATE user_auth SET email_verification_expires_at = now() - interval '1 minute' WHERE user_id = %s",
        (user_id,),
    )
    expired = client.post("/api/v1/auth/verify-email", json={"token": token})
    assert expired.status_code == 400 and expired.json()["error"]["code"] == "VERIFICATION_TOKEN_EXPIRED"
    assert sql.execute("SELECT status FROM users WHERE user_id = %s", (user_id,)).fetchone()["status"] == "PENDING_VERIFICATION"

    # Restore valid expiry and verify once.
    sql.execute(
        "UPDATE user_auth SET email_verification_expires_at = now() + interval '1 hour' WHERE user_id = %s",
        (user_id,),
    )
    ok = client.post("/api/v1/auth/verify-email", json={"token": token})
    assert ok.status_code == 200 and ok.json()["verified"] is True

    # Token is cleared and cannot be reused.
    stored = sql.execute(
        "SELECT email_verification_token_hash, email_verification_expires_at FROM user_auth WHERE user_id = %s",
        (user_id,),
    ).fetchone()
    assert stored["email_verification_token_hash"] is None and stored["email_verification_expires_at"] is None
    reused = client.post("/api/v1/auth/verify-email", json={"token": token})
    assert reused.status_code == 400 and reused.json()["error"]["code"] == "VERIFICATION_TOKEN_INVALID"


def test_resend_verification_replaces_old_token_and_is_rate_limited(client, sql, monkeypatch):
    from app import ratelimit
    from app.services import email as email_service

    email = f"{uuid.uuid4().hex[:10]}@example.in"
    assert _register(client, email=email).status_code == 201
    old_token = _token_from_outbox(email)

    # Anti-enumeration: unknown email still gets 200 and sends nothing.
    before_unknown = len(email_service.get_outbox())
    unknown = client.post("/api/v1/auth/verify-email/resend", json={"email": "nobody-here@example.in"})
    assert unknown.status_code == 200
    assert len(email_service.get_outbox()) == before_unknown

    # Resend issues a fresh token and invalidates the previous one.
    resent = client.post("/api/v1/auth/verify-email/resend", json={"email": email})
    assert resent.status_code == 200 and resent.json()["message"] == unknown.json()["message"]
    new_token = _token_from_outbox(email)
    assert new_token != old_token

    assert client.post("/api/v1/auth/verify-email", json={"token": old_token}).status_code == 400
    assert client.post("/api/v1/auth/verify-email", json={"token": new_token}).status_code == 200

    # Active accounts receive the same 200 response without dispatching another email.
    before_active = len(email_service.get_outbox())
    already_active = client.post("/api/v1/auth/verify-email/resend", json={"email": email})
    assert already_active.status_code == 200
    assert len(email_service.get_outbox()) == before_active

    # Rate limit: 5 requests per 15 minutes per IP.
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    ratelimit.reset()
    try:
        codes = [
            client.post("/api/v1/auth/verify-email/resend", json={"email": "nobody@example.in"}).status_code
            for _ in range(7)
        ]
    finally:
        ratelimit.reset()
    assert codes[:5] == [200] * 5 and codes[5:] == [429, 429]


def test_verification_email_sends_via_smtp_when_configured(monkeypatch):
    from unittest.mock import MagicMock, patch

    from app.config import get_settings
    from app.services import email as email_service

    monkeypatch.setenv("SMTP_HOST", "smtp.example.invalid")
    get_settings.cache_clear()
    server = MagicMock()
    server.has_extn.return_value = True
    cm = MagicMock()
    cm.__enter__.return_value = server
    cm.__exit__.return_value = False
    try:
        with patch("app.services.email.smtplib.SMTP", return_value=cm):
            assert email_service.send_verification_email("someone@example.in", "Someone", "tok-123456") is True
        server.send_message.assert_called_once()
        sent = email_service.get_outbox()[-1]
        assert "verify-email?token=tok-123456" in sent["text"]
    finally:
        monkeypatch.delenv("SMTP_HOST")
        get_settings.cache_clear()
