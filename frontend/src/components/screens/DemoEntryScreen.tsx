"use client";

import React from "react";
import { useApp } from "@/context/AppContext";
import { ArrowRight, Loader2 } from "lucide-react";

/** Shown while the demo session opens, after leaving it, or when the server cannot provide one. */
export function DemoEntryScreen() {
  const { language, toggleLanguage, isStarting, startDemo } = useApp();
  const ar = language === "ar";

  return (
    <div className="flex min-h-screen items-center justify-center bg-zinc-950 p-4">
      <div className="w-full max-w-sm rounded-2xl border border-zinc-800 bg-white dark:bg-zinc-900 p-7 text-center flex flex-col items-center gap-4 shadow-2xl">
        <h1 className="text-xl font-bold text-zinc-900 dark:text-zinc-50">
          {ar ? "العرض التجريبي" : "DocIntel demo"}
        </h1>
        <p className="text-xs text-zinc-500 leading-relaxed">
          {ar
            ? "لا حاجة لتسجيل الدخول. مساحة العرض مشتركة، فلا ترفع مستندات حقيقية."
            : "No sign-in needed. The demo workspace is shared, so please do not upload real documents."}
        </p>
        <button
          type="button"
          onClick={startDemo}
          disabled={isStarting}
          className="w-full py-2.5 rounded-xl bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 text-sm font-semibold flex items-center justify-center gap-2 disabled:opacity-60"
        >
          {isStarting ? <Loader2 className="w-4 h-4 animate-spin" /> : <ArrowRight className="w-4 h-4 rtl:rotate-180" />}
          <span>{isStarting ? (ar ? "جارٍ الفتح..." : "Opening...") : ar ? "دخول العرض" : "Enter demo"}</span>
        </button>
        <button type="button" onClick={toggleLanguage} className="text-[11px] text-zinc-400 hover:text-zinc-700 dark:hover:text-zinc-200">
          {ar ? "English" : "العربية"}
        </button>
      </div>
    </div>
  );
}
