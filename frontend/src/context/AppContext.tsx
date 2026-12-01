"use client";

import React, { createContext, useContext, useState, useEffect, ReactNode, useCallback } from "react";
import { translations, TranslationKey } from "@/lib/translations";
import {
  DocumentItem,
  DocumentStatus,
  DocumentTypeSchema,
  AuditLogEntry,
  SystemUser,
  ApiKeyItem,
} from "@/types";
import { api, DocumentStats } from "@/lib/api";
import { setUiLanguage } from "@/lib/i18n";
import { DEFAULT_STANDARD_SCHEMAS } from "@/lib/defaultSchemas";

export type ScreenId =
  | "command"
  | "dashboard"
  | "upload"
  | "documents"
  | "review"
  | "builder"
  | "schemas"
  | "audit"
  | "governance"
  | "team"
  | "settings"
  | "ask"
  | "welcome"
  | "landing";

export type Language = "en" | "ar";
export type Theme = "light" | "dark";

export interface TenantInfo {
  id: string;
  nameEn: string;
  nameAr: string;
  slug: string;
  tier: string;
  region: string;
}

export interface ToastNotification {
  id: string;
  type: "success" | "error" | "info";
  messageEn: string;
  messageAr: string;
}

interface AppContextType {
  // Navigation & Core Environment
  language: Language;
  dir: "ltr" | "rtl";
  theme: Theme;
  useArabicDigits: boolean;
  activeTenant: TenantInfo;
  currentScreen: ScreenId;
  sidebarCollapsed: boolean;
  isMobileMenuOpen: boolean;
  isUploadModalOpen: boolean;
  isCommandPaletteOpen: boolean;
  setIsMobileMenuOpen: (open: boolean) => void;
  setIsUploadModalOpen: (open: boolean) => void;
  setIsCommandPaletteOpen: (open: boolean) => void;
  toggleLanguage: () => void;
  toggleTheme: () => void;
  toggleArabicDigits: () => void;
  toggleSidebar: () => void;
  setCurrentScreen: (screen: ScreenId) => void;
  t: (key: TranslationKey) => string;

  // Documents & Review State
  documents: DocumentItem[];
  selectedDocumentId: string;
  selectedDocument: DocumentItem | undefined;
  activeFieldKey: string | null;
  piiMasked: boolean;
  setSelectedDocumentId: (id: string) => void;
  setActiveFieldKey: (key: string | null) => void;
  togglePiiMasked: () => Promise<void>;
  refreshDocuments: () => Promise<void>;
  updateDocumentField: (docId: string, fieldKey: string, newValue: string) => Promise<void>;
  approveDocument: (docId: string, force?: boolean, reason?: string) => Promise<void>;
  rejectDocument: (docId: string, reason?: string) => Promise<void>;
  deleteDocument: (docId: string) => Promise<void>;
  reprocessDocument: (docId: string, docType?: string) => Promise<void>;
  stats: DocumentStats | null;
  documentsLoaded: boolean;
  inboxFilter: "all" | DocumentStatus;
  setInboxFilter: (status: "all" | DocumentStatus) => void;
  inboxTypeFilter: string | null;
  setInboxTypeFilter: (docType: string | null) => void;

  // Schemas State
  schemas: DocumentTypeSchema[];
  refreshSchemas: () => Promise<void>;
  addSchema: (schema: DocumentTypeSchema) => Promise<void>;
  updateSchema: (schema: DocumentTypeSchema) => Promise<void>;
  deleteSchema: (id: string) => Promise<void>;

  // Audit State
  auditLogs: AuditLogEntry[];
  refreshAuditLogs: () => Promise<void>;

  // Users & Settings State
  isAuthenticated: boolean;
  isStarting: boolean;
  startDemo: () => Promise<void>;
  /** False when the server only accepts accounts with a password. */
  demoAvailable: boolean;
  signIn: (email: string, password: string) => Promise<void>;
  currentUser: SystemUser | null;
  userRole: SystemUser["role"];
  logout: () => void;
  users: SystemUser[];
  refreshUsers: () => Promise<void>;
  apiKeys: ApiKeyItem[];
  refreshApiKeys: () => Promise<void>;
  retentionDays: number;
  webhookUrl: string;
  saveRetentionDays: (days: number) => Promise<void>;
  setWebhookUrl: (url: string) => void;
  testWebhook: (targetUrl?: string) => Promise<any>;
  runRetentionSweep: () => Promise<void>;
  addUser: (name: string, email: string, role: SystemUser["role"], password?: string) => Promise<void>;
  updateUserRole: (id: string, role: SystemUser["role"]) => Promise<void>;
  deleteUser: (id: string) => Promise<void>;
  generateApiKey: (name: string, role: string) => Promise<string>;
  revokeApiKey: (id: string) => Promise<void>;

  // Notifications
  toasts: ToastNotification[];
  dismissToast: (id: string) => void;
  showToast: (type: "success" | "error" | "info", messageEn: string, messageAr: string) => void;
}

const defaultTenant: TenantInfo = {
  id: "00000000-0000-0000-0000-000000000001",
  nameEn: "Organization Workspace",
  nameAr: "مساحة عمل المؤسسة",
  slug: "tenant",
  tier: "Enterprise",
  region: "UAE",
};

const AppContext = createContext<AppContextType | undefined>(undefined);

let toastSeq = 1;

const DEMO_EXITED = "sanad_demo_exited";

export function AppProvider({ children }: { children: ReactNode }) {
  const [language, setLanguage] = useState<Language>("en");
  const [theme, setTheme] = useState<Theme>("light");
  const [useArabicDigits, setUseArabicDigits] = useState<boolean>(false);
  const [currentScreen, setCurrentScreen] = useState<ScreenId>("dashboard");
  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(false);
  const [isMobileMenuOpen, setIsMobileMenuOpen] = useState<boolean>(false);
  const [isUploadModalOpen, setIsUploadModalOpen] = useState<boolean>(false);
  const [isCommandPaletteOpen, setIsCommandPaletteOpen] = useState<boolean>(false);
  const [activeTenant, setActiveTenant] = useState<TenantInfo>(defaultTenant);

  const [isAuthenticated, setIsAuthenticated] = useState<boolean>(false);
  const [currentUser, setCurrentUser] = useState<SystemUser | null>(null);
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [selectedDocumentId, setSelectedDocumentId] = useState<string>("");
  const [activeFieldKey, setActiveFieldKey] = useState<string | null>(null);
  const [piiMasked, setPiiMasked] = useState<boolean>(true);
  const [stats, setStats] = useState<DocumentStats | null>(null);
  const [documentsLoaded, setDocumentsLoaded] = useState<boolean>(false);
  const [isStarting, setIsStarting] = useState<boolean>(true);
  const [demoAvailable, setDemoAvailable] = useState<boolean>(true);
  const [inboxFilter, setInboxFilter] = useState<"all" | DocumentStatus>("all");
  const [inboxTypeFilter, setInboxTypeFilter] = useState<string | null>(null);

  // Config Collections
  const [schemas, setSchemas] = useState<DocumentTypeSchema[]>(DEFAULT_STANDARD_SCHEMAS);
  const [auditLogs, setAuditLogs] = useState<AuditLogEntry[]>([]);
  const [users, setUsers] = useState<SystemUser[]>([]);
  const [apiKeys, setApiKeys] = useState<ApiKeyItem[]>([]);
  const [retentionDays, setRetentionDays] = useState<number>(365);
  const [webhookUrl, setWebhookUrl] = useState<string>("");
  const [toasts, setToasts] = useState<ToastNotification[]>([]);

  const userRole: SystemUser["role"] = currentUser?.role || "viewer";

  const showToast = useCallback((type: "success" | "error" | "info", messageEn: string, messageAr: string) => {
    const newToast: ToastNotification = {
      id: `toast-${Date.now()}-${toastSeq++}`,
      type,
      messageEn,
      messageAr,
    };
    setToasts((prev) => [newToast, ...prev.slice(0, 4)]);
  }, []);

  // Stable identity: toast timers restart when this changes
  const dismissToast = useCallback((id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const refreshDocuments = useCallback(async () => {
    try {
      if (!api.auth.getToken()) return;
      const [docs, totals] = await Promise.all([api.documents.list(), api.documents.stats().catch(() => null)]);
      setDocuments(docs || []);
      setStats(totals);
      setDocumentsLoaded(true);
      if (docs && docs.length > 0) {
        setSelectedDocumentId((prev) => {
          if (docs.some((d) => d.id === prev)) return prev;
          return docs[0].id;
        });
      }
    } catch {}
  }, []);

  const refreshAuditLogs = useCallback(async () => {
    try {
      if (!api.auth.getToken()) return;
      const logs = await api.audit.list();
      setAuditLogs(logs || []);
    } catch {}
  }, []);

  const refreshSchemas = useCallback(async () => {
    try {
      if (!api.auth.getToken()) return;
      const liveSchemas = await api.schemas.list();
      if (liveSchemas && liveSchemas.length > 0) {
        setSchemas(liveSchemas);
      }
    } catch {}
  }, []);

  const refreshUsers = useCallback(async () => {
    try {
      if (!api.auth.getToken()) return;
      const liveUsers = await api.users.list();
      setUsers(liveUsers || []);
    } catch {}
  }, []);

  const refreshApiKeys = useCallback(async () => {
    try {
      if (!api.auth.getToken()) return;
      const liveKeys = await api.apiKeys.list();
      setApiKeys(liveKeys || []);
    } catch {}
  }, []);

  const refreshTenantSettings = useCallback(async () => {
    try {
      if (!api.auth.getToken()) return;
      const tenant = await api.tenants.getMe();
      if (tenant) {
        if (tenant.name) {
          setActiveTenant((prev) => ({
            ...prev,
            id: tenant.id || prev.id,
            nameEn: tenant.name,
            nameAr: tenant.name_ar || tenant.name,
          }));
        }
        if (tenant.webhook_url !== undefined && tenant.webhook_url !== null) {
          setWebhookUrl(tenant.webhook_url);
        }
        if (tenant.retention_days) {
          setRetentionDays(tenant.retention_days);
        }
        if (tenant.pii_masking_default !== undefined) {
          setPiiMasked(tenant.pii_masking_default);
        }
      }
    } catch {}
  }, []);

  const loadUserProfile = useCallback(async () => {
    try {
      if (!api.auth.getToken()) return;
      const me = await api.auth.getMe();
      if (me) {
        setCurrentUser({
          id: me.id,
          name: me.full_name || me.email?.split("@")[0] || "User",
          email: me.email,
          role: me.role || "viewer",
          status: "active",
        });
      }
    } catch {}
  }, []);

  const clearSession = useCallback(() => {
    setIsAuthenticated(false);
    setCurrentUser(null);
    setDocuments([]);
    setStats(null);
    setDocumentsLoaded(false);
    setAuditLogs([]);
    setUsers([]);
    setApiKeys([]);
    setSelectedDocumentId("");
  }, []);

  const loadWorkspace = useCallback(
    async () => {
      await Promise.all([
        loadUserProfile(),
        refreshDocuments(),
        refreshAuditLogs(),
        refreshSchemas(),
        refreshUsers(),
        refreshApiKeys(),
        refreshTenantSettings(),
      ]);
    },
    [loadUserProfile, refreshApiKeys, refreshAuditLogs, refreshDocuments, refreshSchemas, refreshTenantSettings, refreshUsers]
  );

  const openSession = useCallback(
    async (authenticate: () => Promise<void>) => {
      setIsStarting(true);
      try {
        sessionStorage.removeItem(DEMO_EXITED);
        await authenticate();
        setIsAuthenticated(true);
        await loadWorkspace();
      } catch (err: any) {
        clearSession();
        showToast("error", err.message || "Could not open the workspace", "تعذر فتح مساحة العمل");
      } finally {
        setIsStarting(false);
      }
    },
    [clearSession, loadWorkspace, showToast]
  );

  const startDemo = useCallback(() => openSession(() => api.auth.startDemo()), [openSession]);
  const signIn = useCallback(
    (email: string, password: string) => openSession(() => api.auth.signIn(email, password)),
    [openSession]
  );

  // Open the demo automatically, unless the visitor left it in this tab
  useEffect(() => {
    window.addEventListener("sanad:unauthorized", clearSession);
    const open = async () => {
      const demo = await api.auth.demoAvailable();
      setDemoAvailable(demo);
      if (demo && !sessionStorage.getItem(DEMO_EXITED)) return startDemo();
      // Without the demo, a session from an earlier visit continues until it expires
      if (!demo && api.auth.getToken()) return openSession(async () => void (await api.auth.getMe()));
      setIsStarting(false);
    };
    open();
    return () => window.removeEventListener("sanad:unauthorized", clearSession);
  }, [clearSession, openSession, startDemo]);

  const logout = useCallback(() => {
    sessionStorage.setItem(DEMO_EXITED, "1");
    api.auth.logout();
    clearSession();
  }, [clearSession]);

  // Sync document dir and lang attributes
  useEffect(() => {
    const dir = language === "ar" ? "rtl" : "ltr";
    document.documentElement.dir = dir;
    document.documentElement.lang = language;
  }, [language]);

  // Sync theme class
  useEffect(() => {
    if (theme === "dark") {
      document.documentElement.classList.add("dark");
    } else {
      document.documentElement.classList.remove("dark");
    }
  }, [theme]);

  const toggleLanguage = () => {
    setLanguage((prev) => (prev === "en" ? "ar" : "en"));
  };

  const toggleTheme = () => {
    setTheme((prev) => (prev === "light" ? "dark" : "light"));
  };

  const toggleArabicDigits = () => {
    setUseArabicDigits((prev) => !prev);
  };

  const toggleSidebar = () => {
    setSidebarCollapsed((prev) => !prev);
  };

  // Live updates, batched so a burst of pipeline stages causes one refresh
  useEffect(() => {
    if (!isAuthenticated) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const unsubscribe = api.documents.subscribeTenantEvents(() => {
      if (timer) return;
      timer = setTimeout(() => {
        timer = undefined;
        refreshDocuments();
        refreshAuditLogs();
      }, 800);
    });
    return () => {
      if (timer) clearTimeout(timer);
      unsubscribe();
    };
  }, [isAuthenticated, refreshDocuments, refreshAuditLogs]);

  const togglePiiMasked = async () => {
    const next = !piiMasked;
    try {
      await api.tenants.updateSettings({ pii_masking_default: next });
      setPiiMasked(next);
      refreshAuditLogs();
    } catch (err: any) {
      showToast("error", `Could not change the export default: ${err.message}`, "تعذر تغيير إعداد التصدير");
    }
  };

  const updateDocumentField = async (docId: string, fieldKey: string, newValue: string) => {
    try {
      await api.documents.correctField(docId, fieldKey, newValue);
      await refreshDocuments();
      await refreshAuditLogs();
      showToast("success", `Updated ${fieldKey}`, `تم تحديث الحقل ${fieldKey}`);
    } catch (err: any) {
      await refreshDocuments();
      showToast("error", `Failed to save correction: ${err.message}`, "فشل حفظ التعديل على الخادم");
      throw err;
    }
  };

  const approveDocument = async (docId: string, force = false, reason?: string) => {
    try {
      await api.documents.approve(docId, force, reason);
      await refreshDocuments();
      await refreshAuditLogs();
      showToast(
        "success",
        `Document approved successfully!`,
        `تم اعتماد المستند بنجاح!`
      );
    } catch (err: any) {
      showToast("error", `Failed to approve document: ${err.message}`, "فشل اعتماد المستند");
      throw err;
    }
  };

  const rejectDocument = async (docId: string, reason?: string) => {
    try {
      await api.documents.reject(docId, reason || "Rejected during human review");
      await refreshDocuments();
      await refreshAuditLogs();
      showToast(
        "info",
        `Document marked as rejected.`,
        `تم رفض المستند.`
      );
    } catch (err: any) {
      showToast("error", `Failed to reject document: ${err.message}`, "فشل رفض المستند");
      throw err;
    }
  };

  const deleteDocument = async (docId: string) => {
    try {
      await api.documents.delete(docId);
      setDocuments((prev) => prev.filter((doc) => doc.id !== docId));
      await Promise.all([refreshDocuments(), refreshAuditLogs()]);
      showToast("info", "Document permanently deleted.", "تم حذف المستند نهائياً.");
    } catch (err: any) {
      showToast("error", `Failed to delete document: ${err.message}`, "فشل حذف المستند");
      throw err;
    }
  };

  const reprocessDocument = async (docId: string, docType?: string) => {
    try {
      await api.documents.reprocess(docId, docType);
      await refreshDocuments();
      showToast("info", "Document queued for processing.", "تمت إعادة المستند إلى المعالجة.");
    } catch (err: any) {
      showToast("error", `Failed to reprocess: ${err.message}`, "فشلت إعادة المعالجة");
      throw err;
    }
  };

  const addSchema = async (schema: DocumentTypeSchema) => {
    try {
      const saved = await api.schemas.save(schema);
      await refreshSchemas();
      await refreshAuditLogs();
      showToast("success", `Schema '${saved.nameEn}' created!`, `تم إنشاء القالب '${saved.nameAr}'!`);
    } catch (err: any) {
      showToast("error", `Failed to save schema: ${err.message}`, "فشل حفظ القالب");
      throw err;
    }
  };

  const updateSchema = async (schema: DocumentTypeSchema) => {
    try {
      const saved = await api.schemas.save(schema);
      await refreshSchemas();
      await refreshAuditLogs();
      showToast("success", `Schema '${saved.nameEn}' updated.`, `تم تحديث القالب '${saved.nameAr}'.`);
    } catch (err: any) {
      showToast("error", `Failed to update schema: ${err.message}`, "فشل تحديث القالب");
      throw err;
    }
  };

  const deleteSchema = async (id: string) => {
    try {
      await api.schemas.delete(id);
      await refreshSchemas();
      await refreshAuditLogs();
      showToast("info", "Schema deleted.", "تم حذف القالب.");
    } catch (err: any) {
      showToast("error", `Failed to delete schema: ${err.message}`, "فشل حذف القالب");
      throw err;
    }
  };

  const addUser = async (name: string, email: string, role: SystemUser["role"], password?: string) => {
    try {
      const created = await api.users.create(name, email, role, password);
      await refreshUsers();
      await refreshAuditLogs();
      showToast("success", `User ${created.email} added!`, `تمت إضافة المستخدم ${created.email} بنجاح!`);
    } catch (err: any) {
      showToast("error", `Failed to add user: ${err.message}`, "فشل إضافة المستخدم");
      throw err;
    }
  };

  const updateUserRole = async (id: string, role: SystemUser["role"]) => {
    try {
      await api.users.updateRole(id, role);
      await refreshUsers();
      await refreshAuditLogs();
      showToast("info", "User permissions updated.", "تم تحديث صلاحيات المستخدم.");
    } catch (err: any) {
      showToast("error", `Failed to update user role: ${err.message}`, "فشل تحديث صلاحيات المستخدم");
    }
  };

  const deleteUser = async (id: string) => {
    try {
      await api.users.delete(id);
      await refreshUsers();
      await refreshAuditLogs();
      showToast("info", "User deactivated.", "تم إلغاء تفعيل المستخدم.");
    } catch (err: any) {
      showToast("error", `Failed to delete user: ${err.message}`, "فشل حذف المستخدم");
    }
  };

  const generateApiKey = async (name: string, role: string): Promise<string> => {
    try {
      const res = await api.apiKeys.create(name, role);
      await refreshApiKeys();
      await refreshAuditLogs();
      showToast("success", `API key '${name}' created!`, `تم إصدار المفتاح البرمجي '${name}'!`);
      return res.api_key;
    } catch (err: any) {
      showToast("error", `Failed to generate API key: ${err.message}`, "فشل إصدار المفتاح البرمجي");
      throw err;
    }
  };

  const revokeApiKey = async (id: string) => {
    try {
      await api.apiKeys.revoke(id);
      await refreshApiKeys();
      await refreshAuditLogs();
      showToast("info", "API key revoked.", "تم إلغاء تفعيل المفتاح البرمجي.");
    } catch (err: any) {
      showToast("error", `Failed to revoke key: ${err.message}`, "فشل إلغاء المفتاح");
      throw err;
    }
  };

  const saveRetentionDays = async (days: number) => {
    try {
      await api.tenants.updateSettings({ retention_days: days });
      setRetentionDays(days);
      await refreshAuditLogs();
      showToast("success", `Retention set to ${days} days`, `تم تعيين مدة الاحتفاظ إلى ${days} يوماً`);
    } catch (err: any) {
      showToast("error", `Failed to update retention: ${err.message}`, "فشل تحديث سياسة الاحتفاظ");
      throw err;
    }
  };

  const runRetentionSweep = async () => {
    try {
      const res = await api.tenants.runRetentionSweep();
      await refreshDocuments();
      await refreshAuditLogs();
      const count = res.total_purged !== undefined ? res.total_purged : (res.purged_count || 0);
      showToast(
        "success",
        `Retention sweep executed: ${count} expired documents purged.`,
        `تم تنفيذ مسح الاحتفاظ: تم حذف ${count} مستندات منتهية الصلاحية.`
      );
    } catch (err: any) {
      showToast("error", `Retention sweep failed: ${err.message}`, "فشل تنفيذ مسح الاحتفاظ");
      throw err;
    }
  };

  const testWebhook = async (targetUrl?: string) => {
    try {
      const urlToTest = targetUrl || webhookUrl;
      const res = await api.tenants.testWebhook(urlToTest);
      showToast(
        res.dispatched ? "success" : "info",
        `Webhook evaluated: dispatched=${res.dispatched} (${res.reason})`,
        `تم تقييم الويب هوك: تم الإرسال=${res.dispatched}`
      );
      return res;
    } catch (err: any) {
      showToast("error", `Webhook test error: ${err.message}`, "خطأ أثناء اختبار الويب هوك");
      throw err;
    }
  };

  const selectedDocument = documents.find((d) => d.id === selectedDocumentId);

  const t = (key: TranslationKey): string => {
    const translationObj = translations[key];
    if (!translationObj) return key;
    return translationObj[language] || translationObj.en || key;
  };

  setUiLanguage(language);

  return (
    <AppContext.Provider
      value={{
        language,
        dir: language === "ar" ? "rtl" : "ltr",
        theme,
        useArabicDigits,
        activeTenant,
        currentScreen,
        sidebarCollapsed,
        isMobileMenuOpen,
        isUploadModalOpen,
        isCommandPaletteOpen,
        setIsMobileMenuOpen,
        setIsUploadModalOpen,
        setIsCommandPaletteOpen,
        toggleLanguage,
        toggleTheme,
        toggleArabicDigits,
        toggleSidebar,
        setCurrentScreen,
        t,

        documents,
        selectedDocumentId,
        selectedDocument,
        activeFieldKey,
        piiMasked,
        setSelectedDocumentId,
        setActiveFieldKey,
        togglePiiMasked,
        refreshDocuments,
        updateDocumentField,
        approveDocument,
        rejectDocument,
        deleteDocument,
        reprocessDocument,
        stats,
        documentsLoaded,
        inboxFilter,
        setInboxFilter,
        inboxTypeFilter,
        setInboxTypeFilter,

        schemas,
        refreshSchemas,
        addSchema,
        updateSchema,
        deleteSchema,

        auditLogs,
        refreshAuditLogs,

        isAuthenticated,
        isStarting,
        startDemo,
        demoAvailable,
        signIn,
        currentUser,
        userRole,
        logout,
        users,
        refreshUsers,
        apiKeys,
        refreshApiKeys,
        retentionDays,
        webhookUrl,
        saveRetentionDays,
        setWebhookUrl,
        testWebhook,
        runRetentionSweep,
        addUser,
        updateUserRole,
        deleteUser,
        generateApiKey,
        revokeApiKey,

        toasts,
        dismissToast,
        showToast,
      }}
    >
      {children}
    </AppContext.Provider>
  );
}

export function useApp() {
  const context = useContext(AppContext);
  if (!context) {
    throw new Error("useApp must be used within an AppProvider");
  }
  return context;
}
