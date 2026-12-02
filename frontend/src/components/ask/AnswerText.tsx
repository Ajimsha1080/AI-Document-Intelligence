"use client";

import React from "react";

/**
 * Shows an answer written in simple markdown (bold, lists, headings, tables) as React elements.
 * Nothing is inserted as HTML, so text from documents cannot add markup or scripts.
 * Citations like [1] become small buttons that open that source.
 */

type Props = {
  text: string;
  onCite?: (n: number) => void;
  className?: string;
};

function inline(text: string, onCite: Props["onCite"], key: string): React.ReactNode[] {
  const out: React.ReactNode[] = [];
  const pattern = /\*\*([^*]+)\*\*|\[(\d{1,2})\]/g;
  let last = 0;
  let match: RegExpExecArray | null;
  let i = 0;
  while ((match = pattern.exec(text))) {
    if (match.index > last) out.push(text.slice(last, match.index));
    if (match[1] !== undefined) {
      out.push(<strong key={`${key}-b${i++}`} className="font-semibold">{match[1]}</strong>);
    } else {
      const n = Number(match[2]);
      out.push(
        <button
          key={`${key}-c${i++}`}
          type="button"
          onClick={() => onCite?.(n)}
          className="inline-flex items-center justify-center min-w-[1.25rem] h-4 px-1 mx-0.5 align-text-top rounded bg-zinc-200 dark:bg-zinc-700 text-[10px] font-semibold text-zinc-700 dark:text-zinc-200 hover:bg-zinc-300 dark:hover:bg-zinc-600"
          aria-label={`Source ${n}`}
        >
          {n}
        </button>,
      );
    }
    last = pattern.lastIndex;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

const cells = (line: string) => line.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
const isDivider = (line: string) => /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/.test(line);

export function AnswerText({ text, onCite, className = "" }: Props) {
  const lines = (text || "").replace(/\r/g, "").split("\n");
  const blocks: React.ReactNode[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const key = `l${i}`;
    if (!line.trim()) {
      i++;
      continue;
    }
    // Table: consecutive lines starting with "|"
    if (line.trim().startsWith("|")) {
      const rows: string[][] = [];
      let header: string[] | null = null;
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        if (isDivider(lines[i])) {
          if (rows.length === 1 && !header) header = rows.pop() || null;
        } else {
          rows.push(cells(lines[i]));
        }
        i++;
      }
      blocks.push(
        <div key={key} className="overflow-x-auto my-1">
          <table className="text-xs border-collapse w-full">
            {header && (
              <thead>
                <tr>
                  {header.map((c, j) => (
                    <th key={j} className="border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-800/60 px-2 py-1 text-start font-semibold">
                      {inline(c, onCite, `${key}h${j}`)}
                    </th>
                  ))}
                </tr>
              </thead>
            )}
            <tbody>
              {rows.map((r, ri) => (
                <tr key={ri}>
                  {r.map((c, j) => (
                    <td key={j} className="border border-zinc-200 dark:border-zinc-700 px-2 py-1 align-top">
                      {inline(c, onCite, `${key}r${ri}c${j}`)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
      continue;
    }
    // List: consecutive "- ", "* ", "• " or "1. " lines (indented lines nest one level)
    if (/^\s*([-*•]|\d+[.)])\s+/.test(line)) {
      const items: { text: string; nested: boolean }[] = [];
      const ordered = /^\s*\d+[.)]\s+/.test(line);
      while (i < lines.length && /^\s*([-*•]|\d+[.)])\s+/.test(lines[i])) {
        items.push({ text: lines[i].replace(/^\s*([-*•]|\d+[.)])\s+/, ""), nested: /^\s{2,}/.test(lines[i]) });
        i++;
      }
      const ListTag = ordered ? "ol" : "ul";
      blocks.push(
        <ListTag key={key} className={`${ordered ? "list-decimal" : "list-disc"} ps-5 space-y-0.5`}>
          {items.map((it, j) => (
            <li key={j} className={it.nested ? "ms-4" : ""}>{inline(it.text, onCite, `${key}i${j}`)}</li>
          ))}
        </ListTag>,
      );
      continue;
    }
    // Heading
    const heading = line.match(/^\s*#{1,4}\s+(.*)$/);
    if (heading) {
      blocks.push(<p key={key} className="font-semibold">{inline(heading[1], onCite, key)}</p>);
      i++;
      continue;
    }
    blocks.push(<p key={key}>{inline(line, onCite, key)}</p>);
    i++;
  }
  return (
    <div dir="auto" className={`text-sm leading-relaxed space-y-2 ${className}`}>
      {blocks}
    </div>
  );
}
