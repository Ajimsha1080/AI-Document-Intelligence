"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";

// One request per page load, shared by every panel that says where processing happens
let pending: Promise<string | null> | null = null;

function load(): Promise<string | null> {
  if (!pending) {
    pending = api.rag
      .info()
      .then((info) => info.external_host || null)
      .catch(() => {
        pending = null; // not signed in yet, or offline: ask again next time
        return null;
      });
  }
  return pending;
}

/** The outside AI service that writes Ask answers, or null when everything runs on this server. */
export function useAiHost(): string | null {
  const [host, setHost] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    load().then((h) => live && setHost(h));
    return () => {
      live = false;
    };
  }, []);
  return host;
}
