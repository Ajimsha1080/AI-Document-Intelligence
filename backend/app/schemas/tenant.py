from pydantic import BaseModel, Field, ConfigDict, field_validator
from typing import Optional
from datetime import datetime
from urllib.parse import urlparse

def validate_webhook_url(v: Optional[str]) -> Optional[str]:
    if not v or not v.strip():
        return v if v is None else ""
    v = v.strip()
    parsed = urlparse(v)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or len(v) > 500:
        raise ValueError("Webhook URL must be an https:// address without credentials (max 500 characters)")
    return v

class TenantBase(BaseModel):
    name: str = Field(..., min_length=2, max_length=255)
    slug: str = Field(..., min_length=2, max_length=100)
    tier: str = Field(default="standard")
    retention_days: int = Field(default=365, ge=1, le=3650)
    pii_masking_default: bool = True
    webhook_url: Optional[str] = None

    @field_validator("webhook_url")
    @classmethod
    def _check_webhook(cls, v):
        return validate_webhook_url(v)

class TenantCreate(TenantBase):
    pass

class TenantUpdate(BaseModel):
    """Settings a tenant admin may change. Tier and activation belong to the platform operator."""
    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(None, min_length=2, max_length=255)
    retention_days: Optional[int] = Field(None, ge=1, le=3650)
    pii_masking_default: Optional[bool] = None
    webhook_url: Optional[str] = None

    @field_validator("webhook_url")
    @classmethod
    def _check_webhook(cls, v):
        return validate_webhook_url(v)

class TenantResponse(TenantBase):
    # Stored values are returned as they are, even if older than current validation
    @field_validator("webhook_url")
    @classmethod
    def _check_webhook(cls, v):
        return v

    id: str
    is_active: bool
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)

class WebhookTestRequest(BaseModel):
    url: Optional[str] = None

    @field_validator("url")
    @classmethod
    def _check_url(cls, v):
        return validate_webhook_url(v)
