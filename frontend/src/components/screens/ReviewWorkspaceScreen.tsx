"use client";

import React, { useState, useEffect, useCallback, useMemo } from "react";
import { useApp } from "@/context/AppContext";
import { tx } from "@/lib/i18n";
import { ExtractedField } from "@/types";
import { api } from "@/lib/api";
import { downloadBlob } from "@/lib/utils";
import { ArrowLeft, CheckCircle2, AlertTriangle, RotateCw, Check, X, Download } from "lucide-react";

export function ReviewWorkspaceScreen() {
  const {
    language,
    documents,
    selectedDocumentId,
    setSelectedDocumentId,
    setCurrentScreen,
    updateDocumentField,
    approveDocument,
    rejectDocument,
    showToast,
    userRole,
    activeFieldKey,
    setActiveFieldKey,
    refreshDocuments,
    reprocessDocument,
    schemas,
    isUploadModalOpen,
    isCommandPaletteOpen,
  } = useApp();
  const canReview = userRole === "admin" || userRole === "reviewer";

  const doc = documents.find((d) => d.id === selectedDocumentId) || documents[0];

  const [detailedDoc, setDetailedDoc] = useState<any>(null);
  const [isLoadingDetails, setIsLoadingDetails] = useState<boolean>(false);
  const [isForceModalOpen, setIsForceModalOpen] = useState<boolean>(false);
  const [forceReason, setForceReason] = useState<string>("");
  const [isRejectModalOpen, setIsRejectModalOpen] = useState<boolean>(false);
  const [rejectReason, setRejectReason] = useState<string>("");
  const [newType, setNewType] = useState<string>("auto");
  const [previewError, setPreviewError] = useState<string | null>(null);

  const [editingKey, setEditingKey] = useState<string | null>(null);
  const [editValue, setEditValue] = useState<string>("");
  const [rotation, setRotation] = useState<number>(0);
  const [currentPage, setCurrentPage] = useState<number>(1);
  const [isApproving, setIsApproving] = useState<boolean>(false);
  const [isRejecting, setIsRejecting] = useState<boolean>(false);
  const [blobUrl, setBlobUrl] = useState<string | null>(null);
  const [isLoadingFile, setIsLoadingFile] = useState<boolean>(false);

  // Reset page, rotation, and cached detailed doc when switching documents
  useEffect(() => {
    setDetailedDoc(null);
    setCurrentPage(1);
    setRotation(0);
    setEditingKey(null);
    setIsForceModalOpen(false);
    setIsRejectModalOpen(false);
    setForceReason("");
    setRejectReason("");
    setNewType("auto");
  }, [doc?.id]);

  // Fetch full document details (fields, validation results, pages)
  useEffect(() => {
    if (!doc?.id) return;
    let isMounted = true;
    setIsLoadingDetails(true);

    api.documents.get(doc.id)
      .then((fullDoc) => {
        if (isMounted && fullDoc) {
          setDetailedDoc(fullDoc);
        }
      })
      .catch((err) => {
        console.warn("Could not load full document details:", err);
      })
      .finally(() => {
        if (isMounted) setIsLoadingDetails(false);
      });

    return () => {
      isMounted = false;
    };
    // Reload when the pipeline or another reviewer changes the document
  }, [doc?.id, doc?.status, doc?.processedAt]);

  const currentDoc = (detailedDoc && detailedDoc.id === doc?.id) ? detailedDoc : doc;
  const totalPages = Math.max(1, currentDoc?.pageCount || 1);

  // Auto-refresh when document is processing or queued
  useEffect(() => {
    if (!doc?.id) return;
    if (currentDoc?.status !== "processing" && currentDoc?.status !== "queued") return;

    const timer = setInterval(async () => {
      try {
        const fullDoc = await api.documents.get(doc.id);
        if (fullDoc) {
          setDetailedDoc(fullDoc);
          if (fullDoc.status !== "processing" && fullDoc.status !== "queued") {
            clearInterval(timer);
            refreshDocuments();
          }
        }
      } catch {}
    }, 1500);

    return () => clearInterval(timer);
  }, [doc?.id, currentDoc?.status, refreshDocuments]);

  useEffect(() => {
    if (!doc?.id) return;
    let activeUrl: string | null = null;
    let isMounted = true;
    setIsLoadingFile(true);
    setPreviewError(null);

    api.documents.getPreviewBlobUrl(doc.id, currentPage)
      .then((url) => {
        if (!isMounted) {
          URL.revokeObjectURL(url);
          return;
        }
        activeUrl = url;
        setBlobUrl(url);
      })
      .catch((err) => {
        if (isMounted) {
          setBlobUrl(null);
          setPreviewError(err.message || null);
        }
      })
      .finally(() => {
        if (isMounted) setIsLoadingFile(false);
      });

    return () => {
      isMounted = false;
      if (activeUrl) {
        URL.revokeObjectURL(activeUrl);
      }
    };
  }, [doc?.id, currentPage]);

  const needsReviewList = useMemo(
    () => documents.filter((d) => d.status === "needs_review"),
    [documents]
  );
  const currentIndex = needsReviewList.findIndex((d) => d.id === doc?.id);

  const handlePrevDoc = () => {
    if (currentIndex > 0) {
      setSelectedDocumentId(needsReviewList[currentIndex - 1].id);
    }
  };

  const handleNextDoc = () => {
    if (currentIndex < needsReviewList.length - 1) {
      setSelectedDocumentId(needsReviewList[currentIndex + 1].id);
    }
  };

  const startEdit = useCallback((field: ExtractedField) => {
    setEditingKey(field.key);
    setEditValue(field.value || "");
    setActiveFieldKey(field.key);
  }, [setActiveFieldKey]);

  const saveEdit = async (fieldKey: string) => {
    if (!currentDoc?.id) return;
    try {
      await updateDocumentField(currentDoc.id, fieldKey, editValue);
      // Reload full document details to get updated validation results from backend
      try {
        const fullDoc = await api.documents.get(currentDoc.id);
        if (fullDoc) setDetailedDoc(fullDoc);
      } catch {}
      setEditingKey(null);
    } catch {
      // Error toast already handled in AppContext
    }
  };

  // Real validation results from detailed document
  const validationResults = currentDoc?.validationResults || (currentDoc?.validationErrors || []).map((e: any) => ({
    id: e.id,
    ruleName: e.ruleName || "Validation Check",
    passed: false,
    severity: e.severity,
    message: e.messageEn,
    messageAr: e.messageAr,
  }));
  const passedChecksCount = validationResults.filter((c: any) => c.passed).length;
  const failedErrorChecks = validationResults.filter((c: any) => !c.passed && c.severity === "error");

  const hasFailedErrors =
    failedErrorChecks.length > 0 ||
    (currentDoc?.validationErrors || []).some((e: any) => e.severity === "error" && !e.isResolved);

  const isApproved = currentDoc?.status === "approved";
  const isRejected = currentDoc?.status === "rejected";
  const isFailed = currentDoc?.status === "failed";
  const isProcessing = currentDoc?.status === "processing" || currentDoc?.status === "queued";
  const canApprove = canReview && (userRole === "admin" || !hasFailedErrors) && currentDoc?.status === "needs_review";
  const canReject = canReview && (currentDoc?.status === "needs_review" || isApproved);
  const canEdit = canReview && currentDoc?.status === "needs_review";
  const canReprocess = canReview && (currentDoc?.status === "needs_review" || isFailed || isRejected);

  const handleApprove = useCallback(async (forceOverride = false) => {
    if (!currentDoc?.id) return;

    if (isProcessing) {
      showToast("info", "Document is still being processed by the AI pipeline. Please wait a moment.", "المستند قيد المعالجة الآلية حالياً، يرجى الانتظار");
      return;
    }

    if (currentDoc.status !== "needs_review") return;

    if (hasFailedErrors && !forceOverride) {
      if (userRole === "admin") {
        setIsForceModalOpen(true);
        return;
      } else {
        showToast("error", "Cannot approve document with unresolved errors.", "لا يمكن اعتماد المستند مع وجود أخطاء");
        return;
      }
    }

    setIsApproving(true);
    try {
      await approveDocument(currentDoc.id, forceOverride, forceOverride ? forceReason : undefined);
      setIsForceModalOpen(false);
      // Reload full document to reflect approved state
      try {
        const fullDoc = await api.documents.get(currentDoc.id);
        if (fullDoc) setDetailedDoc(fullDoc);
      } catch {}

      // Go to next review doc if available
      if (currentIndex >= 0 && currentIndex < needsReviewList.length - 1) {
        setSelectedDocumentId(needsReviewList[currentIndex + 1].id);
      }
    } catch {
      // Toast notification is already handled by approveDocument in AppContext
    } finally {
      setIsApproving(false);
    }
  }, [currentDoc?.id, currentDoc?.status, isProcessing, hasFailedErrors, userRole, approveDocument, forceReason, currentIndex, needsReviewList, setSelectedDocumentId, showToast]);

  const handleReject = useCallback(async () => {
    if (!currentDoc?.id || !canReject) return;
    setIsRejecting(true);
    try {
      await rejectDocument(currentDoc.id, rejectReason.trim());
      setIsRejectModalOpen(false);
      try {
        const fullDoc = await api.documents.get(currentDoc.id);
        if (fullDoc) setDetailedDoc(fullDoc);
      } catch {}
      if (currentIndex >= 0 && currentIndex < needsReviewList.length - 1) {
        setSelectedDocumentId(needsReviewList[currentIndex + 1].id);
      }
    } catch {
      // Toast notification is already handled by rejectDocument in AppContext
    } finally {
      setIsRejecting(false);
    }
  }, [currentDoc?.id, canReject, rejectReason, rejectDocument, currentIndex, needsReviewList, setSelectedDocumentId]);

  // Wire review workspace hotkeys (A Approve, R Reject, E Edit)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (isForceModalOpen || isRejectModalOpen || isUploadModalOpen || isCommandPaletteOpen || editingKey || !currentDoc) return;
      const target = e.target as HTMLElement | null;
      if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.tagName === "SELECT" || target.isContentEditable)) {
        return;
      }
      if (e.metaKey || e.ctrlKey || e.altKey) return;

      const key = e.key.toLowerCase();
      if (e.key === "ArrowLeft" && totalPages > 1) {
        e.preventDefault();
        setCurrentPage((p) => Math.max(1, p - 1));
      } else if (e.key === "ArrowRight" && totalPages > 1) {
        e.preventDefault();
        setCurrentPage((p) => Math.min(totalPages, p + 1));
      } else if (key === "a" && canApprove && !isApproving) {
        e.preventDefault();
        handleApprove(false);
      } else if (key === "r" && canReject && !isRejecting) {
        e.preventDefault();
        setIsRejectModalOpen(true);
      } else if (key === "e" && canEdit && (currentDoc.fields || []).length > 0) {
        e.preventDefault();
        const activeField =
          currentDoc.fields.find((f: any) => f.key === activeFieldKey) || currentDoc.fields[0];
        if (activeField) startEdit(activeField);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isForceModalOpen, isRejectModalOpen, isUploadModalOpen, isCommandPaletteOpen, editingKey, currentDoc, totalPages, canApprove, canReject, canEdit, isApproving, isRejecting, activeFieldKey, handleApprove, startEdit]);

  const handleReprocess = async () => {
    if (!currentDoc?.id) return;
    try {
      await reprocessDocument(currentDoc.id, newType);
      const fullDoc = await api.documents.get(currentDoc.id);
      if (fullDoc) setDetailedDoc(fullDoc);
    } catch {
      // Toast handled in AppContext
    }
  };

  const handleExport = async (format: "csv" | "json") => {
    try {
      downloadBlob(await api.documents.export(currentDoc.id, format), `${currentDoc.referenceNumber}.${format}`);
    } catch (err: any) {
      showToast("error", err.message || "Export failed", "تعذر التصدير");
    }
  };

  if (!doc) {
    return (
      <div className="p-12 text-center text-zinc-500 flex flex-col items-center gap-3">
        <span>{tx("No document selected for review.")}</span>
        <button
          onClick={() => setCurrentScreen("command")}
          className="px-4 py-2 bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 rounded-lg text-xs font-semibold"
        >
          {tx("Return to Inbox")}
        </button>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-4 -mt-2">
      {/* Top Header Bar (Matching v2/ReviewPro.dc.html) */}
      <div className="flex flex-wrap items-center justify-between gap-3 p-3 bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 rounded-xl shadow-xs">
        <div className="flex items-center gap-3">
          <button
            onClick={() => setCurrentScreen("command")}
            className="flex items-center gap-1.5 text-xs font-semibold text-zinc-600 dark:text-zinc-400 hover:text-zinc-900 dark:hover:text-zinc-100 transition"
          >
            <ArrowLeft className="w-3.5 h-3.5" />
            <span>{tx("Inbox")}</span>
          </button>
          <span className="text-zinc-300 dark:text-zinc-700">/</span>
          <span dir="auto" className="font-bold text-sm text-zinc-900 dark:text-zinc-100 truncate max-w-xs">
            {currentDoc.fileName}
          </span>
          <span className="text-xs text-zinc-400 font-medium">{currentDoc.referenceNumber}</span>
          <span
            className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
              currentDoc.status === "approved"
                ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
                : currentDoc.status === "needs_review"
                ? "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300"
                : "bg-zinc-100 text-zinc-800 dark:bg-zinc-800 dark:text-zinc-300"
            }`}
          >
            {tx(currentDoc.status.replace(/_/g, " "))}
          </span>
        </div>

        {/* Queue Navigator */}
        <div className="flex items-center gap-3 text-xs text-zinc-500">
          <span>
            {currentIndex >= 0 ? tx("{0} of {1} in queue", currentIndex + 1, needsReviewList.length) : tx("All documents")}
          </span>
          <div className="flex items-center gap-1">
            <button
              onClick={handlePrevDoc}
              disabled={currentIndex <= 0}
              className="p-1.5 rounded-md border border-zinc-200 dark:border-zinc-800 hover:bg-zinc-100 dark:hover:bg-zinc-800 disabled:opacity-40"
            >
              ↑
            </button>
            <button
              onClick={handleNextDoc}
              disabled={currentIndex < 0 || currentIndex >= needsReviewList.length - 1}
              className="p-1.5 rounded-md border border-zinc-200 dark:border-zinc-800 hover:bg-zinc-100 dark:hover:bg-zinc-800 disabled:opacity-40"
            >
              ↓
            </button>
          </div>
        </div>
      </div>

      {/* Main Split: Left Document Viewer / Right Fields & Checks */}
      <div className="flex flex-col lg:flex-row gap-5 items-stretch min-h-[640px]">
        {/* Left: Document Viewport */}
        <section className="flex-1 lg:flex-[3] border border-zinc-200 dark:border-zinc-800 rounded-xl bg-zinc-100 dark:bg-zinc-950/60 overflow-hidden flex flex-col shadow-xs">
          {/* Viewport Toolbar */}
          <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 bg-white dark:bg-zinc-900 border-b border-zinc-200 dark:border-zinc-800 text-xs text-zinc-500">
            <div className="flex items-center gap-2">
              <span className="font-medium text-zinc-700 dark:text-zinc-300">
                {tx("Page")} {currentPage} {tx("of")} {totalPages}
              </span>
              {totalPages > 1 && (
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    disabled={currentPage <= 1}
                    onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
                    className="px-2 py-0.5 rounded border border-zinc-200 dark:border-zinc-800 hover:bg-zinc-50 dark:hover:bg-zinc-800 disabled:opacity-40 cursor-pointer font-semibold"
                    title={tx("Previous page (Left Arrow)")}
                  >
                    {tx("‹ Prev")}
                  </button>
                  <select
                    aria-label={tx("Jump to page")}
                    value={currentPage}
                    onChange={(e) => setCurrentPage(Number(e.target.value))}
                    className="px-1.5 py-0.5 rounded border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 text-zinc-700 dark:text-zinc-200 text-xs cursor-pointer"
                  >
                    {Array.from({ length: totalPages }, (_, idx) => idx + 1).map((p) => (
                      <option key={p} value={p}>
                        {p} / {totalPages}
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    disabled={currentPage >= totalPages}
                    onClick={() => setCurrentPage((p) => Math.min(totalPages, p + 1))}
                    className="px-2 py-0.5 rounded border border-zinc-200 dark:border-zinc-800 hover:bg-zinc-50 dark:hover:bg-zinc-800 disabled:opacity-40 cursor-pointer font-semibold"
                    title={tx("Next page (Right Arrow)")}
                  >
                    {tx("Next ›")}
                  </button>
                </div>
              )}
            </div>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => setRotation((r) => (r + 90) % 360)}
                className="px-2 py-1 rounded border border-zinc-200 dark:border-zinc-800 hover:bg-zinc-50 dark:hover:bg-zinc-800 flex items-center gap-1 cursor-pointer"
              >
                <RotateCw className="w-3 h-3" />
                <span>{tx("Rotate")}</span>
              </button>
              <button
                type="button"
                onClick={() => setRotation(0)}
                className="px-2 py-1 rounded border border-zinc-200 dark:border-zinc-800 hover:bg-zinc-50 dark:hover:bg-zinc-800 cursor-pointer"
              >
                {tx("Fit")}
              </button>
              {canReview && (
                <button
                  type="button"
                  onClick={async () => {
                    try {
                      const rawUrl = await api.documents.getRawFileBlobUrl(currentDoc.id);
                      const a = document.createElement("a");
                      a.href = rawUrl;
                      a.download = currentDoc.fileName || "document";
                      a.click();
                      setTimeout(() => URL.revokeObjectURL(rawUrl), 1000);
                    } catch {
                      showToast("error", "Failed to download original file", "تعذر تنزيل الملف الأصلي");
                    }
                  }}
                  className="px-2 py-1 rounded border border-zinc-200 dark:border-zinc-800 hover:bg-zinc-50 dark:hover:bg-zinc-800 flex items-center gap-1 cursor-pointer"
                  title={tx("Download original file")}
                >
                  <Download className="w-3 h-3" />
                  <span>{tx("Original")}</span>
                </button>
              )}
              {(["csv", "json"] as const).map((format) => (
                <button
                  key={format}
                  type="button"
                  onClick={() => handleExport(format)}
                  className="px-2 py-1 rounded border border-zinc-200 dark:border-zinc-800 hover:bg-zinc-50 dark:hover:bg-zinc-800 uppercase cursor-pointer"
                  title={tx("Export extracted fields as {0}", format.toUpperCase())}
                >
                  {format}
                </button>
              ))}
            </div>
          </div>

          {/* Canvas Area with Real Document & Bounding Boxes */}
          <div className="flex-1 p-6 flex items-center justify-center overflow-auto min-h-[440px] bg-zinc-50/50 dark:bg-zinc-950/40">
            {isLoadingFile ? (
              <div className="text-xs text-zinc-400 animate-pulse">{tx("Loading document...")}</div>
            ) : blobUrl ? (
              <div
                style={{ transform: `rotate(${rotation}deg)` }}
                className="relative inline-block max-w-full rounded-xl shadow-xl overflow-hidden transition-transform duration-200 select-none border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-900"
              >
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  src={blobUrl}
                  alt={currentDoc.fileName}
                  className={`object-contain block transition-all ${
                    rotation % 180 !== 0
                      ? "max-w-[420px] max-h-[420px]"
                      : "max-w-full max-h-[600px]"
                  }`}
                />
                {/* Real field bounding box overlays */}
                {(currentDoc.fields || []).map((field: any) => {
                  if (!field.bbox || (field.page && field.page !== currentPage)) return null;
                  const isSelected = activeFieldKey === field.key;
                  return (
                    <div
                      key={field.id}
                      onClick={() => setActiveFieldKey(field.key)}
                      style={{
                        position: "absolute",
                        left: `${field.bbox.x}%`,
                        top: `${field.bbox.y}%`,
                        width: `${field.bbox.width}%`,
                        height: `${field.bbox.height}%`,
                      }}
                      className={`cursor-pointer transition border rounded-sm ${
                        isSelected
                          ? "border-2 border-zinc-900 bg-zinc-900/20 ring-2 ring-zinc-900/30 z-20"
                          : field.confidence < 0.85
                          ? "border-2 border-dashed border-amber-500 bg-amber-500/10 z-10"
                          : "border border-zinc-400/80 bg-zinc-400/10 hover:bg-zinc-400/25 z-10"
                      }`}
                      title={`${language === "ar" ? field.nameAr : field.nameEn}: ${field.value || "Not found"}`}
                    />
                  );
                })}
              </div>
            ) : (
              <div className="text-xs text-zinc-400 p-8 border border-dashed border-zinc-300 dark:border-zinc-700 rounded-xl text-center">
                <span>{previewError || tx("Preview unavailable for this document.")}</span>
              </div>
            )}
          </div>

          {/* Canvas Legend */}
          <div className="p-3 bg-white dark:bg-zinc-900 border-t border-zinc-200 dark:border-zinc-800 flex items-center gap-4 text-xs text-zinc-500">
            <span className="flex items-center gap-1.5">
              <span className="w-3 h-3 rounded-sm border-2 border-zinc-900 dark:border-white" />
              {tx("Selected field")}
            </span>
            <span className="flex items-center gap-1.5">
              <span className="w-3 h-3 rounded-sm border-2 border-dashed border-amber-500" />
              {tx("Needs attention")}
            </span>
            <span className="flex items-center gap-1.5">
              <span className="w-3 h-3 rounded-sm border border-zinc-400" />
              {tx("Read confidently")}
            </span>
          </div>
        </section>

        {/* Right: Fields, Checks & Review Actions */}
        <section className="flex-1 lg:flex-[2] border border-zinc-200 dark:border-zinc-800 rounded-xl bg-white dark:bg-zinc-900 flex flex-col shadow-xs overflow-hidden">
          {/* Issue Banner (Matching v2/ReviewPro.dc.html) */}
          {isProcessing ? (
            <div className="m-4 p-4 rounded-xl bg-zinc-100 dark:bg-zinc-800/60 border border-zinc-200 dark:border-zinc-700 flex items-center gap-2.5 text-zinc-900 dark:text-zinc-100 text-xs font-semibold">
              <RotateCw className="w-4 h-4 animate-spin shrink-0 text-zinc-900 dark:text-zinc-100" />
              <span>{tx("Reading the document and running checks...")}</span>
            </div>
          ) : isRejected ? (
            <div className="m-4 p-4 rounded-xl bg-rose-50 dark:bg-rose-950/40 border border-rose-200 dark:border-rose-800 flex items-center gap-2 text-rose-900 dark:text-rose-200 text-xs font-semibold">
              <X className="w-4 h-4 text-rose-600 dark:text-rose-400 shrink-0" />
              <span>{tx("This document was rejected. You can reprocess it to review it again.")}</span>
            </div>
          ) : isFailed ? (
            <div className="m-4 p-4 rounded-xl bg-rose-50 dark:bg-rose-950/40 border border-rose-200 dark:border-rose-800 flex items-center gap-2 text-rose-900 dark:text-rose-200 text-xs font-semibold">
              <AlertTriangle className="w-4 h-4 shrink-0" />
              <span>{tx("Processing failed. Try reprocessing the document.")}</span>
            </div>
          ) : hasFailedErrors ? (
            <div className="m-4 p-4 rounded-xl bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-800 flex flex-col gap-2.5">
              <div className="flex items-start gap-2">
                <AlertTriangle className="w-4 h-4 text-amber-600 mt-0.5 shrink-0" />
                <div className="flex flex-col">
                  <span className="font-bold text-xs text-amber-900 dark:text-amber-200">
                    {tx("Validation Checks Require Attention")}
                  </span>
                  <div className="text-[11px] text-amber-800 dark:text-amber-300 mt-0.5 space-y-1">
                    {(failedErrorChecks.length > 0 ? failedErrorChecks : (currentDoc.validationErrors || [])).map((err: any, i: number) => (
                      <p key={i} className="leading-relaxed">
                        • {(language === "ar" && err.messageAr) || err.message || err.messageEn || err.ruleName}
                      </p>
                    ))}
                  </div>
                </div>
              </div>
              <div className="flex items-center gap-2 pt-1">
                {canEdit && currentDoc.fields?.find((f: any) => f.key === "id_number") && (
                  <button
                    type="button"
                    onClick={() => {
                      const idF = currentDoc.fields?.find((f: any) => f.key === "id_number");
                      if (idF) startEdit(idF);
                    }}
                    className="px-3 py-1.5 rounded-lg border border-zinc-200 dark:border-zinc-800 text-xs font-medium hover:bg-zinc-100 dark:hover:bg-zinc-800"
                  >
                    {tx("Edit field")}
                  </button>
                )}
              </div>
            </div>
          ) : isApproved ? (
            <div className="m-4 p-4 rounded-xl bg-zinc-100 dark:bg-zinc-800/60 border border-zinc-200 dark:border-zinc-700 flex items-center gap-2 text-zinc-900 dark:text-zinc-100 text-xs font-semibold">
              <CheckCircle2 className="w-4 h-4 text-zinc-900 dark:text-zinc-100 shrink-0" />
              <span>{tx("Approved and recorded in the audit log.")}</span>
            </div>
          ) : null}

          {/* Fields List */}
          <div className="px-4 py-2 border-b border-zinc-100 dark:border-zinc-800/80 flex items-center justify-between text-xs">
            <span className="font-bold text-zinc-900 dark:text-zinc-100">{tx("Extracted Fields")}</span>
            <span className="text-zinc-400 text-[11px]">{canEdit ? tx("Click to highlight and edit") : tx("Click to highlight")}</span>
          </div>

          <div className="flex-1 overflow-y-auto p-3 divide-y divide-zinc-100 dark:divide-zinc-800/60">
            {isLoadingDetails && !detailedDoc ? (
              <div className="p-8 text-center text-xs text-zinc-400 animate-pulse">
                {tx("Loading fields...")}
              </div>
            ) : (currentDoc.fields || []).length === 0 ? (
              <div className="p-8 text-center text-xs text-zinc-400">
                {tx("No fields extracted for this document.")}
              </div>
            ) : (
              (currentDoc.fields || []).map((field: any) => {
              const isSelected = activeFieldKey === field.key;
              const isEditing = editingKey === field.key;
              const confPct = Math.round((field.confidence || 0) * 100);

              return (
                <div
                  key={field.id}
                  onClick={() => {
                    setActiveFieldKey(field.key);
                    if (field.bbox && field.page) setCurrentPage(field.page);
                  }}
                  className={`p-3 rounded-xl transition cursor-pointer flex flex-col gap-1.5 ${
                    isSelected
                      ? "bg-zinc-50 dark:bg-zinc-800/60 border border-zinc-900 dark:border-white shadow-xs"
                      : "hover:bg-zinc-50/50 dark:hover:bg-zinc-800/30"
                  }`}
                >
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-medium text-zinc-500">{language === "ar" ? field.nameAr : field.nameEn}</span>
                    <span
                      className={`px-2 py-0.5 rounded-full text-[10px] font-semibold ${
                        field.isCorrected
                          ? "bg-zinc-200 text-zinc-900 dark:bg-zinc-800 dark:text-zinc-100"
                          : confPct >= 85
                          ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
                          : "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300"
                      }`}
                    >
                      {field.isCorrected ? tx("Fixed") : `${confPct}%`}
                    </span>
                  </div>

                  {isEditing ? (
                    <div className="flex items-center gap-2 mt-1" onClick={(e) => e.stopPropagation()}>
                      <input
                        type="text"
                        autoFocus
                        value={editValue}
                        onChange={(e) => setEditValue(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") saveEdit(field.key);
                          if (e.key === "Escape") setEditingKey(null);
                        }}
                        maxLength={1000}
                        dir="auto"
                        aria-label={language === "ar" ? field.nameAr : field.nameEn}
                        className="flex-1 px-2.5 py-1 text-xs border border-zinc-300 dark:border-zinc-700 rounded-md bg-white dark:bg-zinc-900 outline-none focus:ring-1 focus:ring-zinc-900 font-medium"
                      />
                      <button
                        type="button"
                        onClick={() => saveEdit(field.key)}
                        className="p-1.5 bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 rounded hover:opacity-90"
                      >
                        <Check className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => setEditingKey(null)}
                        className="p-1.5 bg-zinc-200 dark:bg-zinc-800 rounded hover:bg-zinc-300"
                      >
                        <X className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  ) : (
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-sm text-zinc-900 dark:text-zinc-100 truncate">
                        {field.value || <span className="text-zinc-400 italic text-xs">{tx("Not found")}</span>}
                      </span>
                      {canEdit && (
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            startEdit(field);
                          }}
                          className="text-[11px] text-zinc-400 hover:text-zinc-900 dark:hover:text-zinc-100 font-medium"
                        >
                          {tx("Edit")}
                        </button>
                      )}
                    </div>
                  )}
                </div>
              );
            }))}
          </div>

          {/* Validation Checks Summary */}
          <div className="p-4 bg-zinc-50 dark:bg-zinc-950/60 border-t border-zinc-200 dark:border-zinc-800 flex flex-col gap-2 text-xs">
            <div className="flex items-center justify-between font-bold text-zinc-700 dark:text-zinc-300">
              <span>{tx("Validation Results")}</span>
              <span className="font-medium text-zinc-400">
                {passedChecksCount} / {validationResults.length} {tx("Passed")}
              </span>
            </div>
            {validationResults.length === 0 ? (
              <span className="text-zinc-400 text-[11px]">{tx("No validation checks run.")}</span>
            ) : (
              <div className="space-y-1.5 max-h-48 overflow-y-auto">
                {validationResults.map((chk: any, i: number) => (
                  <div key={chk.id || i} className="flex flex-col gap-0.5 text-[11px] p-1.5 rounded-sm bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800">
                    <div className="flex items-center justify-between">
                      <span className="text-zinc-700 dark:text-zinc-300 font-medium flex items-center gap-1.5">
                        <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${chk.passed ? "bg-zinc-900 dark:bg-zinc-100" : chk.severity === "warning" ? "bg-amber-500" : "bg-rose-500"}`} />
                        {chk.ruleName}
                      </span>
                      <span className={`font-semibold text-[10px] uppercase ${chk.passed ? "text-zinc-900 dark:text-zinc-100" : chk.severity === "warning" ? "text-amber-600" : "text-rose-600"}`}>
                        {chk.passed ? tx("Passed") : chk.severity === "warning" ? tx("Warning") : tx("Failed")}
                      </span>
                    </div>
                    {chk.message && (
                      <p className="text-[10px] text-zinc-500 dark:text-zinc-400 pl-3">
                        {(language === "ar" && chk.messageAr) || chk.message}
                      </p>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          {canReprocess && (
            <div className="p-4 border-t border-zinc-200 dark:border-zinc-800 flex items-center gap-2 text-xs">
              <select
                aria-label={tx("Document type")}
                value={newType}
                onChange={(e) => setNewType(e.target.value)}
                className="flex-1 min-w-0 px-2.5 py-1.5 rounded-lg border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900"
              >
                <option value="auto">{tx("Detect type automatically")}</option>
                {schemas.map((t) => (
                  <option key={t.code} value={t.code}>
                    {language === "ar" ? t.nameAr || t.nameEn : t.nameEn}
                  </option>
                ))}
              </select>
              <button
                type="button"
                onClick={handleReprocess}
                className="px-3 py-1.5 rounded-lg border border-zinc-200 dark:border-zinc-800 font-semibold hover:bg-zinc-100 dark:hover:bg-zinc-800 flex items-center gap-1.5"
                title={tx("Reads the document again and replaces the fields, including corrections")}
              >
                <RotateCw className="w-3 h-3" />
                <span>{tx("Reprocess")}</span>
              </button>
            </div>
          )}

          {/* Action Footer (Approve / Reject Buttons) */}
          {canReview && (
          <div className="p-4 bg-white dark:bg-zinc-900 border-t border-zinc-200 dark:border-zinc-800 flex flex-col gap-2.5">
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setIsRejectModalOpen(true)}
                disabled={isRejecting || !canReject}
                className="flex-1 py-2.5 px-4 rounded-xl border border-rose-200 dark:border-rose-900 text-rose-700 dark:text-rose-400 bg-rose-50 dark:bg-rose-950/30 hover:bg-rose-100 font-semibold text-xs transition disabled:opacity-50 cursor-pointer"
              >
                {isRejected ? tx("Rejected") : tx("Reject Document")}
              </button>
              <button
                type="button"
                onClick={() => handleApprove(false)}
                disabled={isApproving || !canApprove}
                className={`flex-[2] py-2.5 px-4 rounded-xl font-semibold text-xs transition shadow-xs flex items-center justify-center gap-2 ${
                  isApproved
                    ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 cursor-default"
                    : isProcessing
                    ? "bg-zinc-100 dark:bg-zinc-800/80 text-zinc-500 cursor-not-allowed border border-zinc-200 dark:border-zinc-700"
                    : canApprove
                    ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 hover:opacity-90 cursor-pointer"
                    : "bg-zinc-200 dark:bg-zinc-800 text-zinc-400 cursor-not-allowed"
                }`}
              >
                {isProcessing ? (
                  <>
                    <RotateCw className="w-4 h-4 animate-spin" />
                    <span>{tx("Processing...")}</span>
                  </>
                ) : (
                  <>
                    <Check className="w-4 h-4" />
                    <span>{isApproved ? tx("Approved") : isRejected ? tx("Rejected") : isFailed ? tx("Processing failed") : canApprove ? (hasFailedErrors ? tx("Force Approve (Admin)") : tx("Approve Document")) : tx("Resolve Issues to Approve")}</span>
                  </>
                )}
              </button>
            </div>
            <div className="flex items-center justify-between text-[10px] text-zinc-400 font-medium">
              <span>{tx("Hotkeys:")} <strong>A</strong> {tx("Approve ·")} <strong>R</strong> {tx("Reject ·")} <strong>E</strong> {tx("Edit")}</span>
            </div>
          </div>
          )}
        </section>
      </div>

      {isRejectModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60" onClick={() => setIsRejectModalOpen(false)}>
          <form
            role="dialog"
            aria-modal="true"
            aria-label={tx("Reject document")}
            className="w-full max-w-md bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 rounded-2xl shadow-2xl p-6 text-zinc-900 dark:text-zinc-100 flex flex-col gap-4"
            onClick={(e) => e.stopPropagation()}
            onSubmit={(e) => {
              e.preventDefault();
              handleReject();
            }}
          >
            <h2 className="font-bold text-base">{tx("Reject this document?")}</h2>
            <label className="flex flex-col gap-1.5 text-xs font-semibold">
              {tx("Reason")}
              <input
                autoFocus
                required
                maxLength={500}
                value={rejectReason}
                onChange={(e) => setRejectReason(e.target.value)}
                placeholder={tx("e.g. Expired document")}
                className="w-full px-3 py-2 text-xs font-normal border border-zinc-300 dark:border-zinc-700 rounded-lg bg-zinc-50 dark:bg-zinc-800"
              />
            </label>
            <div className="flex items-center justify-end gap-2.5">
              <button type="button" onClick={() => setIsRejectModalOpen(false)} className="px-4 py-2 rounded-xl border border-zinc-200 dark:border-zinc-800 text-xs font-semibold">
                {tx("Cancel")}
              </button>
              <button type="submit" disabled={isRejecting || !rejectReason.trim()} className="px-4 py-2 rounded-xl bg-rose-600 text-white text-xs font-semibold disabled:opacity-50">
                {isRejecting ? tx("Rejecting...") : tx("Reject")}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Admin Force Approval Modal */}
      {isForceModalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 backdrop-blur-xs animate-in fade-in duration-150"
          onClick={() => setIsForceModalOpen(false)}
        >
          <div
            className="w-full max-w-md bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 rounded-2xl shadow-2xl p-6 text-zinc-900 dark:text-zinc-100 flex flex-col gap-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-rose-600 dark:text-rose-400 font-bold text-sm sm:text-base">
                <AlertTriangle className="w-5 h-5 shrink-0" />
                <span>{tx("Admin Force Approval")}</span>
              </div>
              <button
                type="button"
                onClick={() => setIsForceModalOpen(false)}
                className="p-1 rounded-md text-zinc-400 hover:text-zinc-600 dark:hover:text-zinc-200 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <p className="text-xs text-zinc-500 leading-relaxed">
              {tx("This document has")} {failedErrorChecks.length || 1} {tx("unresolved error validation check(s). As an administrator, you can override validation and approve this document. This action is recorded in the audit log.")}
            </p>

            <div className="p-3 rounded-xl bg-rose-50 dark:bg-rose-950/30 border border-rose-200 dark:border-rose-900 text-xs text-rose-700 dark:text-rose-300 space-y-1">
              <span className="font-semibold block text-[11px] uppercase tracking-wider text-rose-800 dark:text-rose-200">
                {tx("Failed Validation Checks:")}
              </span>
              {(failedErrorChecks.length > 0 ? failedErrorChecks : (currentDoc.validationErrors || [])).map((chk: any, idx: number) => (
                <div key={idx} className="flex items-start gap-1.5 text-[11px]">
                  <span className="font-bold">•</span>
                  <span>{chk.ruleName || tx("Validation Check")}: {(language === "ar" && chk.messageAr) || chk.message || chk.messageEn || tx("Failed rule check")}</span>
                </div>
              ))}
            </div>

            <div className="flex flex-col gap-1.5">
              <label className="text-xs font-semibold text-zinc-700 dark:text-zinc-300">
                {tx("Audit Reason for Exception Approval")}
              </label>
              <input
                type="text"
                value={forceReason}
                onChange={(e) => setForceReason(e.target.value)}
                placeholder={tx("e.g. Manual verification confirmed valid")}
                className="w-full px-3 py-2 text-xs border border-zinc-300 dark:border-zinc-700 rounded-lg bg-zinc-50 dark:bg-zinc-800 focus:outline-none focus:ring-1 focus:ring-zinc-900 dark:focus:ring-zinc-100"
              />
            </div>

            <div className="flex items-center justify-end gap-2.5 pt-2">
              <button
                type="button"
                onClick={() => setIsForceModalOpen(false)}
                className="px-4 py-2 rounded-xl border border-zinc-200 dark:border-zinc-800 text-xs font-semibold text-zinc-600 dark:text-zinc-400 hover:bg-zinc-100 dark:hover:bg-zinc-800 transition cursor-pointer"
              >
                {tx("Cancel")}
              </button>
              <button
                type="button"
                disabled={isApproving || !forceReason.trim()}
                onClick={() => handleApprove(true)}
                className="px-4 py-2 rounded-xl bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 text-xs font-semibold hover:opacity-90 transition disabled:opacity-50 flex items-center gap-1.5 shadow-xs cursor-pointer"
              >
                {isApproving ? tx("Approving...") : tx("Confirm Force Approval")}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
