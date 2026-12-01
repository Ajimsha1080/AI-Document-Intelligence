"use client";

import React, { useState, useEffect, useCallback } from "react";
import { useApp } from "@/context/AppContext";
import { DocumentItem, DocumentStatus } from "@/types";
import { api } from "@/lib/api";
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
  }, [selectedDocSummary?.id]);

  const totalCount = documents.length;
  const needsReviewDocs = documents.filter((d) => d.status === "needs_review");
  const approvedDocs = documents.filter((d) => d.status === "approved");
  const processingDocs = documents.filter((d) => d.status === "processing" || d.status === "queued");
  const rejectedDocs = documents.filter((d) => d.status === "rejected" || d.status === "failed");

  const straightThroughRate = totalCount > 0 ? Math.round((approvedDocs.length / totalCount) * 100) : 0;

  const filteredDocuments = documents.filter((d) => {
    if (inboxTypeFilter && d.documentType !== inboxTypeFilter) {
      if (!(inboxTypeFilter === "commercial_invoice" && d.documentType === "uae_trade_license")) {
        return false;
      }
    }
    if (inboxFilter === "all") return true;
    if (inboxFilter === "rejected" || inboxFilter === "failed") {
      return d.status === "rejected" || d.status === "failed";
    }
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
      if (filteredDocuments.length === 0) return;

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
  }, [filteredDocuments, selectedDoc?.id, setSelectedDocumentId, handleOpenReview]);

  const handleDelete = async (docId: string, e: React.MouseEvent) => {
    e.stopPropagation();
    if (confirm("Are you sure you want to hard delete this document and all extracted data?")) {
      try {
        await deleteDocument(docId);
      } catch {
        // Error toast already handled in AppContext
      }
    }
  };

  return (
    <div className="flex flex-col gap-6">
      {/* Top Banner / Metrics Cards (Matching v2/Command.dc.html) */}
      <section className="grid grid-cols-2 md:grid-cols-4 border border-zinc-200 dark:border-zinc-800 rounded-2xl bg-white dark:bg-zinc-900 divide-x divide-y md:divide-y-0 divide-zinc-200 dark:divide-zinc-800 shadow-xs overflow-hidden">
        <div className="p-5 sm:p-6 flex flex-col gap-2">
          <span className="text-xs sm:text-sm text-zinc-500 font-semibold uppercase tracking-wider">Total Ingested</span>
          <div className="flex items-baseline justify-between">
            <span className="text-3xl sm:text-4xl font-extrabold tracking-tight text-zinc-900 dark:text-zinc-50">{totalCount}</span>
            <div className="flex items-end gap-1.5 h-6" aria-hidden="true">
              {[40, 65, 45, 80, 95, 60, 85].map((h, i) => (
                <span key={i} className="w-1.5 bg-zinc-900/80 dark:bg-zinc-100/80 rounded-t" style={{ height: `${h}%` }} />
              ))}
            </div>
          </div>
          <span className="text-xs text-zinc-400 font-medium">All tenant documents</span>
        </div>

        <div className="p-5 sm:p-6 flex flex-col gap-2">
          <span className="text-xs sm:text-sm text-zinc-500 font-semibold uppercase tracking-wider">Needs Review</span>
          <div className="flex items-baseline justify-between">
            <span className="text-3xl sm:text-4xl font-extrabold tracking-tight text-amber-600 dark:text-amber-400">
              {needsReviewDocs.length}
            </span>
            <div className="flex items-end gap-1.5 h-6" aria-hidden="true">
              {[80, 50, 90, 70, 60, 85, 90].map((h, i) => (
                <span key={i} className="w-1.5 bg-amber-500/80 rounded-t" style={{ height: `${h}%` }} />
              ))}
            </div>
          </div>
          <span className="text-xs text-zinc-400 font-medium">Awaiting human review</span>
        </div>

        <div className="p-5 sm:p-6 flex flex-col gap-2">
          <span className="text-xs sm:text-sm text-zinc-500 font-semibold uppercase tracking-wider">Straight-Through</span>
          <div className="flex items-baseline justify-between">
            <span className="text-3xl sm:text-4xl font-extrabold tracking-tight text-zinc-900 dark:text-zinc-50">{straightThroughRate}%</span>
            <div className="flex items-end gap-1.5 h-6" aria-hidden="true">
              {[70, 75, 80, 85, 90, 88, 92].map((h, i) => (
                <span key={i} className="w-1.5 bg-zinc-900/80 dark:bg-zinc-100/80 rounded-t" style={{ height: `${h}%` }} />
              ))}
            </div>
          </div>
          <span className="text-xs text-zinc-400 font-medium">Zero touch auto-approved</span>
        </div>

        <div className="p-5 sm:p-6 flex flex-col gap-2">
          <span className="text-xs sm:text-sm text-zinc-500 font-semibold uppercase tracking-wider">Avg Processing P95</span>
          <div className="flex items-baseline justify-between">
            <span className="text-3xl sm:text-4xl font-extrabold tracking-tight text-zinc-900 dark:text-zinc-50">1.8s</span>
            <span className="text-xs font-semibold text-zinc-900 dark:text-zinc-100 bg-zinc-100 dark:bg-zinc-800 px-2.5 py-1 rounded-full">
              In-Country
            </span>
          </div>
          <span className="text-xs text-zinc-400 font-medium">Zero foreign egress</span>
        </div>
      </section>

      {/* Main Workspace Split: Table + Side Sheet */}
      <div className="flex flex-col lg:flex-row gap-6 items-start">
        {/* Left Column: Documents Table */}
        <div className="flex-1 w-full flex flex-col gap-3 min-w-0">
          {/* Filter Bar & Hotkey Hints */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-1.5 p-1 bg-zinc-100 dark:bg-zinc-800/80 rounded-xl text-sm font-medium">
              {[
                { id: "all", label: "All", count: totalCount },
                { id: "needs_review", label: "Needs Review", count: needsReviewDocs.length },
                { id: "approved", label: "Approved", count: approvedDocs.length },
                { id: "processing", label: "Processing", count: processingDocs.length },
                { id: "rejected", label: "Rejected", count: rejectedDocs.length },
              ].map((t) => (
                <button
                  key={t.id}
                  onClick={() => setInboxFilter(t.id as any)}
                  className={`px-3.5 py-2 rounded-lg transition flex items-center gap-2 cursor-pointer ${
                    inboxFilter === t.id || (t.id === "rejected" && inboxFilter === "failed")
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
                  title="Clear saved view filter"
                >
                  <span>{inboxTypeFilter.replace(/_/g, " ")}</span>
                  <X className="w-3 h-3" />
                </button>
              )}
            </div>

            <div className="hidden sm:flex items-center gap-2 text-xs sm:text-sm text-zinc-400">
              <span className="font-semibold bg-white dark:bg-zinc-900 px-1.5 py-0.5 rounded border border-zinc-200 dark:border-zinc-800">J</span>
              <span className="font-semibold bg-white dark:bg-zinc-900 px-1.5 py-0.5 rounded border border-zinc-200 dark:border-zinc-800">K</span>
              <span>navigate</span>
              <span className="font-semibold bg-white dark:bg-zinc-900 px-1.5 py-0.5 rounded border border-zinc-200 dark:border-zinc-800">↵</span>
              <span>open</span>
            </div>
          </div>

          {/* Table Container */}
          <div className="border border-zinc-200 dark:border-zinc-800 rounded-2xl bg-white dark:bg-zinc-900 overflow-hidden shadow-xs">
            <div className="overflow-x-auto">
              <div className="w-full min-w-0">
                <div className="grid grid-cols-12 gap-3 px-4 sm:px-5 py-3.5 text-xs sm:text-sm font-semibold text-zinc-500 bg-zinc-50/80 dark:bg-zinc-950/60 border-b border-zinc-200 dark:border-zinc-800 uppercase tracking-wider">
                  <span className="col-span-5 md:col-span-4">Document</span>
                  <span className="col-span-4 md:col-span-3">Status</span>
                  <span className="hidden sm:flex col-span-2">Confidence</span>
                  <span className="col-span-3 sm:col-span-3 text-end">Action</span>
                </div>

                <div className="divide-y divide-zinc-100 dark:divide-zinc-800/60">
                  {filteredDocuments.length === 0 ? (
                    <div className="p-16 text-center text-zinc-400 text-sm flex flex-col items-center gap-3">
                      <FileText className="w-10 h-10 text-zinc-300 dark:text-zinc-700" />
                      <span className="font-medium text-base">No documents found in this status.</span>
                      <button
                        onClick={() => setIsUploadModalOpen(true)}
                        className="mt-2 text-sm font-semibold text-zinc-900 dark:text-zinc-100 hover:underline"
                      >
                        + Upload your first document
                      </button>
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
                          <div className="col-span-5 md:col-span-4 flex flex-col min-w-0 gap-0.5">
                            <span className="font-semibold text-zinc-900 dark:text-zinc-100 text-sm sm:text-base truncate">
                              {doc.fileName}
                            </span>
                            <span className="text-xs text-zinc-400 font-medium truncate">
                              {doc.referenceNumber} · {doc.documentTypeNameEn}
                            </span>
                          </div>

                          {/* Status */}
                          <div className="col-span-4 md:col-span-3 flex items-center gap-2">
                            <span className={`w-2.5 h-2.5 rounded-full shrink-0 ${statusInfo.dot}`} />
                            <span className="font-medium text-xs sm:text-sm text-zinc-800 dark:text-zinc-200 truncate">
                              {statusInfo.text}
                            </span>
                          </div>

                          {/* Confidence Bar & Pct */}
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

                          {/* Quick Action Button */}
                          <div className="col-span-3 sm:col-span-3 flex items-center justify-end gap-1.5 shrink-0">
                            <button
                              type="button"
                              onClick={() => handleOpenReview(doc.id)}
                              className="px-2.5 py-1 rounded-lg bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 font-semibold hover:opacity-90 transition text-xs flex items-center gap-1 shadow-2xs shrink-0 cursor-pointer"
                            >
                              Review
                              <ArrowUpRight className="w-3 h-3" />
                            </button>
                            {userRole === "admin" && (
                              <button
                                type="button"
                                onClick={(e) => handleDelete(doc.id, e)}
                                className="p-1 text-zinc-400 hover:text-rose-600 transition shrink-0 cursor-pointer"
                                title="Delete document"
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
              <h3 className="font-bold text-base text-zinc-900 dark:text-zinc-100 truncate">
                {selectedDoc.fileName}
              </h3>
              <div className="flex items-center gap-2 mt-1">
                <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold border ${getStatusBadge(selectedDoc.status).chip}`}>
                  {getStatusBadge(selectedDoc.status).text}
                </span>
                <span className="text-xs text-zinc-500">{selectedDoc.documentTypeNameEn}</span>
              </div>
            </div>

            {/* Validation Callout / Alert */}
            {selectedDoc.validationErrors && selectedDoc.validationErrors.length > 0 ? (
              <div className="p-3 rounded-lg bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-800 text-amber-900 dark:text-amber-200 text-xs flex flex-col gap-1">
                <span className="font-bold flex items-center gap-1">
                  <AlertCircle className="w-3.5 h-3.5 text-amber-600 shrink-0" />
                  {selectedDoc.validationErrors.length} Issue(s) Requiring Attention
                </span>
                <span className="text-amber-800 dark:text-amber-300 text-[11px] leading-relaxed">
                  {selectedDoc.validationErrors[0].messageEn}
                </span>
              </div>
            ) : (
              <div className="p-3 rounded-lg bg-zinc-100 dark:bg-zinc-800/60 border border-zinc-200 dark:border-zinc-700 text-zinc-900 dark:text-zinc-100 text-xs flex items-center gap-2">
                <CheckCircle2 className="w-4 h-4 text-zinc-900 dark:text-zinc-100 shrink-0" />
                <span>All sovereign compliance and format rules passed.</span>
              </div>
            )}

            {/* Extracted Fields Summary */}
            <div className="flex flex-col border border-zinc-200 dark:border-zinc-800 rounded-lg overflow-hidden text-xs divide-y divide-zinc-100 dark:divide-zinc-800">
              {(selectedDoc.fields || []).slice(0, 4).map((f) => (
                <div key={f.id} className="p-2.5 flex items-center justify-between gap-2">
                  <span className="text-zinc-500">{f.nameEn}</span>
                  <span className="font-semibold text-zinc-900 dark:text-zinc-100 truncate max-w-[140px]">
                    {f.value || "null"}
                  </span>
                </div>
              ))}
            </div>

            {/* Timeline */}
            <div className="flex flex-col gap-2 text-xs">
              <span className="font-semibold text-zinc-500 text-[11px] uppercase tracking-wider">Audit Timeline</span>
              <div className="space-y-1.5 text-[11px] text-zinc-500 font-medium">
                {(() => {
                  const docLogs = auditLogs
                    .filter((l) => l.documentId === selectedDoc.id)
                    .slice(0, 3);
                  if (docLogs.length > 0) {
                    return docLogs.map((l) => (
                      <div key={l.id} className="flex gap-2">
                        <span className="text-zinc-400 shrink-0">
                          {l.timestamp ? new Date(l.timestamp).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "--:--"}
                        </span>
                        <span className="truncate">{l.action.replace(/_/g, " ")}</span>
                      </div>
                    ));
                  }
                  return (
                    <>
                      <div className="flex gap-2">
                        <span className="text-zinc-400 shrink-0">
                          {selectedDoc.uploadedAt
                            ? new Date(selectedDoc.uploadedAt).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
                            : "--:--"}
                        </span>
                        <span>Ingested into sovereign boundary</span>
                      </div>
                      <div className="flex gap-2">
                        <span className="text-zinc-400 shrink-0">
                          {selectedDoc.processedAt
                            ? new Date(selectedDoc.processedAt).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
                            : "--:--"}
                        </span>
                        <span>Status: {selectedDoc.status.replace("_", " ")}</span>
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
                <span>Open in Review Workspace</span>
                <ChevronRight className="w-4 h-4" />
              </button>
            </div>
          </aside>
        )}
      </div>
    </div>
  );
}
