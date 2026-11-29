// SPDX-License-Identifier: Elastic-2.0
// Copyright (c) 2026 ClaymoreLab
import { afterEach, describe, expect, it, vi } from "vitest";

const get = vi.fn();
vi.mock("@/lib/api", () => ({ api: { get: (...args: unknown[]) => get(...args) } }));

const answer = (bootId: string) => ({ json: async () => ({ ok: true, data: { bootId } }) });
const down = () => ({ json: async () => Promise.reject(new Error("502")) });

describe("waitForNewApiProcess", () => {
  afterEach(() => get.mockReset());

  it("waits through the old process and the gap until a new one answers", async () => {
    get
      .mockReturnValueOnce(answer("old"))
      .mockReturnValueOnce(down())
      .mockReturnValueOnce(answer("new"));
    const { waitForNewApiProcess } = await import("@/lib/queries/model-profiles");

    await waitForNewApiProcess("old", { pollMs: 1, timeoutMs: 1_000 });

    expect(get).toHaveBeenCalledTimes(3);
  });

  it("gives up when the API never comes back", async () => {
    get.mockImplementation(down);
    const { RestartTimeoutError, waitForNewApiProcess } = await import(
      "@/lib/queries/model-profiles"
    );

    await expect(
      waitForNewApiProcess("old", { pollMs: 1, timeoutMs: 20 }),
    ).rejects.toBeInstanceOf(RestartTimeoutError);
  });
});
