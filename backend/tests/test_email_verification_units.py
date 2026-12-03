"""Unit tests for citizen email verification (no database required)."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest
from starlette.requests import Request

from app import security
from app.config import get_settings
from app.errors import ApiError
from app.routers import auth as auth_router
from app.services import email as email_service


def _request() -> Request:
    return Request({"type": "http", "client": ("127.0.0.1", 54321), "headers": []})


class _FakeResult:
    def __init__(self, row=None):
        self._row = row

    def fetchone(self):
        return self._row


class _InMemoryAuthDB:
    """Minimal transactional double for users / user_auth / audit_logs."""

    def __init__(self):
        self.users: dict[uuid.UUID, dict] = {}
        self.audits: list[dict] = []

    def add_user(
        self,
        *,
        email: str,
        full_name: str = "Citizen",
        role: str = "NORMAL_USER",
        status: str = "PENDING_VERIFICATION",
        password_hash: str | None = None,
        token_hash: str | None = None,
        expires_at: datetime | None = None,
    ) -> uuid.UUID:
        uid = uuid.uuid4()
        self.users[uid] = {
            "user_id": uid,
            "email": email.lower(),
            "full_name": full_name,
            "phone": None,
            "role": role,
            "status": status,
            "password_hash": password_hash,
            "mfa_enabled": False,
            "mfa_secret": None,
            "failed_login_count": 0,
            "locked_until": None,
            "token_version": 1,
            "invitation_token_hash": None,
            "invitation_expires_at": None,
            "password_reset_token_hash": None,
            "password_reset_expires_at": None,
            "email_verification_token_hash": token_hash,
            "email_verification_expires_at": expires_at,
        }
        return uid


class _FakeConn:
    def __init__(self, store: _InMemoryAuthDB):
        self.store = store

    @contextmanager
    def pipeline(self):
        yield

    def execute(self, sql: str, params=None):
        q = " ".join(sql.split())
        if q.startswith("SELECT 1 FROM users WHERE email"):
            email = params[0].lower()
            found = any(u["email"] == email for u in self.store.users.values())
            return _FakeResult({"?column?": 1} if found else None)

        if q.startswith("INSERT INTO users "):
            email, full_name, phone = params
            uid = self.store.add_user(
                email=email,
                full_name=full_name,
                role="NORMAL_USER",
                status="PENDING_VERIFICATION",
            )
            self.store.users[uid]["phone"] = phone
            return _FakeResult({"user_id": uid})

        if q.startswith("INSERT INTO user_auth "):
            uid, pw_hash, tok_hash, exp = params
            self.store.users[uid]["password_hash"] = pw_hash
            self.store.users[uid]["email_verification_token_hash"] = tok_hash
            self.store.users[uid]["email_verification_expires_at"] = exp
            return _FakeResult()

        if "FROM users u JOIN roles r" in q and "WHERE (%(uid)s::uuid" in q:
            uid = params.get("uid")
            email = params.get("email")
            for u in self.store.users.values():
                if (uid is not None and u["user_id"] == uid) or (
                    email is not None and u["email"] == email.lower()
                ):
                    return _FakeResult(dict(u))
            return _FakeResult(None)

        if "FROM users u JOIN roles r" in q and "WHERE a.email_verification_token_hash = %s" in q:
            tok_hash = params[0]
            for u in self.store.users.values():
                if u["email_verification_token_hash"] == tok_hash:
                    return _FakeResult(dict(u))
            return _FakeResult(None)

        if q.startswith("UPDATE users SET status = 'ACTIVE'"):
            uid = params[0]
            self.store.users[uid]["status"] = "ACTIVE"
            return _FakeResult()

        if q.startswith("UPDATE user_auth SET email_verification_token_hash = NULL"):
            uid = params[0]
            self.store.users[uid]["email_verification_token_hash"] = None
            self.store.users[uid]["email_verification_expires_at"] = None
            return _FakeResult()

        if q.startswith("UPDATE user_auth SET password_hash = NULL, email_verification_token_hash = NULL"):
            uid = params[0]
            self.store.users[uid]["password_hash"] = None
            self.store.users[uid]["email_verification_token_hash"] = None
            self.store.users[uid]["email_verification_expires_at"] = None
            self.store.users[uid]["token_version"] += 1
            return _FakeResult()

        if q.startswith("UPDATE user_auth SET email_verification_token_hash = %s"):
            tok_hash, exp, uid = params
            self.store.users[uid]["email_verification_token_hash"] = tok_hash
            self.store.users[uid]["email_verification_expires_at"] = exp
            return _FakeResult()

        if q.startswith("UPDATE user_auth SET failed_login_count = 0"):
            uid = params[0]
            self.store.users[uid]["failed_login_count"] = 0
            self.store.users[uid]["locked_until"] = None
            return _FakeResult()

        if q.startswith("UPDATE user_auth SET failed_login_count = %s"):
            attempts, uid = params
            self.store.users[uid]["failed_login_count"] = attempts
            return _FakeResult()

        if q.startswith("INSERT INTO refresh_tokens"):
            return _FakeResult()

        if q.startswith("UPDATE refresh_tokens"):
            return _FakeResult()

        raise AssertionError(f"Unexpected SQL in fake DB: {q}")


@pytest.fixture
def fake_db(monkeypatch):
    store = _InMemoryAuthDB()
    email_service.clear_outbox()

    @contextmanager
    def _tx():
        yield _FakeConn(store)

    def _audit(conn, *, actor, action, entity_type, entity_id, result="SUCCESS", rationale=None, **kwargs):
        store.audits.append(
            {
                "action": action,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "result": result,
                "rationale": rationale,
            }
        )

    monkeypatch.setattr(auth_router.db, "transaction", _tx)
    monkeypatch.setattr(auth_router.audit, "record", _audit)
    monkeypatch.setenv("JWT_SECRET", "unit-test-jwt-secret-with-at-least-32-chars")
    get_settings.cache_clear()
    yield store
    email_service.clear_outbox()
    get_settings.cache_clear()


def _extract_token(to_email: str) -> str:
    sent = [m for m in email_service.get_outbox() if m["to"] == to_email]
    assert sent
    return sent[-1]["text"].split("verify-email?token=")[1].split()[0]


def test_send_verification_email_escapes_html_and_uses_smtp(monkeypatch):
    email_service.clear_outbox()
    monkeypatch.setenv("SMTP_HOST", "smtp.example.invalid")
    monkeypatch.setenv("FRONTEND_URL", "https://resq.gujarat.gov.in")
    get_settings.cache_clear()
    server = MagicMock()
    server.has_extn.return_value = True
    cm = MagicMock()
    cm.__enter__.return_value = server
    cm.__exit__.return_value = False
    try:
        with patch("app.services.email.smtplib.SMTP", return_value=cm):
            ok = email_service.send_verification_email("ramesh@example.in", "<script>Ramesh</script>", "tok-xyz")
        assert ok is True
        server.send_message.assert_called_once()
        msg = email_service.get_outbox()[-1]
        assert "https://resq.gujarat.gov.in/verify-email?token=tok-xyz" in msg["text"]
        assert "&lt;script&gt;Ramesh&lt;/script&gt;" in msg["html"]
        assert "<script>" not in msg["html"]
    finally:
        monkeypatch.delenv("SMTP_HOST")
        monkeypatch.delenv("FRONTEND_URL")
        get_settings.cache_clear()
        email_service.clear_outbox()


def test_signup_login_block_verify_and_reuse_flow(fake_db):
    req = _request()
    res = auth_router.signup(
        auth_router.SignupRequest(
            email="Citizen@Example.in",
            password="Str0ng!Password",
            full_name="Asha Patel",
            phone="+919876543210",
        ),
        req,
    )
    assert res["status"] == "PENDING_VERIFICATION"
    assert res["verification_required"] is True
    assert "access_token" not in res

    uid = uuid.UUID(res["user_id"])
    user = fake_db.users[uid]
    assert user["status"] == "PENDING_VERIFICATION"
    token = _extract_token("citizen@example.in")
    assert user["email_verification_token_hash"] == security.hash_token(token)
    assert [a["action"] for a in fake_db.audits] == ["CITIZEN_REGISTERED"]

    # Wrong password while unverified -> generic 401
    with pytest.raises(ApiError) as wrong_exc:
        auth_router.login(auth_router.LoginRequest(email="citizen@example.in", password="Wrong!Password1"), req)
    assert wrong_exc.value.status == 401 and wrong_exc.value.code == "INVALID_CREDENTIALS"

    # Right password while unverified -> 403 EMAIL_NOT_VERIFIED
    with pytest.raises(ApiError) as unverified_exc:
        auth_router.login(auth_router.LoginRequest(email="citizen@example.in", password="Str0ng!Password"), req)
    assert unverified_exc.value.status == 403 and unverified_exc.value.code == "EMAIL_NOT_VERIFIED"

    # Verify with valid token
    verify_res = auth_router.verify_email(auth_router.VerifyEmailRequest(token=token), req)
    assert verify_res["verified"] is True and verify_res["status"] == "ACTIVE"
    assert user["status"] == "ACTIVE"
    assert user["email_verification_token_hash"] is None
    assert user["email_verification_expires_at"] is None
    assert any(a["action"] == "EMAIL_VERIFIED" and a["result"] == "SUCCESS" for a in fake_db.audits)

    # Reusing the same token fails
    with pytest.raises(ApiError) as reuse_exc:
        auth_router.verify_email(auth_router.VerifyEmailRequest(token=token), req)
    assert reuse_exc.value.status == 400 and reuse_exc.value.code == "VERIFICATION_TOKEN_INVALID"

    # Verified citizen can now sign in
    login_res = auth_router.login(auth_router.LoginRequest(email="citizen@example.in", password="Str0ng!Password"), req)
    assert login_res["access_token"] and login_res["role"] == "NORMAL_USER"


def test_verify_email_rejects_expired_token(fake_db):
    token = "expired-token-123456"
    fake_db.add_user(
        email="late@example.in",
        status="PENDING_VERIFICATION",
        token_hash=security.hash_token(token),
        expires_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    with pytest.raises(ApiError) as exc:
        auth_router.verify_email(auth_router.VerifyEmailRequest(token=token), _request())
    assert exc.value.status == 400 and exc.value.code == "VERIFICATION_TOKEN_EXPIRED"


def test_resend_verification_rotates_token_and_preserves_anti_enumeration(fake_db):
    req = _request()
    res = auth_router.signup(
        auth_router.SignupRequest(email="r@example.in", password="Str0ng!Password", full_name="Ravi"),
        req,
    )
    uid = uuid.UUID(res["user_id"])
    old_token = _extract_token("r@example.in")

    # Unknown email returns same generic 200 without sending email
    before = len(email_service.get_outbox())
    unknown = auth_router.resend_verification_email(auth_router.ResendVerificationRequest(email="noone@example.in"), req)
    assert len(email_service.get_outbox()) == before

    # Valid unverified email gets a fresh token; old token stops working
    known = auth_router.resend_verification_email(auth_router.ResendVerificationRequest(email="r@example.in"), req)
    assert known == unknown
    new_token = _extract_token("r@example.in")
    assert new_token != old_token
    assert fake_db.users[uid]["email_verification_token_hash"] == security.hash_token(new_token)

    with pytest.raises(ApiError) as old_exc:
        auth_router.verify_email(auth_router.VerifyEmailRequest(token=old_token), req)
    assert old_exc.value.code == "VERIFICATION_TOKEN_INVALID"

    assert auth_router.verify_email(auth_router.VerifyEmailRequest(token=new_token), req)["verified"] is True

    # Already active email sends nothing
    after_verify = len(email_service.get_outbox())
    auth_router.resend_verification_email(auth_router.ResendVerificationRequest(email="r@example.in"), req)
    assert len(email_service.get_outbox()) == after_verify


def test_google_sign_in_activates_pending_citizen_and_clears_unverified_password(fake_db):
    uid = fake_db.add_user(
        email="owner@gmail.com",
        status="PENDING_VERIFICATION",
        password_hash=security.hash_password("Attacker-Set-Pass1!"),
        token_hash=security.hash_token("pending-token-123456"),
        expires_at=datetime.now(UTC) + timedelta(hours=24),
    )
    login = auth_router._google_sign_in("owner@gmail.com", "Real Owner", "google-sub-1", "127.0.0.1")
    assert login["access_token"]
    assert fake_db.users[uid]["status"] == "ACTIVE"
    assert fake_db.users[uid]["email_verification_token_hash"] is None
    assert fake_db.users[uid]["password_hash"] is None
    assert any(a["action"] == "EMAIL_VERIFIED" for a in fake_db.audits)

