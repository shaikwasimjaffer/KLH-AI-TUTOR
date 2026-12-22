from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any, Callable, Dict, List, Optional, Sequence

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from shared.config import DEFAULT_INSECURE_JWT_SECRET, get_settings

bearer_scheme = HTTPBearer(auto_error=False)

ALLOWED_ROLES = frozenset({"student", "faculty", "admin"})
# Single source of truth for hierarchical access priority: Admin > Faculty > Student
ROLE_PRIORITY: Dict[str, int] = {
    "student": 1,
    "faculty": 2,
    "admin": 3,
}


def role_priority(role: str) -> int:
    return ROLE_PRIORITY.get((role or "").strip().lower(), 0)


def has_min_role(role: str, min_role: str) -> bool:
    return role_priority(role) >= role_priority(min_role)


def is_admin(user: "TokenUser") -> bool:
    return (user.role or "").strip().lower() == "admin"


def can_override_resource(
    actor_role: str,
    owner_role: str,
    actor_id: str = "",
    owner_id: str = "",
    locked: bool = False,
) -> bool:
    """Enforce Admin > Faculty > Student priority over shared course resources.

    - Admin (priority 3) can manage any resource, including locked ones.
    - Faculty (priority 2) can manage unlocked faculty/student/starter resources, never admin-owned or locked ones.
    - Student (priority 1) can only manage their own personal student resources when unlocked.
    """
    a_rank = role_priority(actor_role)
    o_rank = role_priority(owner_role)
    if a_rank >= ROLE_PRIORITY["admin"]:
        return True
    if locked:
        return False
    if a_rank == ROLE_PRIORITY["faculty"]:
        return o_rank < ROLE_PRIORITY["admin"]
    if a_rank == ROLE_PRIORITY["student"]:
        return bool(actor_id and owner_id and actor_id == owner_id and o_rank <= ROLE_PRIORITY["student"])
    return False


def ensure_can_override(
    user: "TokenUser",
    owner_role: str,
    owner_id: str = "",
    *,
    locked: bool = False,
    resource_label: str = "resource",
) -> None:
    if not can_override_resource(user.role, owner_role, user.sub, owner_id, locked=locked):
        reason = (
            f"This {resource_label} is locked by an administrator"
            if locked
            else f"Role '{user.role}' cannot modify a higher-priority '{owner_role}' {resource_label}"
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=reason,
        )


_SUPPORTED_HMAC_ALGS = {
    "HS256": hashlib.sha256,
    "HS384": hashlib.sha384,
    "HS512": hashlib.sha512,
}
MIN_JWT_SECRET_LENGTH = 32


class TokenUser(BaseModel):
    sub: str
    email: str
    name: str
    role: str  # "student" | "faculty" | "admin"
    courses: List[str] = Field(default_factory=list)
    token_type: str = "access"
    jti: str = ""
    tv: int = 0  # token version for global revocation
    exp: int = 0


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    if not data or any(ch not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_" for ch in data):
        raise ValueError("Invalid base64url characters")
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def _get_jwt_config():
    settings = get_settings()
    alg = settings.jwt_algorithm.upper()
    if alg not in _SUPPORTED_HMAC_ALGS:
        raise RuntimeError(
            f"Unsupported JWT_ALGORITHM '{settings.jwt_algorithm}'. Use one of: HS256, HS384, HS512."
        )
    secret = settings.jwt_secret.strip()
    if (
        not secret
        or len(secret) < MIN_JWT_SECRET_LENGTH
        or secret == DEFAULT_INSECURE_JWT_SECRET
        or secret.upper().startswith("CHANGE_ME")
    ):
        raise RuntimeError(
            "JWT_SECRET is missing, a placeholder, or shorter than 32 characters. "
            "Set a strong random JWT_SECRET in .env."
        )
    return settings, alg, _SUPPORTED_HMAC_ALGS[alg], secret.encode("utf-8")


def hash_token(token: str) -> str:
    """Return a SHA-256 hex digest so raw refresh tokens are never persisted in MongoDB."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def create_jwt_token(payload: Dict[str, Any], expires_in_seconds: int) -> str:
    """Create a standard HMAC-signed JWT with iss, aud, iat, nbf, exp, and jti claims."""
    settings, alg, digestmod, secret_bytes = _get_jwt_config()
    now = int(time.time())
    body = dict(payload)
    body.setdefault("iss", settings.jwt_issuer)
    body.setdefault("aud", settings.jwt_audience)
    body.setdefault("jti", secrets.token_urlsafe(16))
    body.setdefault("iat", now)
    body.setdefault("nbf", now)
    body["exp"] = now + int(expires_in_seconds)

    header = {"alg": alg, "typ": "JWT"}
    h_b64 = _b64url_encode(json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    p_b64 = _b64url_encode(json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    sig = hmac.new(secret_bytes, signing_input, digestmod).digest()
    return f"{h_b64}.{p_b64}.{_b64url_encode(sig)}"


def decode_jwt_token(token: str, *, expected_type: Optional[str] = None) -> Dict[str, Any]:
    """Verify HMAC JWT header, signature, issuer, audience, nbf, exp, and optional token type."""
    if not isinstance(token, str) or not token or any(ch.isspace() for ch in token):
        raise _unauthorized("Invalid token format")

    parts = token.split(".")
    if len(parts) != 3 or not all(parts):
        raise _unauthorized("Invalid token format")

    settings, expected_alg, digestmod, secret_bytes = _get_jwt_config()
    h_b64, p_b64, s_b64 = parts
    try:
        header = json.loads(_b64url_decode(h_b64).decode("utf-8"))
        if not isinstance(header, dict):
            raise ValueError("Header must be a JSON object")
        alg = header.get("alg")
        if alg != expected_alg:
            raise ValueError("Unsupported or mismatched algorithm")
        typ = header.get("typ")
        if typ is not None and typ != "JWT":
            raise ValueError("Invalid token typ")

        signing_input = f"{h_b64}.{p_b64}".encode("ascii")
        expected_sig = hmac.new(secret_bytes, signing_input, digestmod).digest()
        actual_sig = _b64url_decode(s_b64)
        if not hmac.compare_digest(expected_sig, actual_sig):
            raise ValueError("Signature mismatch")

        payload = json.loads(_b64url_decode(p_b64).decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("Payload must be a JSON object")
    except HTTPException:
        raise
    except Exception:
        raise _unauthorized("Invalid token signature")

    if payload.get("iss") != settings.jwt_issuer:
        raise _unauthorized("Invalid token issuer")
    if payload.get("aud") != settings.jwt_audience:
        raise _unauthorized("Invalid token audience")

    now = time.time()
    leeway = settings.jwt_leeway_seconds

    nbf = payload.get("nbf")
    if nbf is not None:
        if isinstance(nbf, bool) or not isinstance(nbf, (int, float)):
            raise _unauthorized("Invalid token nbf claim")
        if now + leeway < nbf:
            raise _unauthorized("Token is not yet valid")

    exp = payload.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)):
        raise _unauthorized("Invalid token expiry")
    if now >= exp + leeway:
        raise _unauthorized("Token has expired")

    if expected_type is not None and payload.get("type") != expected_type:
        raise _unauthorized(f"{expected_type.capitalize()} token required")

    return payload


def create_token_pair(
    user: Dict[str, Any],
    *,
    family_id: Optional[str] = None,
) -> Dict[str, Any]:
    settings = get_settings()
    user_id = str(user["id"])
    role = str(user["role"])
    if role not in ALLOWED_ROLES:
        raise ValueError(f"Invalid role '{role}'")
    courses = ["*"] if role == "admin" else [str(c) for c in user.get("courses", [])]
    token_version = int(user.get("token_version", 0))
    fam = family_id or f"fam_{secrets.token_urlsafe(12)}"

    base_claims = {
        "sub": user_id,
        "email": str(user["email"]).lower().strip(),
        "name": str(user["name"]),
        "role": role,
        "courses": courses,
        "tv": token_version,
    }
    access_ttl = settings.access_token_expire_minutes * 60
    refresh_ttl = settings.refresh_token_expire_days * 86400
    access_jti = f"acc_{secrets.token_urlsafe(16)}"
    refresh_jti = f"ref_{secrets.token_urlsafe(16)}"

    access_token = create_jwt_token(
        {**base_claims, "type": "access", "jti": access_jti},
        access_ttl,
    )
    refresh_token = create_jwt_token(
        {**base_claims, "type": "refresh", "jti": refresh_jti, "fid": fam},
        refresh_ttl,
    )
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": access_ttl,
        "refresh_expires_in": refresh_ttl,
        "user": {
            "id": base_claims["sub"],
            "email": base_claims["email"],
            "name": base_claims["name"],
            "role": base_claims["role"],
            "courses": base_claims["courses"],
        },
    }


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> TokenUser:
    """Shared FastAPI dependency enforced by EVERY microservice."""
    if not credentials or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise _unauthorized("Missing authentication token")

    payload = decode_jwt_token(credentials.credentials, expected_type="access")
    sub = payload.get("sub")
    email = payload.get("email")
    role = payload.get("role")
    courses = payload.get("courses", [])

    if not isinstance(sub, str) or not sub.strip():
        raise _unauthorized("Invalid token subject")
    if not isinstance(email, str) or not email.strip():
        raise _unauthorized("Invalid token email")
    if not isinstance(role, str) or role not in ALLOWED_ROLES:
        raise _unauthorized("Invalid token role")
    if not isinstance(courses, list):
        raise _unauthorized("Invalid token courses claim")

    tv = payload.get("tv", 0)
    if isinstance(tv, bool) or not isinstance(tv, int) or tv < 0:
        raise _unauthorized("Invalid token version")

    return TokenUser(
        sub=sub.strip(),
        email=email.strip().lower(),
        name=str(payload.get("name", "")).strip() or email.strip(),
        role=role,
        courses=[str(c) for c in courses],
        token_type="access",
        jti=str(payload.get("jti", "")),
        tv=tv,
        exp=int(payload.get("exp", 0)),
    )


def ensure_course_access(user: TokenUser, course_id: str) -> None:
    """Admins can access all courses; students/faculty must be enrolled in course_id."""
    if is_admin(user):
        return
    if "*" in user.courses:
        return
    if course_id not in user.courses:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"User does not have access to course '{course_id}'",
        )


def require_min_role(min_role: str, course_param: Optional[str] = None) -> Callable:
    """Return a FastAPI dependency enforcing hierarchical role rank (Admin > Faculty > Student)."""

    async def _dependency(
        request: Request,
        user: TokenUser = Depends(get_current_user),
    ) -> TokenUser:
        if not has_min_role(user.role, min_role):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{user.role}' requires at least '{min_role}' priority for this action",
            )
        if course_param:
            cid = request.path_params.get(course_param) or request.query_params.get(course_param)
            if cid:
                ensure_course_access(user, cid)
        return user

    return _dependency


def require_roles(allowed_roles: Sequence[str], course_param: Optional[str] = None) -> Callable:
    """Return a FastAPI dependency checking JWT (401), role (403), and optional course claim (403)."""
    allowed = set(allowed_roles)

    async def _dependency(
        request: Request,
        user: TokenUser = Depends(get_current_user),
    ) -> TokenUser:
        if user.role not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{user.role}' is not permitted for this action",
            )
        if course_param:
            cid = request.path_params.get(course_param) or request.query_params.get(course_param)
            if cid:
                ensure_course_access(user, cid)
        return user

    return _dependency
