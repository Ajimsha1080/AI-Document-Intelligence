"use client";

import React from "react";
import { useApp, ScreenId } from "@/context/AppContext";
import { tx } from "@/lib/i18n";
import { useAiHost } from "@/lib/useAiHost";
import {
  Inbox,
  CheckSquare,
  Sparkles,
  FileCode2,
  Shield,
  Users,
  Compass,
  ArrowUpRight,
  ShieldCheck,
  X,
} from "lucide-react";

export function Sidebar() {
  const {
    currentScreen,
    setCurrentScreen,
    documents,
    activeTenant,
    language,
    isMobileMenuOpen,
    setIsMobileMenuOpen,
    setInboxFilter,
    setInboxTypeFilter,
    stats,
    userRole,
  } = useApp();
  const aiHost = useAiHost();

  const totalCount = stats?.total ?? documents.length;
  const needsReviewCount = stats?.by_status.needs_review ?? documents.filter((d) => d.status === "needs_review").length;
  const emiratesIdNeedsReviewCount = documents.filter(
    (d) => d.documentType === "emirates_id" && d.status === "needs_review"
  ).length;
  const invoiceCount = stats?.by_type.commercial_invoice ?? documents.filter((d) => d.documentType === "commercial_invoice").length;

  const navLinks = [
    {
      id: "command" as ScreenId,
      label: tx("Inbox"),
      icon: Inbox,
      badge: totalCount > 0 ? totalCount : undefined,
    },
    {
      id: "review" as ScreenId,
      label: tx("My review queue"),
      icon: CheckSquare,
      badge: needsReviewCount > 0 ? needsReviewCount : undefined,
      badgeAmber: true,
    },
    {
      id: "ask" as ScreenId,
      label: tx("Ask documents"),
      icon: Sparkles,
    },
    {
      id: "schemas" as ScreenId,
      label: tx("Document types"),
      icon: FileCode2,
    },
    {
      id: "governance" as ScreenId,
      label: tx("Audit & access"),
      icon: Shield,
    },
    {
      id: "team" as ScreenId,
      label: tx("Team"),
      icon: Users,
    },
    {
      id: "welcome" as ScreenId,
      label: tx("Getting started"),
      icon: Compass,
    },
  ];

  // Audit, access and team administration need the admin role
  const visibleLinks = navLinks.filter((l) => userRole === "admin" || (l.id !== "governance" && l.id !== "team"));

  const isCurrent = (id: ScreenId) => {
    if (id === "command" && (currentScreen === "command" || currentScreen === "dashboard" || currentScreen === "documents")) return true;
    if (id === "schemas" && (currentScreen === "schemas" || currentScreen === "builder")) return true;
    if (id === "governance" && (currentScreen === "governance" || currentScreen === "audit" || currentScreen === "settings")) return true;
    return currentScreen === id;
  };

  const handleNavigate = (id: ScreenId) => {
    if (id === "command") {
      setInboxFilter("all");
      setInboxTypeFilter(null);
    }
    setCurrentScreen(id);
    setIsMobileMenuOpen(false);
  };

  const navContent = (
    <>
      {/* Navigation Links */}
      <nav aria-label={tx("Main")} className="flex-1 flex flex-col gap-1.5 overflow-y-auto">
        <span className="px-3 pb-1 text-xs font-bold text-zinc-400 uppercase tracking-wider">
          {tx("Workspace")}
        </span>

        {visibleLinks.map((item) => {
          const Icon = item.icon;
          const active = isCurrent(item.id);

          return (
            <button
              key={item.id}
              onClick={() => handleNavigate(item.id)}
              className={`w-full flex items-center justify-between px-3 py-2.5 rounded-xl text-sm font-medium transition text-start cursor-pointer ${
                active
                  ? "bg-zinc-100 dark:bg-zinc-800 text-zinc-950 dark:text-zinc-50 font-semibold shadow-xs"
                  : "text-zinc-600 dark:text-zinc-400 hover:bg-zinc-50 dark:hover:bg-zinc-800/60 hover:text-zinc-900 dark:hover:text-zinc-100"
              }`}
            >
              <div className="flex items-center gap-3 truncate">
                <Icon
                  className={`w-[18px] h-[18px] shrink-0 ${
                    active ? "text-zinc-950 dark:text-zinc-50" : "text-zinc-400"
                  }`}
                />
                <span className="truncate">{item.label}</span>
              </div>

              {item.badge !== undefined && (
                <span
                  className={`text-xs font-bold px-2 py-0.5 rounded-full ${
                    item.badgeAmber
                      ? "text-amber-800 bg-amber-100 dark:bg-amber-950 dark:text-amber-300"
                      : "text-zinc-600 bg-zinc-200 dark:bg-zinc-800 dark:text-zinc-300"
                  }`}
                >
                  {item.badge}
                </span>
              )}
            </button>
          );
        })}

        {/* Saved Views */}
        <div className="pt-5 flex flex-col gap-1">
          <span className="px-3 pb-1 text-xs font-bold text-zinc-400 uppercase tracking-wider">
            {tx("Saved Views")}
          </span>
          <button
            onClick={() => {
              setInboxFilter("needs_review");
              setInboxTypeFilter("emirates_id");
              setCurrentScreen("command");
              setIsMobileMenuOpen(false);
            }}
            className="w-full flex items-center justify-between px-3 py-2 rounded-lg text-sm text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-200 hover:bg-zinc-50 dark:hover:bg-zinc-800/60 transition text-start cursor-pointer"
          >
            <span>{language === "ar" ? "هويات للمراجعة" : "IDs Needing Review"}</span>
            <span className="text-xs text-zinc-400 font-semibold">{emiratesIdNeedsReviewCount}</span>
          </button>
          <button
            onClick={() => {
              setInboxFilter("all");
              setInboxTypeFilter("commercial_invoice");
              setCurrentScreen("command");
              setIsMobileMenuOpen(false);
            }}
            className="w-full flex items-center justify-between px-3 py-2 rounded-lg text-sm text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-200 hover:bg-zinc-50 dark:hover:bg-zinc-800/60 transition text-start cursor-pointer"
          >
            <span>{language === "ar" ? "الفواتير" : "Invoices"}</span>
            <span className="text-xs text-zinc-400 font-semibold">{invoiceCount}</span>
          </button>
        </div>

        {/* Public Landing Page Showcase */}
        <div className="pt-3">
          <button
            onClick={() => handleNavigate("landing")}
            className={`w-full flex items-center justify-between px-3 py-2 rounded-lg text-sm transition text-start cursor-pointer ${
              currentScreen === "landing"
                ? "bg-zinc-100 dark:bg-zinc-800 text-zinc-950 dark:text-zinc-50 font-bold"
                : "text-zinc-500 hover:bg-zinc-50 dark:hover:bg-zinc-800/60"
            }`}
          >
            <span className="flex items-center gap-2.5">
              <span className="w-1.5 h-1.5 rounded-full bg-zinc-950 dark:bg-zinc-100" />
              <span>{tx("Landing Page")}</span>
            </span>
            <ArrowUpRight className="w-4 h-4 text-zinc-400" />
          </button>
        </div>
      </nav>

      {/* Sovereign Air-Gap Status Box at bottom */}
      <div className="mt-auto pt-3">
        <div className="p-3 rounded-xl bg-zinc-50 dark:bg-zinc-950/60 border border-zinc-200 dark:border-zinc-800 text-xs sm:text-sm flex flex-col gap-1.5">
          <div className="flex items-center gap-2 font-bold text-zinc-900 dark:text-zinc-100 text-xs sm:text-sm">
            <ShieldCheck className="w-4 h-4 text-zinc-900 dark:text-zinc-100 shrink-0" />
            <span>{aiHost ? tx("Documents stay on this server") : tx("Local processing")}</span>
          </div>
          <p className="text-[11px] sm:text-xs text-zinc-500 leading-snug">
            {aiHost ? (
              <>
                {tx("Reading and search run here. Ask answers are written by")}{" "}
                <bdi className="font-medium">{aiHost}</bdi>
                {tx(", which receives each question and the matching excerpts.")}
              </>
            ) : (
              tx("Processing runs on this server. No document content is sent to outside services.")
            )}
          </p>
          <div className="pt-1.5 border-t border-zinc-200 dark:border-zinc-800 flex items-center justify-between text-xs text-zinc-400 font-medium">
            <span>{tx(activeTenant.tier.split(" ")[0])}</span>
            <span className="text-zinc-900 dark:text-zinc-100 font-bold">{tx("Demo")}</span>
          </div>
        </div>
      </div>
    </>
  );

  return (
    <>
      {/* Desktop Persistent Sidebar */}
      <aside className="hidden md:flex w-64 shrink-0 bg-white dark:bg-zinc-900 border-e border-zinc-200 dark:border-zinc-800 flex-col py-5 px-3.5 select-none h-full">
        {navContent}
      </aside>

      {/* Mobile Slide-Over Drawer with Backdrop */}
      {isMobileMenuOpen && (
        <div className="fixed inset-0 z-50 md:hidden flex animate-in fade-in duration-150">
          <div
            className="fixed inset-0 bg-black/60 backdrop-blur-xs transition-opacity"
            onClick={() => setIsMobileMenuOpen(false)}
          />
          <aside className="relative w-72 max-w-[85vw] bg-white dark:bg-zinc-900 h-full p-4 flex flex-col z-10 shadow-2xl animate-in slide-in-from-left duration-200">
            {/* Mobile Drawer Header */}
            <div className="flex items-center justify-between pb-3 mb-2 border-b border-zinc-100 dark:border-zinc-800">
              <span className="font-bold text-sm text-zinc-900 dark:text-zinc-100">
                {language === "ar" ? activeTenant.nameAr : activeTenant.nameEn}
              </span>
              <button
                type="button"
                onClick={() => setIsMobileMenuOpen(false)}
                className="p-1 rounded-md text-zinc-400 hover:text-zinc-700 dark:hover:text-zinc-200"
                aria-label={tx("Close menu")}
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            {navContent}
          </aside>
        </div>
      )}
    </>
  );
}
