import re
from pydantic import BaseModel, Field, ConfigDict, field_validator
from typing import Optional, Dict, Any, List
from datetime import datetime

RULE_NAMES = {"not_expired", "valid_eid_format", "valid_trn_format"}

def normalize_rule(rule: Dict[str, Any]) -> Dict[str, Any]:
    """Converts UI / legacy rule shapes into the {rule, field, enabled} shape the validator runs."""
    name = rule.get("rule") or rule.get("rule_type") or rule.get("ruleType") or ""
    field = rule.get("field") or rule.get("target_field") or rule.get("targetField") or ""
    if name == "format_match":
        if field in ("id_number", "emirates_id"):
            name = "valid_eid_format"
        elif field == "trn":
            name = "valid_trn_format"
    out = {"rule": name, "field": field, "enabled": bool(rule.get("enabled", True))}
    for key in ("name_en", "name_ar"):
        if rule.get(key):
            out[key] = rule[key]
    return out

class FieldSchema(BaseModel):
    key: str = Field(..., min_length=1, max_length=100)
    name_en: str
    name_ar: str
    data_type: str = "string"  # string, number, date, regex
    required: bool = True
    confidence_threshold: float = 0.85
    validation_regex: Optional[str] = None
    options: Optional[List[str]] = None

    @field_validator("validation_regex")
    @classmethod
    def _regex_compiles(cls, v):
        if not v:
            return None
        if len(v) > 300:
            raise ValueError("validation_regex is too long")
        try:
            re.compile(v)
        except re.error as e:
            raise ValueError(f"validation_regex is not a valid pattern: {e}")
        return v

class DocumentTypeSchema(BaseModel):
    version: str = "1.0"
    fields: List[FieldSchema] = Field(..., min_length=1)
    rules: Optional[List[Dict[str, Any]]] = None

    @field_validator("rules")
    @classmethod
    def _canonical_rules(cls, v):
        if not v:
            return []
        rules = [normalize_rule(r) for r in v]
        for rule in rules:
            if rule["rule"] not in RULE_NAMES:
                raise ValueError(f"Unknown rule '{rule['rule']}'. Supported: {', '.join(sorted(RULE_NAMES))}")
            if not rule["field"]:
                raise ValueError(f"Rule '{rule['rule']}' needs a target field")
        return rules

class StoredDocumentTypeSchema(BaseModel):
    """Read model: tolerant of rows saved before validation was tightened."""
    version: str = "1.0"
    fields: List[Dict[str, Any]] = Field(default_factory=list)
    rules: List[Dict[str, Any]] = Field(default_factory=list)

    @field_validator("rules", mode="before")
    @classmethod
    def _canonical_rules(cls, v):
        return [r for r in (normalize_rule(x) for x in (v or [])) if r["rule"] in RULE_NAMES and r["field"]]

class DocumentTypeBase(BaseModel):
    code: str = Field(..., min_length=2, max_length=64)
    name_en: str = Field(..., min_length=2, max_length=255)
    name_ar: str = Field(..., min_length=2, max_length=255)
    description: Optional[str] = None
    schema_definition: DocumentTypeSchema

class DocumentTypeCreate(DocumentTypeBase):
    pass

class DocumentTypeUpdate(BaseModel):
    name_en: Optional[str] = Field(None, min_length=2, max_length=255)
    name_ar: Optional[str] = Field(None, min_length=2, max_length=255)
    description: Optional[str] = None
    schema_definition: Optional[DocumentTypeSchema] = None
    is_active: Optional[bool] = None

class DocumentTypeResponse(DocumentTypeBase):
    schema_definition: StoredDocumentTypeSchema
    id: str
    tenant_id: str
    is_active: bool
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)

# Predefined standard schemas for UAE market
DEFAULT_EMIRATES_ID_SCHEMA = DocumentTypeSchema(
    version="1.0",
    fields=[
        FieldSchema(
            key="id_number",
            name_en="Identity Number",
            name_ar="رقم الهوية",
            data_type="regex",
            validation_regex=r"^784-[0-9]{4}-[0-9]{7}-[0-9]{1}$",
            required=True,
            confidence_threshold=0.90
        ),
        FieldSchema(
            key="full_name_ar",
            name_en="Name (Arabic)",
            name_ar="الاسم (بالعربية)",
            data_type="string",
            required=True,
            confidence_threshold=0.85
        ),
        FieldSchema(
            key="full_name_en",
            name_en="Name (English)",
            name_ar="الاسم (بالإنجليزية)",
            data_type="string",
            required=True,
            confidence_threshold=0.85
        ),
        FieldSchema(
            key="nationality_ar",
            name_en="Nationality (Arabic)",
            name_ar="الجنسية (بالعربية)",
            data_type="string",
            required=False,
            confidence_threshold=0.80
        ),
        FieldSchema(
            key="nationality_en",
            name_en="Nationality (English)",
            name_ar="الجنسية (بالإنجليزية)",
            data_type="string",
            required=False,
            confidence_threshold=0.80
        ),
        FieldSchema(
            key="expiry_date",
            name_en="Expiry Date",
            name_ar="تاريخ الانتهاء",
            data_type="date",
            required=True,
            confidence_threshold=0.90
        ),
        FieldSchema(
            key="date_of_birth",
            name_en="Date of Birth",
            name_ar="تاريخ الميلاد",
            data_type="date",
            required=True,
            confidence_threshold=0.85
        )
    ],
    rules=[
        {"rule": "not_expired", "field": "expiry_date"},
        {"rule": "valid_eid_format", "field": "id_number"}
    ]
)

DEFAULT_TRADE_LICENSE_SCHEMA = DocumentTypeSchema(
    version="1.0",
    fields=[
        FieldSchema(
            key="license_number",
            name_en="License Number",
            name_ar="رقم الرخصة",
            data_type="string",
            required=True,
            confidence_threshold=0.88
        ),
        FieldSchema(
            key="company_name_en",
            name_en="Company Name (English)",
            name_ar="الاسم التجاري (بالإنجليزية)",
            data_type="string",
            required=True,
            confidence_threshold=0.85
        ),
        FieldSchema(
            key="company_name_ar",
            name_en="Trade Name (Arabic)",
            name_ar="الاسم التجاري (بالعربية)",
            data_type="string",
            required=True,
            confidence_threshold=0.85
        ),
        FieldSchema(
            key="issuing_authority",
            name_en="Issuing Authority",
            name_ar="سلطة الترخيص",
            data_type="string",
            required=True,
            confidence_threshold=0.85
        ),
        FieldSchema(
            key="expiry_date",
            name_en="Expiry Date",
            name_ar="تاريخ انتهاء الرخصة",
            data_type="date",
            required=True,
            confidence_threshold=0.90
        )
    ],
    rules=[
        {"rule": "not_expired", "field": "expiry_date"}
    ]
)

DEFAULT_COMMERCIAL_INVOICE_SCHEMA = DocumentTypeSchema(
    version="1.0",
    fields=[
        FieldSchema(
            key="invoice_number",
            name_en="Invoice Number",
            name_ar="رقم الفاتورة",
            data_type="string",
            required=True,
            confidence_threshold=0.88
        ),
        FieldSchema(
            key="trn",
            name_en="Tax Registration Number (TRN)",
            name_ar="رقم التسجيل الضريبي",
            data_type="string",
            required=True,
            confidence_threshold=0.90
        ),
        FieldSchema(
            key="invoice_date",
            name_en="Invoice Date",
            name_ar="تاريخ الفاتورة",
            data_type="date",
            required=True,
            confidence_threshold=0.85
        ),
        FieldSchema(
            key="supplier_name",
            name_en="Supplier Name",
            name_ar="اسم المورد",
            data_type="string",
            required=True,
            confidence_threshold=0.85
        ),
        FieldSchema(
            key="total_amount",
            name_en="Total Amount",
            name_ar="المبلغ الإجمالي",
            data_type="number",
            required=True,
            confidence_threshold=0.85
        ),
        FieldSchema(
            key="vat_amount",
            name_en="VAT Amount",
            name_ar="ضريبة القيمة المضافة",
            data_type="number",
            required=False,
            confidence_threshold=0.80
        )
    ],
    rules=[
        {"rule": "valid_trn_format", "field": "trn"}
    ]
)

DEFAULT_DOCUMENT_TYPES = [
    {
        "code": "emirates_id",
        "name_en": "UAE Identity Card (Emirates ID)",
        "name_ar": "بطاقة الهوية الإماراتية",
        "description": "Federal Authority for Identity and Citizenship (ICP) National ID card",
        "schema": DEFAULT_EMIRATES_ID_SCHEMA,
    },
    {
        "code": "uae_trade_license",
        "name_en": "UAE Commercial Trade License",
        "name_ar": "رخصة تجارية في دولة الإمارات",
        "description": "Department of Economy and Tourism (DET / DED / Freezones) commercial license",
        "schema": DEFAULT_TRADE_LICENSE_SCHEMA,
    },
    {
        "code": "commercial_invoice",
        "name_en": "UAE Commercial Tax Invoice",
        "name_ar": "فاتورة ضريبية تجارية",
        "description": "Federal Tax Authority (FTA) compliant commercial invoice with TRN",
        "schema": DEFAULT_COMMERCIAL_INVOICE_SCHEMA,
    },
]
STANDARD_TYPE_CODES = {d["code"] for d in DEFAULT_DOCUMENT_TYPES}
