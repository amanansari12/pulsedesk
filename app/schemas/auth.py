"""
Pydantic schemas for authentication operations.

These schemas validate login, refresh-token and logout requests,
and define the token information returned by the authentication API.
"""

from pydantic import BaseModel, EmailStr, Field


class LoginRequest(BaseModel):
    """Schema for authenticating a user."""

    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class TokenResponse(BaseModel):
    """Schema for returning access and refresh tokens."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class RefreshRequest(BaseModel):
    """Schema for requesting access-token and refresh-token rotation."""

    refresh_token: str = Field(min_length=1)


class LogoutRequest(BaseModel):
    """Schema for requesting refresh-token family revocation."""

    refresh_token: str = Field(min_length=1)
