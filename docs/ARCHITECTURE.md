# UAE Document Intelligence SaaS Platform
## Phase 1: System Architecture & Compliance Specification

---

### 1. Executive Summary & Regulatory Context

This platform is a multi-tenant Document Intelligence SaaS tailored for the United Arab Emirates (UAE) market, specifically serving Banking/KYC, Insurance, Logistics, and Corporate Services.

#### Compliance Non-Negotiables (UAE Data Sovereignty):
1. **Federal Decree-Law No. 45 of 2021 on Personal Data Protection (PDPL)**:
   - Personal data processing, storage, backups, and derived intelligence must remain in-country.
   - Cross-border transfers require an adequate level of protection or explicit statutory exception.
2. **Central Bank of the UAE (CBUAE) Consumer Protection & Outsourcing Regulations**:
   - Banking KYC data, Emirates IDs, and financial records must be isolated by tenant and held in UAE-based infrastructure (e.g., Azure UAE North / Central, AWS me-central-1 UAE, or on-premise private clouds).
3. **Cross-Border Leakage Prevention**:
   - Default setting: `STRICT_LOCAL_ONLY = true`.
   - Zero external cloud OCR/LLM API calls by default.
   - Fonts and assets are bundled in the frontend (no external CDNs).
   - Zero foreign SaaS telemetry/analytics (no external Datadog, Sentry, or Google Analytics sending document payloads).

---

### 2. High-Level System Architecture

```mermaid
flowchart TD
    subgraph ClientLayer ["Client & Ingestion Layer"]
        UI["Next.js Bilingual Web UI (LTR/RTL)\nEnglish / Arabic"]
        REST["FastAPI REST Clients / Webhooks"]
    end

    subgraph SecurityBoundary ["Security & Compliance Perimeter (UAE In-Country)"]
        INGRESS["Traefik / NGINX Reverse Proxy\n(TLS 1.3 Termination, WAF)"]
        
        subgraph AppLayer ["Application Services"]
            API["FastAPI Core Service\n- Multi-Tenant Middleware\n- RBAC Enforcement\n- PII Masking Engine\n- Audit Logger"]
            WORKER["Async Job Worker (Redis Queue)\n- Document Preprocessing (Deskew/Denoise)\n- Extraction & Layout Engine\n- Arabic OCR / RTL Normalizer\n- Validation Rules Engine"]
        end

        subgraph ModelLayer ["Swappable Model Engine Interface"]
            IFACE["ModelProvider Protocol / ABC"]
            LOCAL["Local In-Cluster Adapter\n(Tesseract)"]
            IN_REGION["UAE In-Region Cloud Adapter\n(not implemented)"]
        end

        subgraph StorageLayer ["Data & Storage Layer (Encrypted at Rest)"]
            POSTGRES[("PostgreSQL 16 + pgvector\n- Query-Level Tenant Isolation\n- Immutable Audit Logs\n- Configurable Document Schemas")]
            REDIS[("Redis 7 (In-Country)\n- Async Queue & Cache")]
            MINIO[("S3-Compatible Object Store (SeaweedFS/Local disk)\n- Encrypted Document Blobs & Pages")]
        end
    end

    UI --> INGRESS
    REST --> INGRESS
    INGRESS --> API
    API --> POSTGRES
    API --> MINIO
    API --> REDIS
    REDIS --> WORKER
    WORKER --> IFACE
    IFACE --> LOCAL
    IFACE --> IN_REGION
    WORKER --> POSTGRES
    WORKER --> MINIO
```

---

### 3. Cross-Border Risk Assessment & Mitigation Matrix

| Potential Risk Vector | Risk Level | Compliance Threat | Architectural Mitigation |
| :--- | :--- | :--- | :--- |
| **Model Provider Calls** (OpenAI, Gemini US, Anthropic) | **CRITICAL** | Data transmitted outside UAE borders in violation of PDPL. | `ModelProvider` abstraction with strict policy guard: only local open models or UAE in-region private endpoints allowed. Hard-blocked via environment validation. |
| **Telemetry / Log Shipping** (Sentry, Datadog cloud) | **HIGH** | Error stack traces may leak Emirates ID, names, addresses abroad. | Self-hosted OpenTelemetry and local audit log table. Document contents never logged in raw application logs. |
| **Frontend CDN Assets** (Google Fonts, unpkg) | **MEDIUM** | Browser requests leak client IP addresses and user metadata abroad. | All fonts (Inter, Noto Sans Arabic) and assets are bundled in the frontend container. |
| **Third-Party Email / SMS APIs** (SendGrid, Twilio) | **HIGH** | Notification payloads contain customer names and document references. | Local UAE SMTP gateway or sovereign SMS aggregator. |

---

### 4. Multi-Tenant Isolation Model

1. **Logical Separation with Query-Layer Enforcement**:
   - Every single persistent table contains `tenant_id: UUID`.
   - `get_current_actor()` takes the tenant from the authenticated user or API key.
   - Every query filters on that tenant explicitly.
2. **PostgreSQL Row-Level Security**:
   - After authentication each transaction switches to the `docintel_app` role and sets `app.tenant_id`; policies on document tables hide other tenants' rows. System jobs (sweeper, retention) run as the owner.
3. **Storage Isolation**:
   - Object storage paths are strictly prefixed: `/{tenant_id}/{document_id}/original{ext}`.

---

### 5. Role-Based Access Control (RBAC) Matrix

| Permission / Action | Admin | Reviewer | Viewer | API Client |
| :--- | :---: | :---: | :---: | :---: |
| **Manage Tenant & Settings** | :white_check_mark: | :x: | :x: | :x: |
| **Manage Users & Roles** | :white_check_mark: | :x: | :x: | :x: |
| **Manage Document Schemas** | :white_check_mark: | :x: | :x: | :x: |
| **Upload Documents** | :white_check_mark: | :white_check_mark: | :x: | :white_check_mark: |
| **View Documents & Previews** | :white_check_mark: | :white_check_mark: | :white_check_mark: | :white_check_mark: |
| **Correct & Approve Fields** | :white_check_mark: | :white_check_mark: | :x: | :x: |
| **Export Structured Data (CSV/JSON)** | :white_check_mark: | :white_check_mark: | :white_check_mark: | :white_check_mark: |
| **View Audit Logs** | :white_check_mark: | :x: | :x: | :x: |
| **Configure Retention & Hard Delete**| :white_check_mark: | :x: | :x: | :x: |

---

### 6. Immutable Audit Log Architecture

- Views, downloads, questions, writes, exports, corrections and deletions trigger an audit event.
- Append-only: the ORM and database triggers reject updates and deletes.
- Stored in `audit_logs` table.
- Contains:
  - `tenant_id`: Tenant context
  - `actor_id`: User UUID or API key identifier
  - `actor_role`: Role at execution time
  - `action`: `DOCUMENT_VIEW`, `DOCUMENT_UPLOAD`, `FIELD_CORRECT`, `DOCUMENT_APPROVE`, `DOCUMENT_EXPORT`, `DOCUMENT_DELETE`, `TENANT_CONFIG_CHANGE`
  - `entity_type`: e.g., `document`, `extracted_field`, `tenant`
  - `entity_id`: Target entity UUID
  - `ip_address`: Client remote IP
  - `user_agent`: Client user agent
  - `payload_diff`: JSON representation of previous vs updated state (with PII masking applied where appropriate)
  - `created_at`: UTC timestamp (immutable, no update allowed)

---

### 7. Swappable Model Layer Specification

```python
class ModelProvider(Protocol):
    """Abstract interface for UAE-compliant Document Intelligence model backends."""
    async def extract_layout(self, image_bytes: bytes) -> LayoutResult: ...
    async def classify_document(self, text_or_image: bytes) -> ClassificationResult: ...
    async def extract_fields(self, image_bytes: bytes, schema: dict) -> ExtractionResult: ...
```

Implemented: `LocalOCRAdapter` (Tesseract, in process). The interface allows an in-region cloud adapter; none exists yet.
