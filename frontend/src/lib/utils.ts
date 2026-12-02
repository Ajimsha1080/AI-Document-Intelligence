import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";
import { uiLanguage } from "./i18n";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

/**
 * Normalizes digits to Arabic-Indic (Eastern Arabic numerals: ٠١٢٣٤٥٦٧٨٩)
 */
export function toArabicIndicDigits(value: string | number): string {
  const arabicNumerals = ["٠", "١", "٢", "٣", "٤", "٥", "٦", "٧", "٨", "٩"];
  return String(value).replace(/[0-9]/g, (digit) => arabicNumerals[parseInt(digit, 10)]);
}

/**
 * Formats UAE Dirham currency amounts according to current locale
 */
export function formatCurrencyAED(amount: number, useArabicNumerals: boolean = false): string {
  const formattedStandard = new Intl.NumberFormat("en-AE", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(amount);

  if (useArabicNumerals) {
    return `${toArabicIndicDigits(formattedStandard)} د.إ`;
  }
  return `AED ${formattedStandard}`;
}

/**
 * One date-time style for the whole interface, in the interface language: "02 Dec 2026, 11:41".
 * Arabic text is formatted as Arabic, so it reads correctly right to left.
 */
export function formatDateTime(value: string | number | Date | null | undefined, parts: "datetime" | "time" = "datetime"): string {
  if (value === null || value === undefined || value === "") return "–";
  const d = new Date(value);
  if (isNaN(d.getTime())) return "–";
  const locale = uiLanguage() === "ar" ? "ar-AE-u-nu-latn" : "en-GB";
  const time: Intl.DateTimeFormatOptions = { hour: "2-digit", minute: "2-digit" };
  return parts === "time"
    ? d.toLocaleTimeString(locale, time)
    : d.toLocaleString(locale, { day: "2-digit", month: "short", year: "numeric", ...time });
}

/**
 * Formats date to display format with optional Arabic numerals
 */
export function formatDateBilingual(dateStr: string, isArabic: boolean = false): string {
  try {
    const d = new Date(dateStr);
    if (isNaN(d.getTime())) return dateStr;

    const formatted = d.toLocaleDateString(isArabic ? "ar-AE" : "en-GB", {
      year: "numeric",
      month: "short",
      day: "numeric",
    });

    return formatted;
  } catch {
    return dateStr;
  }
}

/** Quotes a CSV cell and stops spreadsheet apps from running it as a formula. */
export function csvCell(value: unknown): string {
  let text = String(value ?? "");
  if (/^[=+\-@\t\r]/.test(text)) text = `'${text}`;
  return `"${text.replace(/"/g, '""')}"`;
}

export function downloadBlob(blob: Blob, fileName: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = fileName;
  a.click();
  // Revoking immediately can cancel the download
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
