import { ARABIC } from "./arabic";

let current: "en" | "ar" = "en";

/** Called by AppProvider while rendering, so every component below it uses the same language. */
export function setUiLanguage(language: "en" | "ar") {
  current = language;
}

export function uiLanguage() {
  return current;
}

/** Translates interface text; {0}, {1}... are replaced by the arguments. */
export function tx(english: string, ...args: unknown[]): string {
  const text = current === "ar" ? ARABIC[english] ?? english : english;
  return text.replace(/\{(\d+)\}/g, (_, i) => String(args[Number(i)] ?? ""));
}
