// SPDX-License-Identifier: Elastic-2.0
// Copyright (c) 2026 ClaymoreLab
import { ChevronDown, ChevronRight } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { cn } from "@/lib/utils";

const LONG_STRING = 400;

type Json = null | boolean | number | string | Json[] | { [key: string]: Json };

/** A string whose whole content is a JSON object/array (model output, tool args). */
function parseEmbeddedJson(value: string): Json | undefined {
  const trimmed = value.trim();
  if (!(trimmed.startsWith("{") || trimmed.startsWith("["))) return undefined;
  try {
    const parsed = JSON.parse(trimmed) as Json;
    return parsed !== null && typeof parsed === "object" ? parsed : undefined;
  } catch {
    return undefined;
  }
}

function summary(value: Json[] | { [key: string]: Json }): string {
  return Array.isArray(value) ? `[${value.length}]` : `{${Object.keys(value).length}}`;
}

function Primitive({ value }: { value: null | boolean | number | string }) {
  const { t } = useTranslation();
  const [full, setFull] = useState(false);
  if (value === null) return <span className="text-muted-foreground italic">null</span>;
  if (typeof value === "boolean") return <span className="text-warning">{String(value)}</span>;
  if (typeof value === "number") return <span className="text-success">{value}</span>;
  const long = value.length > LONG_STRING;
  const shown = long && !full ? `${value.slice(0, LONG_STRING)}…` : value;
  return (
    <span className="whitespace-pre-wrap break-words text-foreground [overflow-wrap:anywhere]">
      <span className="text-muted-foreground">&quot;</span>
      {shown}
      <span className="text-muted-foreground">&quot;</span>
      {long ? (
        <button
          type="button"
          className="ml-2 text-primary hover:underline"
          onClick={() => setFull((v) => !v)}
        >
          {full
            ? t("llmLogs.json.showLess")
            : t("llmLogs.json.showMore", { count: value.length })}
        </button>
      ) : null}
    </span>
  );
}

function Node({
  name,
  value,
  depth,
  expandDepth,
}: {
  name?: string;
  value: Json;
  depth: number;
  expandDepth: number;
}) {
  const { t } = useTranslation();
  const parsed = typeof value === "string" ? parseEmbeddedJson(value) : undefined;
  const container =
    parsed ?? (value !== null && typeof value === "object" ? value : undefined);
  const [open, setOpen] = useState(depth < expandDepth);

  const label =
    name !== undefined ? (
      <span className="text-muted-foreground">
        {name}
        <span className="mx-1">:</span>
      </span>
    ) : null;

  if (container === undefined) {
    return (
      <div className="flex gap-0 py-px pl-5">
        {label}
        <Primitive value={value as null | boolean | number | string} />
      </div>
    );
  }

  const entries: [string, Json][] = Array.isArray(container)
    ? container.map((item, index) => [String(index), item])
    : Object.entries(container);

  return (
    <div className="py-px">
      <button
        type="button"
        aria-expanded={open}
        className="flex items-center gap-1 rounded-sm text-left hover:bg-muted/60"
        onClick={() => setOpen((v) => !v)}
      >
        {open ? (
          <ChevronDown className="size-4 shrink-0 text-muted-foreground" />
        ) : (
          <ChevronRight className="size-4 shrink-0 text-muted-foreground" />
        )}
        {label}
        <span className="text-muted-foreground">{summary(container)}</span>
        {parsed !== undefined ? (
          <span className="ml-1 rounded-full bg-muted px-1.5 text-muted-foreground">
            {t("llmLogs.json.parsedString")}
          </span>
        ) : null}
      </button>
      {open ? (
        <div className="ml-2 border-l border-border pl-2">
          {entries.length === 0 ? (
            <div className="pl-5 text-muted-foreground">{t("llmLogs.json.empty")}</div>
          ) : (
            entries.map(([key, item]) => (
              <Node
                key={key}
                name={key}
                value={item}
                depth={depth + 1}
                expandDepth={expandDepth}
              />
            ))
          )}
        </div>
      ) : null}
    </div>
  );
}

/**
 * Collapsible, pretty JSON. Objects and arrays toggle per key; strings that hold
 * JSON are parsed and shown as a tree too. Remount with a new `key` and
 * `expandDepth` to expand or collapse everything.
 */
export function JsonTree({
  value,
  expandDepth = 2,
  className,
}: {
  value: unknown;
  expandDepth?: number;
  className?: string;
}) {
  return (
    <div className={cn("font-mono text-xs leading-5", className)}>
      <Node value={(value ?? null) as Json} depth={0} expandDepth={expandDepth} />
    </div>
  );
}
