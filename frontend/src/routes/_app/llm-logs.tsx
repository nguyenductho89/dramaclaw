// SPDX-License-Identifier: Elastic-2.0
// Copyright (c) 2026 ClaymoreLab
import { createFileRoute } from "@tanstack/react-router";
import { ArrowLeft, Check, ChevronsDownUp, ChevronsUpDown, Copy, RefreshCw, Trash2 } from "lucide-react";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";

import { JsonTree } from "@/components/json-tree/JsonTree";
import { confirmDialog } from "@/components/confirm-dialog-host";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  type LlmLogFilters,
  type LlmLogSummary,
  useClearLlmLogs,
  useLlmLog,
  useLlmLogStats,
  useLlmLogs,
} from "@/lib/queries/llm-logs";
import { cn } from "@/lib/utils";

const EMPTY_FILTERS: LlmLogFilters = { task_type: "", project_id: "", status: "", q: "", violations: "" };

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function formatTime(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString();
}

function FilterSelect({
  value,
  onChange,
  label,
  options,
}: {
  value: string;
  onChange: (value: string) => void;
  label: string;
  options: { value: string; label: string }[];
}) {
  return (
    <select
      aria-label={label}
      value={value}
      onChange={(event) => onChange(event.target.value)}
      className="h-8 min-w-0 max-w-[200px] rounded-full border border-border bg-card px-3 text-xs text-foreground"
    >
      <option value="">{label}</option>
      {options.map((option) => (
        <option key={option.value} value={option.value}>
          {option.label}
        </option>
      ))}
    </select>
  );
}

function LogRow({
  item,
  selected,
  onSelect,
}: {
  item: LlmLogSummary;
  selected: boolean;
  onSelect: () => void;
}) {
  const { t } = useTranslation();
  const tokens =
    item.input_tokens != null || item.output_tokens != null
      ? `${item.input_tokens ?? "–"} → ${item.output_tokens ?? "–"}`
      : "";
  return (
    <button
      type="button"
      onClick={onSelect}
      className={cn(
        "flex w-full flex-col gap-1 rounded-md px-3 py-2 text-left transition-colors duration-100 hover:bg-muted/60",
        selected && "bg-muted",
      )}
    >
      <div className="flex items-center gap-2">
        <span
          className={cn(
            "size-2 shrink-0 rounded-full",
            item.status === "ok" ? "bg-success" : "bg-destructive",
          )}
          aria-label={t(`llmLogs.status.${item.status}`)}
        />
        <span className="truncate text-sm text-foreground">
          {item.task_type || t("llmLogs.noTask")}
        </span>
        {item.violation_count > 0 ? (
          <Badge variant="destructive" className="shrink-0">
            {t("llmLogs.badge.language")}
          </Badge>
        ) : null}
        <span className="ml-auto shrink-0 text-xs text-muted-foreground">
          {formatTime(item.created_at)}
        </span>
      </div>
      <div className="flex items-center gap-2 pl-4 font-mono text-xs text-muted-foreground">
        <span className="truncate">{item.model}</span>
        <span className="ml-auto shrink-0">{item.duration_ms} ms</span>
        {tokens ? <span className="shrink-0">{tokens}</span> : null}
      </div>
      {item.status === "error" && item.error ? (
        <div className="truncate pl-4 text-xs text-destructive">{item.error}</div>
      ) : null}
    </button>
  );
}

function JsonPanel({ value }: { value: unknown }) {
  const { t } = useTranslation();
  const [mode, setMode] = useState<{ depth: number; version: number }>({ depth: 2, version: 0 });
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(JSON.stringify(value, null, 2));
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      toast.error(t("llmLogs.copyFailed"));
    }
  };
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2">
      <div className="flex shrink-0 gap-1">
        <Button
          size="sm"
          variant="ghost"
          onClick={() => setMode((m) => ({ depth: 99, version: m.version + 1 }))}
        >
          <ChevronsUpDown className="size-4" />
          {t("llmLogs.json.expandAll")}
        </Button>
        <Button
          size="sm"
          variant="ghost"
          onClick={() => setMode((m) => ({ depth: 1, version: m.version + 1 }))}
        >
          <ChevronsDownUp className="size-4" />
          {t("llmLogs.json.collapseAll")}
        </Button>
        <Button size="sm" variant="ghost" className="ml-auto" onClick={() => void copy()}>
          {copied ? <Check className="size-4" /> : <Copy className="size-4" />}
          {t("llmLogs.json.copy")}
        </Button>
      </div>
      <div className="ui-scrollbar min-h-0 flex-1 overflow-auto rounded-md bg-muted/30 p-3">
        <JsonTree key={mode.version} value={value} expandDepth={mode.depth} />
      </div>
    </div>
  );
}

function MetaRow({ label, value }: { label: string; value: string | number | null }) {
  if (value === null || value === "") return null;
  return (
    <div className="flex gap-3 py-1 text-sm">
      <span className="w-28 shrink-0 text-muted-foreground">{label}</span>
      <span className="min-w-0 break-all font-mono text-xs leading-5 text-foreground">{value}</span>
    </div>
  );
}

function LogDetail({ id, onBack }: { id: number; onBack: () => void }) {
  const { t } = useTranslation();
  const detail = useLlmLog(id);
  const item = detail.data?.data;

  if (detail.isLoading) {
    return <div className="p-4 text-sm text-muted-foreground">{t("common.loading")}</div>;
  }
  if (!item) {
    return <div className="p-4 text-sm text-muted-foreground">{t("llmLogs.notFound")}</div>;
  }
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2 p-3">
      <div className="flex shrink-0 items-center gap-2">
        <Button size="icon-sm" variant="ghost" className="lg:hidden" onClick={onBack} aria-label={t("common.back")}>
          <ArrowLeft className="size-4" />
        </Button>
        <span className="truncate text-sm text-foreground">{item.task_type || t("llmLogs.noTask")}</span>
        <Badge variant={item.status === "ok" ? "secondary" : "destructive"}>
          {t(`llmLogs.status.${item.status}`)}
        </Badge>
        <span className="ml-auto truncate font-mono text-xs text-muted-foreground">{item.model}</span>
      </div>
      {item.violations.length > 0 ? (
        <div className="shrink-0 rounded-md bg-destructive/10 p-3 text-xs text-destructive">
          <div className="mb-1 font-medium">{t("llmLogs.violations.title")}</div>
          <ul className="space-y-0.5 font-mono">
            {item.violations.map((violation) => (
              <li key={violation.where} className="[overflow-wrap:anywhere]">
                {violation.where}: {violation.runs.join(", ")}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      <Tabs defaultValue="request" className="flex min-h-0 flex-1 flex-col">
        <TabsList className="shrink-0 self-start">
          <TabsTrigger value="request">{t("llmLogs.tabs.input")}</TabsTrigger>
          <TabsTrigger value="response">{t("llmLogs.tabs.output")}</TabsTrigger>
          <TabsTrigger value="meta">{t("llmLogs.tabs.meta")}</TabsTrigger>
        </TabsList>
        <TabsContent value="request" className="flex min-h-0 flex-1 flex-col">
          <JsonPanel value={item.request} />
        </TabsContent>
        <TabsContent value="response" className="flex min-h-0 flex-1 flex-col">
          {item.status === "error" ? (
            <pre className="mb-2 shrink-0 whitespace-pre-wrap break-words rounded-md bg-destructive/10 p-3 font-mono text-xs text-destructive">
              {item.error}
            </pre>
          ) : null}
          <JsonPanel value={item.response} />
        </TabsContent>
        <TabsContent value="meta" className="ui-scrollbar min-h-0 flex-1 overflow-auto">
          <MetaRow label={t("llmLogs.meta.time")} value={formatTime(item.created_at)} />
          <MetaRow label={t("llmLogs.meta.model")} value={item.model} />
          <MetaRow label={t("llmLogs.meta.source")} value={item.source} />
          <MetaRow label={t("llmLogs.meta.duration")} value={`${item.duration_ms} ms`} />
          <MetaRow label={t("llmLogs.meta.inputTokens")} value={item.input_tokens} />
          <MetaRow label={t("llmLogs.meta.outputTokens")} value={item.output_tokens} />
          <MetaRow label={t("llmLogs.meta.taskType")} value={item.task_type} />
          <MetaRow label={t("llmLogs.meta.taskId")} value={item.task_id} />
          <MetaRow label={t("llmLogs.meta.project")} value={item.project_id} />
          <MetaRow label={t("llmLogs.meta.size")} value={formatBytes(item.bytes)} />
          <MetaRow label={t("llmLogs.meta.error")} value={item.error} />
        </TabsContent>
      </Tabs>
    </div>
  );
}

export function LlmLogsPage() {
  const { t } = useTranslation();
  const [filters, setFilters] = useState<LlmLogFilters>(EMPTY_FILTERS);
  const [search, setSearch] = useState("");
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const logs = useLlmLogs(filters);
  const stats = useLlmLogStats();
  const clear = useClearLlmLogs();
  const items = useMemo(() => logs.data?.pages.flatMap((page) => page.data.items) ?? [], [logs.data]);
  const statsData = stats.data?.data;

  const setFilter = (key: keyof LlmLogFilters, value: string) => {
    setFilters((current) => ({ ...current, [key]: value }));
    setSelectedId(null);
  };

  const handleClear = async () => {
    const confirmed = await confirmDialog({
      title: t("llmLogs.clear.title"),
      description: t("llmLogs.clear.description"),
      confirmText: t("llmLogs.clear.confirm"),
      confirmVariant: "destructive",
    });
    if (!confirmed) return;
    try {
      const result = await clear.mutateAsync();
      setSelectedId(null);
      toast.success(t("llmLogs.clear.done", { count: result.data.deleted }));
    } catch (error) {
      toast.error(error instanceof Error ? error.message : String(error));
    }
  };

  const refresh = () => {
    void logs.refetch();
    void stats.refetch();
  };

  return (
    <div className="flex h-full min-h-0 flex-col gap-3 p-3 lg:p-4">
      <div className="flex shrink-0 flex-wrap items-center gap-2">
        <h1 className="text-base font-medium text-foreground">{t("llmLogs.title")}</h1>
        {statsData ? (
          <span className="text-xs text-muted-foreground">
            {t("llmLogs.stats", {
              count: statsData.count,
              size: formatBytes(statsData.bytes),
              max: formatBytes(statsData.max_bytes),
            })}
            {statsData.violation_calls > 0
              ? ` · ${t("llmLogs.statsViolations", { count: statsData.violation_calls })}`
              : ""}
            {statsData.enabled ? "" : ` · ${t("llmLogs.disabled")}`}
          </span>
        ) : null}
        <div className="ml-auto flex gap-1">
          <Button size="sm" variant="ghost" onClick={refresh} disabled={logs.isFetching}>
            <RefreshCw className={cn("size-4", logs.isFetching && "animate-spin")} />
            {t("llmLogs.refresh")}
          </Button>
          <Button
            size="sm"
            variant="destructive"
            onClick={() => void handleClear()}
            disabled={clear.isPending || !statsData?.count}
          >
            <Trash2 className="size-4" />
            {t("llmLogs.clear.button")}
          </Button>
        </div>
      </div>

      <div className="flex shrink-0 flex-wrap gap-2">
        <form
          className="min-w-0 flex-1 basis-[200px]"
          onSubmit={(event) => {
            event.preventDefault();
            setFilter("q", search.trim());
          }}
        >
          <Input
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            onBlur={() => setFilter("q", search.trim())}
            placeholder={t("llmLogs.searchPlaceholder")}
            className="h-8 rounded-full text-sm"
          />
        </form>
        <FilterSelect
          label={t("llmLogs.filters.allTasks")}
          value={filters.task_type}
          onChange={(value) => setFilter("task_type", value)}
          options={(statsData?.task_types ?? []).map((value) => ({ value, label: value }))}
        />
        <FilterSelect
          label={t("llmLogs.filters.allProjects")}
          value={filters.project_id}
          onChange={(value) => setFilter("project_id", value)}
          options={(statsData?.project_ids ?? []).map((value) => ({ value, label: value }))}
        />
        <FilterSelect
          label={t("llmLogs.filters.allStatuses")}
          value={filters.status}
          onChange={(value) => setFilter("status", value)}
          options={[
            { value: "ok", label: t("llmLogs.status.ok") },
            { value: "error", label: t("llmLogs.status.error") },
            { value: "blocked", label: t("llmLogs.status.blocked") },
          ]}
        />
        <FilterSelect
          label={t("llmLogs.filters.language")}
          value={filters.violations}
          onChange={(value) => setFilter("violations", value)}
          options={[{ value: "1", label: t("llmLogs.filters.violationsOnly") }]}
        />
      </div>

      <div className="flex min-h-0 flex-1 gap-3">
        <div
          className={cn(
            "ui-scrollbar min-h-0 w-full overflow-y-auto rounded-md bg-card/60 p-1 lg:w-[420px] lg:shrink-0",
            selectedId != null && "hidden lg:block",
          )}
        >
          {logs.isLoading ? (
            <div className="p-4 text-sm text-muted-foreground">{t("common.loading")}</div>
          ) : items.length === 0 ? (
            <div className="p-4 text-sm text-muted-foreground">{t("llmLogs.empty")}</div>
          ) : (
            <>
              {items.map((item) => (
                <LogRow
                  key={item.id}
                  item={item}
                  selected={item.id === selectedId}
                  onSelect={() => setSelectedId(item.id)}
                />
              ))}
              {logs.hasNextPage ? (
                <Button
                  variant="ghost"
                  size="sm"
                  className="mt-1 w-full"
                  disabled={logs.isFetchingNextPage}
                  onClick={() => void logs.fetchNextPage()}
                >
                  {t("llmLogs.loadMore")}
                </Button>
              ) : null}
            </>
          )}
        </div>
        <div
          className={cn(
            "min-h-0 min-w-0 flex-1 flex-col rounded-md bg-card/60",
            selectedId != null ? "flex" : "hidden lg:flex",
          )}
        >
          {selectedId != null ? (
            <LogDetail id={selectedId} onBack={() => setSelectedId(null)} />
          ) : (
            <div className="p-4 text-sm text-muted-foreground">{t("llmLogs.selectHint")}</div>
          )}
        </div>
      </div>
    </div>
  );
}

export const Route = createFileRoute("/_app/llm-logs")({
  component: LlmLogsPage,
});
