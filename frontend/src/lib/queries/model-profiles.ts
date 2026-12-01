// SPDX-License-Identifier: Elastic-2.0
// Copyright (c) 2026 ClaymoreLab
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/lib/api";
import { expectBackendRestart } from "@/lib/dev-backend-watch";
import { queryKeys } from "@/lib/query-keys";
import type { OkResponse } from "@/types/api";

export interface ModelProfile {
  name: string;
  /** Committed with the code; can be selected but not edited. */
  builtin: boolean;
  base: string;
  /** `*_MODEL` environment name → model. */
  models: Record<string, string>;
}

export interface ModelProfilesState {
  /** New on every API start. */
  bootId: string;
  /** Profile the running API loaded; empty when it was started without one. */
  running: string;
  /** Profile the next API start will load. */
  active: string;
  /** True when the start script restarts the API on request. */
  supervised: boolean;
  unfinishedTasks: number;
  allowedModels: string[];
  visionModel: string;
  visionModels: string[];
  claudeModels: string[];
  gatewayOnlyTasks: string[];
  /** False when no Claude wrapper answers on its port. */
  claudeWrapperUp: boolean;
  visionTasks: string[];
  profiles: ModelProfile[];
}

export interface ApplyModelProfileInput {
  name: string;
  base?: string;
  models?: Record<string, string>;
}

export interface ApplyModelProfileResult {
  /** False when the choice was saved but the API has to be restarted by hand. */
  restarted: boolean;
}

const RESTART_POLL_MS = 1_500;
const RESTART_TIMEOUT_MS = 90_000;

async function fetchModelProfiles(timeout?: number) {
  return api
    .get("api/v1/model-profiles", timeout ? { timeout, retry: 0 } : undefined)
    .json<OkResponse<ModelProfilesState>>();
}

/** Resolves once a different API process answers; requests fail while it is down. */
export async function waitForNewApiProcess(
  previousBootId: string,
  { pollMs = RESTART_POLL_MS, timeoutMs = RESTART_TIMEOUT_MS } = {},
): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, pollMs));
    try {
      const response = await fetchModelProfiles(5_000);
      if (response.data.bootId !== previousBootId) return;
    } catch {
      // The API is between processes.
    }
  }
  throw new RestartTimeoutError();
}

export class RestartTimeoutError extends Error {
  constructor() {
    super("The API did not come back after the restart.");
    this.name = "RestartTimeoutError";
  }
}

export function useModelProfiles(enabled: boolean) {
  return useQuery({
    queryKey: queryKeys.modelProfiles(),
    queryFn: () => fetchModelProfiles(),
    enabled,
    // Keeps the running-task count current while the page is open.
    refetchInterval: 5_000,
  });
}

export function useApplyModelProfile() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (input: ApplyModelProfileInput): Promise<ApplyModelProfileResult> => {
      const response = await api
        .post("api/v1/model-profiles/apply", { json: input })
        .json<OkResponse<{ restarting: boolean; bootId: string }>>();
      if (!response.data.restarting) return { restarted: false };
      // The dev watcher polls less often than we do, so allow it extra time.
      const withdraw = expectBackendRestart(RESTART_TIMEOUT_MS + 10_000);
      try {
        await waitForNewApiProcess(response.data.bootId);
      } catch (error) {
        withdraw();
        throw error;
      }
      return { restarted: true };
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.modelProfiles() });
      void queryClient.invalidateQueries({ queryKey: queryKeys.modelGateway() });
    },
  });
}

export function useDeleteModelProfile() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (name: string) =>
      api
        .delete(`api/v1/model-profiles/${encodeURIComponent(name)}`)
        .json<OkResponse<ModelProfilesState>>(),
    onSuccess: (response) => {
      queryClient.setQueryData(queryKeys.modelProfiles(), response);
    },
  });
}
