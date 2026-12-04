import jwt
import pytest

from app.core.config import PLACEHOLDER_SECRET, Settings
from app.core.exceptions import AppError
from app.core.permissions import Permission, Role, has_permission
from app.core.rate_limit import SlidingWindowLimiter
from app.core.security import create_access_token, decode_access_token, hash_password, verify_password
from app.schemas.common import decode_cursor


def test_role_matrix():
    assert has_permission(Role.OWNER, Permission.BILLING_MANAGE)
    assert not has_permission(Role.ADMIN, Permission.BILLING_MANAGE)
    assert has_permission(Role.ADMIN, Permission.MEMBERS_MANAGE)
    assert has_permission(Role.EDITOR, Permission.CONTENT_WRITE)
    assert not has_permission(Role.EDITOR, Permission.MEMBERS_MANAGE)
    assert not has_permission(Role.EDITOR, Permission.CONTENT_APPROVE)
    assert has_permission(Role.VIEWER, Permission.WORKSPACE_READ)
    assert not has_permission(Role.VIEWER, Permission.CONTENT_WRITE)


def test_password_hash_is_argon2id():
    h = hash_password("a-long-password")
    assert h.startswith("$argon2id$")
    assert verify_password("a-long-password", h)
    assert not verify_password("wrong", h)
    assert not verify_password("anything", None)


def test_access_token_roundtrip_and_tamper():
    import uuid

    uid = uuid.uuid4()
    tok = create_access_token(uid)
    assert decode_access_token(tok) == uid
    with pytest.raises(AppError):
        decode_access_token(tok[:-2] + "xx")
    forged = jwt.encode({"sub": str(uid), "iss": "growthos-api", "type": "access", "exp": 9999999999}, "other", "HS256")
    with pytest.raises(AppError):
        decode_access_token(forged)


def test_limiter_blocks_after_limit():
    lim = SlidingWindowLimiter()
    assert all(lim.hit("k", 3, 60) is None for _ in range(3))
    assert lim.hit("k", 3, 60) is not None
    assert lim.hit("other", 3, 60) is None


def test_bad_cursor():
    with pytest.raises(AppError):
        decode_cursor("not-a-cursor")


def test_production_rejects_placeholder_secret():
    with pytest.raises(ValueError):
        Settings(app_env="production", secret_key=PLACEHOLDER_SECRET)
    with pytest.raises(ValueError):
        Settings(app_env="production", secret_key="x" * 40)
    with pytest.raises(ValueError):
        Settings(app_env="production", secret_key="x" * 40, token_encryption_key="k", enabled_providers="mock")
    Settings(app_env="production", secret_key="x" * 40, token_encryption_key="k")
