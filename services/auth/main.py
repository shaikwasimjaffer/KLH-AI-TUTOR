from __future__ import annotations

import hashlib
import logging
import os
import secrets
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Deque, Dict, List, Optional, Tuple

import bcrypt
from fastapi import Body, Depends, FastAPI, HTTPException, Request, Response, status
from pydantic import BaseModel, EmailStr, Field
from pymongo import MongoClient
from pymongo.errors import DuplicateKeyError, PyMongoError

from shared.auth_deps import (
    TokenUser,
    _get_jwt_config,
    create_token_pair,
    decode_jwt_token,
    ensure_course_access,
    get_current_user,
    hash_token,
    is_admin,
    require_min_role,
    require_roles,
    role_priority,
)
from shared.config import get_settings
from shared.course_loader import list_courses, validate_course_id

logger = logging.getLogger("klh.auth")

REFRESH_COOKIE_NAME = "klh_refresh_token"
REFRESH_COOKIE_PATH = "/"
MAX_BCRYPT_BYTES = 72

_mongo_client: Optional[MongoClient] = None
_seeded_once = False
_seed_lock = threading.Lock()
_rate_lock = threading.Lock()
_failed_logins: Dict[Tuple[str, str], Deque[float]] = defaultdict(deque)
_DUMMY_PASSWORD_HASH = bcrypt.hashpw(b"klh-dummy-timing-guard", bcrypt.gensalt(rounds=10)).decode("utf-8")


def get_db():
    global _mongo_client
    settings = get_settings()
    if _mongo_client is None:
        _mongo_client = MongoClient(settings.mongo_uri, serverSelectionTimeoutMS=2500)
    return _mongo_client[settings.mongo_db]


def _validate_password_bytes(password: str) -> None:
    if len(password.encode("utf-8")) > MAX_BCRYPT_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Password must not exceed {MAX_BCRYPT_BYTES} bytes",
        )


def hash_password(password: str) -> str:
    _validate_password_bytes(password)
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=10)).decode("utf-8")


def verify_password(password: str, hashed: str) -> bool:
    if not password or not hashed or len(password.encode("utf-8")) > MAX_BCRYPT_BYTES:
        return False
    try:
        return bcrypt.checkpw(password.encode("utf-8"), hashed.encode("utf-8"))
    except Exception:
        return False


def _password_sig(password: str) -> str:
    return hashlib.sha256(f"klh-demo-pw:{password}".encode("utf-8")).hexdigest()


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "").strip()
    if fwd:
        return fwd.split(",")[0].strip()
    real_ip = request.headers.get("x-real-ip", "").strip()
    if real_ip:
        return real_ip
    return request.client.host if request.client else "unknown"


def _check_login_rate_limit(ip: str, email: str) -> None:
    settings = get_settings()
    window = settings.auth_rate_limit_window_seconds
    max_attempts = settings.auth_rate_limit_max_attempts
    now = time.monotonic()
    key = (ip, email)
    with _rate_lock:
        bucket = _failed_logins[key]
        while bucket and (now - bucket[0]) > window:
            bucket.popleft()
        if len(bucket) >= max_attempts:
            retry_after = max(1, int(window - (now - bucket[0])))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed login attempts. Please try again later.",
                headers={"Retry-After": str(retry_after)},
            )


def _record_failed_login(ip: str, email: str) -> None:
    settings = get_settings()
    window = settings.auth_rate_limit_window_seconds
    now = time.monotonic()
    key = (ip, email)
    with _rate_lock:
        bucket = _failed_logins[key]
        while bucket and (now - bucket[0]) > window:
            bucket.popleft()
        bucket.append(now)


def _clear_failed_logins(ip: str, email: str) -> None:
    with _rate_lock:
        _failed_logins.pop((ip, email), None)


def _default_course_ids() -> List[str]:
    ids = [c.id for c in list_courses()]
    return ids or [
        "sdp42-genai-ml-tutor",
        "sdp41-sql-query-coach",
        "sdp16-electronics-lab-viva",
        "sdp13-research-paper-coreader",
    ]


def _ensure_indexes(db) -> None:
    db.users.create_index("email", unique=True)
    db.users.create_index("id", unique=True)
    db.refresh_sessions.create_index("token_hash", unique=True)
    db.refresh_sessions.create_index("user_id")
    db.refresh_sessions.create_index("family_id")
    db.refresh_sessions.create_index("expires_at", expireAfterSeconds=0)


def seed_demo_users(*, force: bool = False) -> None:
    """Ensure demo accounts exist and stay synced with .env passwords/courses unless manually edited."""
    global _seeded_once
    with _seed_lock:
        if _seeded_once and not force:
            return
        db = get_db()
        _ensure_indexes(db)
        course_ids = _default_course_ids()
        demo_specs = [
            {
                "email": os.getenv("DEMO_STUDENT_EMAIL", "student@klh.edu.in").lower().strip(),
                "password": os.getenv("DEMO_STUDENT_PASSWORD") or "Student@KLH2026",
                "name": "KLH Student",
                "role": "student",
                "courses": course_ids,
            },
            {
                "email": os.getenv("DEMO_FACULTY_EMAIL", "faculty@klh.edu.in").lower().strip(),
                "password": os.getenv("DEMO_FACULTY_PASSWORD") or "Faculty@KLH2026",
                "name": "KLH Faculty",
                "role": "faculty",
                "courses": course_ids,
            },
            {
                "email": os.getenv("DEMO_ADMIN_EMAIL", "admin@klh.edu.in").lower().strip(),
                "password": os.getenv("DEMO_ADMIN_PASSWORD") or "Admin@KLH2026",
                "name": "KLH Admin",
                "role": "admin",
                "courses": ["*"],
            },
        ]
        now = datetime.now(timezone.utc).isoformat()
        for spec in demo_specs:
            existing = db.users.find_one({"email": spec["email"]})
            pw_sig = _password_sig(spec["password"])
            if not existing:
                db.users.insert_one(
                    {
                        "id": f"usr_{secrets.token_hex(6)}",
                        "email": spec["email"],
                        "name": spec["name"],
                        "role": spec["role"],
                        "courses": spec["courses"],
                        "password_hash": hash_password(spec["password"]),
                        "is_active": True,
                        "is_demo": True,
                        "password_customized": False,
                        "courses_customized": False,
                        "seeded_env_sig": pw_sig,
                        "token_version": 0,
                        "created_at": now,
                    }
                )
            else:
                updates: Dict[str, Any] = {}
                # Sync .env password updates for demo accounts unless user changed password in-app
                if existing.get("is_demo", True) and not existing.get("password_customized", False):
                    if existing.get("seeded_env_sig") != pw_sig:
                        updates["password_hash"] = hash_password(spec["password"])
                        updates["seeded_env_sig"] = pw_sig
                        updates["is_demo"] = True
                # Keep admin wildcard and uncustomized demo course lists in sync with loaded course packs
                if spec["role"] == "admin" and "*" not in existing.get("courses", []):
                    updates["courses"] = ["*"]
                elif (
                    existing.get("is_demo", True)
                    and spec["role"] != "admin"
                    and not existing.get("courses_customized", False)
                    and set(existing.get("courses", [])) != set(spec["courses"])
                ):
                    updates["courses"] = spec["courses"]
                if "is_active" not in existing:
                    updates["is_active"] = True
                if "token_version" not in existing:
                    updates["token_version"] = 0
                if updates:
                    db.users.update_one({"_id": existing["_id"]}, {"$set": updates})
        _seeded_once = True


def _set_refresh_cookie(response: Response, refresh_token: str, max_age_seconds: int) -> None:
    settings = get_settings()
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=refresh_token,
        max_age=max_age_seconds,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path=REFRESH_COOKIE_PATH,
    )


def _clear_refresh_cookie(response: Response) -> None:
    settings = get_settings()
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path=REFRESH_COOKIE_PATH,
    )


def _store_refresh_session(db, token_pair: Dict[str, Any], *, user_id: str) -> Dict[str, Any]:
    refresh_token = token_pair["refresh_token"]
    claims = decode_jwt_token(refresh_token, expected_type="refresh")
    now_dt = datetime.now(timezone.utc)
    exp_dt = datetime.fromtimestamp(int(claims["exp"]), tz=timezone.utc)
    doc = {
        "token_hash": hash_token(refresh_token),
        "jti": str(claims.get("jti", "")),
        "family_id": str(claims.get("fid", "")),
        "user_id": user_id,
        "created_at": now_dt,
        "expires_at": exp_dt,
        "revoked_at": None,
        "replaced_by": None,
    }
    db.refresh_sessions.insert_one(doc)
    return doc


def _revoke_family(db, family_id: str) -> None:
    if not family_id:
        return
    db.refresh_sessions.update_many(
        {"family_id": family_id, "revoked_at": None},
        {"$set": {"revoked_at": datetime.now(timezone.utc)}},
    )


def _revoke_all_user_sessions(db, user_id: str) -> None:
    db.refresh_sessions.update_many(
        {"user_id": user_id, "revoked_at": None},
        {"$set": {"revoked_at": datetime.now(timezone.utc)}},
    )


def _public_user(doc: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": str(doc["id"]),
        "email": doc["email"],
        "name": doc["name"],
        "role": doc["role"],
        "priority": role_priority(doc["role"]),
        "courses": list(doc.get("courses", [])),
        "is_active": bool(doc.get("is_active", True)),
        "created_at": doc.get("created_at"),
    }


def _verify_active_user_doc(db, user: TokenUser) -> Dict[str, Any]:
    try:
        doc = db.users.find_one({"id": user.sub})
    except PyMongoError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication database unavailable",
        )
    if not doc or not doc.get("is_active", True):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account not found or deactivated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if int(doc.get("token_version", 0)) != int(user.tv):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session has been invalidated. Please sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return doc


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        _get_jwt_config()
    except RuntimeError as exc:
        logger.error("JWT configuration error: %s", exc)
    try:
        seed_demo_users(force=True)
    except Exception as exc:
        # Allows service startup even if MongoDB is still warming up; /auth/login retries cleanly
        logger.warning("Initial demo user seeding deferred: %s", exc)
    yield


app = FastAPI(title="KLH-AI Tutor Auth Service", version="1.1.0", lifespan=lifespan)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)


class RefreshRequest(BaseModel):
    refresh_token: Optional[str] = Field(default=None, min_length=10)


class LogoutRequest(BaseModel):
    refresh_token: Optional[str] = None


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=6, max_length=200)


class CreateUserRequest(BaseModel):
    email: EmailStr
    name: str = Field(min_length=2, max_length=100)
    password: str = Field(min_length=6, max_length=200)
    role: str = Field(pattern="^(student|faculty|admin)$")
    courses: List[str] = Field(default_factory=list)


class UpdateCoursesRequest(BaseModel):
    courses: List[str] = Field(default_factory=list)


@app.get("/health")
def health() -> Dict[str, Any]:
    mongo_ok = False
    jwt_ok = False
    jwt_error: Optional[str] = None
    try:
        _get_jwt_config()
        jwt_ok = True
    except RuntimeError as exc:
        jwt_error = str(exc)
    try:
        get_db().command("ping")
        mongo_ok = True
    except Exception:
        pass
    ok = mongo_ok and jwt_ok
    payload: Dict[str, Any] = {
        "service": "auth",
        "status": "ok" if ok else "degraded",
        "mongo": mongo_ok,
        "jwt_configured": jwt_ok,
    }
    if jwt_error:
        payload["jwt_error"] = jwt_error
    return payload


@app.post("/auth/login")
def login(payload: LoginRequest, request: Request, response: Response) -> Dict[str, Any]:
    email = str(payload.email).lower().strip()
    ip = _client_ip(request)
    _check_login_rate_limit(ip, email)
    _validate_password_bytes(payload.password)

    try:
        db = get_db()
        if not _seeded_once:
            seed_demo_users()
        user = db.users.find_one({"email": email})
    except PyMongoError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication database unavailable",
        )

    if not user:
        # Constant-time dummy bcrypt check to avoid timing-based email enumeration
        verify_password(payload.password, _DUMMY_PASSWORD_HASH)
        _record_failed_login(ip, email)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    if not verify_password(payload.password, user.get("password_hash", "")):
        _record_failed_login(ip, email)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    if not user.get("is_active", True):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is deactivated",
        )

    _clear_failed_logins(ip, email)
    if user.get("role") == "admin" and "*" not in user.get("courses", []):
        user["courses"] = ["*"]

    token_pair = create_token_pair(user)
    try:
        _store_refresh_session(db, token_pair, user_id=str(user["id"]))
        db.users.update_one(
            {"id": user["id"]},
            {"$set": {"last_login_at": datetime.now(timezone.utc).isoformat()}},
        )
    except PyMongoError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not create login session",
        )

    _set_refresh_cookie(response, token_pair["refresh_token"], token_pair["refresh_expires_in"])
    return token_pair


@app.post("/auth/refresh")
def refresh(
    request: Request,
    response: Response,
    payload: Optional[RefreshRequest] = Body(default=None),
) -> Dict[str, Any]:
    raw_token = (payload.refresh_token if payload and payload.refresh_token else None) or request.cookies.get(
        REFRESH_COOKIE_NAME
    )
    if not raw_token:
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing refresh token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        claims = decode_jwt_token(raw_token, expected_type="refresh")
    except HTTPException:
        _clear_refresh_cookie(response)
        raise

    token_hash = hash_token(raw_token)
    try:
        db = get_db()
        session_doc = db.refresh_sessions.find_one({"token_hash": token_hash})
        if not session_doc:
            _clear_refresh_cookie(response)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Refresh session not found or expired",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if session_doc.get("revoked_at") is not None:
            # Refresh token reuse detected -> revoke entire token family immediately
            _revoke_family(db, str(session_doc.get("family_id", "")))
            _clear_refresh_cookie(response)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Refresh token has been revoked. Please sign in again.",
                headers={"WWW-Authenticate": "Bearer"},
            )

        user = db.users.find_one({"id": claims.get("sub")})
        if not user or not user.get("is_active", True):
            _revoke_family(db, str(session_doc.get("family_id", "")))
            _clear_refresh_cookie(response)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found or deactivated",
                headers={"WWW-Authenticate": "Bearer"},
            )

        if int(user.get("token_version", 0)) != int(claims.get("tv", 0)):
            _revoke_family(db, str(session_doc.get("family_id", "")))
            _clear_refresh_cookie(response)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session invalidated. Please sign in again.",
                headers={"WWW-Authenticate": "Bearer"},
            )

        family_id = str(session_doc.get("family_id") or claims.get("fid") or "") or None
        new_pair = create_token_pair(user, family_id=family_id)
        new_claims = decode_jwt_token(new_pair["refresh_token"], expected_type="refresh")

        # Atomically mark old refresh session as rotated so concurrent replays cannot both succeed
        rotated = db.refresh_sessions.update_one(
            {"_id": session_doc["_id"], "revoked_at": None},
            {
                "$set": {
                    "revoked_at": datetime.now(timezone.utc),
                    "replaced_by": str(new_claims.get("jti", "")),
                }
            },
        )
        if rotated.modified_count != 1:
            _revoke_family(db, str(session_doc.get("family_id", "")))
            _clear_refresh_cookie(response)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Refresh token was already used",
                headers={"WWW-Authenticate": "Bearer"},
            )

        _store_refresh_session(db, new_pair, user_id=str(user["id"]))
    except HTTPException:
        raise
    except PyMongoError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication database unavailable",
        )

    _set_refresh_cookie(response, new_pair["refresh_token"], new_pair["refresh_expires_in"])
    return new_pair


@app.post("/auth/logout")
def logout(
    request: Request,
    response: Response,
    payload: Optional[LogoutRequest] = Body(default=None),
) -> Dict[str, Any]:
    raw_token = (payload.refresh_token if payload and payload.refresh_token else None) or request.cookies.get(
        REFRESH_COOKIE_NAME
    )
    if raw_token:
        try:
            db = get_db()
            session_doc = db.refresh_sessions.find_one({"token_hash": hash_token(raw_token)})
            if session_doc:
                _revoke_family(db, str(session_doc.get("family_id", "")))
        except PyMongoError:
            pass
    _clear_refresh_cookie(response)
    return {"logged_out": True}


@app.post("/auth/logout-all")
def logout_all(
    response: Response,
    user: TokenUser = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        db = get_db()
        db.users.update_one({"id": user.sub}, {"$inc": {"token_version": 1}})
        _revoke_all_user_sessions(db, user.sub)
    except PyMongoError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication database unavailable",
        )
    _clear_refresh_cookie(response)
    return {"logged_out_all": True}


@app.post("/auth/change-password")
def change_password(
    payload: ChangePasswordRequest,
    response: Response,
    user: TokenUser = Depends(get_current_user),
) -> Dict[str, Any]:
    _validate_password_bytes(payload.current_password)
    _validate_password_bytes(payload.new_password)
    if payload.current_password == payload.new_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must be different from current password",
        )
    db = get_db()
    doc = _verify_active_user_doc(db, user)
    if not verify_password(payload.current_password, doc.get("password_hash", "")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect",
        )

    new_hash = hash_password(payload.new_password)
    try:
        updated = db.users.find_one_and_update(
            {"id": user.sub},
            {
                "$set": {"password_hash": new_hash, "password_customized": True},
                "$inc": {"token_version": 1},
            },
            return_document=True,
        )
        _revoke_all_user_sessions(db, user.sub)
        new_pair = create_token_pair(updated)
        _store_refresh_session(db, new_pair, user_id=str(updated["id"]))
    except PyMongoError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication database unavailable",
        )

    _set_refresh_cookie(response, new_pair["refresh_token"], new_pair["refresh_expires_in"])
    return new_pair


@app.get("/auth/me")
def me(user: TokenUser = Depends(get_current_user)) -> Dict[str, Any]:
    db = get_db()
    doc = _verify_active_user_doc(db, user)
    return _public_user(doc)


@app.get("/auth/users")
def list_users(_admin: TokenUser = Depends(require_roles(["admin"]))) -> Dict[str, Any]:
    db = get_db()
    users = [_public_user(u) for u in db.users.find({}, {"password_hash": 0}).sort("email", 1)]
    users.sort(key=lambda u: (-u["priority"], u["email"]))
    return {"users": users}


@app.get("/auth/courses/{course_id}/students")
def list_course_students(
    course_id: str,
    user: TokenUser = Depends(require_min_role("faculty", course_param="course_id")),
) -> Dict[str, Any]:
    """Allow Faculty (own courses) and Admin (all courses) to view enrolled student roster."""
    validate_course_id(course_id)
    ensure_course_access(user, course_id)
    db = get_db()
    cursor = db.users.find(
        {"role": "student", "$or": [{"courses": course_id}, {"courses": "*"}]},
        {"password_hash": 0},
    ).sort("name", 1)
    students = [_public_user(u) for u in cursor]
    # Include faculty assigned to this course so admins/faculty see clear ownership
    faculty = []
    if is_admin(user):
        f_cursor = db.users.find(
            {"role": "faculty", "$or": [{"courses": course_id}, {"courses": "*"}]},
            {"password_hash": 0},
        ).sort("name", 1)
        faculty = [_public_user(u) for u in f_cursor]
    return {"course_id": course_id, "students": students, "faculty": faculty}


@app.post("/auth/users", status_code=status.HTTP_201_CREATED)
def create_user(
    payload: CreateUserRequest,
    _admin: TokenUser = Depends(require_roles(["admin"])),
) -> Dict[str, Any]:
    _validate_password_bytes(payload.password)
    db = get_db()
    email = str(payload.email).lower().strip()
    doc = {
        "id": f"usr_{secrets.token_hex(6)}",
        "email": email,
        "name": payload.name.strip(),
        "role": payload.role,
        "courses": ["*"] if payload.role == "admin" else list(dict.fromkeys(payload.courses)),
        "password_hash": hash_password(payload.password),
        "is_active": True,
        "is_demo": False,
        "password_customized": True,
        "courses_customized": True,
        "token_version": 0,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        db.users.insert_one(doc)
    except DuplicateKeyError:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")
    return _public_user(doc)


@app.put("/auth/users/{user_id}/courses")
def update_user_courses(
    user_id: str,
    payload: UpdateCoursesRequest,
    _admin: TokenUser = Depends(require_roles(["admin"])),
) -> Dict[str, Any]:
    db = get_db()
    existing = db.users.find_one({"id": user_id})
    if not existing:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    new_courses = ["*"] if existing.get("role") == "admin" else list(dict.fromkeys(payload.courses))
    res = db.users.find_one_and_update(
        {"id": user_id},
        {"$set": {"courses": new_courses, "courses_customized": True}},
        return_document=True,
    )
    return _public_user(res)


@app.delete("/auth/users/{user_id}")
def delete_user(
    user_id: str,
    admin: TokenUser = Depends(require_roles(["admin"])),
) -> Dict[str, Any]:
    if user_id == admin.sub:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Admins cannot delete their own active account",
        )
    db = get_db()
    res = db.users.delete_one({"id": user_id})
    if res.deleted_count == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    db.refresh_sessions.delete_many({"user_id": user_id})
    return {"deleted": True, "user_id": user_id}
