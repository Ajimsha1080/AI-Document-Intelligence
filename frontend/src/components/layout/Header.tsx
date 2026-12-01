"use client";

import React, { useState } from "react";
import { useApp } from "@/context/AppContext";
import { tx } from "@/lib/i18n";
import { LanguageSwitcher } from "@/components/common/LanguageSwitcher";
import { Search, Plus, Sparkles, Menu, LogOut, Moon, Sun } from "lucide-react";

export function Header() {
  const [isProfileOpen, setIsProfileOpen] = useState(false);
  const {
    setCurrentScreen,
    language,
    currentUser,
    userRole,
    activeTenant,
    setIsUploadModalOpen,
    setIsCommandPaletteOpen,
    setIsMobileMenuOpen,
    theme,
    toggleTheme,
    logout,
  } = useApp();
  const ar = language === "ar";

  return (
    <header className="sticky top-0 z-30 w-full h-16 bg-white dark:bg-zinc-900 border-b border-zinc-200 dark:border-zinc-800 px-4 sm:px-8 flex items-center justify-between gap-3 select-none">
      {/* Brand & Organization Title & Mobile Hamburger */}
      <div className="flex items-center gap-2.5 min-w-0">
        <button
          type="button"
          onClick={() => setIsMobileMenuOpen(true)}
          className="md:hidden p-1.5 -ml-1 text-zinc-600 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800 rounded-lg transition shrink-0"
          aria-label={tx("Open Navigation Menu")}
        >
          <Menu className="w-5 h-5" />
        </button>

        <button
          type="button"
          onClick={() => setCurrentScreen("command")}
          className="text-sm sm:text-base font-bold text-zinc-900 dark:text-zinc-50 hover:opacity-85 transition truncate max-w-[150px] sm:max-w-none"
        >
          {language === "ar" ? activeTenant.nameAr : activeTenant.nameEn}
        </button>

        {/* Demo pill */}
        <span className="hidden md:inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-semibold text-zinc-800 dark:text-zinc-200 bg-zinc-100 dark:bg-zinc-800 border border-zinc-200 dark:border-zinc-700 shrink-0 whitespace-nowrap">
          <span className="w-1.5 h-1.5 rounded-full bg-zinc-950 dark:bg-zinc-100" />
          {ar ? "عرض تجريبي" : "Demo"}
        </span>
      </div>

      {/* Center: Command Palette Trigger (Desktop) */}
      <div className="flex-1 max-w-sm md:max-w-md lg:max-w-xl mx-auto hidden lg:block min-w-[240px] lg:min-w-[320px] px-2">
        <button
          type="button"
          onClick={() => setIsCommandPaletteOpen(true)}
          className="w-full h-10 px-3.5 bg-zinc-50 dark:bg-zinc-800/60 hover:bg-zinc-100 dark:hover:bg-zinc-800 border border-zinc-200 dark:border-zinc-700/80 rounded-xl text-xs sm:text-sm text-zinc-400 flex items-center justify-between gap-2 transition shadow-2xs overflow-hidden select-none whitespace-nowrap cursor-pointer"
        >
          <span className="flex items-center gap-2.5 min-w-0 flex-1 overflow-hidden whitespace-nowrap">
            <Search className="w-4 h-4 text-zinc-400 shrink-0" />
            <span className="truncate whitespace-nowrap block min-w-0 max-w-full text-start leading-none">
              {language === "ar" ? "ابحث في المستندات والحقول والأشخاص..." : "Search documents, fields, people…"}
            </span>
          </span>
          <kbd className="shrink-0 text-[11px] text-zinc-500 bg-white dark:bg-zinc-900 px-2 py-0.5 rounded-md border border-zinc-200 dark:border-zinc-700 font-semibold shadow-2xs leading-normal">
            ⌘K
          </kbd>
        </button>
      </div>

      {/* Right Controls */}
      <div className="flex items-center gap-2 sm:gap-2.5 shrink-0">
        {/* Mobile / Tablet Search Button */}
        <button
          type="button"
          onClick={() => setIsCommandPaletteOpen(true)}
          className="lg:hidden p-2 rounded-lg text-zinc-600 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800 transition"
          aria-label={tx("Open Search Command Palette")}
        >
          <Search className="w-4 h-4" />
        </button>

        {/* Quick Upload Button */}
        {userRole !== "viewer" && (
          <button
            type="button"
            onClick={() => setIsUploadModalOpen(true)}
            className="h-9 px-3.5 rounded-xl bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 text-xs sm:text-sm font-semibold hover:opacity-90 transition flex items-center gap-1.5 shadow-xs cursor-pointer"
          >
            <Plus className="w-4 h-4" />
            <span className="hidden sm:inline">{ar ? "تحميل" : "Upload"}</span>
          </button>
        )}

        {/* Ask AI Shortcut */}
        <button
          type="button"
          onClick={() => setCurrentScreen("ask")}
          className="h-9 px-3 rounded-xl border border-zinc-200 dark:border-zinc-800 hover:bg-zinc-100 dark:hover:bg-zinc-800 text-xs sm:text-sm font-medium text-zinc-700 dark:text-zinc-300 transition flex items-center gap-1.5 cursor-pointer"
          title={tx("Ask documents")}
        >
          <Sparkles className="w-4 h-4 text-zinc-900 dark:text-zinc-100" />
          <span className="hidden lg:inline">{ar ? "اسأل" : "Ask AI"}</span>
        </button>

        {/* Bilingual Switcher */}
        <LanguageSwitcher />

        {/* Profile menu */}
        <div className="relative">
          <button
            type="button"
            onClick={() => setIsProfileOpen((open) => !open)}
            aria-haspopup="menu"
            aria-expanded={isProfileOpen}
            className="w-9 h-9 rounded-full bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 flex items-center justify-center font-bold text-xs sm:text-sm shadow-xs hover:opacity-85"
            title={ar ? "الحساب" : "Account"}
          >
            {(currentUser?.name || "D").slice(0, 2).toUpperCase()}
          </button>
          {isProfileOpen && (
            <>
              <div className="fixed inset-0 z-40" onClick={() => setIsProfileOpen(false)} />
              <div role="menu" className="absolute end-0 mt-2 w-60 z-50 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 shadow-2xl p-2 text-xs text-start">
                <div className="px-3 py-2 border-b border-zinc-100 dark:border-zinc-800 mb-1">
                  <div className="font-semibold text-zinc-900 dark:text-zinc-100 truncate">{currentUser?.name}</div>
                  <div className="text-zinc-500">
                    {ar ? "جلسة تجريبية" : "Demo session"} · {userRole}
                  </div>
                </div>
                <button type="button" role="menuitem" onClick={toggleTheme} className="w-full px-3 py-2 rounded-lg hover:bg-zinc-100 dark:hover:bg-zinc-800 flex items-center gap-2 text-zinc-700 dark:text-zinc-300">
                  {theme === "dark" ? <Sun className="w-3.5 h-3.5" /> : <Moon className="w-3.5 h-3.5" />}
                  <span>{theme === "dark" ? (ar ? "الوضع النهاري" : "Light mode") : ar ? "الوضع الليلي" : "Dark mode"}</span>
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setIsProfileOpen(false);
                    logout();
                  }}
                  className="w-full px-3 py-2 rounded-lg hover:bg-zinc-100 dark:hover:bg-zinc-800 flex items-center gap-2 text-zinc-700 dark:text-zinc-300"
                >
                  <LogOut className="w-3.5 h-3.5" />
                  <span>{ar ? "الخروج من العرض" : "Exit demo"}</span>
                </button>
              </div>
            </>
          )}
        </div>
      </div>
    </header>
  );
}
