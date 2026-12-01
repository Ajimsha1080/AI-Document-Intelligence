import re
from typing import List, Dict, Any, Optional
from datetime import datetime, date
from app.schemas.document_type import normalize_rule
from app.services.model_engine.base import ExtractedFieldData
from app.pipeline.emirates_id_parser import validate_emirates_id_number, parse_date_string, normalize_arabic_digits
from app.core.security import mask_pii_value
from app.services.cross_script import names_agree

BASELINE_RULES = {
    "emirates_id": [
        {"rule": "valid_eid_format", "field": "id_number"},
        {"rule": "not_expired", "field": "expiry_date"},
    ],
    "uae_trade_license": [{"rule": "not_expired", "field": "expiry_date"}],
    "commercial_invoice": [{"rule": "valid_trn_format", "field": "trn"}],
}

def _cross_checks(code: str, fields: Dict[str, ExtractedFieldData]) -> List[Dict[str, Any]]:
    """
    Compares values that must agree with each other. OCR can be confident and wrong, so a disagreement
    sends the document to a reviewer instead of approving it.
    """
    def value(*keys: str) -> Optional[str]:
        return next((fields[k].value for k in keys if k in fields and fields[k].value), None)

    out: List[Dict[str, Any]] = []

    def add(rule: str, field: str, passed: bool, good: str, bad: str) -> None:
        out.append({
            "rule_name": rule, "field_name": field, "passed": passed,
            "severity": "info" if passed else "warning", "message": good if passed else bad,
        })

    if code == "emirates_id":
        latin, arabic = value("full_name_en", "name_en"), value("full_name_ar", "name_ar")
        if latin and arabic:
            add("NAMES_AGREE", "full_name_ar", names_agree(latin, arabic),
                "The Arabic and English names agree.",
                "The Arabic and English names may differ. Please compare them with the card.")
        number, born = value("id_number"), value("date_of_birth")
        digits = re.sub(r"\D", "", normalize_arabic_digits(number or ""))
        parsed = parse_date_string(born) if born else None
        if len(digits) == 15 and parsed:
            add("ID_BIRTH_YEAR_AGREE", "id_number", digits[3:7] == parsed[:4],
                "The ID number and the date of birth agree.",
                "The year in the ID number differs from the date of birth.")
    elif code == "commercial_invoice":
        try:
            total, vat = float(value("total_amount") or ""), float(value("vat_amount") or "")
        except ValueError:
            return out
        # 5% of the net amount, whether the printed total includes VAT or not; zero-rated invoices carry none
        expected = (total * 0.05, total * 5 / 105)
        add("VAT_AMOUNT_AGREES", "vat_amount", vat == 0 or any(abs(vat - e) <= max(0.05, e * 0.01) for e in expected),
            "The VAT amount fits the total.", "The VAT amount does not fit the total at 5%.")
    return out


def run_validation_rules(
    document_type_code: str,
    fields: List[ExtractedFieldData],
    schema_definition: Optional[Dict[str, Any]] = None
) -> List[Dict[str, Any]]:
    """
    Executes validation rules per document type and schema definition:
    - Enforces mandatory fields
    - Unparseable date = failed error
    - Runs schema rules (not_expired on any type, valid_eid_format, valid_trn_format = 15 digits starting 100)
    - Validates regex patterns and checks confidence_threshold
    """
    results: List[Dict[str, Any]] = []
    field_map: Dict[str, ExtractedFieldData] = {f.field_name: f for f in fields}

    # 1. Resolve schema fields and rules
    schema_fields = []
    schema_rules = []
    if schema_definition:
        schema_fields = schema_definition.get("fields", [])
        # Rules saved by older UIs used other key names
        schema_rules = [normalize_rule(x) for x in (schema_definition.get("rules") or [])]
        schema_rules = [x for x in schema_rules if x["enabled"]]

    # Default fallback for emirates_id if schema_definition is empty
    if not schema_fields and document_type_code == "emirates_id":
        schema_fields = [
            {"key": "id_number", "required": True, "confidence_threshold": 0.90, "validation_regex": r"^784-[0-9]{4}-[0-9]{7}-[0-9]{1}$"},
            {"key": "full_name_ar", "required": True, "confidence_threshold": 0.85},
            {"key": "full_name_en", "required": True, "confidence_threshold": 0.85},
            {"key": "expiry_date", "data_type": "date", "required": True, "confidence_threshold": 0.90},
            {"key": "date_of_birth", "data_type": "date", "required": True, "confidence_threshold": 0.85},
        ]
        if not schema_rules:
            schema_rules = [
                {"rule": "not_expired", "field": "expiry_date"},
                {"rule": "valid_eid_format", "field": "id_number"}
            ]

    # 2. Required Fields Check, Validation Regex, and Confidence Threshold
    for sf in schema_fields:
        f_key = sf.get("key") or sf.get("name")
        if not f_key:
            continue
        is_required = sf.get("required", False)
        data_type = sf.get("data_type", "string")
        conf_threshold = sf.get("confidence_threshold", 0.85)
        val_regex = sf.get("validation_regex")

        f = field_map.get(f_key)
        # Check alias (e.g. name_en vs full_name_en)
        if not f and f_key == "full_name_en":
            f = field_map.get("name_en")
        elif not f and f_key == "full_name_ar":
            f = field_map.get("name_ar")

        # 2a. Required check
        if is_required:
            if not f or not f.value:
                results.append({
                    "rule_name": f"REQUIRED_FIELD_{f_key.upper()}",
                    "field_name": f_key,
                    "passed": False,
                    "severity": "error",
                    "message": f"Mandatory field '{f_key}' was not detected in document."
                })
            else:
                results.append({
                    "rule_name": f"REQUIRED_FIELD_{f_key.upper()}",
                    "field_name": f_key,
                    "passed": True,
                    "severity": "info",
                    "message": f"Mandatory field '{f_key}' is present."
                })

        # 2b. Date format check (Unparseable date = failed error)
        if f and f.value and data_type == "date":
            parsed_dt = parse_date_string(f.value)
            if not parsed_dt:
                results.append({
                    "rule_name": f"DATE_FORMAT_{f_key.upper()}",
                    "field_name": f_key,
                    "passed": False,
                    "severity": "error",
                    "message": f"The value of '{f_key}' could not be parsed into a valid date."
                })
            else:
                results.append({
                    "rule_name": f"DATE_FORMAT_{f_key.upper()}",
                    "field_name": f_key,
                    "passed": True,
                    "severity": "info",
                    "message": "Date format verified."
                })

        # 2c. Validation Regex
        if f and f.value and val_regex:
            cleaned_val = normalize_arabic_digits(f.value).strip()
            try:
                regex_ok = re.search(val_regex, cleaned_val) is not None
            except re.error:
                regex_ok = False
            if not regex_ok:
                results.append({
                    "rule_name": f"REGEX_{f_key.upper()}",
                    "field_name": f_key,
                    "passed": False,
                    "severity": "error",
                    "message": f"Field '{f_key}' does not match the required format."
                })
            else:
                results.append({
                    "rule_name": f"REGEX_{f_key.upper()}",
                    "field_name": f_key,
                    "passed": True,
                    "severity": "info",
                    "message": f"Field '{f_key}' format matches required regex."
                })

        # 2d. Confidence threshold check
        if f and f.value is not None:
            if f.confidence < conf_threshold:
                results.append({
                    "rule_name": f"CONFIDENCE_THRESHOLD_{f_key.upper()}",
                    "field_name": f_key,
                    "passed": False,
                    "severity": "warning",
                    "message": f"Field '{f_key}' confidence ({f.confidence:.2f}) is below threshold ({conf_threshold:.2f})."
                })
            else:
                results.append({
                    "rule_name": f"CONFIDENCE_THRESHOLD_{f_key.upper()}",
                    "field_name": f_key,
                    "passed": True,
                    "severity": "info",
                    "message": f"Field '{f_key}' meets confidence threshold."
                })

    # 3. Explicit Schema Rules & Document Type Specific Rules
    # Gather all rules to execute
    rules_to_run = list(schema_rules)

    # Baseline rules of the standard types always run, whatever the stored schema says
    for base in BASELINE_RULES.get(document_type_code, []):
        if base not in [{"rule": r.get("rule"), "field": r.get("field")} for r in rules_to_run]:
            rules_to_run.append(dict(base))

    if document_type_code == "emirates_id":
        # Date of birth plausibility
        dob_f = field_map.get("date_of_birth")
        if dob_f and dob_f.value:
            parsed_dob = parse_date_string(dob_f.value)
            if parsed_dob:
                try:
                    dob_dt = datetime.strptime(parsed_dob, "%Y-%m-%d").date()
                    if dob_dt >= date.today():
                        results.append({
                            "rule_name": "DATE_OF_BIRTH_PLAUSIBILITY",
                            "field_name": "date_of_birth",
                            "passed": False,
                            "severity": "error",
                            "message": "Date of birth cannot be in the future."
                        })
                    else:
                        results.append({
                            "rule_name": "DATE_OF_BIRTH_PLAUSIBILITY",
                            "field_name": "date_of_birth",
                            "passed": True,
                            "severity": "info",
                            "message": "Date of birth is valid."
                        })
                except Exception:
                    pass

    results.extend(_cross_checks(document_type_code, field_map))

    for rule_spec in rules_to_run:
        rule_type = rule_spec.get("rule")
        target_field = rule_spec.get("field", "")
        f_entry = field_map.get(target_field)

        # Rule: not_expired (Any document type)
        if rule_type == "not_expired":
            if not f_entry or not f_entry.value:
                results.append({
                    "rule_name": f"NOT_EXPIRED_{target_field.upper()}",
                    "field_name": target_field,
                    "passed": False,
                    "severity": "error",
                    "message": f"Expiry date field '{target_field}' is missing or empty."
                })
            else:
                parsed_exp = parse_date_string(f_entry.value)
                if not parsed_exp:
                    results.append({
                        "rule_name": f"NOT_EXPIRED_{target_field.upper()}",
                        "field_name": target_field,
                        "passed": False,
                        "severity": "error",
                        "message": "Expiry date could not be parsed into a valid date."
                    })
                else:
                    try:
                        exp_dt = datetime.strptime(parsed_exp, "%Y-%m-%d").date()
                        today = date.today()
                        if exp_dt < today:
                            results.append({
                                "rule_name": f"NOT_EXPIRED_{target_field.upper()}",
                                "field_name": target_field,
                                "passed": False,
                                "severity": "error",
                                "message": f"Document expired on {parsed_exp}. Current date is {today.isoformat()}."
                            })
                        else:
                            results.append({
                                "rule_name": f"NOT_EXPIRED_{target_field.upper()}",
                                "field_name": target_field,
                                "passed": True,
                                "severity": "info",
                                "message": f"Document expiry date {parsed_exp} is currently valid."
                            })
                    except Exception as e:
                        results.append({
                            "rule_name": f"NOT_EXPIRED_{target_field.upper()}",
                            "field_name": target_field,
                            "passed": False,
                            "severity": "error",
                            "message": f"Failed comparing expiry date: {e}"
                        })

        # Rule: valid_eid_format (784-YYYY-NNNNNNN-C with Luhn checksum)
        elif rule_type == "valid_eid_format":
            if not f_entry or not f_entry.value:
                results.append({
                    "rule_name": "EMIRATES_ID_FORMAT_AND_CHECKSUM",
                    "field_name": target_field,
                    "passed": False,
                    "severity": "error",
                    "message": "Emirates ID number is missing or not detected."
                })
            else:
                valid, formatted_id, _ = validate_emirates_id_number(f_entry.value)
                masked_id = mask_pii_value("emirates_id", str(f_entry.value))
                if not valid:
                    results.append({
                        "rule_name": "EMIRATES_ID_FORMAT_AND_CHECKSUM",
                        "field_name": target_field,
                        "passed": False,
                        "severity": "error",
                        "message": (
                            f"Emirates ID '{masked_id}' failed format or check-digit validation."
                        )
                    })
                else:
                    masked_formatted = mask_pii_value("emirates_id", formatted_id)
                    results.append({
                        "rule_name": "EMIRATES_ID_FORMAT_AND_CHECKSUM",
                        "field_name": target_field,
                        "passed": True,
                        "severity": "info",
                        "message": f"Emirates ID check digit verified successfully ({masked_formatted})."
                    })

        # Rule: valid_trn_format (15 digits starting with 100)
        elif rule_type == "valid_trn_format":
            if not f_entry or not f_entry.value:
                results.append({
                    "rule_name": "VALID_TRN_FORMAT",
                    "field_name": target_field,
                    "passed": False,
                    "severity": "error",
                    "message": "TRN is missing or not detected."
                })
            else:
                digits_only = re.sub(r"\D", "", normalize_arabic_digits(f_entry.value))
                masked_trn = mask_pii_value("trn", digits_only)
                if len(digits_only) == 15 and digits_only.startswith("100"):
                    results.append({
                        "rule_name": "VALID_TRN_FORMAT",
                        "field_name": target_field,
                        "passed": True,
                        "severity": "info",
                        "message": f"TRN '{masked_trn}' verified (15 digits starting with 100)."
                    })
                else:
                    raw_masked_trn = mask_pii_value("trn", str(f_entry.value))
                    results.append({
                        "rule_name": "VALID_TRN_FORMAT",
                        "field_name": target_field,
                        "passed": False,
                        "severity": "error",
                        "message": f"Invalid UAE TRN '{raw_masked_trn}': must be exactly 15 digits starting with 100."
                    })

    return results
