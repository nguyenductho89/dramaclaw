// SPDX-License-Identifier: Elastic-2.0
// Copyright (c) 2026 ClaymoreLab
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/lib/api";
import { p } from "@/lib/api-path";
import { jsonWithBackendError } from "@/lib/api-errors";
import { queryKeys } from "@/lib/query-keys";
import type { OkResponse } from "@/types/api";

export interface LlmLogFilters {
  task_type: string;
  project_id: string;
  status: string;
  q: string;
  /** "1" lists only calls whose request still carried Chinese for an English project. */
  violations: string;
}

export interface LlmLogSummary {
  id: number;
  created_at: string;
  source: string;
  model: string;
  status: "ok" | "error" | "blocked";
  duration_ms: number;
  input_tokens: number | null;
  output_tokens: number | null;
  task_type: string;
  task_id: string;
  project_id: string;
  bytes: number;
  error: string;
  violation_count: number;
}

export interface LlmLogViolation {
  where: string;
  runs: string[];
}

export interface LlmLogDetail extends LlmLogSummary {
  violations: LlmLogViolation[];
  request: unknown;
  response: unknown;
}

export interface LlmLogPage {
  items: LlmLogSummary[];
  next_before_id: number | null;
}

export interface LlmLogStats {
  count: number;
  bytes: number;
  max_bytes: number;
  enabled: boolean;
  violation_calls: number;
  task_types: string[];
  project_ids: string[];
}

const PAGE_SIZE = 50;

export function useLlmLogs(filters: LlmLogFilters) {
  return useInfiniteQuery({
    queryKey: queryKeys.llmLogs(filters),
    initialPageParam: null as number | null,
    queryFn: ({ pageParam, signal }) => {
      const searchParams: Record<string, string | number> = { limit: PAGE_SIZE };
      for (const [key, value] of Object.entries(filters)) {
        if (!value) continue;
        if (key === "violations") searchParams.violations_only = "true";
        else searchParams[key] = value;
      }
      if (pageParam) searchParams.before_id = pageParam;
      return jsonWithBackendError<OkResponse<LlmLogPage>>(
        api.get("api/v1/llm-logs", { searchParams, signal }),
      );
    },
    getNextPageParam: (last) => last.data.next_before_id ?? undefined,
    staleTime: 5_000,
  });
}

export function useLlmLog(id: number | null) {
  return useQuery({
    queryKey: queryKeys.llmLog(id ?? 0),
    queryFn: ({ signal }) =>
      jsonWithBackendError<OkResponse<LlmLogDetail>>(
        api.get(p`api/v1/llm-logs/${String(id)}`, { signal }),
      ),
    enabled: id != null,
    staleTime: Infinity,
  });
}

export function useLlmLogStats() {
  return useQuery({
    queryKey: queryKeys.llmLogStats(),
    queryFn: ({ signal }) =>
      jsonWithBackendError<OkResponse<LlmLogStats>>(
        api.get("api/v1/llm-logs/stats", { signal }),
      ),
    staleTime: 5_000,
  });
}

export function useClearLlmLogs() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () =>
      jsonWithBackendError<OkResponse<{ deleted: number; bytes_after: number }>>(
        api.delete("api/v1/llm-logs"),
      ),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: queryKeys.llmLogsRoot() });
    },
  });
}
