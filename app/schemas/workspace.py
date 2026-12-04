import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr

from app.core.permissions import MembershipStatus, Role


class WorkspaceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    slug: str
    timezone: str
    plan: str
    created_at: datetime


class MemberInviteRequest(BaseModel):
    email: EmailStr
    role: Role


class MemberUpdateRequest(BaseModel):
    role: Role | None = None
    status: MembershipStatus | None = None


class MemberOut(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    name: str
    email: EmailStr
    role: Role
    status: MembershipStatus
    created_at: datetime
