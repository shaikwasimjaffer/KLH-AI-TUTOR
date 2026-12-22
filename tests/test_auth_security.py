from __future__ import annotations

import base64
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("COURSES_DIR", str(ROOT / "courses"))
os.environ.setdefault("PROMPTS_DIR", str(ROOT / "prompts"))
os.environ.setdefault("JWT_SECRET", "test-secret-klh-ai-tutor-auth-security-32chars!")

from shared.auth_deps import (
    _b64url_encode,
    create_jwt_token,
    create_token_pair,
    decode_jwt_token,
    get_current_user,
)
from fastapi.security import HTTPAuthorizationCredentials


def _make_raw_jwt(header: dict, payload: object, sig: bytes = b"fake") -> str:
    h = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    s = _b64url_encode(sig)
    return f"{h}.{p}.{s}"


class _FakeCollection:
    def __init__(self) -> None:
        self.docs: list[dict] = []
        self._id = 0

    def create_index(self, *_args, **_kwargs):
        return None

    def _matches(self, doc: dict, query: dict) -> bool:
        for k, v in query.items():
            if doc.get(k) != v:
                return False
        return True

    def find_one(self, query: dict, _proj=None):
        for d in self.docs:
            if self._matches(d, query):
                return dict(d)
        return None

    def find(self, query: dict | None = None, _proj=None):
        q = query or {}
        return _FakeCursor([dict(d) for d in self.docs if self._matches(d, q)])

    def insert_one(self, doc: dict):
        from pymongo.errors import DuplicateKeyError

        for d in self.docs:
            if "email" in doc and d.get("email") == doc.get("email"):
                raise DuplicateKeyError("duplicate email")
            if "token_hash" in doc and d.get("token_hash") == doc.get("token_hash"):
                raise DuplicateKeyError("duplicate token_hash")
        self._id += 1
        stored = dict(doc)
        stored.setdefault("_id", self._id)
        self.docs.append(stored)
        return SimpleNamespace(inserted_id=stored["_id"])

    def update_one(self, query: dict, update: dict):
        for d in self.docs:
            if self._matches(d, query):
                self._apply_update(d, update)
                return SimpleNamespace(modified_count=1)
        return SimpleNamespace(modified_count=0)

    def update_many(self, query: dict, update: dict):
        count = 0
        for d in self.docs:
            if self._matches(d, query):
                self._apply_update(d, update)
                count += 1
        return SimpleNamespace(modified_count=count)

    def find_one_and_update(self, query: dict, update: dict, return_document=False):
        for d in self.docs:
            if self._matches(d, query):
                before = dict(d)
                self._apply_update(d, update)
                return dict(d) if return_document else before
        return None

    def delete_one(self, query: dict):
        for idx, d in enumerate(self.docs):
            if self._matches(d, query):
                self.docs.pop(idx)
                return SimpleNamespace(deleted_count=1)
        return SimpleNamespace(deleted_count=0)

    def delete_many(self, query: dict):
        before = len(self.docs)
        self.docs = [d for d in self.docs if not self._matches(d, query)]
        return SimpleNamespace(deleted_count=before - len(self.docs))

    @staticmethod
    def _apply_update(doc: dict, update: dict) -> None:
        if "$set" in update:
            doc.update(update["$set"])
        if "$inc" in update:
            for k, v in update["$inc"].items():
                doc[k] = doc.get(k, 0) + v


class _FakeCursor(list):
    def sort(self, key: str, direction: int = 1):
        return _FakeCursor(sorted(self, key=lambda d: str(d.get(key, "")), reverse=direction < 0))


class _FakeDB:
    def __init__(self) -> None:
        self.users = _FakeCollection()
        self.refresh_sessions = _FakeCollection()

    def command(self, _name: str):
        return {"ok": 1}


def test_jwt_hardening_rejects_bad_tokens():
    pair = create_token_pair(
        {
            "id": "usr_1",
            "email": "student@klh.edu.in",
            "name": "Student",
            "role": "student",
            "courses": ["sdp41-sql-query-coach"],
        }
    )
    access = pair["access_token"]
    refresh = pair["refresh_token"]

    claims = decode_jwt_token(access, expected_type="access")
    assert claims["iss"] == "klh-ai-tutor"
    assert claims["aud"] == "klh-ai-tutor-api"
    assert claims["jti"].startswith("acc_")
    assert claims["tv"] == 0

    # Refresh token must NOT work as access token
    with pytest.raises(HTTPException) as exc:
        get_current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=refresh))
    assert exc.value.status_code == 401

    # Access token must NOT work as refresh token
    with pytest.raises(HTTPException) as exc:
        decode_jwt_token(access, expected_type="refresh")
    assert exc.value.status_code == 401

    # Tampered signature
    h, p, _s = access.split(".")
    with pytest.raises(HTTPException):
        decode_jwt_token(f"{h}.{p}.AAAA")

    # alg=none attack
    none_tok = _make_raw_jwt({"alg": "none", "typ": "JWT"}, {"sub": "u1", "exp": time.time() + 600})
    with pytest.raises(HTTPException):
        decode_jwt_token(none_tok)

    # Non-dict JSON payload
    bad_payload = _make_raw_jwt({"alg": "HS256", "typ": "JWT"}, ["not", "a", "dict"])
    with pytest.raises(HTTPException):
        decode_jwt_token(bad_payload)

    # Wrong issuer / audience
    wrong_iss = create_jwt_token({"sub": "u1", "iss": "evil", "type": "access"}, 60)
    with pytest.raises(HTTPException):
        decode_jwt_token(wrong_iss)

    wrong_aud = create_jwt_token({"sub": "u1", "aud": "evil", "type": "access"}, 60)
    with pytest.raises(HTTPException):
        decode_jwt_token(wrong_aud)

    # Bool exp rejected
    bool_exp = create_jwt_token({"sub": "u1", "type": "access"}, 60)
    bh, bp, bs = bool_exp.split(".")
    decoded_p = json.loads(base64.urlsafe_b64decode(bp + "=" * (-len(bp) % 4)))
    decoded_p["exp"] = True
    with pytest.raises(HTTPException):
        decode_jwt_token(_make_raw_jwt({"alg": "HS256", "typ": "JWT"}, decoded_p, b"sig"))

    # Whitespace / malformed
    with pytest.raises(HTTPException):
        decode_jwt_token(f" {access} ")


def test_weak_or_placeholder_jwt_secret_rejected(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "short")
    with pytest.raises(RuntimeError):
        create_jwt_token({"sub": "u1"}, 60)

    monkeypatch.setenv("JWT_SECRET", "CHANGE_ME_GENERATE_A_LONG_RANDOM_SECRET_KEY_32PLUS_CHARS")
    with pytest.raises(RuntimeError):
        create_jwt_token({"sub": "u1"}, 60)


def test_auth_service_login_rotation_reuse_logout_and_rate_limit(monkeypatch):
    pytest.importorskip("bcrypt")
    pytest.importorskip("pymongo")
    import services.auth.main as auth_main

    fake_db = _FakeDB()
    monkeypatch.setenv("DEMO_STUDENT_EMAIL", "student@klh.edu.in")
    monkeypatch.setenv("DEMO_STUDENT_PASSWORD", "StudentTest@123")
    monkeypatch.setenv("AUTH_RATE_LIMIT_MAX_ATTEMPTS", "3")
    monkeypatch.setenv("AUTH_RATE_LIMIT_WINDOW_SECONDS", "300")
    auth_main._failed_logins.clear()
    auth_main._seeded_once = False

    with patch.object(auth_main, "get_db", return_value=fake_db):
        auth_main.seed_demo_users(force=True)
        client = TestClient(auth_main.app)

        # Password > 72 bytes returns clean 400 (not 500)
        too_long = client.post("/auth/login", json={"email": "student@klh.edu.in", "password": "a" * 80})
        assert too_long.status_code == 400

        # Valid login issues pair + HttpOnly refresh cookie
        login_res = client.post(
            "/auth/login",
            json={"email": "student@klh.edu.in", "password": "StudentTest@123"},
        )
        assert login_res.status_code == 200
        body = login_res.json()
        assert body["access_token"] and body["refresh_token"]
        set_cookie = login_res.headers.get("set-cookie", "").lower()
        assert "klh_refresh_token=" in set_cookie
        assert "httponly" in set_cookie

        access1 = body["access_token"]
        refresh1 = body["refresh_token"]

        # /auth/me works with valid access token
        me_res = client.get("/auth/me", headers={"Authorization": f"Bearer {access1}"})
        assert me_res.status_code == 200
        assert me_res.json()["email"] == "student@klh.edu.in"

        # Rotate refresh token using cookie (empty body)
        ref_res = client.post("/auth/refresh", json={})
        assert ref_res.status_code == 200
        body2 = ref_res.json()
        refresh2 = body2["refresh_token"]
        access2 = body2["access_token"]
        assert refresh2 != refresh1

        # Replaying old refresh1 triggers reuse detection & revokes the whole family (including refresh2!)
        replay_res = client.post("/auth/refresh", json={"refresh_token": refresh1})
        assert replay_res.status_code == 401

        after_reuse = client.post("/auth/refresh", json={"refresh_token": refresh2})
        assert after_reuse.status_code == 401

        # New login + logout revokes refresh token even without Authorization header
        login2 = client.post(
            "/auth/login",
            json={"email": "student@klh.edu.in", "password": "StudentTest@123"},
        ).json()
        logout_res = client.post("/auth/logout", json={"refresh_token": login2["refresh_token"]})
        assert logout_res.status_code == 200
        assert logout_res.json()["logged_out"] is True
        post_logout_ref = client.post("/auth/refresh", json={"refresh_token": login2["refresh_token"]})
        assert post_logout_ref.status_code == 401

        # Change password rotates token_version & invalidates old access tokens
        login3 = client.post(
            "/auth/login",
            json={"email": "student@klh.edu.in", "password": "StudentTest@123"},
        ).json()
        chg = client.post(
            "/auth/change-password",
            headers={"Authorization": f"Bearer {login3['access_token']}"},
            json={"current_password": "StudentTest@123", "new_password": "NewPassword@456"},
        )
        assert chg.status_code == 200
        old_me = client.get("/auth/me", headers={"Authorization": f"Bearer {login3['access_token']}"})
        assert old_me.status_code == 401
        new_me = client.get("/auth/me", headers={"Authorization": f"Bearer {chg.json()['access_token']}"})
        assert new_me.status_code == 200

        # Deleted user must NOT get stale fallback on /auth/me
        fake_db.users.delete_one({"email": "student@klh.edu.in"})
        deleted_me = client.get("/auth/me", headers={"Authorization": f"Bearer {chg.json()['access_token']}"})
        assert deleted_me.status_code == 401

        # Rate limiting kicks in after 3 failed attempts
        for _ in range(3):
            r = client.post("/auth/login", json={"email": "nobody@klh.edu.in", "password": "wrong"})
            assert r.status_code == 401
        r4 = client.post("/auth/login", json={"email": "nobody@klh.edu.in", "password": "wrong"})
        assert r4.status_code == 429
        assert "retry-after" in {k.lower() for k in r4.headers.keys()}
