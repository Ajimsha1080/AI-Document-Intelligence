import {
  DocumentItem,
  DocumentStatus,
  DocumentTypeCode,
  ExtractedField,
  AuditLogEntry,
  DocumentTypeSchema,
  SystemUser,
  ApiKeyItem,
  ValidationRuleDefinition,
} from "@/types";

export interface PipelineStageEvent {
  event_id: string;
  document_id: string;
  tenant_id: string;
  stage: "queued" | "preprocessing" | "ocr" | "parsing" | "validating" | "needs_review" | "approved" | "failed";
  status: string;
  stage_duration_ms: number | null;
  progress_pct: number | null;
  details: Record<string, any>;
  timestamp: string;
}

export const STORAGE_KEY_TOKEN = "sanad_access_token";

// Same-origin by default: Next.js proxies /api/v1 to the backend (see next.config.mjs).
// Set NEXT_PUBLIC_API_URL only when the API lives on another public host.
// A loopback URL would only work in a browser on the server itself, so it falls back to the proxy.
const configuredApi = (process.env.NEXT_PUBLIC_API_URL || "").replace(/\/$/, "");
export const API_BASE = /^https?:\/\/(localhost|127\.0\.0\.1|0\.0\.0\.0)(:|$)/.test(configuredApi) ? "" : configuredApi;

function storedToken(): string | null {
  return typeof window === "undefined" ? null : localStorage.getItem(STORAGE_KEY_TOKEN);
}

function isExpired(token: string): boolean {
  try {
    const payload = JSON.parse(atob(token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/")));
    return typeof payload.exp === "number" && payload.exp * 1000 < Date.now() + 30000;
  } catch {
    return true;
  }
}

function endSession() {
  if (typeof window === "undefined") return;
  localStorage.removeItem(STORAGE_KEY_TOKEN);
  window.dispatchEvent(new CustomEvent("sanad:unauthorized"));
}

// The server decides whether a demo session exists; no credentials live in the browser.
let demoLogin: Promise<string> | null = null;
function startDemoSession(): Promise<string> {
  if (!demoLogin) {
    demoLogin = (async () => {
      const res = await fetch(`${API_BASE}/api/v1/auth/demo-login`, { method: "POST" });
      if (!res.ok) throw new Error(await extractApiError(res, "The demo workspace is not available"));
      const data = await res.json();
      localStorage.setItem(STORAGE_KEY_TOKEN, data.access_token);
      return data.access_token as string;
    })().finally(() => {
      demoLogin = null;
    });
  }
  return demoLogin;
}

async function currentToken(): Promise<string | null> {
  const token = storedToken();
  if (!token) return null;
  return isExpired(token) ? startDemoSession().catch(() => null) : token;
}

export async function authFetch(url: string, options: RequestInit = {}): Promise<Response> {
  const token = await currentToken();
  if (!token) {
    endSession();
    throw new Error("No active session");
  }
  const send = (t: string) => {
    const headers = new Headers(options.headers || {});
    headers.set("Authorization", `Bearer ${t}`);
    return fetch(url, { ...options, headers });
  };
  let res = await send(token);
  if (res.status === 401) {
    // e.g. the backend restarted: renew the demo session once
    const renewed = await startDemoSession().catch(() => null);
    if (renewed) res = await send(renewed);
    if (res.status === 401) endSession();
  }
  return res;
}

async function requireOk(res: Response, fallback: string): Promise<Response> {
  if (!res.ok) throw new Error(await extractApiError(res, fallback));
  return res;
}

// Map backend field names to localized UI names
function formatFieldNameEn(name: string): string {
  const map: Record<string, string> = {
    id_number: "Identity Number",
    full_name_ar: "Full Name (Arabic)",
    full_name_en: "Full Name (English)",
    name_ar: "Full Name (Arabic)",
    name_en: "Full Name (English)",
    nationality: "Nationality",
    nationality_en: "Nationality (English)",
    nationality_ar: "Nationality (Arabic)",
    date_of_birth: "Date of Birth",
    expiry_date: "Expiry Date",
    issue_date: "Issue Date",
    sex: "Sex",
    gender: "Sex / Gender",
    trade_name: "Trade Name",
    company_name_en: "Company Name (English)",
    company_name_ar: "Company Name (Arabic)",
    license_number: "License Number",
    trn: "Tax Registration Number (TRN)",
    total_amount: "Total Amount (AED)",
    vat_amount: "VAT Amount",
    subtotal: "Subtotal",
    invoice_number: "Invoice Number",
    invoice_date: "Invoice Date",
    supplier_name: "Supplier / Vendor Name",
    vendor_name: "Vendor Name",
    customer_name: "Customer Name",
  };
  return map[name] || name.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

function formatFieldNameAr(name: string): string {
  const map: Record<string, string> = {
    id_number: "رقم الهوية",
    full_name_ar: "الاسم الكامل (بالعربية)",
    full_name_en: "الاسم الكامل (بالإنجليزية)",
    name_ar: "الاسم الكامل (بالعربية)",
    name_en: "الاسم الكامل (بالإنجليزية)",
    nationality: "الجنسية",
    nationality_en: "الجنسية (بالإنجليزية)",
    nationality_ar: "الجنسية (بالعربية)",
    date_of_birth: "تاريخ الميلاد",
    expiry_date: "تاريخ الانتهاء",
    issue_date: "تاريخ الإصدار",
    sex: "الجنس",
    gender: "الجنس",
    trade_name: "الاسم التجاري",
    company_name_en: "اسم الشركة (بالإنجليزية)",
    company_name_ar: "اسم الشركة (بالعربية)",
    license_number: "رقم الرخصة",
    trn: "رقم التسجيل الضريبي",
    total_amount: "المبلغ الإجمالي (درهم)",
    vat_amount: "مبلغ ضريبة القيمة المضافة",
    subtotal: "المبلغ الفرعي",
    invoice_number: "رقم الفاتورة",
    invoice_date: "تاريخ الفاتورة",
    supplier_name: "اسم المورد",
    vendor_name: "اسم المورد",
    customer_name: "اسم العميل",
  };
  return map[name] || name;
}

/** Arabic for the server's validation messages; unknown ones stay in English. */
function validationArabic(rule: string, message: string, passed: boolean): string {
  const field = (message.match(/'([a-z0-9_]+)'/) || [])[1];
  const name = field ? `«${formatFieldNameAr(field)}»` : "";
  const pick = (good: string, bad: string) => (passed ? good : bad);
  if (rule.startsWith("REQUIRED_FIELD_")) return pick(`الحقل المطلوب ${name} موجود.`, `الحقل المطلوب ${name} غير موجود في المستند.`);
  if (rule.startsWith("DATE_FORMAT_")) return pick("صيغة التاريخ صحيحة.", `قيمة ${name} ليست تاريخًا صالحًا.`);
  if (rule.startsWith("REGEX_")) return pick(`صيغة الحقل ${name} صحيحة.`, `صيغة الحقل ${name} غير مطابقة.`);
  if (rule.startsWith("CONFIDENCE_THRESHOLD_")) return pick(`ثقة الحقل ${name} كافية.`, `ثقة الحقل ${name} أقل من الحد المطلوب.`);
  if (rule.startsWith("NOT_EXPIRED_")) {
    const date = (message.match(/\d{4}-\d{2}-\d{2}/) || [])[0];
    if (passed) return `تاريخ الانتهاء ${date || ""} سارٍ.`;
    return date ? `انتهت صلاحية المستند في ${date}.` : "تاريخ الانتهاء غير موجود أو غير صالح.";
  }
  const fixed: Record<string, [string, string]> = {
    EMIRATES_ID_FORMAT_AND_CHECKSUM: ["رقم التحقق في الهوية صحيح.", "رقم الهوية غير موجود أو غير صحيح."],
    VALID_TRN_FORMAT: ["رقم التسجيل الضريبي صحيح.", "رقم التسجيل الضريبي غير موجود أو غير صحيح (15 رقمًا تبدأ بـ100)."],
    DATE_OF_BIRTH_PLAUSIBILITY: ["تاريخ الميلاد معقول.", "تاريخ الميلاد لا يمكن أن يكون في المستقبل."],
    NAMES_AGREE: ["الاسمان بالعربية والإنجليزية متوافقان.", "قد يختلف الاسمان بالعربية والإنجليزية. يرجى مقارنتهما بالبطاقة."],
    ID_BIRTH_YEAR_AGREE: ["رقم الهوية يوافق تاريخ الميلاد.", "السنة في رقم الهوية تختلف عن تاريخ الميلاد."],
    VAT_AMOUNT_AGREES: ["مبلغ الضريبة يوافق الإجمالي.", "مبلغ الضريبة لا يوافق الإجمالي بنسبة 5%."],
    UNSTRUCTURED_DOCUMENT: ["", "لم يُتعرف على نموذج قياسي. اعتمده ليصبح نصه قابلًا للبحث، أو اختر نوعًا وأعد المعالجة."],
    DOCUMENT_TYPE_CLASSIFICATION: ["", "لم يُتعرف على نوع المستند. اختر نوعًا وأعد المعالجة."],
    NO_FIELDS_EXTRACTED: ["", "لم تُقرأ أي قيم من هذا المستند."],
    DOCUMENT_TYPE_MISMATCH: ["", "محتوى المستند لا يوافق النوع المحدد."],
    OCR_PAGE_LIMIT: ["", "توجد صفحات ممسوحة لم تُقرأ لتجاوزها الحد الأقصى."],
  };
  return (fixed[rule] || [])[passed ? 0 : 1] || message;
}

function getFieldSection(name: string): "identity" | "company" | "dates" | "financials" | "general" {
  if (["id_number", "name_ar", "name_en", "full_name_ar", "full_name_en", "nationality", "nationality_en", "nationality_ar", "sex", "gender"].includes(name)) return "identity";
  if (["date_of_birth", "expiry_date", "issue_date", "invoice_date"].includes(name)) return "dates";
  if (["trade_name", "license_number", "entity_name", "company_name_en", "company_name_ar", "supplier_name", "vendor_name", "customer_name"].includes(name)) return "company";
  if (["total_amount", "trn", "vat_amount", "subtotal", "invoice_number"].includes(name)) return "financials";
  return "general";
}

// The API sends UTC; SQLite drops the offset, and a bare timestamp would be read as local time
function asUtc(value: string): string {
  return value && !/(Z|[+-]\d{2}:?\d{2})$/.test(value) ? `${value}Z` : value;
}

// Convert Backend Document JSON to frontend DocumentItem
export function mapBackendDocumentToItem(doc: any): DocumentItem {
  // Use document_type_code from API; default unclassified docs cleanly to "unknown"
  const rawTypeCode = doc.document_type_code || doc.document_type?.code || "unknown";
  const typeCode = rawTypeCode as DocumentTypeCode;
  const isEid = typeCode === "emirates_id";
  const isLicense = typeCode === "uae_trade_license";
  const isInvoice = typeCode === "commercial_invoice";

  let typeNameEn =
    typeCode === "unknown"
      ? "General Business Document"
      : formatFieldNameEn(String(typeCode));
  let typeNameAr =
    typeCode === "unknown"
      ? "مستند أعمال عام"
      : String(typeCode);
  if (isEid) {
    typeNameEn = "UAE Identity Card (Emirates ID)";
    typeNameAr = "بطاقة الهوية الإماراتية";
  } else if (isLicense) {
    typeNameEn = "UAE Commercial Trade License";
    typeNameAr = "رخصة تجارية إماراتية";
  } else if (isInvoice) {
    typeNameEn = "Commercial Tax Invoice";
    typeNameAr = "فاتورة ضريبية تجارية";
  } else if (doc.document_type?.name_en) {
    typeNameEn = doc.document_type.name_en;
    typeNameAr = doc.document_type.name_ar || doc.document_type.name_en;
  }

  const fields: ExtractedField[] = (doc.extracted_fields || []).map((f: any) => {
    let bbox = undefined;
    if (f.bounding_box) {
      const bx = f.bounding_box.x * 100;
      const by = f.bounding_box.y * 100;
      const bw = f.bounding_box.width * 100;
      const bh = f.bounding_box.height * 100;
      bbox = { x: bx, y: by, width: bw, height: bh, page: f.page_number || 1 };
    }

    return {
      id: f.id,
      key: f.field_name,
      nameEn: formatFieldNameEn(f.field_name),
      nameAr: formatFieldNameAr(f.field_name),
      value: f.corrected_value !== null && f.corrected_value !== undefined ? f.corrected_value : (f.value !== undefined ? f.value : null),
      originalValue: f.raw_value !== null && f.raw_value !== undefined ? f.raw_value : (f.value !== undefined ? f.value : null),
      confidence: f.confidence,
      section: getFieldSection(f.field_name),
      page: f.page_number || 1,
      bbox,
      isCorrected: f.is_corrected,
      required: true,
    };
  });

  const validationErrors = (doc.validation_results || [])
    .filter((v: any) => !v.passed)
    .map((v: any) => ({
      id: v.id,
      ruleName: v.rule_name,
      severity: v.severity as "error" | "warning",
      messageEn: v.message,
      messageAr: validationArabic(v.rule_name || "", v.message || "", false),
      isResolved: false,
    }));

  const validationResults = (doc.validation_results || []).map((v: any) => ({
    id: v.id || String(Math.random()),
    ruleName: v.rule_name || "Rule",
    passed: Boolean(v.passed),
    severity: (v.severity as "error" | "warning") || "error",
    message: v.message || "",
    messageAr: validationArabic(v.rule_name || "", v.message || "", Boolean(v.passed)),
  }));

  return {
    id: doc.id,
    referenceNumber: `DOC-${doc.id.substring(0, 8).toUpperCase()}`,
    fileName: doc.file_name,
    documentType: typeCode,
    documentTypeNameEn: typeNameEn,
    documentTypeNameAr: typeNameAr,
    status: (doc.status as DocumentStatus) || "processing",
    overallConfidence: doc.confidence_score !== null && doc.confidence_score !== undefined ? doc.confidence_score : 0.0,
    uploadedAt: asUtc(doc.created_at),
    processedAt: asUtc(doc.updated_at),
    fileSizeKB: Math.round((doc.file_size || 0) / 1024),
    pageCount: doc.page_count || doc.pages?.length || 1,
    extractedLanguage: (doc.language_detected as any) || "mixed",
    validationErrors,
    validationResults,
    fields,
  };
}

export const RULE_LABELS: Record<string, { en: string; ar: string }> = {
  not_expired: { en: "Not expired", ar: "سارية الصلاحية" },
  valid_eid_format: { en: "Valid Emirates ID number", ar: "رقم هوية إماراتية صحيح" },
  valid_trn_format: { en: "Valid 15-digit TRN", ar: "رقم تسجيل ضريبي صحيح" },
};

// Schema field & rule mappers (snake_case backend <-> camelCase UI)
function mapBackendSchemaToUi(d: any): DocumentTypeSchema {
  const rawFields = d.schema_definition?.fields || [];
  const rawRules = d.schema_definition?.rules || [];
  return {
    id: d.id,
    code: d.code,
    nameEn: d.name_en,
    nameAr: d.name_ar,
    descriptionEn: d.description || "",
    descriptionAr: d.description || "",
    fields: rawFields.map((f: any, idx: number) => ({
      id: f.id || `${d.code}-${f.key || idx}`,
      key: f.key || `field_${idx}`,
      nameEn: f.name_en || f.nameEn || formatFieldNameEn(f.key || ""),
      nameAr: f.name_ar || f.nameAr || formatFieldNameAr(f.key || ""),
      dataType: (f.data_type || f.dataType || "string") as any,
      required: f.required !== undefined ? Boolean(f.required) : true,
      confidenceThreshold: f.confidence_threshold ?? f.confidenceThreshold ?? 0.85,
      validationRegex: f.validation_regex || f.validationRegex || f.regexPattern,
      section: (f.section || getFieldSection(f.key || "")) as any,
    })),
    rules: rawRules.map((r: any, idx: number) => {
      const rule = r.rule || r.rule_type || "";
      const label = RULE_LABELS[rule];
      return {
        id: `${d.code}-rule-${idx}`,
        nameEn: r.name_en || label?.en || rule,
        nameAr: r.name_ar || label?.ar || rule,
        ruleType: rule as ValidationRuleDefinition["ruleType"],
        targetField: r.field || r.target_field || "",
        enabled: r.enabled !== false,
      };
    }),
    isStandard: ["emirates_id", "uae_trade_license", "commercial_invoice"].includes(d.code),
  };
}

function mapUiSchemaToBackendDef(schema: DocumentTypeSchema) {
  return {
    version: "1.0",
    fields: (schema.fields || []).map((f) => ({
      key: f.key,
      name_en: f.nameEn,
      name_ar: f.nameAr || f.nameEn,
      data_type: f.dataType || "string",
      required: Boolean(f.required),
      confidence_threshold: typeof f.confidenceThreshold === "number" ? f.confidenceThreshold : 0.85,
      validation_regex: f.validationRegex || null,
    })),
    rules: (schema.rules || []).map((r) => ({
      rule: r.ruleType,
      field: r.targetField,
      enabled: r.enabled,
      name_en: r.nameEn,
      name_ar: r.nameAr,
    })),
  };
}

async function extractApiError(res: Response, fallback: string): Promise<string> {
  try {
    const err = await res.json();
    if (Array.isArray(err.detail)) {
      return err.detail.map((d: any) => d.msg || JSON.stringify(d)).join(", ");
    }
    if (typeof err.detail === "string") return err.detail;
    if (err.detail?.message) {
      const arabic = typeof document !== "undefined" && document.documentElement.lang === "ar";
      return (arabic && err.detail.message_ar) || err.detail.message;
    }
    if (err.detail) return JSON.stringify(err.detail);
  } catch {}
  return fallback;
}

const ROLE_LABELS: Record<string, string> = {
  admin: "Admin",
  reviewer: "Reviewer",
  viewer: "Viewer",
  api_client: "API Client",
  system: "System",
};

// Convert Backend Audit Log JSON to frontend AuditLogEntry
export function mapBackendAuditToEntry(log: any): AuditLogEntry {
  const actionMap: Record<string, string> = {
    DOCUMENT_UPLOAD: "DOCUMENT_UPLOAD",
    FIELD_CORRECT: "FIELD_CORRECTED",
    FIELD_CORRECTED: "FIELD_CORRECTED",
    DOCUMENT_APPROVE: "DOCUMENT_APPROVED",
    DOCUMENT_APPROVED: "DOCUMENT_APPROVED",
    DOCUMENT_REJECT: "DOCUMENT_REJECTED",
    DOCUMENT_REJECTED: "DOCUMENT_REJECTED",
    DOCUMENT_DELETE: "DOCUMENT_DELETED",
    DOCUMENT_DELETED: "DOCUMENT_DELETED",
    DOCUMENT_EXPORT: "DOCUMENT_EXPORTED",
    DOCUMENT_EXPORTED: "DOCUMENT_EXPORTED",
    PII_UNMASK: "PII_UNMASKED",
    PII_UNMASKED: "PII_UNMASKED",
  };

  // Show unknown actions as-is
  const action = actionMap[log.action] || log.action || "UNKNOWN_ACTION";

  // Audit diff uses original_value / corrected_value
  const diff = log.details && (log.details.field_name || log.details.field)
    ? {
        field: log.details.field_name || log.details.field,
        oldValue: String(log.details.original_value ?? log.details.old_value ?? ""),
        newValue: String(log.details.corrected_value ?? log.details.new_value ?? ""),
      }
    : undefined;

  return {
    id: log.id,
    timestamp: asUtc(log.created_at),
    actorName: log.actor_email ? log.actor_email.split("@")[0] : "System",
    actorEmail: log.actor_email || "system@pipeline.local",
    actorRole: ROLE_LABELS[log.actor_role] || log.actor_role,
    action,
    documentId: log.details?.document_id || log.entity_id,
    documentRef: log.entity_id ? `DOC-${log.entity_id.substring(0, 8).toUpperCase()}` : undefined,
    ipAddress: log.ip_address || undefined,
    detailsEn: log.details?.reason || describeAudit(log.action, "en"),
    detailsAr: describeAudit(log.action, "ar"),
    diff,
  };
}

// What each audit action means, in plain words. The screen adds which document it concerned.
const AUDIT_DESCRIPTIONS: Record<string, [string, string]> = {
  AUTH_DEMO_LOGIN: ["Opened the demo workspace", "فتح مساحة العرض التجريبي"],
  AUTH_LOGIN_SUCCESS: ["Signed in", "سجّل الدخول"],
  AUTH_LOGIN_FAILED: ["Failed sign-in attempt", "محاولة دخول فاشلة"],
  AUTH_LOGIN_LOCKED_OUT: ["Account locked after failed sign-ins", "قُفل الحساب بعد محاولات دخول فاشلة"],
  API_KEY_CREATED: ["Created an API key", "أنشأ مفتاح واجهة برمجية"],
  API_KEY_REVOKED: ["Revoked an API key", "ألغى مفتاح واجهة برمجية"],
  DOCUMENT_UPLOAD: ["Uploaded a document", "رفع مستندًا"],
  DOCUMENT_VIEW: ["Viewed a document", "عرض مستندًا"],
  DOCUMENT_DOWNLOAD: ["Downloaded the original file", "نزّل الملف الأصلي"],
  DOCUMENT_EXPORT: ["Exported extracted data", "صدّر البيانات المستخرجة"],
  DOCUMENT_EXPORTED: ["Exported extracted data", "صدّر البيانات المستخرجة"],
  DOCUMENT_APPROVE: ["Approved a document", "اعتمد مستندًا"],
  DOCUMENT_APPROVED: ["Approved a document", "اعتمد مستندًا"],
  DOCUMENT_APPROVE_FORCED: ["Approved a document despite failed checks", "اعتمد مستندًا رغم فشل التحقق"],
  DOCUMENT_REJECT: ["Rejected a document", "رفض مستندًا"],
  DOCUMENT_REJECTED: ["Rejected a document", "رفض مستندًا"],
  DOCUMENT_DELETE: ["Deleted a document", "حذف مستندًا"],
  DOCUMENT_REPROCESS: ["Reprocessed a document", "أعاد معالجة مستند"],
  DOCUMENT_PROCESSED: ["Finished reading a document", "انتهت قراءة مستند"],
  DOCUMENT_PROCESS_FAILED: ["Could not read a document", "تعذرت قراءة مستند"],
  DOCUMENT_PROCESS_RETRY: ["Retried reading a document", "أعاد محاولة قراءة مستند"],
  DOCUMENT_PROCESS_TIMEOUT: ["Reading a document timed out", "انتهت مهلة قراءة مستند"],
  FIELD_CORRECT: ["Corrected a field", "صحّح حقلًا"],
  FIELD_CORRECTED: ["Corrected a field", "صحّح حقلًا"],
  PII_UNMASKED: ["Revealed masked personal data", "كشف بيانات شخصية مخفية"],
  RAG_QUERY: ["Asked a question about documents", "طرح سؤالًا عن المستندات"],
  RETENTION_EXPIRY_PURGE: ["Deleted documents past the retention period", "حذف مستندات تجاوزت مدة الاحتفاظ"],
  DOCUMENT_TYPE_CREATED: ["Created a document type", "أنشأ نوع مستند"],
  DOCUMENT_TYPE_UPDATED: ["Changed a document type", "عدّل نوع مستند"],
  DOCUMENT_TYPE_DELETED: ["Deleted a document type", "حذف نوع مستند"],
  SCHEMAS_DEFAULT_SEEDED: ["Added the standard document types", "أضاف أنواع المستندات القياسية"],
  TENANT_ONBOARDED: ["Workspace created", "أُنشئت مساحة العمل"],
  TENANT_SETTINGS_UPDATED: ["Changed workspace settings", "عدّل إعدادات مساحة العمل"],
  USER_CREATED: ["Added a team member", "أضاف عضوًا إلى الفريق"],
  USER_UPDATED: ["Changed a team member", "عدّل بيانات عضو في الفريق"],
  USER_DELETED: ["Deactivated a team member", "أوقف عضوًا في الفريق"],
  WEBHOOK_TEST: ["Sent a test webhook", "أرسل إشعارًا تجريبيًا"],
};

function describeAudit(action: string, language: "en" | "ar"): string {
  const known = AUDIT_DESCRIPTIONS[action];
  if (known) return known[language === "ar" ? 1 : 0];
  const words = (action || "").toLowerCase().replace(/_/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export interface ApiAdapter {
  auth: {
    startDemo: () => Promise<void>;
    getMe: () => Promise<any>;
    demoAvailable: () => Promise<boolean>;
    signIn: (email: string, password: string) => Promise<void>;
    getStreamToken: () => Promise<string>;
    logout: () => void;
    getToken: () => string | null;
  };
  documents: {
    list: () => Promise<DocumentItem[]>;
    get: (id: string) => Promise<DocumentItem>;
    stats: () => Promise<DocumentStats>;
    getPreviewBlobUrl: (id: string, page?: number) => Promise<string>;
    getRawFileBlobUrl: (id: string) => Promise<string>;
    upload: (file: File, docType?: string, onProgress?: (p: number) => void) => Promise<DocumentItem>;
    correctField: (id: string, fieldName: string, correctedValue: string, reason?: string) => Promise<ExtractedField>;
    approve: (id: string, force?: boolean, reason?: string) => Promise<{ status: string; webhook?: any }>;
    reject: (id: string, reason?: string) => Promise<{ status: string }>;
    reprocess: (id: string, docType?: string) => Promise<void>;
    delete: (id: string) => Promise<void>;
    export: (id: string, format: "json" | "csv", maskPii?: boolean) => Promise<Blob>;
    subscribeDocumentEvents: (id: string, onEvent: (evt: PipelineStageEvent) => void) => () => void;
    subscribeTenantEvents: (onEvent: (evt: PipelineStageEvent) => void) => () => void;
  };
  audit: {
    list: (maxEntries?: number) => Promise<AuditLogEntry[]>;
  };
  schemas: {
    list: () => Promise<DocumentTypeSchema[]>;
    save: (schema: DocumentTypeSchema) => Promise<DocumentTypeSchema>;
    delete: (id: string) => Promise<void>;
  };
  users: {
    list: () => Promise<SystemUser[]>;
    create: (name: string, email: string, role: string, password?: string) => Promise<SystemUser>;
    updateRole: (id: string, role: string) => Promise<SystemUser>;
    delete: (id: string) => Promise<void>;
  };
  apiKeys: {
    list: () => Promise<ApiKeyItem[]>;
    create: (name: string, role?: string, expiresInDays?: number) => Promise<{ api_key: string; key: ApiKeyItem }>;
    revoke: (id: string) => Promise<void>;
  };
  tenants: {
    getMe: () => Promise<any>;
    updateSettings: (data: { retention_days?: number; pii_masking_default?: boolean; webhook_url?: string }) => Promise<any>;
    testWebhook: (url: string) => Promise<any>;
    runRetentionSweep: () => Promise<any>;
  };
  rag: {
    info: () => Promise<{ external_host: string | null }>;
    query: (query: string, options?: { documentId?: string; history?: string[] }) => Promise<RAGResponse>;
  };
}

export interface RAGCitationItem {
  chunk_id: string;
  document_id?: string;
  document_name?: string;
  score?: number;
  page: number;
  bounding_box?: { x: number; y: number; width: number; height: number; page?: number };
  snippet: string;
}

export interface RAGResponse {
  query: string;
  answer: string;
  answer_ar: string;
  mode: string;
  confidence: number;
  citations: RAGCitationItem[];
  prompt_guard_flagged: boolean;
  generator?: string | null;
  ai_offline: boolean;
}

export interface DocumentStats {
  total: number;
  by_status: Record<string, number>;
  by_type: Record<string, number>;
  auto_approved: number;
  processed: number;
  straight_through_rate: number | null;
  p95_processing_ms: number | null;
}

// Server-sent events with a fresh single-use token for every (re)connection
function openEventStream(path: string, onEvent: (evt: PipelineStageEvent) => void): () => void {
  if (typeof window === "undefined") return () => {};
  let closed = false;
  let source: EventSource | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let delay = 1000;

  const retry = () => {
    source?.close();
    source = null;
    if (closed) return;
    timer = setTimeout(connect, delay);
    delay = Math.min(delay * 2, 30000);
  };
  const connect = async () => {
    try {
      const token = await api.auth.getStreamToken();
      if (closed) return;
      source = new EventSource(`${API_BASE}${path}?token=${encodeURIComponent(token)}`);
      source.onopen = () => {
        delay = 1000;
      };
      source.onmessage = (e) => {
        try {
          const parsed = JSON.parse(e.data);
          if (parsed.type !== "heartbeat") onEvent(parsed);
        } catch {}
      };
      source.onerror = retry;
    } catch {
      retry();
    }
  };
  connect();

  return () => {
    closed = true;
    if (timer) clearTimeout(timer);
    source?.close();
  };
}

// -------------------------------------------------------------
// LIVE ADAPTER (Connects to real FastAPI Sovereign Backend)
// -------------------------------------------------------------
export const api: ApiAdapter = {
  auth: {
    async startDemo() {
      // Reuse this browser's demo session while it is valid: each new one is a sign-in in the audit log
      const token = storedToken();
      if (token && !isExpired(token)) {
        const res = await fetch(`${API_BASE}/api/v1/auth/me`, { headers: { Authorization: `Bearer ${token}` } }).catch(() => null);
        if (res?.ok) return;
        localStorage.removeItem(STORAGE_KEY_TOKEN);
      }
      await startDemoSession();
    },
    async demoAvailable() {
      try {
        const res = await fetch(`${API_BASE}/api/v1/auth/config`);
        return res.ok ? Boolean((await res.json()).demo_mode) : true;
      } catch {
        return true;
      }
    },
    async signIn(email: string, password: string) {
      const res = await fetch(`${API_BASE}/api/v1/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password }),
      });
      if (!res.ok) throw new Error(await extractApiError(res, "Sign-in failed"));
      localStorage.setItem(STORAGE_KEY_TOKEN, (await res.json()).access_token);
    },
    async getMe() {
      const res = await authFetch(`${API_BASE}/api/v1/auth/me`);
      if (!res.ok) throw new Error("Failed to fetch user profile");
      return await res.json();
    },
    async getStreamToken(): Promise<string> {
      const res = await authFetch(`${API_BASE}/api/v1/auth/stream-token`, {
        method: "POST",
      });
      if (!res.ok) {
        throw new Error("Failed to obtain secure stream token");
      }
      const data = await res.json();
      return data.stream_token;
    },
    logout() {
      endSession();
    },
    getToken() {
      return storedToken();
    },
  },

  documents: {
    async list() {
      // All pages, newest first (bounded so a huge tenant cannot freeze the browser)
      const all: any[] = [];
      for (let offset = 0; offset < 2000; offset += 100) {
        const res = await requireOk(
          await authFetch(`${API_BASE}/api/v1/documents?limit=100&offset=${offset}`),
          "Failed to fetch documents"
        );
        const data = await res.json();
        all.push(...(data.documents || []));
        if (all.length >= data.total || !data.documents?.length) break;
      }
      return all.map(mapBackendDocumentToItem);
    },

    async stats() {
      const res = await requireOk(await authFetch(`${API_BASE}/api/v1/documents/stats`), "Failed to load statistics");
      return await res.json();
    },

    async get(id) {
      const res = await authFetch(`${API_BASE}/api/v1/documents/${id}`);
      if (!res.ok) throw new Error(`Document ${id} not found`);
      const data = await res.json();
      return mapBackendDocumentToItem(data);
    },

    async getPreviewBlobUrl(id: string, page = 1): Promise<string> {
      const res = await requireOk(
        await authFetch(`${API_BASE}/api/v1/documents/${id}/preview?page=${page}`),
        "Preview unavailable for this document"
      );
      return URL.createObjectURL(await res.blob());
    },

    async getRawFileBlobUrl(id: string): Promise<string> {
      const res = await requireOk(
        await authFetch(`${API_BASE}/api/v1/documents/${id}/file`),
        "Failed to download the original file"
      );
      return URL.createObjectURL(await res.blob());
    },

    // Real upload progress via XMLHttpRequest; auto-detects type unless user picks one
    async upload(file: File, docType?: string, onProgress?: (p: number) => void): Promise<DocumentItem> {
      const token = await currentToken();

      const performUpload = (authToken: string | null, allowRetry = true): Promise<DocumentItem> => {
        return new Promise((resolve, reject) => {
          const formData = new FormData();
          formData.append("file", file);
          // Only append if user explicitly chose a type (auto-detects if omitted)
          if (docType && docType !== "auto") {
            formData.append("document_type_code", docType);
          }

          const xhr = new XMLHttpRequest();
          xhr.open("POST", `${API_BASE}/api/v1/documents/upload`);

          if (authToken) {
            xhr.setRequestHeader("Authorization", `Bearer ${authToken}`);
          }

          if (xhr.upload && onProgress) {
            xhr.upload.onprogress = (evt) => {
              if (evt.lengthComputable) {
                const pct = Math.round((evt.loaded / evt.total) * 100);
                onProgress(pct);
              }
            };
          }

          xhr.onload = async () => {
            if (xhr.status >= 200 && xhr.status < 300) {
              try {
                resolve(mapBackendDocumentToItem(JSON.parse(xhr.responseText)));
              } catch (err) {
                reject(err);
              }
            } else if (xhr.status === 401 && allowRetry) {
              const renewed = await startDemoSession().catch(() => null);
              if (renewed) return performUpload(renewed, false).then(resolve, reject);
              endSession();
              reject(new Error("Your session ended. Please re-enter the demo."));
            } else {
              try {
                const detail = JSON.parse(xhr.responseText).detail;
                // The server may explain in both languages, e.g. a file already in the workspace
                const error: Error & { messageAr?: string } = new Error(
                  typeof detail === "string" ? detail : detail?.message || "Document upload failed"
                );
                if (detail?.message_ar) error.messageAr = detail.message_ar;
                reject(error);
              } catch {
                reject(new Error(`Upload failed with status ${xhr.status}`));
              }
            }
          };

          xhr.onerror = () => {
            reject(new Error("Cannot reach the processing server. Please make sure the backend is running."));
          };
          xhr.ontimeout = () => {
            reject(new Error("Document upload timed out. Please check server responsiveness."));
          };
          xhr.timeout = 60000; // 60s upload timeout
          xhr.send(formData);
        });
      };

      return performUpload(token);
    },

    async correctField(id, fieldName, correctedValue, reason = "User correction") {
      // encodeURIComponent on field name
      const res = await authFetch(`${API_BASE}/api/v1/documents/${id}/fields/${encodeURIComponent(fieldName)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ corrected_value: correctedValue, reason }),
      });
      await requireOk(res, "Failed to correct field");
      const f = await res.json();
      return {
        id: f.id,
        key: f.field_name,
        nameEn: formatFieldNameEn(f.field_name),
        nameAr: formatFieldNameAr(f.field_name),
        value: f.value,
        originalValue: f.raw_value,
        confidence: f.confidence,
        section: getFieldSection(f.field_name),
        page: f.page_number,
        isCorrected: f.is_corrected,
      };
    },

    async approve(id, force = false, reason?: string) {
      const q = new URLSearchParams();
      if (force) q.set("force", "true");
      if (reason && reason.trim()) q.set("reason", reason.trim());
      const qs = q.toString();
      const url = qs ? `${API_BASE}/api/v1/documents/${id}/approve?${qs}` : `${API_BASE}/api/v1/documents/${id}/approve`;
      const res = await authFetch(url, {
        method: "POST",
      });
      await requireOk(res, "Failed to approve document");
      return await res.json();
    },

    async reject(id, reason = "Rejected during human review") {
      const res = await authFetch(`${API_BASE}/api/v1/documents/${id}/reject`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ rejection_reason: reason }),
      });
      await requireOk(res, "Failed to reject document");
      return await res.json();
    },

    async delete(id) {
      const res = await authFetch(`${API_BASE}/api/v1/documents/${id}`, {
        method: "DELETE",
      });
      await requireOk(res, "Failed to delete document");
    },

    async reprocess(id, docType) {
      const res = await authFetch(`${API_BASE}/api/v1/documents/${id}/reprocess`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(docType ? { document_type_code: docType } : {}),
      });
      await requireOk(res, "Failed to reprocess document");
    },

    async export(id, format = "json", maskPii) {
      const mask = maskPii === undefined ? "" : `&mask_pii=${maskPii}`;
      const res = await authFetch(`${API_BASE}/api/v1/documents/${id}/export?format=${format}${mask}`);
      await requireOk(res, "Failed to export document");
      return await res.blob();
    },

    subscribeDocumentEvents(id, onEvent) {
      return openEventStream(`/api/v1/documents/${id}/events`, onEvent);
    },

    subscribeTenantEvents(onEvent) {
      return openEventStream("/api/v1/documents/events", onEvent);
    },
  },

  audit: {
    async list(maxEntries = 200) {
      const all: any[] = [];
      while (all.length < maxEntries) {
        const limit = Math.min(200, maxEntries - all.length);
        const res = await authFetch(`${API_BASE}/api/v1/audit?limit=${limit}&offset=${all.length}`);
        if (res.status === 403) return [];
        await requireOk(res, "Failed to load the audit log");
        const data = await res.json();
        all.push(...data);
        if (data.length < limit) break;
      }
      return all.map(mapBackendAuditToEntry);
    },
  },

  schemas: {
    async list() {
      const res = await authFetch(`${API_BASE}/api/v1/document-types`);
      if (!res.ok) return [];
      const data = await res.json();
      return data.map(mapBackendSchemaToUi);
    },

    async save(schema: DocumentTypeSchema) {
      const isExistingUuid = schema.id && schema.id.length === 36 && schema.id.includes("-");
      const schemaDef = mapUiSchemaToBackendDef(schema);
      if (isExistingUuid) {
        const res = await authFetch(`${API_BASE}/api/v1/document-types/${schema.id}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            name_en: schema.nameEn,
            name_ar: schema.nameAr || schema.nameEn,
            description: schema.descriptionEn || "",
            schema_definition: schemaDef,
          }),
        });
        if (!res.ok) {
          throw new Error(await extractApiError(res, "Failed to update schema"));
        }
        return mapBackendSchemaToUi(await res.json());
      } else {
        const res = await authFetch(`${API_BASE}/api/v1/document-types`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            code: schema.code,
            name_en: schema.nameEn,
            name_ar: schema.nameAr || schema.nameEn,
            description: schema.descriptionEn || "",
            schema_definition: schemaDef,
          }),
        });
        if (!res.ok) {
          throw new Error(await extractApiError(res, "Failed to create schema"));
        }
        return mapBackendSchemaToUi(await res.json());
      }
    },

    async delete(id: string) {
      const res = await authFetch(`${API_BASE}/api/v1/document-types/${id}`, {
        method: "DELETE",
      });
      if (!res.ok) throw new Error(await extractApiError(res, "Failed to delete schema"));
    },
  },

  users: {
    async list(): Promise<SystemUser[]> {
      const res = await authFetch(`${API_BASE}/api/v1/users`);
      if (!res.ok) return [];
      const data = await res.json();
      return data.map((u: any) => ({
        id: u.id,
        name: u.full_name || u.email.split("@")[0],
        email: u.email,
        role: u.role,
        status: u.is_active ? "active" : "deactivated",
      }));
    },

    async create(name: string, email: string, role: string, password?: string): Promise<SystemUser> {
      const payload: Record<string, any> = {
        full_name: name.trim(),
        email: email.trim().toLowerCase(),
        role,
      };
      if (password) {
        payload.password = password;
      }
      const res = await authFetch(`${API_BASE}/api/v1/users`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      await requireOk(res, "Failed to create user");
      const u = await res.json();
      return {
        id: u.id,
        name: u.full_name || name || u.email.split("@")[0],
        email: u.email,
        role: u.role,
        status: "active",
      };
    },

    async updateRole(id: string, role: string): Promise<SystemUser> {
      const res = await authFetch(`${API_BASE}/api/v1/users/${id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ role }),
      });
      await requireOk(res, "Failed to update role");
      const u = await res.json();
      return {
        id: u.id,
        name: u.full_name || u.email.split("@")[0],
        email: u.email,
        role: u.role,
        status: u.is_active ? "active" : "deactivated",
      };
    },

    async delete(id: string): Promise<void> {
      const res = await authFetch(`${API_BASE}/api/v1/users/${id}`, {
        method: "DELETE",
      });
      await requireOk(res, "Failed to delete user");
    },
  },

  apiKeys: {
    async list(): Promise<ApiKeyItem[]> {
      const res = await authFetch(`${API_BASE}/api/v1/users/api-keys`);
      if (!res.ok) return [];
      const data = await res.json();
      return data.map((k: any) => ({
        id: k.id,
        name: k.name,
        prefix: k.prefix,
        role: k.role,
        createdDate: k.created_at ? k.created_at.split("T")[0] : "",
        expiresInDays: k.expires_at ? Math.max(0, Math.ceil((new Date(asUtc(k.expires_at)).getTime() - Date.now()) / (1000 * 86400))) : null,
        status: k.is_active ? "active" : "revoked",
      }));
    },

    async create(name: string, role = "api_client", expiresInDays = 90): Promise<{ api_key: string; key: ApiKeyItem }> {
      const res = await authFetch(`${API_BASE}/api/v1/users/api-keys`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, role, expires_in_days: expiresInDays }),
      });
      await requireOk(res, "Failed to create API key");
      const data = await res.json();
      return {
        api_key: data.raw_key,
        key: {
          id: data.id,
          name: data.name,
          prefix: data.prefix,
          role: data.role,
          createdDate: new Date().toISOString().split("T")[0],
          expiresInDays,
          status: "active",
        },
      };
    },

    async revoke(id: string): Promise<void> {
      const res = await authFetch(`${API_BASE}/api/v1/users/api-keys/${id}`, {
        method: "DELETE",
      });
      await requireOk(res, "Failed to revoke API key");
    },
  },

  tenants: {
    async getMe(): Promise<any> {
      const res = await authFetch(`${API_BASE}/api/v1/tenants/me`);
      if (!res.ok) throw new Error("Failed to load tenant info");
      return await res.json();
    },

    async updateSettings(data: { retention_days?: number; pii_masking_default?: boolean; webhook_url?: string }): Promise<any> {
      const res = await authFetch(`${API_BASE}/api/v1/tenants/me`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(data),
      });
      await requireOk(res, "Failed to update tenant settings");
      return await res.json();
    },

    async testWebhook(url: string): Promise<any> {
      const res = await authFetch(`${API_BASE}/api/v1/tenants/test-webhook`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url }),
      });
      await requireOk(res, "Webhook test failed");
      return await res.json();
    },

    async runRetentionSweep(): Promise<any> {
      const res = await authFetch(`${API_BASE}/api/v1/documents/retention/sweep`, {
        method: "POST",
      });
      await requireOk(res, "Failed to run retention sweep");
      return await res.json();
    },
  },

  rag: {
    async info(): Promise<{ external_host: string | null }> {
      const res = await authFetch(`${API_BASE}/api/v1/rag/info`);
      await requireOk(res, "Could not read the answer settings");
      return await res.json();
    },

    async query(query, options = {}): Promise<RAGResponse> {
      const res = await authFetch(`${API_BASE}/api/v1/rag/query`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          query,
          document_id: options.documentId,
          history: (options.history || []).slice(-6),
        }),
      });
      await requireOk(res, "The question could not be answered");
      return await res.json();
    },
  },
};
