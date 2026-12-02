"use client";

import React, { useState, useEffect } from "react";
import { useApp } from "@/context/AppContext";
import { tx } from "@/lib/i18n";
import { AuditLogEntry } from "@/types";
import { api } from "@/lib/api";
import { csvCell, downloadBlob, formatDateTime } from "@/lib/utils";
import { Send, Eye, EyeOff, Search, Download, Trash2 } from "lucide-react";

type GovernanceTab = "audit" | "team" | "apikeys" | "retention" | "webhooks";

export function GovernanceScreen({ initialTab = "audit" }: { initialTab?: GovernanceTab }) {
  const {
    auditLogs,
    apiKeys,
    generateApiKey,
    revokeApiKey,
    retentionDays,
    saveRetentionDays,
    runRetentionSweep,
    testWebhook,
    webhookUrl: contextWebhookUrl,
    setWebhookUrl: setContextWebhookUrl,
    piiMasked,
    togglePiiMasked,
    userRole,
    showToast,
    users,
    currentUser,
    addUser,
    deleteUser,
    documents,
    language,
  } = useApp();
  const fileNames = React.useMemo(() => new Map(documents.map((d) => [d.id, d.fileName])), [documents]);

  const [activeTab, setActiveTab] = useState<GovernanceTab>(initialTab);
  const [searchQuery, setSearchQuery] = useState("");
  const [actionFilter, setActionFilter] = useState("all");

  // Retention state
  const [sliderDays, setSliderDays] = useState(retentionDays);
  const [isSavingRetention, setIsSavingRetention] = useState(false);
  const [isSweeping, setIsSweeping] = useState(false);

  // API Key state
  const [newKeyName, setNewKeyName] = useState("");
  const [newKeyRole, setNewKeyRole] = useState<string>("api_client");
  const [createdKeyValue, setCreatedKeyValue] = useState<string | null>(null);

  // Webhook state
  const [webhookUrl, setWebhookUrl] = useState(contextWebhookUrl || "");
  const [isTestingWebhook, setIsTestingWebhook] = useState(false);
  const [isSavingWebhook, setIsSavingWebhook] = useState(false);
  const [webhookResult, setWebhookResult] = useState<any>(null);

  useEffect(() => {
    if (retentionDays) setSliderDays(retentionDays);
  }, [retentionDays]);

  useEffect(() => {
    if (contextWebhookUrl !== undefined) setWebhookUrl(contextWebhookUrl);
  }, [contextWebhookUrl]);

  // Team invite state
  const [inviteName, setInviteName] = useState("");
  const [inviteEmail, setInviteEmail] = useState("");
  const [invitePassword, setInvitePassword] = useState("");
  const [generatedPasswordNotice, setGeneratedPasswordNotice] = useState<string | null>(null);
  const [inviteRole, setInviteRole] = useState<"admin" | "reviewer" | "viewer">("reviewer");

  const generateRandomPassword = () => {
    const chars = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789!@#$%&*";
    const array = new Uint8Array(16);
    window.crypto.getRandomValues(array);
    let pwd = "";
    for (let i = 0; i < array.length; i++) {
      pwd += chars[array[i] % chars.length];
    }
    setInvitePassword(pwd);
    setGeneratedPasswordNotice(pwd);
  };

  const matchesFilters = (log: AuditLogEntry) => {
    const text = searchQuery.toLowerCase();
    const matchesSearch = [log.actorName, log.actorEmail, log.action, log.detailsEn, log.documentRef].some((v) =>
      v?.toLowerCase().includes(text)
    );
    return matchesSearch && (actionFilter === "all" || log.action.toLowerCase().includes(actionFilter));
  };
  const filteredLogs = auditLogs.filter(matchesFilters);

  const handleSaveRetention = async () => {
    if (sliderDays < retentionDays && !confirm(tx("Documents older than {0} days will be permanently deleted at the next sweep. Continue?", sliderDays))) return;
    setIsSavingRetention(true);
    try {
      await saveRetentionDays(sliderDays);
    } catch {
      // Toast handled in AppContext
    } finally {
      setIsSavingRetention(false);
    }
  };

  const handleRunSweep = async () => {
    if (!confirm(tx("Permanently delete every document older than {0} days?", retentionDays))) return;
    setIsSweeping(true);
    try {
      await runRetentionSweep();
    } catch {
      // Toast handled in AppContext
    } finally {
      setIsSweeping(false);
    }
  };

  const handleGenerateKey = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newKeyName.trim()) return;
    try {
      const fullKey = await generateApiKey(newKeyName.trim(), newKeyRole);
      setCreatedKeyValue(fullKey);
      setNewKeyName("");
    } catch {
      // Toast handled in AppContext
    }
  };

  const handleRevokeKey = async (id: string) => {
    if (confirm(tx("Revoke this API key? Systems using it will stop working."))) {
      try {
        await revokeApiKey(id);
      } catch {
        // Toast handled in AppContext
      }
    }
  };

  const handleTestWebhook = async () => {
    setIsTestingWebhook(true);
    try {
      const res = await testWebhook(webhookUrl);
      setWebhookResult(res);
    } catch {
      // Toast handled in AppContext
    } finally {
      setIsTestingWebhook(false);
    }
  };

  const handleSaveWebhook = async () => {
    setIsSavingWebhook(true);
    try {
      await api.tenants.updateSettings({ webhook_url: webhookUrl });
      setContextWebhookUrl(webhookUrl);
      showToast("success", "Webhook URL saved successfully", "تم حفظ رابط الويب هوك بنجاح");
    } catch (err: any) {
      showToast("error", err.message || "Failed to save webhook URL", "تعذر حفظ رابط الويب هوك");
    } finally {
      setIsSavingWebhook(false);
    }
  };

  const handleInviteUser = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!inviteName.trim() || !inviteEmail.trim()) {
      showToast("error", "Name and email are required", "الاسم والبريد مطلوبان");
      return;
    }
    if (!invitePassword || invitePassword.length < 8) {
      showToast("error", "Initial password must be at least 8 characters", "يجب أن تكون كلمة المرور 8 خانات على الأقل");
      return;
    }
    try {
      await addUser(inviteName.trim(), inviteEmail.trim(), inviteRole, invitePassword);
      setInviteName("");
      setInviteEmail("");
      setInvitePassword("");
      setGeneratedPasswordNotice(null);
    } catch {
      // Toast handled in AppContext
    }
  };

  const handleExportAuditCsv = async () => {
    try {
      // The whole log, not just what is on screen
      const all = await api.audit.list(10000);
      const rows = [
        ["timestamp", "actor_email", "actor_role", "action", "details", "ip_address"],
        ...all
          .filter(matchesFilters)
          .map((l) => [l.timestamp, l.actorEmail, l.actorRole, l.action, l.detailsEn, l.ipAddress || ""]),
      ];
      const csv = "\uFEFF" + rows.map((row) => row.map(csvCell).join(",")).join("\n");
      downloadBlob(new Blob([csv], { type: "text/csv;charset=utf-8;" }), `audit_log_${new Date().toISOString().slice(0, 10)}.csv`);
      showToast("info", "Audit CSV downloaded", "تم تنزيل سجل التدقيق بصيغة CSV");
    } catch (err: any) {
      showToast("error", err.message || "Export failed", "تعذر التصدير");
    }
  };

  return (
    <div className="flex flex-col gap-5">
      {/* Header (Matching screens/Governance.dc.html) */}
      <div className="flex flex-col gap-1">
        <h1 className="text-xl font-bold tracking-tight text-zinc-900 dark:text-zinc-100">
          {tx("Audit, Access & Retention")}
        </h1>
        <p className="text-xs text-zinc-500">
          {tx("Who did what, who can do what, and how long documents are kept.")}
        </p>
      </div>

      {/* Tabs Bar */}
      <div className="flex items-center gap-1 border-b border-zinc-200 dark:border-zinc-800 text-xs font-medium">
        {[
          { id: "audit", label: tx("Audit Log"), count: auditLogs.length },
          { id: "team", label: tx("Team & Roles"), count: users.length },
          { id: "apikeys", label: tx("API Keys"), count: apiKeys.length },
          { id: "retention", label: tx("Retention Policy") },
          { id: "webhooks", label: tx("Webhooks") },
        ].map((t) => (
          <button
            key={t.id}
            onClick={() => setActiveTab(t.id as any)}
            className={`px-3 py-2.5 border-b-2 transition flex items-center gap-1.5 ${
              activeTab === t.id
                ? "border-zinc-900 dark:border-white text-zinc-900 dark:text-zinc-100 font-bold"
                : "border-transparent text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-100"
            }`}
          >
            <span>{t.label}</span>
            {t.count !== undefined && (
              <span className="text-[10px] font-semibold text-zinc-400 bg-zinc-100 dark:bg-zinc-800 px-1.5 py-0.5 rounded-full">
                {t.count}
              </span>
            )}
          </button>
        ))}
      </div>

      {/* Tab 1: Audit Log */}
      {activeTab === "audit" && (
        <section className="border border-zinc-200 dark:border-zinc-800 rounded-xl bg-white dark:bg-zinc-900 overflow-hidden shadow-xs flex flex-col">
          <div className="p-3 bg-zinc-50 dark:bg-zinc-950/60 border-b border-zinc-200 dark:border-zinc-800 flex flex-wrap items-center justify-between gap-3 text-xs">
            <div className="flex items-center gap-2 flex-1 max-w-sm relative">
              <Search className="w-3.5 h-3.5 text-zinc-400 absolute left-2.5" />
              <input
                type="text"
                placeholder={tx("Search audit trail by actor, action, doc...")}
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="w-full pl-8 pr-3 py-1.5 bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 rounded-lg text-xs outline-none"
              />
            </div>

            <div className="flex items-center gap-2">
              <select
                value={actionFilter}
                onChange={(e) => setActionFilter(e.target.value)}
                className="px-2.5 py-1.5 bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 rounded-lg text-xs text-zinc-600 dark:text-zinc-300 outline-none"
              >
                <option value="all">{tx("All Actions")}</option>
                <option value="upload">{tx("Uploads")}</option>
                <option value="approve">{tx("Approvals")}</option>
                <option value="reject">{tx("Rejections")}</option>
                <option value="correct">{tx("Corrections")}</option>
                <option value="delete">{tx("Deletions")}</option>
              </select>
              {userRole === "admin" && (
                <button
                  type="button"
                  onClick={togglePiiMasked}
                  title={tx("Default for exports by admins and reviewers. Viewers and API clients are always masked.")}
                  className={`px-3 py-1.5 rounded-lg border text-xs font-semibold flex items-center gap-1.5 transition ${
                    piiMasked
                      ? "border-zinc-300 bg-zinc-100 text-zinc-900 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-100"
                      : "border-amber-200 bg-amber-50 text-amber-800 dark:bg-amber-950/60 dark:text-amber-300"
                  }`}
                >
                  {piiMasked ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
                  <span>{piiMasked ? tx("Exports masked by default") : tx("Exports unmasked by default")}</span>
                </button>
              )}

              <button
                type="button"
                onClick={handleExportAuditCsv}
                className="px-3 py-1.5 rounded-lg border border-zinc-200 dark:border-zinc-800 hover:bg-zinc-100 dark:hover:bg-zinc-800 text-xs font-medium flex items-center gap-1 cursor-pointer"
              >
                <Download className="w-3.5 h-3.5" />
                <span>{tx("Export CSV")}</span>
              </button>
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-xs text-start">
              <thead>
                <tr className="border-b border-zinc-200 dark:border-zinc-800 bg-zinc-50/50 dark:bg-zinc-950/40 text-zinc-500 font-semibold">
                  <th className="p-3 text-start">{tx("Time")}</th>
                  <th className="p-3 text-start">{tx("Actor")}</th>
                  <th className="p-3 text-start">{tx("Action")}</th>
                  <th className="p-3 text-start">{tx("Details")}</th>
                  <th className="p-3 text-start whitespace-nowrap">{tx("IP Address")}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800/60">
                {filteredLogs.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="p-8 text-center text-zinc-400">
                      {tx("No audit records found.")}
                    </td>
                  </tr>
                ) : (
                  filteredLogs.map((log) => (
                    <tr key={log.id} className="hover:bg-zinc-50/60 dark:hover:bg-zinc-800/30">
                      <td className="p-3 font-medium text-zinc-400 whitespace-nowrap">
                        {formatDateTime(log.timestamp)}
                      </td>
                      <td className="p-3">
                        <div className="flex items-center gap-2">
                          <span className="w-6 h-6 rounded-full bg-zinc-100 dark:bg-zinc-800 text-[10px] font-bold flex items-center justify-center">
                            {(log.actorName || "U").slice(0, 2).toUpperCase()}
                          </span>
                          <span className="font-medium text-zinc-900 dark:text-zinc-100">
                            {log.actorName}
                          </span>
                        </div>
                      </td>
                      <td className="p-3">
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-zinc-100 dark:bg-zinc-800 text-zinc-700 dark:text-zinc-300">
                          {tx(log.action.replace(/_/g, " "))}
                        </span>
                      </td>
                      <td className="p-3 text-zinc-600 dark:text-zinc-400">
                        {language === "ar" ? log.detailsAr : log.detailsEn}
                        {log.documentId && fileNames.has(log.documentId) && (
                          <span dir="auto" className="block font-medium text-[11px] text-zinc-500 mt-0.5 truncate max-w-md">
                            {fileNames.get(log.documentId)}
                          </span>
                        )}
                        {log.diff && (
                          <span className="block font-medium text-[10px] text-zinc-400 mt-0.5">
                            {log.diff.field}: {log.diff.oldValue} → {log.diff.newValue}
                          </span>
                        )}
                      </td>
                      <td className="p-3 font-medium text-zinc-400 text-[11px]">
                        {log.ipAddress || "–"}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* Tab 2: Team & Roles */}
      {activeTab === "team" && (
        <section className="flex flex-col gap-6">
          {userRole === "admin" && (
            <div className="flex flex-col gap-3">
              {generatedPasswordNotice && (
                <div className="p-3 bg-zinc-100 dark:bg-zinc-800/60 border border-zinc-200 dark:border-zinc-700 rounded-xl text-xs text-zinc-900 dark:text-zinc-100 flex items-center justify-between">
                  <div>
                    <span className="font-bold">{tx("Initial Password Generated:")} </span>
                    <span className="bg-white dark:bg-zinc-900 px-2 py-0.5 rounded border border-zinc-300 dark:border-zinc-600 font-semibold text-zinc-900 dark:text-zinc-100">{generatedPasswordNotice}</span>
                    <span className="text-[11px] text-zinc-500 ml-2">{tx("(Record securely — shown only once)")}</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => setGeneratedPasswordNotice(null)}
                    className="text-xs text-zinc-400 hover:text-zinc-600 dark:hover:text-zinc-200"
                  >
                    {tx("✕ Dismiss")}
                  </button>
                </div>
              )}
              <form onSubmit={handleInviteUser} className="p-4 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 flex flex-wrap items-end gap-3 shadow-xs">
                <div className="flex-1 min-w-[160px] flex flex-col gap-1">
                  <label className="text-xs font-semibold text-zinc-500">{tx("Name")}</label>
                  <input
                    type="text"
                    placeholder={tx("Full name")}
                    value={inviteName}
                    onChange={(e) => setInviteName(e.target.value)}
                    className="px-3 py-2 text-xs border border-zinc-200 dark:border-zinc-800 rounded-lg bg-zinc-50 dark:bg-zinc-950 outline-none"
                  />
                </div>
                <div className="flex-1 min-w-[180px] flex flex-col gap-1">
                  <label className="text-xs font-semibold text-zinc-500">{tx("Email Address")}</label>
                  <input
                    type="email"
                    placeholder={tx("user@organization.ae")}
                    value={inviteEmail}
                    onChange={(e) => setInviteEmail(e.target.value)}
                    className="px-3 py-2 text-xs border border-zinc-200 dark:border-zinc-800 rounded-lg bg-zinc-50 dark:bg-zinc-950 outline-none"
                  />
                </div>
                <div className="flex-1 min-w-[180px] flex flex-col gap-1">
                  <div className="flex items-center justify-between">
                    <label className="text-xs font-semibold text-zinc-500">{tx("Initial Password")}</label>
                    <button
                      type="button"
                      onClick={generateRandomPassword}
                      className="text-[10px] text-zinc-900 dark:text-zinc-100 hover:underline font-semibold"
                    >
                      {tx("Generate Random")}
                    </button>
                  </div>
                  <input
                    type="text"
                    placeholder={tx("Min 8 characters")}
                    value={invitePassword}
                    onChange={(e) => setInvitePassword(e.target.value)}
                    className="px-3 py-2 text-xs border border-zinc-200 dark:border-zinc-800 rounded-lg bg-zinc-50 dark:bg-zinc-950 outline-none font-medium"
                  />
                </div>
                <div className="w-32 flex flex-col gap-1">
                  <label className="text-xs font-semibold text-zinc-500">{tx("Role")}</label>
                  <select
                    value={inviteRole}
                    onChange={(e) => setInviteRole(e.target.value as any)}
                    className="px-3 py-2 text-xs border border-zinc-200 dark:border-zinc-800 rounded-lg bg-zinc-50 dark:bg-zinc-950 outline-none"
                  >
                    <option value="reviewer">{tx("Reviewer")}</option>
                    <option value="viewer">{tx("Viewer")}</option>
                    <option value="admin">{tx("Admin")}</option>
                  </select>
                </div>
                <button
                  type="submit"
                  className="px-4 py-2 bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 rounded-lg text-xs font-semibold hover:opacity-90"
                >
                  {tx("+ Add Member")}
                </button>
              </form>
            </div>
          )}

          <div className="border border-zinc-200 dark:border-zinc-800 rounded-xl bg-white dark:bg-zinc-900 overflow-hidden shadow-xs">
            <table className="w-full text-xs text-start">
              <thead>
                <tr className="border-b border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-950/40 text-zinc-500 font-semibold">
                  <th className="p-3 text-start">{tx("User")}</th>
                  <th className="p-3 text-start">{tx("Email")}</th>
                  <th className="p-3 text-start">{tx("Role")}</th>
                  <th className="p-3 text-start">{tx("Status")}</th>
                  <th className="p-3 text-end">{tx("Action")}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800/60">
                {users.map((u) => (
                  <tr key={u.id} className="hover:bg-zinc-50/50 dark:hover:bg-zinc-800/30">
                    <td className="p-3 font-semibold text-zinc-900 dark:text-zinc-100">{u.name}</td>
                    <td className="p-3 text-zinc-500 font-medium">{u.email}</td>
                    <td className="p-3">
                      <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-zinc-100 dark:bg-zinc-800 text-zinc-800 dark:text-zinc-200 uppercase">
                        {u.role}
                      </span>
                    </td>
                    <td className="p-3">
                      <span className={`font-semibold flex items-center gap-1 ${u.status === "active" ? "text-zinc-900 dark:text-zinc-100" : "text-zinc-400"}`}>
                        <span className={`w-1.5 h-1.5 rounded-full ${u.status === "active" ? "bg-zinc-900 dark:bg-zinc-100" : "bg-zinc-300"}`} />
                        {u.status === "active" ? tx("Active") : tx("Deactivated")}
                      </span>
                    </td>
                    <td className="p-3 text-end">
                      {userRole === "admin" && u.id !== currentUser?.id && u.status === "active" && (
                        <button
                          type="button"
                          aria-label={tx("Deactivate {0}", u.name)}
                          onClick={() => {
                            if (confirm(tx("Deactivate {0}? They will lose access immediately.", u.name))) deleteUser(u.id);
                          }}
                          className="text-zinc-400 hover:text-rose-600 transition"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* Tab 3: API Keys */}
      {activeTab === "apikeys" && (
        <section className="flex flex-col gap-6">
          {userRole === "admin" && (
            <form onSubmit={handleGenerateKey} className="p-4 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 flex flex-wrap items-end gap-3 shadow-xs">
              <div className="flex-1 min-w-[200px] flex flex-col gap-1">
                <label className="text-xs font-semibold text-zinc-500">{tx("Key Name / Description")}</label>
                <input
                  type="text"
                  placeholder={tx("e.g. Core Banking Integration")}
                  value={newKeyName}
                  onChange={(e) => setNewKeyName(e.target.value)}
                  className="px-3 py-2 text-xs border border-zinc-200 dark:border-zinc-800 rounded-lg bg-zinc-50 dark:bg-zinc-950 outline-none"
                />
              </div>
              <div className="w-40 flex flex-col gap-1">
                <label className="text-xs font-semibold text-zinc-500">{tx("Permitted Role")}</label>
                <select
                  value={newKeyRole}
                  onChange={(e) => setNewKeyRole(e.target.value)}
                  className="px-3 py-2 text-xs border border-zinc-200 dark:border-zinc-800 rounded-lg bg-zinc-50 dark:bg-zinc-950 outline-none"
                >
                  <option value="api_client">{tx("API Client")}</option>
                  <option value="viewer">{tx("Viewer")}</option>
                  <option value="reviewer">{tx("Reviewer (can approve)")}</option>
                </select>
              </div>
              <button
                type="submit"
                className="px-4 py-2 bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 rounded-lg text-xs font-semibold hover:opacity-90"
              >
                {tx("+ Generate Key")}
              </button>
            </form>
          )}

          {createdKeyValue && (
            <div className="p-4 rounded-xl bg-zinc-100 dark:bg-zinc-800/60 border border-zinc-200 dark:border-zinc-700 flex flex-col gap-2">
              <span className="font-bold text-xs text-zinc-900 dark:text-zinc-100">
                {tx("Key Generated Successfully — Copy Now (Will Not Be Shown Again)")}
              </span>
              <code className="p-2 rounded bg-white dark:bg-zinc-900 border border-zinc-300 dark:border-zinc-700 font-semibold text-xs text-zinc-900 dark:text-zinc-100 select-all">
                {createdKeyValue}
              </code>
            </div>
          )}

          <div className="border border-zinc-200 dark:border-zinc-800 rounded-xl bg-white dark:bg-zinc-900 overflow-hidden shadow-xs">
            <table className="w-full text-xs text-start">
              <thead>
                <tr className="border-b border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-950/40 text-zinc-500 font-semibold">
                  <th className="p-3 text-start">{tx("Key Name")}</th>
                  <th className="p-3 text-start">{tx("Prefix")}</th>
                  <th className="p-3 text-start">{tx("Role")}</th>
                  <th className="p-3 text-start">{tx("Status")}</th>
                  <th className="p-3 text-end">{tx("Action")}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800/60">
                {apiKeys.map((k) => (
                  <tr key={k.id} className="hover:bg-zinc-50/50 dark:hover:bg-zinc-800/30">
                    <td className="p-3 font-semibold text-zinc-900 dark:text-zinc-100">{k.name}</td>
                    <td className="p-3 font-medium text-zinc-400">{k.prefix || tx("uae_live_...")}</td>
                    <td className="p-3">
                      <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-zinc-100 dark:bg-zinc-800 text-zinc-800 dark:text-zinc-200 uppercase">
                        {k.role}
                      </span>
                    </td>
                    <td className="p-3">
                      <span className={`font-semibold ${k.status === "active" ? "text-zinc-900 dark:text-zinc-100" : "text-zinc-400"}`}>
                        {k.status === "revoked" ? tx("Revoked") : k.expiresInDays === 0 ? tx("Expired") : k.expiresInDays === null ? tx("Active") : tx("Active · {0} days left", k.expiresInDays)}
                      </span>
                    </td>
                    <td className="p-3 text-end">
                      {userRole === "admin" && k.status === "active" && (
                        <button
                          type="button"
                          onClick={() => handleRevokeKey(k.id)}
                          className="text-zinc-400 hover:text-rose-600 transition"
                        >
                          {tx("Revoke")}
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* Tab 4: Retention */}
      {activeTab === "retention" && (
        <section className="p-6 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 flex flex-col gap-6 shadow-xs max-w-2xl">
          <div className="flex flex-col gap-1">
            <h3 className="font-bold text-sm text-zinc-900 dark:text-zinc-100">
              {tx("Document retention")}
            </h3>
            <p className="text-xs text-zinc-500 leading-relaxed">
              {tx("Documents older than this (1–3650 days) are permanently deleted by the daily sweep.")}
            </p>
          </div>

          <div className="flex flex-col gap-3">
            <div className="flex justify-between items-center">
              <span className="text-xs font-semibold text-zinc-700 dark:text-zinc-300">{tx("Retention Duration:")}</span>
              <span className="font-bold text-base text-zinc-900 dark:text-zinc-100">
                {sliderDays} {tx("Days (~")}{Math.round(sliderDays / 30)} {tx("months)")}
              </span>
            </div>
            <input
              type="range"
              min={1}
              max={3650}
              value={sliderDays}
              onChange={(e) => setSliderDays(Number(e.target.value))}
              className="w-full accent-zinc-900 dark:accent-zinc-100 cursor-pointer"
            />
          </div>

          <div className="flex items-center gap-3 pt-3 border-t border-zinc-100 dark:border-zinc-800">
            {userRole === "admin" && (
              <>
                <button
                  type="button"
                  onClick={handleSaveRetention}
                  disabled={isSavingRetention}
                  className="px-4 py-2 bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 rounded-lg text-xs font-semibold hover:opacity-90 disabled:opacity-50"
                >
                  {tx("Save Policy")}
                </button>
                <button
                  type="button"
                  onClick={handleRunSweep}
                  disabled={isSweeping}
                  className="px-4 py-2 border border-zinc-200 dark:border-zinc-800 hover:bg-zinc-100 dark:hover:bg-zinc-800 rounded-lg text-xs font-semibold disabled:opacity-50"
                >
                  {tx("Run Retention Sweep Now")}
                </button>
              </>
            )}
          </div>
        </section>
      )}

      {/* Tab 5: Webhooks */}
      {activeTab === "webhooks" && (
        <section className="p-6 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 flex flex-col gap-6 shadow-xs max-w-2xl">
          <div className="flex flex-col gap-1">
            <h3 className="font-bold text-sm text-zinc-900 dark:text-zinc-100">
              {tx("Approved Document Webhook Dispatcher")}
            </h3>
            <p className="text-xs text-zinc-500 leading-relaxed">
              {tx("Approved documents can be sent to your system as signed HTTPS requests (HMAC-SHA256). The server operator must enable delivery and allowlist the host.")}
            </p>
          </div>

          <div className="flex flex-col gap-2">
            <label className="text-xs font-semibold text-zinc-500">{tx("Webhook Target URL")}</label>
            <input
              type="text"
              placeholder={tx("https://hooks.your-company.ae/docintel")}
              value={webhookUrl}
              onChange={(e) => setWebhookUrl(e.target.value)}
              className="px-3 py-2 text-xs border border-zinc-200 dark:border-zinc-800 rounded-lg bg-zinc-50 dark:bg-zinc-950 font-medium outline-none"
            />
          </div>

          <div className="flex items-center gap-3">
            {userRole === "admin" && (
              <button
                type="button"
                onClick={handleSaveWebhook}
                disabled={isSavingWebhook}
                className="px-4 py-2 bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 rounded-lg text-xs font-semibold hover:opacity-90 disabled:opacity-50"
              >
                {tx("Save Webhook URL")}
              </button>
            )}
            <button
              type="button"
              onClick={handleTestWebhook}
              disabled={isTestingWebhook}
              className="px-4 py-2 border border-zinc-200 dark:border-zinc-800 hover:bg-zinc-100 dark:hover:bg-zinc-800 rounded-lg text-xs font-semibold hover:opacity-90 disabled:opacity-50 flex items-center gap-1.5"
            >
              <Send className="w-3.5 h-3.5" />
              <span>{tx("Test Webhook Dispatch")}</span>
            </button>
          </div>

          {webhookResult && (
            <div className="p-3 rounded-lg bg-zinc-100 dark:bg-zinc-800 text-xs">
              <span className="font-bold text-zinc-700 dark:text-zinc-300 block mb-1">
                {tx("Dispatch Result:")}
              </span>
              <pre className="text-[11px] text-zinc-600 dark:text-zinc-400 overflow-x-auto">
                {JSON.stringify(webhookResult, null, 2)}
              </pre>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
