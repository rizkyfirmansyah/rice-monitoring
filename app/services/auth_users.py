"""Platform user accounts: password hashing and DB helpers."""
from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import PlatformUser

_PBKDF2_ROUNDS = 120_000
_HASH_PREFIX = "pbkdf2_sha256"


def new_user_id() -> str:
    return str(uuid.uuid4())


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        _PBKDF2_ROUNDS,
    ).hex()
    return f"{_HASH_PREFIX}${salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    raw = str(stored or "")
    if not raw:
        return False
    parts = raw.split("$", 2)
    if len(parts) == 3 and parts[0] == _HASH_PREFIX:
        _, salt, expected = parts
        digest = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt.encode("utf-8"),
            _PBKDF2_ROUNDS,
        ).hex()
        return secrets.compare_digest(digest, expected)
    # Legacy plaintext fallback (localStorage-era / early seeds)
    return secrets.compare_digest(password, raw)


def normalize_role(role: Optional[str]) -> str:
    return "analyst" if str(role or "").strip().lower() == "analyst" else "administrator"


def default_role_name(role: str) -> str:
    return "Analyst" if role == "analyst" else "Administrator"


def user_to_dict(user: PlatformUser) -> Dict[str, Any]:
    return {
        "id": user.id,
        "username": user.username,
        "role": normalize_role(user.role),
        "roleName": user.role_name or default_role_name(normalize_role(user.role)),
        "isSystem": bool(user.is_system),
        "updatedAt": (user.updated_at or user.created_at or datetime.utcnow()).isoformat() + "Z",
    }


def ensure_default_admin(db: Session) -> PlatformUser:
    """Seed admin/admin when the users table is empty."""
    existing = db.query(PlatformUser).order_by(PlatformUser.created_at.asc()).first()
    if existing:
        return existing

    admin = PlatformUser(
        id="default",
        username="admin",
        password_hash=hash_password("admin"),
        role="administrator",
        role_name="Administrator",
        is_system=1,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


def list_users(db: Session) -> List[PlatformUser]:
    ensure_default_admin(db)
    return db.query(PlatformUser).order_by(PlatformUser.username.asc()).all()


def get_user_by_id(db: Session, user_id: str) -> Optional[PlatformUser]:
    return db.query(PlatformUser).filter(PlatformUser.id == user_id).first()


def get_user_by_username(db: Session, username: str) -> Optional[PlatformUser]:
    key = str(username or "").strip()
    if not key:
        return None
    return (
        db.query(PlatformUser)
        .filter(func.lower(PlatformUser.username) == key.lower())
        .first()
    )


def username_taken(db: Session, username: str, exclude_id: Optional[str] = None) -> bool:
    key = str(username or "").strip()
    q = db.query(PlatformUser).filter(func.lower(PlatformUser.username) == key.lower())
    if exclude_id:
        q = q.filter(PlatformUser.id != exclude_id)
    return q.first() is not None
