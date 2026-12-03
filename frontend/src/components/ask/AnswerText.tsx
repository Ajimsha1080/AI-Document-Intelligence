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

const LIST_ITEM = /^\s*([-*•]|\d+[.)])\s+/;
type Item = { text: string; number: number | null; children: Item[] };

const indent = (line: string) => (line.match(/^\s*/)?.[0].length ?? 0);

function parseItem(line: string): Item {
  const marker = line.match(LIST_ITEM)?.[1] ?? "-";
  return { text: line.replace(LIST_ITEM, ""), number: /^\d/.test(marker) ? parseInt(marker, 10) : null, children: [] };
}

function renderList(items: Item[], onCite: Props["onCite"], key: string): React.ReactNode {
  const ordered = items.length > 0 && items[0].number !== null;
  const ListTag = ordered ? "ol" : "ul";
  // Written numbers are kept only when they count up; "1. 1. 1." (common in markdown) is numbered in order
  const numbers = items.map((it) => it.number);
  const keepNumbers = ordered && numbers.every((n, j) => n !== null && (j === 0 || n > (numbers[j - 1] as number)));
  return (
    <ListTag key={key} className={`${ordered ? "list-decimal" : "list-disc"} ps-5 space-y-1`}>
      {items.map((it, j) => (
        <li key={j} value={keepNumbers && it.number !== null ? it.number : undefined}>
          {inline(it.text, onCite, `${key}i${j}`)}
          {it.children.length > 0 && <div className="mt-1">{renderList(it.children, onCite, `${key}i${j}n`)}</div>}
        </li>
      ))}
    </ListTag>
  );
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
    // List: "- ", "* ", "• " or "1. " lines. Blank lines between items do not end the list, the number written
    // in the text is the one shown, and indented items form a nested list under the item before them.
    if (LIST_ITEM.test(line)) {
      const items: Item[] = [];
      const baseIndent = indent(line);
      while (i < lines.length) {
        if (!lines[i].trim()) {
          let next = i + 1;
          while (next < lines.length && !lines[next].trim()) next++;
          if (next < lines.length && LIST_ITEM.test(lines[next])) {
            i = next;
            continue;
          }
          break;
        }
        if (!LIST_ITEM.test(lines[i])) break;
        const item = parseItem(lines[i]);
        if (indent(lines[i]) > baseIndent && items.length) items[items.length - 1].children.push(item);
        else items.push(item);
        i++;
      }
      blocks.push(renderList(items, onCite, key));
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
