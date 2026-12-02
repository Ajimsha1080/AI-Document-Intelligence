from typing import Annotated, List, Optional, Union
from urllib.parse import urlparse
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from pydantic import field_validator, model_validator
import os
import json
import secrets
import logging

_project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
_default_model_dir = os.path.join(_project_root, "backend", "data", "fastembed")
_canonical_db_path = os.path.join(_project_root, "docsmvp.db").replace("\\", "/")

logger = logging.getLogger("uae_compliance")

DEFAULT_SECRET_KEY = "CHANGE_THIS_IN_PRODUCTION_generate_with_openssl_rand_hex_32"
# Published in earlier revisions of this repository. Kept only so it can be refused or rotated.
LEAKED_ADMIN_PASSWORD = "AdminSecurePass2026!"
PLACEHOLDER_MARKERS = ("change_this", "your_", "_here", "example", "placeholder")
DEFAULT_S3_ACCESS_KEY = "docsmvp_dev"
DEFAULT_S3_SECRET_KEY = "docsmvp_dev_secret"

class Settings(BaseSettings):
    PROJECT_NAME: str = "UAE Document Intelligence Platform"
    API_V1_STR: str = "/api/v1"
    ENVIRONMENT: str = "development"
    SEED_DEFAULTS: bool = False

    # Passwordless demo workspace. Refused in production.
    DEMO_MODE: bool = True
    
    # Security
    SECRET_KEY: str = DEFAULT_SECRET_KEY
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 480
    PLATFORM_ADMIN_API_KEY: Optional[str] = None
    WEBHOOK_SIGNING_SECRET: Optional[str] = None
    
    # CORS Configuration - Explicit origin list, strictly no wildcard '*' with credentials
    # Accepts a comma-separated string or a JSON list from the environment
    ALLOWED_ORIGINS: Annotated[List[str], NoDecode] = [
        "http://localhost:3000",
        "http://localhost:3005",
        "http://localhost:3010",
        "http://localhost:3006",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:3005",
        "http://127.0.0.1:3010",
        "http://127.0.0.1:3006",
        "http://0.0.0.0:3000",
        "http://0.0.0.0:3005",
        "http://0.0.0.0:3010",
        "http://0.0.0.0:3006",
    ]
    
    # Login Rate Limiting & Account Lockout
    LOGIN_MAX_FAILED_ATTEMPTS: int = 5          # per IP + email
    LOGIN_MAX_FAILED_PER_EMAIL: int = 25        # per email, all IPs
    LOGIN_MAX_FAILED_PER_IP: int = 30           # per IP, all emails
    LOGIN_LOCKOUT_MINUTES: int = 15

    # UAE Compliance & Data Sovereignty
    STRICT_LOCAL_ONLY: bool = True
    ENFORCE_IN_COUNTRY_STORAGE: bool = True
    ALLOWED_DATA_REGIONS: List[str] = ["uae-north", "uae-central", "local-cluster"]
    CURRENT_REGION: str = "uae-north"
    
    # Storage & Upload Limits
    MAX_UPLOAD_SIZE_MB: int = 25
    MAX_UNCOMPRESSED_OFFICE_MB: int = 100
    MAX_PDF_PAGES: int = 500
    MAX_OCR_PAGES: int = 30
    MAX_IMAGE_PIXELS: int = 60_000_000
    MAX_RENDER_DIMENSION: int = 3000
    LOCAL_STORAGE_DIR: str = "./data/sovereign_storage"
    
    # Database
    DATABASE_URL: str = f"sqlite+aiosqlite:///{_canonical_db_path}"
    
    # Redis
    REDIS_URL: str = "redis://localhost:6379/0"
    
    # Object Storage - Set via env or None for local sovereign storage
    S3_ENDPOINT_URL: Optional[str] = os.getenv("S3_ENDPOINT_URL", None)
    S3_ACCESS_KEY: str = DEFAULT_S3_ACCESS_KEY
    S3_SECRET_KEY: str = DEFAULT_S3_SECRET_KEY
    S3_BUCKET_NAME: str = "uae-documents"
    S3_REGION: str = "uae-central"
    # "AES256" or "aws:kms". Leave empty for a server without a KMS, which rejects the header.
    S3_SERVER_SIDE_ENCRYPTION: Optional[str] = None

    # Webhooks: off unless enabled AND the target host is allowlisted
    WEBHOOK_DISPATCH_ENABLED: bool = False
    WEBHOOK_ALLOWED_HOSTS: str = ""

    # Local RAG models
    DOCS_EMBEDDING_MODEL: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    FASTEMBED_CACHE_DIR: Optional[str] = None
    OLLAMA_HOST: str = "http://localhost:11434"
    OLLAMA_ALLOWED_HOSTS: str = ""
    DOCS_LLM_MODEL: str = "qwen2.5:3b"
    OLLAMA_TIMEOUT_SECONDS: float = 60.0
    # Answers from an OpenAI-compatible API (Groq, a UAE GPU server running vLLM, ...) instead of Ollama.
    # A host outside this machine is used only when listed in LLM_ALLOWED_HOSTS: document excerpts are sent to it.
    LLM_PROVIDER: str = "ollama"  # "ollama" or "openai_compatible"
    LLM_BASE_URL: str = ""  # e.g. https://api.groq.com/openai/v1
    LLM_API_KEY: Optional[str] = None
    GROQ_API_KEY: Optional[str] = None  # used when LLM_API_KEY is empty
    LLM_MODEL: str = ""  # e.g. openai/gpt-oss-120b
    LLM_ALLOWED_HOSTS: str = ""  # e.g. api.groq.com
    LLM_TIMEOUT_SECONDS: float = 30.0
    LLM_REASONING_EFFORT: str = "low"  # for reasoning models (gpt-oss); empty to omit
    # Second model on the same service, used when the first is busy or rate-limited (e.g. openai/gpt-oss-20b)
    LLM_FALLBACK_MODEL: str = ""
    # Words of document text a summary/total/comparison question may send. 2500 (about 3,500 tokens) leaves room
    # for two such questions a minute on an 8,000 tokens-per-minute plan (Groq free tier); raise it on a larger plan.
    LLM_CONTEXT_WORDS: int = 2500
    
    # Model Provider ("local" | "uae_in_region" | "mock")
    MODEL_PROVIDER_BACKEND: str = "local"
    IN_REGION_API_ENDPOINT: Optional[str] = None

    # Default Seed Tenant & Admin for Local & Staging Environment
    DEFAULT_TENANT_ID: str = "00000000-0000-0000-0000-000000000001"
    DEFAULT_TENANT_NAME: str = "Demo Bank (Sample)"
    DEFAULT_ADMIN_EMAIL: str = "admin@demo-bank.example"
    # None = a random password nobody knows; use demo mode to sign in
    DEFAULT_ADMIN_PASSWORD: Optional[str] = None
    
    model_config = SettingsConfigDict(
        # backend/.env wherever the server is started from; a .env in the working folder overrides it
        env_file=(os.path.join(_project_root, "backend", ".env"), ".env"),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="allow"
    )

    @field_validator("ALLOWED_ORIGINS", mode="before")
    @classmethod
    def parse_allowed_origins(cls, v: Union[str, List[str]]) -> List[str]:
        if isinstance(v, str):
            text = v.strip()
            parsed = json.loads(text) if text.startswith("[") else text.split(",")
            origins = [str(origin).strip() for origin in parsed if str(origin).strip()]
        else:
            origins = v
        # Ensure no wildcard '*' is permitted when credentials are used
        sanitized = [o for o in origins if o != "*"]
        if "*" in origins:
            logger.warning("CORS security: Wildcard '*' removed from ALLOWED_ORIGINS because credentials are enabled.")
        return sanitized if sanitized else ["http://localhost:3000", "http://localhost:3005"]

    @field_validator(
        "S3_SERVER_SIDE_ENCRYPTION", "FASTEMBED_CACHE_DIR", "PLATFORM_ADMIN_API_KEY",
        "WEBHOOK_SIGNING_SECRET", "DEFAULT_ADMIN_PASSWORD", "S3_ENDPOINT_URL", mode="before",
    )
    @classmethod
    def blank_is_unset(cls, v):
        return None if isinstance(v, str) and not v.strip() else v

    @field_validator("IN_REGION_API_ENDPOINT")
    @classmethod
    def validate_in_region_endpoint(cls, v: Optional[str], info) -> Optional[str]:
        if not v:
            return v
        host = (urlparse(v).hostname or "").lower()
        allowed_suffixes = (
            "uaenorth.api.cognitive.azure.com",
            "uaecentral.api.cognitive.azure.com",
            "me-central-1.amazonaws.com",
        )
        is_local = host in {"localhost", "127.0.0.1", "::1"}
        if not is_local and not any(host == x or host.endswith("." + x) for x in allowed_suffixes):
            raise ValueError(f"UAE compliance violation: endpoint host '{host}' is not an approved in-country host.")
        return v

    @model_validator(mode="after")
    def use_downloaded_models(self) -> "Settings":
        # Filled by scripts/download_models.py when running without Docker
        if not self.FASTEMBED_CACHE_DIR and "FASTEMBED_CACHE_DIR" not in os.environ and os.path.isdir(_default_model_dir):
            self.FASTEMBED_CACHE_DIR = _default_model_dir
        return self

    @model_validator(mode="after")
    def validate_production_environment(self) -> "Settings":
        """
        Enforces strict refusal to start in production environment if any secrets,
        admin passwords, S3 credentials, or DB passwords remain set to defaults.
        """
        if self.ENVIRONMENT.lower() == "production":
            violations = []
            if (
                self.SECRET_KEY == DEFAULT_SECRET_KEY
                or "CHANGE_THIS" in self.SECRET_KEY
                or "demo_dev_secret_key" in self.SECRET_KEY
                or "demo" in self.SECRET_KEY.lower()
                or "dev_secret" in self.SECRET_KEY.lower()
                or len(self.SECRET_KEY) < 32
            ):
                violations.append("SECRET_KEY is using a demo, development, or insecure key (min 32 chars required)")
            if not self.PLATFORM_ADMIN_API_KEY or len(self.PLATFORM_ADMIN_API_KEY.strip()) < 16:
                violations.append("PLATFORM_ADMIN_API_KEY must be configured in production (min 16 chars)")
            elif any(m in self.PLATFORM_ADMIN_API_KEY.lower() for m in PLACEHOLDER_MARKERS):
                violations.append("PLATFORM_ADMIN_API_KEY is still the example placeholder")
            if self.DEMO_MODE:
                violations.append("DEMO_MODE must be false in production (it grants passwordless access)")
            if self.DEFAULT_ADMIN_PASSWORD == LEAKED_ADMIN_PASSWORD:
                violations.append("DEFAULT_ADMIN_PASSWORD is a publicly known password")
            if self.S3_ACCESS_KEY in (DEFAULT_S3_ACCESS_KEY, "minioadmin") or self.S3_SECRET_KEY in (DEFAULT_S3_SECRET_KEY, "minioadmin"):
                violations.append("S3_ACCESS_KEY / S3_SECRET_KEY are using default credentials")
            if "sqlite" in self.DATABASE_URL.lower():
                violations.append("DATABASE_URL is using SQLite instead of production PostgreSQL with pgvector")
            elif "postgres:postgres" in self.DATABASE_URL.lower():
                violations.append("DATABASE_URL is using default 'postgres:postgres' credentials")
            if self.MODEL_PROVIDER_BACKEND.lower() == "mock":
                violations.append("MODEL_PROVIDER_BACKEND is set to 'mock' which is forbidden in production")
                
            if violations:
                msg = (
                    "FATAL SECURITY VIOLATION: Refusing to start in PRODUCTION environment with default credentials:\n"
                    + "\n".join(f" - {v}" for v in violations)
                    + "\nYou must supply production sovereign secrets via environment variables."
                )
                logger.critical(msg)
                raise RuntimeError(msg)
        elif not self.SECRET_KEY or self.SECRET_KEY == DEFAULT_SECRET_KEY:
            # Never sign with an empty or published key. Sessions reset on restart; the demo UI reconnects.
            self.SECRET_KEY = secrets.token_hex(32)
            logger.warning("SECRET_KEY not set: using a random key for this process.")
        return self

settings = Settings()
