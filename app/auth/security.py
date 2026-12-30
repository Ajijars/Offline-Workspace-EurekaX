"""
Security Utilities — JWT tokens, password hashing, FastAPI dependencies.

JWT flow:
    1. User logs in → receives access_token (short-lived) + refresh_token (long-lived)
    2. Frontend sends Authorization: Bearer <access_token> on every request
    3. get_current_user dependency validates the token and returns the User
    4. require_admin / require_employee raise 403 if role is insufficient
"""

import hashlib
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from passlib.context import CryptContext
from sqlalchemy import Column, DateTime, String, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.database import Base, get_db
from app.db.models import User

logger = logging.getLogger(__name__)


class RevokedToken(Base):
    """Persisted blocklist of revoked JWT tokens (hashed with SHA-256)."""
    __tablename__ = "revoked_tokens"

    token_hash = Column(String(64), primary_key=True)
    expires_at = Column(DateTime(timezone=True), nullable=True, index=True)
    revoked_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


_revoked_tokens: set[str] = set()
_MAX_MEMORY_REVOKED = 10_000
_MAX_DB_REVOKED_ROWS = 50_000


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def revoke_token(token: str) -> None:
    if len(_revoked_tokens) >= _MAX_MEMORY_REVOKED:
        _revoked_tokens.clear()
    _revoked_tokens.add(_hash_token(token))


def is_token_revoked(token: str) -> bool:
    return _hash_token(token) in _revoked_tokens


async def prune_expired_revoked_tokens(db: AsyncSession) -> int:
    """Delete expired revocation rows and cap table growth defensively."""
    now = datetime.now(timezone.utc)
    res = await db.execute(
        delete(RevokedToken).where(
            RevokedToken.expires_at.is_not(None),
            RevokedToken.expires_at < now,
        )
    )
    removed = res.rowcount or 0
    total = await db.scalar(select(func.count(RevokedToken.token_hash))) or 0
    if total > _MAX_DB_REVOKED_ROWS:
        excess = total - _MAX_DB_REVOKED_ROWS
        old_hashes = (
            await db.execute(
                select(RevokedToken.token_hash)
                .order_by(RevokedToken.revoked_at.asc())
                .limit(excess)
            )
        ).scalars().all()
        if old_hashes:
            await db.execute(delete(RevokedToken).where(RevokedToken.token_hash.in_(old_hashes)))
            removed += len(old_hashes)
    if removed:
        await db.commit()
    return removed


async def revoke_token_persistent(db: AsyncSession, token: str, *, require_valid: bool = True) -> bool:
    """
    Persist revocation of a verified JWT token in SQLite and update memory cache.
    When require_valid=True, invalid/unverifiable strings are rejected instead of
    being persisted (prevents unauthenticated DB-bloat DoS).
    """
    expires_at = None
    try:
        payload = decode_token(token)
        exp = payload.get("exp")
        if isinstance(exp, (int, float)):
            expires_at = datetime.fromtimestamp(exp, tz=timezone.utc)
    except Exception:
        if require_valid:
            return False

    token_hash = _hash_token(token)
    revoke_token(token)

    await prune_expired_revoked_tokens(db)
    existing = await db.execute(select(RevokedToken).where(RevokedToken.token_hash == token_hash))
    if not existing.scalar_one_or_none():
        db.add(RevokedToken(token_hash=token_hash, expires_at=expires_at))
        await db.commit()
    return True


async def is_token_revoked_persistent(db: AsyncSession, token: str) -> bool:
    """Check both memory cache and SQLite for token revocation."""
    token_hash = _hash_token(token)
    if token_hash in _revoked_tokens:
        return True
    result = await db.execute(select(RevokedToken.token_hash).where(RevokedToken.token_hash == token_hash))
    found = result.scalar_one_or_none() is not None
    if found:
        if len(_revoked_tokens) >= _MAX_MEMORY_REVOKED:
            _revoked_tokens.clear()
        _revoked_tokens.add(token_hash)
    return found

# ── Password hashing ──

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(plain: str) -> str:
    """Hash a plaintext password with bcrypt."""
    return pwd_context.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    """Verify a plaintext password against its bcrypt hash."""
    return pwd_context.verify(plain, hashed)


# ── JWT tokens ──

def create_access_token(
    data: dict,
    expires_delta: Optional[timedelta] = None,
) -> str:
    """Create a short-lived JWT access token with unique jti and issued-at claims."""
    settings = get_settings()
    to_encode = data.copy()
    now = datetime.now(timezone.utc)
    expire = now + (
        expires_delta or timedelta(minutes=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    to_encode.update({
        "iat": now,
        "nbf": now,
        "exp": expire,
        "jti": uuid.uuid4().hex,
        "iss": "eurekax",
        "type": "access",
    })
    return jwt.encode(to_encode, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def create_refresh_token(
    data: dict,
    expires_delta: Optional[timedelta] = None,
) -> str:
    """Create a long-lived JWT refresh token with unique jti and issued-at claims."""
    settings = get_settings()
    to_encode = data.copy()
    now = datetime.now(timezone.utc)
    expire = now + (
        expires_delta or timedelta(days=settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS)
    )
    to_encode.update({
        "iat": now,
        "nbf": now,
        "exp": expire,
        "jti": uuid.uuid4().hex,
        "iss": "eurekax",
        "type": "refresh",
    })
    return jwt.encode(to_encode, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_token(token: str) -> dict:
    """
    Decode and verify a JWT token using JWT_SECRET_KEY, falling back to
    JWT_SECRET_KEY_PREVIOUS (verification only) for zero-downtime secret rotation.
    Raises JWTError on failure.
    """
    settings = get_settings()
    candidates = [settings.JWT_SECRET_KEY]
    prev_raw = getattr(settings, "JWT_SECRET_KEY_PREVIOUS", "") or ""
    candidates.extend(k.strip() for k in prev_raw.split(",") if k.strip())

    last_err: Exception | None = None
    for secret in candidates:
        if not secret:
            continue
        try:
            return jwt.decode(token, secret, algorithms=[settings.JWT_ALGORITHM])
        except JWTError as exc:
            last_err = exc
    raise last_err or JWTError("Token verification failed")


# ── FastAPI Dependencies ──

bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    """
    Extract and validate the JWT from the Authorization header.
    Returns the authenticated User object, or raises 401.
    """
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        if await is_token_revoked_persistent(db, credentials.credentials):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token has been revoked",
                headers={"WWW-Authenticate": "Bearer"},
            )
        payload = decode_token(credentials.credentials)
        if payload.get("type") != "access":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token type — use an access token",
            )
        user_id: str = payload.get("sub")
        if user_id is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token — missing subject",
            )
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token is invalid or expired",
            headers={"WWW-Authenticate": "Bearer"},
        )

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or deactivated",
        )

    return user


async def get_optional_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> Optional[User]:
    """
    Like get_current_user but returns None instead of raising 401.
    Useful for endpoints that work both authenticated and anonymously.
    """
    if credentials is None:
        return None
    try:
        return await get_current_user(credentials, db)
    except HTTPException:
        return None


# ── Five-Role RBAC Hierarchy & Permission Matrix ──

ROLE_HIERARCHY: dict[str, int] = {
    "restricted": 0,
    "employee": 1,
    "manager": 2,
    "admin": 3,
    "super_admin": 4,
}

PERMISSION_MATRIX: dict[str, frozenset[str]] = {
    "restricted": frozenset({
        "chat:use",
        "documents:read_shared",
    }),
    "employee": frozenset({
        "chat:use",
        "documents:read_shared",
        "documents:write_own",
        "rag:query",
        "sql:read",
        "workspace:own",
        "agent:use",
    }),
    "manager": frozenset({
        "chat:use",
        "documents:read_shared",
        "documents:write_own",
        "documents:share_team",
        "rag:query",
        "sql:read",
        "workspace:own",
        "agent:use",
        "pipelines:manage",
        "reports:team",
    }),
    "admin": frozenset({
        "chat:use",
        "documents:read_shared",
        "documents:write_own",
        "documents:share_team",
        "documents:manage_all",
        "rag:query",
        "sql:read",
        "sql:write",
        "workspace:own",
        "workspace:manage_all",
        "agent:use",
        "pipelines:manage",
        "reports:team",
        "users:manage",
        "audit:read",
        "security:manage",
        "sources:manage",
    }),
    "super_admin": frozenset({
        "*",
    }),
}


def has_role_at_least(user_role: str, required_role: str) -> bool:
    """Return True iff `user_role` meets or exceeds `required_role` in ROLE_HIERARCHY."""
    return ROLE_HIERARCHY.get(user_role, -1) >= ROLE_HIERARCHY.get(required_role, 999)


def has_permission(user_role: str, permission: str) -> bool:
    """Check fine-grained permission against PERMISSION_MATRIX (fail closed on unknown role)."""
    perms = PERMISSION_MATRIX.get(user_role)
    if not perms:
        return False
    return "*" in perms or permission in perms


def require_role(min_role: str):
    """FastAPI dependency enforcing minimum hierarchical role rank."""
    if min_role not in ROLE_HIERARCHY:
        raise ValueError(f"Unknown required role '{min_role}'")

    def _dep(user: User = Depends(get_current_user)) -> User:
        if not has_role_at_least(user.role, min_role):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{min_role}' or higher required",
            )
        return user

    return _dep


def require_permission(permission: str):
    """FastAPI dependency enforcing a named permission from PERMISSION_MATRIX."""
    def _dep(user: User = Depends(get_current_user)) -> User:
        if not has_permission(user.role, permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Missing required permission: '{permission}'",
            )
        return user

    return _dep


def require_admin(user: User = Depends(get_current_user)) -> User:
    """Dependency ensuring the caller has admin or super_admin role."""
    if not has_role_at_least(user.role, "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required",
        )
    return user


def require_employee_or_above(user: User = Depends(get_current_user)) -> User:
    """Dependency allowing employee, manager, admin, or super_admin (excludes restricted)."""
    if not has_role_at_least(user.role, "employee"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Employee role or higher required",
        )
    return user
