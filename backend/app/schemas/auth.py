from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field

from app.models.identity import RoleName


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)
    full_name: str = Field(min_length=2, max_length=200)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class UserOut(BaseModel):
    id: UUID
    email: EmailStr
    roles: list[str]
    is_active: bool
    created_at: datetime
    candidate_id: UUID | None = None
    csrf_token: str | None = None


class AuthResponse(BaseModel):
    user: UserOut
    csrf_token: str


class RoleAssignmentRequest(BaseModel):
    role: RoleName


class DemoLoginRequest(BaseModel):
    role: Literal["recruiter", "candidate"] = "recruiter"


class DemoConfigOut(BaseModel):
    demo_login_enabled: bool
    roles: list[str]
