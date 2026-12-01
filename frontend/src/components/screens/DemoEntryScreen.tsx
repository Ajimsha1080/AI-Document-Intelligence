"use client";

import React, { useState } from "react";
import { useApp } from "@/context/AppContext";
import { ArrowRight, Loader2 } from "lucide-react";

const FIELD =
  "w-full px-3 py-2.5 rounded-xl border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950 text-sm text-zinc-900 dark:text-zinc-50 outline-none focus:border-zinc-500";

/**
 * Opens the demo session. Only a server running without demo mode (production) shows the password form;
 * the server, not this screen, decides who gets in.
 */
export function DemoEntryScreen() {
  const { language, toggleLanguage, isStarting, startDemo, demoAvailable, signIn } = useApp();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const ar = language === "ar";

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (demoAvailable) return startDemo();
    await signIn(email.trim(), password);
    setPassword("");
  };

  const action = demoAvailable ? (ar ? "دخول العرض" : "Enter demo") : ar ? "تسجيل الدخول" : "Sign in";
  const emailLabel = ar ? "البريد الإلكتروني" : "Email";
  const passwordLabel = ar ? "كلمة المرور" : "Password";

  return (
    <div className="flex min-h-screen items-center justify-center bg-zinc-950 p-4">
      <form
        onSubmit={submit}
        className="w-full max-w-sm rounded-2xl border border-zinc-800 bg-white dark:bg-zinc-900 p-7 text-center flex flex-col items-center gap-4 shadow-2xl"
      >
        <h1 className="text-xl font-bold text-zinc-900 dark:text-zinc-50">
          {demoAvailable ? (ar ? "العرض التجريبي" : "DocIntel demo") : "DocIntel"}
        </h1>
        {demoAvailable ? (
          <p className="text-xs text-zinc-500 leading-relaxed">
            {ar
              ? "لا حاجة لتسجيل الدخول. مساحة العرض مشتركة، فلا ترفع مستندات حقيقية."
              : "No sign-in needed. The demo workspace is shared, so please do not upload real documents."}
          </p>
        ) : (
          <>
            <input className={FIELD} type="email" required autoComplete="username" aria-label={emailLabel} placeholder={emailLabel}
              value={email} onChange={(e) => setEmail(e.target.value)} />
            <input className={FIELD} type="password" required autoComplete="current-password" aria-label={passwordLabel} placeholder={passwordLabel}
              value={password} onChange={(e) => setPassword(e.target.value)} />
          </>
        )}
        <button
          type="submit"
          disabled={isStarting}
          className="w-full py-2.5 rounded-xl bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 text-sm font-semibold flex items-center justify-center gap-2 disabled:opacity-60"
        >
          {isStarting ? <Loader2 className="w-4 h-4 animate-spin" /> : <ArrowRight className="w-4 h-4 rtl:rotate-180" />}
          <span>{isStarting ? (ar ? "جارٍ الفتح..." : "Opening...") : action}</span>
        </button>
        <button type="button" onClick={toggleLanguage} className="text-[11px] text-zinc-400 hover:text-zinc-700 dark:hover:text-zinc-200">
          {ar ? "English" : "العربية"}
        </button>
      </form>
    </div>
  );
}
