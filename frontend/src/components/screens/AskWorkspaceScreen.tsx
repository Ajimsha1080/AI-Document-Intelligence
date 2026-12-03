"use client";

import React, { useState, useEffect, useRef } from "react";
import { useApp } from "@/context/AppContext";
import { tx } from "@/lib/i18n";
import { api, RAGResponse } from "@/lib/api";
import { csvCell } from "@/lib/utils";
import { AnswerText } from "@/components/ask/AnswerText";
import { Sparkles, ShieldCheck, CornerDownLeft, Download, Bookmark, AlertTriangle } from "lucide-react";

interface CitationSource {
  id: string;
  n: number;
  documentId?: string;
  file: string;
  where: string;
  quote: string;
  score: string | null;
}

interface Message {
  role: "user" | "assistant";
  content: string;
  citations?: CitationSource[];
  mode?: string;
  aiOffline?: boolean;
  failed?: boolean;
}

const SUGGESTIONS = [
  { en: "What is the total amount on the latest invoice?", ar: "ما هو المبلغ الإجمالي في الفاتورة؟" },
  { en: "When does the trade license expire?", ar: "متى تنتهي الرخصة التجارية؟" },
  { en: "What is the TRN?", ar: "ما هو رقم التسجيل الضريبي؟" },
];

const MODE_LABELS: Record<string, { en: string; ar: string }> = {
  structured_field: { en: "Answered from extracted fields", ar: "من الحقول المستخرجة" },
  document_list: { en: "List of approved documents", ar: "قائمة المستندات المعتمدة" },
  clarification: { en: "Several documents match", ar: "عدة مستندات مطابقة" },
  hybrid_rag: { en: "Answered from document text", ar: "من نص المستندات" },
  refusal: { en: "Refused", ar: "مرفوض" },
};

export function AskWorkspaceScreen() {
  const { documents, stats, showToast, language, setSelectedDocumentId, setCurrentScreen } = useApp();
  const ar = language === "ar";
  const [query, setQuery] = useState("");
  const [isAsking, setIsAsking] = useState(false);
  const [savedQueries, setSavedQueries] = useState<string[]>([]);
  const [messages, setMessages] = useState<Message[]>([]);
  const [activeSources, setActiveSources] = useState<CitationSource[]>([]);
  const [highlighted, setHighlighted] = useState<number | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const endRef = useRef<HTMLDivElement>(null);

  // Outside AI service that receives questions and excerpts, if one is configured
  const [externalHost, setExternalHost] = useState<string | null>(null);
  useEffect(() => {
    api.rag.info().then((info) => setExternalHost(info.external_host || null)).catch(() => setExternalHost(null));
  }, []);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [messages, isAsking]);

  const newConversation = () => {
    setMessages([]);
    setActiveSources([]);
    inputRef.current?.focus();
  };

  const exportAnswer = (m: Message) => {
    const rows: string[][] = [
      ["type", "citation", "document", "location", "text"],
      ["answer", "", "", "", m.content.replace(/\*\*/g, "")],
      ...(m.citations || []).map((c) => ["citation", String(c.n), c.file, c.where, c.quote]),
    ];
    const csv = "﻿" + rows.map((r) => r.map(csvCell).join(",")).join("\n");
    const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8;" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `answer_${new Date().toISOString().slice(0, 10)}.csv`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  const saveQuestion = (assistantIdx: number) => {
    const question = [...messages.slice(0, assistantIdx)].reverse().find((m) => m.role === "user")?.content;
    if (!question) return;
    setSavedQueries((prev) => (prev.includes(question) ? prev : [question, ...prev].slice(0, 8)));
    showToast("success", "Question saved", "تم حفظ السؤال");
  };

  const toMessage = (response: RAGResponse, asked: string): Message => {
    const names = new Map(documents.map((d) => [d.id, d.fileName]));
    const arabicQuestion = /[؀-ۿ]/.test(asked);
    return {
      role: "assistant",
      content: (arabicQuestion && response.answer_ar) || response.answer,
      mode: response.mode,
      aiOffline: response.ai_offline,
      citations: response.citations.map((c, i) => ({
        id: `${c.chunk_id}-${i}`,
        n: i + 1,
        documentId: c.document_id,
        file: c.document_name || (c.document_id && names.get(c.document_id)) || "Document",
        where: `${ar ? "صفحة" : "Page"} ${c.page || 1}`,
        quote: c.snippet,
        score: typeof c.score === "number" ? `${Math.round(c.score * 100)}%` : null,
      })),
    };
  };

  const handleSend = async (e?: React.FormEvent, text?: string) => {
    e?.preventDefault();
    const asked = (text ?? query).trim();
    if (!asked || isAsking) return;
    const history = messages.filter((m) => m.role === "user").map((m) => m.content);
    setQuery("");
    setMessages((prev) => [...prev, { role: "user", content: asked }]);
    setIsAsking(true);
    try {
      const answer = toMessage(await api.rag.query(asked, { history }), asked);
      setMessages((prev) => [...prev, answer]);
      setActiveSources(answer.citations || []);
      setHighlighted(null);
    } catch (err: any) {
      setActiveSources([]);
      setMessages((prev) => [...prev, { role: "assistant", content: err.message || "The question could not be answered.", failed: true }]);
    } finally {
      setIsAsking(false);
    }
  };

  const approved = stats?.by_status.approved ?? documents.filter((d) => d.status === "approved").length;
  const total = stats?.total ?? documents.length;

  return (
    <div className="flex flex-col lg:flex-row gap-5 items-stretch min-h-[700px] -mt-2">
      <aside className="w-full lg:w-64 shrink-0 border border-zinc-200 dark:border-zinc-800 rounded-xl bg-white dark:bg-zinc-900 p-4 flex flex-col gap-4 shadow-xs">
        <button
          type="button"
          onClick={newConversation}
          className="w-full py-2 px-3 rounded-lg border border-zinc-200 dark:border-zinc-800 font-semibold text-xs text-zinc-900 dark:text-zinc-100 hover:bg-zinc-50 dark:hover:bg-zinc-800 transition text-start"
        >
          {ar ? "+ سؤال جديد" : "+ New question"}
        </button>

        {savedQueries.length > 0 && (
          <div className="flex flex-col gap-1">
            <span className="text-[11px] font-bold text-zinc-400 uppercase tracking-wider px-2">{ar ? "المحفوظة" : "Saved"}</span>
            {savedQueries.map((q) => (
              <button
                key={q}
                type="button"
                onClick={() => {
                  setQuery(q);
                  inputRef.current?.focus();
                }}
                className="p-2 text-start rounded-lg text-xs text-zinc-600 dark:text-zinc-400 hover:bg-zinc-100 dark:hover:bg-zinc-800 transition truncate"
              >
                {q}
              </button>
            ))}
          </div>
        )}

        <div className="mt-auto p-3 rounded-lg bg-zinc-50 dark:bg-zinc-950/60 border border-zinc-200 dark:border-zinc-800 text-[11px] text-zinc-500 flex flex-col gap-1">
          <span className="font-semibold text-zinc-900 dark:text-zinc-100 flex items-center gap-1.5">
            <ShieldCheck className="w-3.5 h-3.5 shrink-0" />
            {externalHost ? (ar ? "مستنداتك المعتمدة فقط" : "Approved documents only") : (ar ? "يعمل محلياً" : "Runs locally")}
          </span>
          <p className="leading-snug">
            {ar ? "الإجابات من مستنداتك المعتمدة فقط، وكل سؤال مسجل." : "Answers come from your approved documents only. Every question is audited."}
          </p>
        </div>
      </aside>

      <main className="flex-1 border border-zinc-200 dark:border-zinc-800 rounded-xl bg-white dark:bg-zinc-900 flex flex-col shadow-xs overflow-hidden">
        <div className="px-5 py-3 border-b border-zinc-100 dark:border-zinc-800 text-xs text-zinc-500">
          {ar ? `البحث في ${approved} مستند معتمد من أصل ${total}` : `Searching ${approved} approved of ${total} documents`}
        </div>

        <div className="flex-1 p-6 overflow-y-auto space-y-5" aria-live="polite">
          {messages.length === 0 && (
            <div className="flex flex-col gap-3">
              <p className="text-sm text-zinc-500">{ar ? "اسأل عن أي مستند معتمد، مثلاً:" : "Ask about any approved document, for example:"}</p>
              <div className="flex flex-wrap gap-2">
                {SUGGESTIONS.map((s) => (
                  <button
                    key={s.en}
                    type="button"
                    onClick={() => handleSend(undefined, ar ? s.ar : s.en)}
                    className="px-3 py-1.5 rounded-full border border-zinc-200 dark:border-zinc-800 text-xs text-zinc-700 dark:text-zinc-300 hover:bg-zinc-50 dark:hover:bg-zinc-800"
                  >
                    {ar ? s.ar : s.en}
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map((m, idx) => (
            <div key={idx} className={`flex flex-col ${m.role === "user" ? "items-end" : "items-start"}`}>
              {m.role === "user" ? (
                <div dir="auto" className="max-w-xl p-3.5 rounded-2xl bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 text-sm font-medium shadow-xs">
                  {m.content}
                </div>
              ) : (
                <div className="max-w-2xl flex flex-col gap-3">
                  <div className="flex flex-wrap gap-1.5 text-[11px]">
                    {m.mode && MODE_LABELS[m.mode] && (
                      <span className="px-2 py-0.5 rounded-full bg-zinc-100 dark:bg-zinc-800 text-zinc-600 dark:text-zinc-400">
                        {ar ? MODE_LABELS[m.mode].ar : MODE_LABELS[m.mode].en}
                      </span>
                    )}
                    {m.aiOffline && (
                      <span className="px-2 py-0.5 rounded-full bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300 flex items-center gap-1">
                        <AlertTriangle className="w-3 h-3" />
                        {ar ? "الذكاء الاصطناعي غير متاح الآن" : "AI unavailable right now"}
                      </span>
                    )}
                  </div>
                  {m.failed ? (
                    <p dir="auto" className="text-sm leading-relaxed whitespace-pre-wrap text-rose-600 dark:text-rose-400">{m.content}</p>
                  ) : (
                    <AnswerText
                      text={m.content}
                      className="text-zinc-800 dark:text-zinc-200"
                      onCite={(n) => {
                        setActiveSources(m.citations || []);
                        setHighlighted(n);
                      }}
                    />
                  )}
                  {!m.failed && (
                    <div className="flex items-center gap-2 text-xs">
                      {!!m.citations?.length && (
                        <button type="button" onClick={() => { setActiveSources(m.citations || []); setHighlighted(null); }} className="px-2.5 py-1 rounded-md border border-zinc-200 dark:border-zinc-800 hover:bg-zinc-50 dark:hover:bg-zinc-800 text-zinc-600 dark:text-zinc-400">
                          {ar ? `${m.citations.length} مصادر` : `${m.citations.length} source${m.citations.length === 1 ? "" : "s"}`}
                        </button>
                      )}
                      <button type="button" onClick={() => exportAnswer(m)} className="px-2.5 py-1 rounded-md border border-zinc-200 dark:border-zinc-800 hover:bg-zinc-50 dark:hover:bg-zinc-800 text-zinc-600 dark:text-zinc-400 flex items-center gap-1">
                        <Download className="w-3 h-3" />
                        <span>{tx("CSV")}</span>
                      </button>
                      <button type="button" onClick={() => saveQuestion(idx)} className="px-2.5 py-1 rounded-md border border-zinc-200 dark:border-zinc-800 hover:bg-zinc-50 dark:hover:bg-zinc-800 text-zinc-600 dark:text-zinc-400 flex items-center gap-1">
                        <Bookmark className="w-3 h-3" />
                        <span>{ar ? "حفظ السؤال" : "Save question"}</span>
                      </button>
                    </div>
                  )}
                </div>
              )}
            </div>
          ))}

          {isAsking && (
            <div className="flex items-center gap-2 text-xs text-zinc-400 animate-pulse">
              <Sparkles className="w-4 h-4" />
              <span>{ar ? "جارٍ البحث في المستندات..." : "Searching your documents..."}</span>
            </div>
          )}
          <div ref={endRef} />
        </div>

        <div className="p-4 border-t border-zinc-100 dark:border-zinc-800/80 bg-zinc-50/50 dark:bg-zinc-950/40">
          <form onSubmit={handleSend} className="relative flex items-center">
            <input
              ref={inputRef}
              type="text"
              dir={ar ? "rtl" : "ltr"}
              maxLength={1000}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              aria-label={ar ? "سؤالك" : "Your question"}
              placeholder={ar ? "اسأل عن مستنداتك" : "Ask in English or Arabic"}
              className="w-full ps-4 pe-20 py-3 rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-900 text-sm outline-none focus:ring-1 focus:ring-zinc-900 dark:focus:ring-white shadow-xs"
            />
            <button
              type="submit"
              disabled={!query.trim() || isAsking}
              className="absolute end-2 px-3 py-1.5 rounded-lg bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 font-semibold text-xs hover:opacity-90 disabled:opacity-40 transition flex items-center gap-1"
            >
              <span>{ar ? "اسأل" : "Ask"}</span>
              <CornerDownLeft className="w-3 h-3" />
            </button>
          </form>
          {externalHost && (
            <p className="mt-2 text-[11px] leading-snug text-amber-700 dark:text-amber-400 flex items-start gap-1.5">
              <AlertTriangle className="w-3 h-3 mt-0.5 shrink-0" />
              <span>
                {ar
                  ? <>تُكتب الإجابات بواسطة خدمة ذكاء اصطناعي خارجية (<bdi>{externalHost}</bdi>). يُرسَل سؤالك والمقتطفات المطابقة من مستنداتك إليها.</>
                  : <>Answers are written by an outside AI service (<bdi>{externalHost}</bdi>). Your question and matching excerpts from your documents are sent there.</>}
              </span>
            </p>
          )}
        </div>
      </main>

      <aside className="w-full lg:w-80 shrink-0 border border-zinc-200 dark:border-zinc-800 rounded-xl bg-white dark:bg-zinc-900 p-5 flex flex-col gap-3 shadow-xs">
        <h3 className="font-bold text-sm text-zinc-900 dark:text-zinc-100">
          {ar ? "المصادر" : "Sources"} ({activeSources.length})
        </h3>
        <div className="flex-1 overflow-y-auto space-y-3">
          {activeSources.length === 0 && (
            <p className="text-xs text-zinc-400">{ar ? "تظهر هنا مصادر كل إجابة." : "The sources of each answer appear here."}</p>
          )}
          {activeSources.map((s) => (
            <button
              key={s.id}
              type="button"
              onClick={() => {
                if (!s.documentId) return;
                setSelectedDocumentId(s.documentId);
                setCurrentScreen("review");
              }}
              className={`w-full text-start p-3 rounded-xl border bg-zinc-50/50 dark:bg-zinc-950/40 hover:border-zinc-400 flex flex-col gap-1.5 text-xs ${highlighted === s.n ? "border-zinc-900 dark:border-zinc-100 ring-1 ring-zinc-900 dark:ring-zinc-100" : "border-zinc-200 dark:border-zinc-800"}`}
              title={ar ? "فتح المستند" : "Open document"}
            >
              <span className="flex items-center justify-between gap-2">
                <span className="flex items-center gap-1.5 font-bold text-zinc-900 dark:text-zinc-100 min-w-0">
                  <span className="w-4 h-4 shrink-0 rounded bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 text-[10px] flex items-center justify-center">{s.n}</span>
                  <span className="truncate">{s.file}</span>
                </span>
                <span className="text-[10px] text-zinc-400 shrink-0">{s.where}</span>
              </span>
              <span dir="auto" className="text-[11px] text-zinc-600 dark:text-zinc-400 italic leading-relaxed">&ldquo;{s.quote}&rdquo;</span>
              {s.score && <span className="text-[10px] text-zinc-400">{ar ? "مطابقة" : "Match"} {s.score}</span>}
            </button>
          ))}
        </div>
      </aside>
    </div>
  );
}
