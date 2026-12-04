import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.core.permissions import MembershipStatus, Role
from app.schemas.workspace import WorkspaceOut
from app.services.timezones import is_valid_timezone

Password = Field(min_length=10, max_length=128)


class RegisterRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: EmailStr
    password: str = Password
    workspace_name: str | None = Field(default=None, min_length=2, max_length=200)
    timezone: str = "UTC"

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        if not is_valid_timezone(v):
            raise ValueError("Unknown timezone identifier.")
        return v


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=10, max_length=512)


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=10, max_length=512)
    new_password: str = Password


class VerifyEmailRequest(BaseModel):
    token: str = Field(min_length=10, max_length=512)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    email: EmailStr
    is_active: bool
    email_verified: bool
    created_at: datetime


class MembershipOut(BaseModel):
    id: uuid.UUID
    role: Role
    status: MembershipStatus
    workspace: WorkspaceOut


class RegisterResponse(BaseModel):
    user: UserOut
    workspace: WorkspaceOut


class MeResponse(BaseModel):
    user: UserOut
    memberships: list[MembershipOut]
    active_membership: MembershipOut | None = None
