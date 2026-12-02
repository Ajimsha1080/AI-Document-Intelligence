"use client";

import React, { useState, useEffect, useCallback } from "react";
import { useApp } from "@/context/AppContext";
import { tx } from "@/lib/i18n";
import { DocumentItem, DocumentStatus } from "@/types";
import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/utils";
import { ArrowUpRight, CheckCircle2, AlertCircle, FileText, ChevronRight, Trash2, X } from "lucide-react";

export function CommandCenterScreen() {
  const {
    documents,
    selectedDocumentId,
    setSelectedDocumentId,
    setCurrentScreen,
    language,
    userRole,
    deleteDocument,
    setIsUploadModalOpen,
    inboxFilter,
    setInboxFilter,
    inboxTypeFilter,
    setInboxTypeFilter,
    auditLogs,
    stats,
    documentsLoaded,
    isUploadModalOpen,
    isCommandPaletteOpen,
  } = useApp();

  const [detailedSelectedDoc, setDetailedSelectedDoc] = useState<DocumentItem | null>(null);

  const selectedDocSummary = documents.find((d) => d.id === selectedDocumentId) || documents[0];
  const selectedDoc =
    detailedSelectedDoc && detailedSelectedDoc.id === selectedDocSummary?.id
      ? detailedSelectedDoc
      : selectedDocSummary;

  useEffect(() => {
    if (!selectedDocSummary?.id) return;
    let isMounted = true;
    api.documents
      .get(selectedDocSummary.id)
      .then((full) => {
        if (isMounted && full) setDetailedSelectedDoc(full);
      })
      .catch(() => {});
    return () => {
      isMounted = false;
    };
  }, [selectedDocSummary?.id, selectedDocSummary?.status, selectedDocSummary?.processedAt]);

  const countOf = (...keys: DocumentStatus[]) =>
    stats
      ? keys.reduce((sum, k) => sum + (stats.by_status[k] || 0), 0)
      : documents.filter((d) => keys.includes(d.status)).length;
  const totalCount = stats?.total ?? documents.length;
  const needsReviewCount = countOf("needs_review");
  const approvedCount = countOf("approved");
  const processingCount = countOf("processing", "queued");
  const rejectedCount = countOf("rejected");
  const failedCount = countOf("failed");
  const straightThrough = stats?.straight_through_rate == null ? "–" : `${Math.round(stats.straight_through_rate * 100)}%`;
  const p95 = stats?.p95_processing_ms == null ? "–" : `${(stats.p95_processing_ms / 1000).toFixed(1)}s`;

  const filteredDocuments = documents.filter((d) => {
    if (inboxTypeFilter && d.documentType !== inboxTypeFilter) return false;
    if (inboxFilter === "all") return true;
    if (inboxFilter === "processing") {
      return d.status === "processing" || d.status === "queued";
    }
    return d.status === inboxFilter;
  });

  const getStatusBadge = (status: DocumentStatus) => {
    switch (status) {
      case "approved":
        return {
          dot: "bg-zinc-900 dark:bg-zinc-100",
          text: language === "ar" ? "معتمد" : "Approved",
          chip: "text-zinc-900 bg-zinc-100 border-zinc-300 dark:bg-zinc-800 dark:text-zinc-100 dark:border-zinc-700",
        };
      case "needs_review":
        return {
          dot: "bg-amber-500",
          text: language === "ar" ? "بحاجة للمراجعة" : "Needs review",
          chip: "text-amber-800 bg-amber-50 border-amber-200 dark:bg-amber-950/40 dark:text-amber-300 dark:border-amber-800",
        };
      case "processing":
      case "queued":
        return {
          dot: "bg-blue-500 animate-pulse",
          text: language === "ar" ? "قيد المعالجة" : "Processing",
          chip: "text-blue-700 bg-blue-50 border-blue-200 dark:bg-blue-950/40 dark:text-blue-300 dark:border-blue-800",
        };
      case "failed":
        return {
          dot: "bg-rose-500",
          text: language === "ar" ? "فشلت المعالجة" : "Failed",
          chip: "text-rose-700 bg-rose-50 border-rose-200 dark:bg-rose-950/40 dark:text-rose-300 dark:border-rose-800",
        };
      default:
        return {
          dot: "bg-rose-500",
          text: language === "ar" ? "مرفوض" : "Rejected",
          chip: "text-rose-700 bg-rose-50 border-rose-200 dark:bg-rose-950/40 dark:text-rose-300 dark:border-rose-800",
        };
    }
  };

  const handleOpenReview = useCallback((docId: string) => {
    setSelectedDocumentId(docId);
    setCurrentScreen("review");
  }, [setCurrentScreen, setSelectedDocumentId]);

  // J / K / Enter keyboard navigation in Inbox
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.tagName === "SELECT" || target.isContentEditable)) {
        return;
      }
      if (filteredDocuments.length === 0 || isUploadModalOpen || isCommandPaletteOpen) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      // Enter on a focused button must press that button
      if (e.key === "Enter" && target?.closest("button, a, [role=menu]")) return;

      const idx = filteredDocuments.findIndex((d) => d.id === selectedDoc?.id);
      if (e.key === "j" || e.key === "J") {
        e.preventDefault();
        const nextIdx = idx < filteredDocuments.length - 1 ? idx + 1 : 0;
        setSelectedDocumentId(filteredDocuments[nextIdx].id);
      } else if (e.key === "k" || e.key === "K") {
        e.preventDefault();
        const prevIdx = idx > 0 ? idx - 1 : filteredDocuments.length - 1;
        setSelectedDocumentId(filteredDocuments[prevIdx].id);
      } else if (e.key === "Enter" && selectedDoc?.id) {
        e.preventDefault();
        handleOpenReview(selectedDoc.id);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [filteredDocuments, selectedDoc?.id, setSelectedDocumentId, handleOpenReview, isUploadModalOpen, isCommandPaletteOpen]);

  const handleDelete = async (docId: string, e: React.MouseEvent) => {
    e.stopPropagation();
    if (confirm(tx("Are you sure you want to hard delete this document and all extracted data?"))) {
      try {
        await deleteDocument(docId);
      } catch {
        // Error toast already handled in AppContext
      }
    }
  };

  return (
    <div className="flex flex-col gap-6">
      {/* Measured metrics */}
      <section className="grid grid-cols-2 md:grid-cols-4 border border-zinc-200 dark:border-zinc-800 rounded-2xl bg-white dark:bg-zinc-900 divide-x divide-y md:divide-y-0 rtl:divide-x-reverse divide-zinc-200 dark:divide-zinc-800 shadow-xs overflow-hidden">
        {[
          { label: language === "ar" ? "إجمالي المستندات" : "Total documents", value: totalCount, note: language === "ar" ? "كل المستندات" : "All tenant documents" },
          { label: language === "ar" ? "بحاجة للمراجعة" : "Needs review", value: needsReviewCount, note: language === "ar" ? "بانتظار مراجع" : "Awaiting human review", amber: true },
          { label: language === "ar" ? "اعتماد تلقائي" : "Straight-through", value: straightThrough, note: stats ? (language === "ar" ? `${stats.auto_approved} من ${stats.processed} بدون تدخل` : `${stats.auto_approved} of ${stats.processed} approved with no review`) : "" },
          { label: language === "ar" ? "زمن المعالجة P95" : "Processing time P95", value: p95, note: language === "ar" ? "مقاس على هذا الخادم" : "Measured on this server" },
        ].map((m) => (
          <div key={m.label} className="p-5 sm:p-6 flex flex-col gap-2">
            <span className="text-xs sm:text-sm text-zinc-500 font-semibold">{m.label}</span>
            <span className={`text-3xl sm:text-4xl font-extrabold tracking-tight ${m.amber ? "text-amber-600 dark:text-amber-400" : "text-zinc-900 dark:text-zinc-50"}`}>
              {m.value}
            </span>
            <span className="text-xs text-zinc-400 font-medium">{m.note}</span>
          </div>
        ))}
      </section>

      {/* Main Workspace Split: Table + Side Sheet */}
      <div className="flex flex-col lg:flex-row gap-6 items-start">
        {/* Left Column: Documents Table */}
        <div className="flex-1 w-full flex flex-col gap-3 min-w-0">
          {/* Filter Bar & Hotkey Hints */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-1.5 p-1 bg-zinc-100 dark:bg-zinc-800/80 rounded-xl text-sm font-medium">
              {[
                { id: "all", label: tx("All"), count: totalCount },
                { id: "needs_review", label: tx("Needs Review"), count: needsReviewCount },
                { id: "approved", label: tx("Approved"), count: approvedCount },
                { id: "processing", label: tx("Processing"), count: processingCount },
                { id: "rejected", label: tx("Rejected"), count: rejectedCount },
                { id: "failed", label: tx("Failed"), count: failedCount },
              ].map((t) => (
                <button
                  key={t.id}
                  onClick={() => setInboxFilter(t.id as any)}
                  className={`px-3.5 py-2 rounded-lg transition flex items-center gap-2 cursor-pointer ${
                    inboxFilter === t.id
                      ? "bg-white dark:bg-zinc-900 text-zinc-900 dark:text-zinc-50 shadow-xs font-semibold"
                      : "text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-100"
                  }`}
                >
                  <span>{t.label}</span>
                  <span className="text-xs font-semibold text-zinc-400">{t.count}</span>
                </button>
              ))}
              {inboxTypeFilter && (
                <button
                  type="button"
                  onClick={() => setInboxTypeFilter(null)}
                  className="ml-1 px-2.5 py-1.5 rounded-lg bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 text-xs font-semibold flex items-center gap-1 cursor-pointer"
                  title={tx("Clear saved view filter")}
                >
                  <span>{inboxTypeFilter.replace(/_/g, " ")}</span>
                  <X className="w-3 h-3" />
                </button>
              )}
            </div>

            <div className="hidden sm:flex items-center gap-2 text-xs sm:text-sm text-zinc-400">
              <span className="font-semibold bg-white dark:bg-zinc-900 px-1.5 py-0.5 rounded border border-zinc-200 dark:border-zinc-800">J</span>
              <span className="font-semibold bg-white dark:bg-zinc-900 px-1.5 py-0.5 rounded border border-zinc-200 dark:border-zinc-800">K</span>
              <span>{tx("navigate")}</span>
              <span className="font-semibold bg-white dark:bg-zinc-900 px-1.5 py-0.5 rounded border border-zinc-200 dark:border-zinc-800">↵</span>
              <span>{tx("open")}</span>
            </div>
          </div>

          {/* Table Container */}
          <div className="border border-zinc-200 dark:border-zinc-800 rounded-2xl bg-white dark:bg-zinc-900 overflow-hidden shadow-xs">
            <div className="overflow-x-auto">
              <div className="w-full min-w-0">
                <div className="grid grid-cols-12 gap-3 px-4 sm:px-5 py-3.5 text-xs sm:text-sm font-semibold text-zinc-500 bg-zinc-50/80 dark:bg-zinc-950/60 border-b border-zinc-200 dark:border-zinc-800 uppercase tracking-wider">
                  <span className="col-span-5 sm:col-span-4">{tx("Document")}</span>
                  <span className="col-span-3">{tx("Status")}</span>
                  <span className="hidden sm:flex col-span-2">{tx("Confidence")}</span>
                  <span className="col-span-4 sm:col-span-3 text-end">{tx("Action")}</span>
                </div>

                <div className="divide-y divide-zinc-100 dark:divide-zinc-800/60">
                  {filteredDocuments.length === 0 ? (
                    <div className="p-16 text-center text-zinc-400 text-sm flex flex-col items-center gap-3">
                      <FileText className="w-10 h-10 text-zinc-300 dark:text-zinc-700" />
                      <span className="font-medium text-base">{documentsLoaded ? tx("No documents here.") : tx("Loading documents...")}</span>
                      {userRole !== "viewer" && documentsLoaded && (
                        <button
                          type="button"
                          onClick={() => setIsUploadModalOpen(true)}
                          className="mt-2 text-sm font-semibold text-zinc-900 dark:text-zinc-100 hover:underline"
                        >
                          {tx("+ Upload a document")}
                        </button>
                      )}
                    </div>
                  ) : (
                    filteredDocuments.map((doc) => {
                      const statusInfo = getStatusBadge(doc.status);
                      const isSelected = selectedDoc?.id === doc.id;
                      const confPct = Math.round((doc.overallConfidence || 0) * 100);

                      return (
                        <div
                          key={doc.id}
                          onClick={() => setSelectedDocumentId(doc.id)}
                          className={`grid grid-cols-12 gap-3 px-4 sm:px-5 py-3.5 items-center text-sm cursor-pointer transition ${
                            isSelected
                              ? "bg-zinc-50 dark:bg-zinc-800/60 border-s-4 border-zinc-900 dark:border-zinc-100"
                              : "hover:bg-zinc-50/60 dark:hover:bg-zinc-800/30"
                          }`}
                        >
                          {/* Document Name & Type */}
                          <div className="col-span-5 sm:col-span-4 flex flex-col min-w-0 gap-0.5">
                            <span dir="auto" className="font-semibold text-zinc-900 dark:text-zinc-100 text-sm sm:text-base truncate rtl:text-right">
                              {doc.fileName}
                            </span>
                            <span className="text-xs text-zinc-400 font-medium truncate">
                              {doc.referenceNumber} · {language === "ar" ? doc.documentTypeNameAr || doc.documentTypeNameEn : doc.documentTypeNameEn}
                            </span>
                          </div>

                          {/* Status */}
                          <div className="col-span-3 flex items-center gap-2 min-w-0">
                            <span className={`w-2.5 h-2.5 rounded-full shrink-0 ${statusInfo.dot}`} />
                            <span className="font-medium text-xs sm:text-sm text-zinc-800 dark:text-zinc-200 truncate">
                              {statusInfo.text}
                            </span>
                          </div>

                          {/* Confidence: meaningless for a document that matched no form, so none is shown */}
                          {doc.documentType === "unknown" ? (
                            <div
                              className="hidden sm:flex col-span-2 items-center text-xs font-medium text-zinc-400"
                              title={tx("Not a standard form: no fields to score")}
                            >
                              {tx("Unstructured")}
                            </div>
                          ) : (
                          <div className="hidden sm:flex col-span-2 items-center gap-2">
                            <div className="flex-1 bg-zinc-200 dark:bg-zinc-800 h-2 rounded-full overflow-hidden">
                              <div
                                className={`h-full rounded-full transition-all ${
                                  confPct >= 85
                                    ? "bg-zinc-900 dark:bg-zinc-100"
                                    : confPct >= 65
                                    ? "bg-amber-500"
                                    : "bg-rose-500"
                                }`}
                                style={{ width: `${confPct}%` }}
                              />
                            </div>
                            <span className="font-bold text-zinc-600 dark:text-zinc-400 text-xs">{confPct}%</span>
                          </div>
                          )}

                          {/* Quick Action Button */}
                          <div className="col-span-4 sm:col-span-3 flex items-center justify-end gap-1.5 shrink-0">
                            <button
                              type="button"
                              onClick={() => handleOpenReview(doc.id)}
                              className="px-2.5 py-1 rounded-lg bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 font-semibold hover:opacity-90 transition text-xs flex items-center gap-1 shadow-2xs shrink-0 cursor-pointer"
                            >
                              {tx("Review")}
                              <ArrowUpRight className="w-3 h-3" />
                            </button>
                            {userRole === "admin" && (
                              <button
                                type="button"
                                onClick={(e) => handleDelete(doc.id, e)}
                                className="p-1 text-zinc-400 hover:text-rose-600 transition shrink-0 cursor-pointer"
                                title={tx("Delete document")}
                              >
                                <Trash2 className="w-3.5 h-3.5" />
                              </button>
                            )}
                          </div>
                        </div>
                      );
                })
              )}
            </div>
              </div>
            </div>
          </div>
        </div>

        {/* Right Column: Selected Document Side Sheet (Matching v2/Command.dc.html) */}
        {selectedDoc && (
          <aside className="w-full lg:w-72 xl:w-80 shrink-0 border border-zinc-200 dark:border-zinc-800 rounded-xl bg-white dark:bg-zinc-900 p-5 flex flex-col gap-4 shadow-xs sticky top-20">
            <div className="flex flex-col gap-1">
              <span className="text-[11px] font-medium text-zinc-400">{selectedDoc.referenceNumber}</span>
              <h3 dir="auto" className="font-bold text-base text-zinc-900 dark:text-zinc-100 truncate rtl:text-right">
                {selectedDoc.fileName}
              </h3>
              <div className="flex items-center gap-2 mt-1">
                <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold border ${getStatusBadge(selectedDoc.status).chip}`}>
                  {getStatusBadge(selectedDoc.status).text}
                </span>
                <span className="text-xs text-zinc-500">{language === "ar" ? selectedDoc.documentTypeNameAr || selectedDoc.documentTypeNameEn : selectedDoc.documentTypeNameEn}</span>
              </div>
            </div>

            {/* Validation Callout / Alert */}
            {selectedDoc.validationErrors && selectedDoc.validationErrors.length > 0 ? (
              <div className="p-3 rounded-lg bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-800 text-amber-900 dark:text-amber-200 text-xs flex flex-col gap-1">
                <span className="font-bold flex items-center gap-1">
                  <AlertCircle className="w-3.5 h-3.5 text-amber-600 shrink-0" />
                  {selectedDoc.validationErrors.length} {tx("Issue(s) Requiring Attention")}
                </span>
                <span className="text-amber-800 dark:text-amber-300 text-[11px] leading-relaxed">
                  {language === "ar" ? selectedDoc.validationErrors[0].messageAr : selectedDoc.validationErrors[0].messageEn}
                </span>
              </div>
            ) : (selectedDoc.validationResults || []).length > 0 ? (
              <div className="p-3 rounded-lg bg-zinc-100 dark:bg-zinc-800/60 border border-zinc-200 dark:border-zinc-700 text-zinc-900 dark:text-zinc-100 text-xs flex items-center gap-2">
                <CheckCircle2 className="w-4 h-4 text-zinc-900 dark:text-zinc-100 shrink-0" />
                <span>{tx("All validation rules passed.")}</span>
              </div>
            ) : null}

            {/* Extracted Fields Summary */}
            <div className="flex flex-col border border-zinc-200 dark:border-zinc-800 rounded-lg overflow-hidden text-xs divide-y divide-zinc-100 dark:divide-zinc-800">
              {(selectedDoc.fields || []).slice(0, 4).map((f) => (
                <div key={f.id} className="p-2.5 flex items-center justify-between gap-2">
                  <span className="text-zinc-500">{language === "ar" ? f.nameAr : f.nameEn}</span>
                  <span className="font-semibold text-zinc-900 dark:text-zinc-100 truncate max-w-[140px]">
                    {f.value || tx("Not found")}
                  </span>
                </div>
              ))}
            </div>

            {/* Timeline */}
            <div className="flex flex-col gap-2 text-xs">
              <span className="font-semibold text-zinc-500 text-[11px] uppercase tracking-wider">{tx("Audit Timeline")}</span>
              <div className="space-y-1.5 text-[11px] text-zinc-500 font-medium">
                {(() => {
                  const docLogs = auditLogs
                    .filter((l) => l.documentId === selectedDoc.id)
                    .slice(0, 3);
                  if (docLogs.length > 0) {
                    return docLogs.map((l) => (
                      <div key={l.id} className="flex gap-2">
                        <span className="text-zinc-400 shrink-0">
                          {formatDateTime(l.timestamp)}
                        </span>
                        <span className="truncate">{tx(l.action.replace(/_/g, " "))}</span>
                      </div>
                    ));
                  }
                  return (
                    <>
                      <div className="flex gap-2">
                        <span className="text-zinc-400 shrink-0">
                          {formatDateTime(selectedDoc.uploadedAt, "time")}
                        </span>
                        <span>{tx("Uploaded")}</span>
                      </div>
                      <div className="flex gap-2">
                        <span className="text-zinc-400 shrink-0">
                          {formatDateTime(selectedDoc.processedAt, "time")}
                        </span>
                        <span>{tx("Status:")} {tx(selectedDoc.status.replace(/_/g, " "))}</span>
                      </div>
                    </>
                  );
                })()}
              </div>
            </div>

            {/* CTA Button */}
            <div className="pt-2 border-t border-zinc-100 dark:border-zinc-800">
              <button
                type="button"
                onClick={() => handleOpenReview(selectedDoc.id)}
                className="w-full py-2.5 px-4 rounded-lg bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 font-semibold text-xs hover:opacity-90 transition flex items-center justify-center gap-1.5 shadow-xs"
              >
                <span>{tx("Open in Review Workspace")}</span>
                <ChevronRight className="w-4 h-4" />
              </button>
            </div>
          </aside>
        )}
      </div>
    </div>
  );
}
