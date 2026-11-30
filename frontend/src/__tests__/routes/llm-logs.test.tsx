import type { ComponentType } from "react";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const clearMock = vi.hoisted(() => vi.fn());

vi.mock("@tanstack/react-router", () => ({
  createFileRoute: () => (options: Record<string, unknown>) => ({ options }),
}));

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

vi.mock("@/lib/queries/llm-logs", () => ({
  useLlmLogs: () => ({
    data: {
      pages: [
        {
          data: {
            items: [
              {
                id: 7,
                created_at: "2026-11-30T03:00:00Z",
                source: "pydantic_ai",
                model: "deepseek-v4-pro",
                status: "ok",
                duration_ms: 1234,
                input_tokens: 10,
                output_tokens: 20,
                task_type: "build_characters",
                task_id: "t1",
                project_id: "p1",
                bytes: 2048,
                error: "",
                violation_count: 1,
              },
            ],
            next_before_id: null,
          },
        },
      ],
    },
    isLoading: false,
    isFetching: false,
    hasNextPage: false,
    refetch: vi.fn(),
  }),
  useLlmLog: (id: number | null) => ({
    isLoading: false,
    data:
      id == null
        ? undefined
        : {
            data: {
              id: 7,
              created_at: "2026-11-30T03:00:00Z",
              source: "pydantic_ai",
              model: "deepseek-v4-pro",
              status: "ok",
              duration_ms: 1234,
              input_tokens: 10,
              output_tokens: 20,
              task_type: "build_characters",
              task_id: "t1",
              project_id: "p1",
              bytes: 2048,
              error: "",
              violation_count: 1,
              violations: [{ where: "system-prompt", runs: ["角色"] }],
              request: { messages: [{ content: "extract characters" }] },
              response: { parts: [{ content: "Maya" }] },
            },
          },
  }),
  useLlmLogStats: () => ({
    data: {
      data: {
        count: 1,
        bytes: 4096,
        max_bytes: 200 * 1024 * 1024,
        enabled: true,
        violation_calls: 1,
        task_types: ["build_characters"],
        project_ids: ["p1"],
      },
    },
    refetch: vi.fn(),
  }),
  useClearLlmLogs: () => ({ mutateAsync: clearMock, isPending: false }),
}));

import { ConfirmDialogHost } from "@/components/confirm-dialog-host";
import { Route } from "@/routes/_app/llm-logs";

function renderPage() {
  const Component = (Route as unknown as { options: { component: ComponentType } }).options
    .component;
  return render(
    <>
      <ConfirmDialogHost />
      <Component />
    </>,
  );
}

describe("LLM logs page", () => {
  beforeEach(() => clearMock.mockReset());

  it("lists calls and opens one to show its input", async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(screen.getByRole("button", { name: /build_characters/ }));
    expect(screen.getByText("输入")).toBeInTheDocument();
    expect(screen.getAllByText("deepseek-v4-pro").length).toBeGreaterThan(0);
    await user.click(screen.getByRole("button", { name: /全部展开/ }));
    expect(screen.getByText("extract characters")).toBeInTheDocument();
  });

  it("flags a request that still carried Chinese for an English project", async () => {
    const user = userEvent.setup();
    renderPage();
    expect(screen.getByText("中文")).toBeInTheDocument();
    expect(screen.getByText(/1 次请求含中文/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /build_characters/ }));
    expect(screen.getByText("英文项目的模型请求里仍含中文模板文本")).toBeInTheDocument();
    expect(screen.getByText(/system-prompt: 角色/)).toBeInTheDocument();
  });

  it("clears the log only after confirmation", async () => {
    clearMock.mockResolvedValue({ ok: true, data: { deleted: 1, bytes_after: 0 } });
    const user = userEvent.setup();
    renderPage();
    await user.click(screen.getByRole("button", { name: /清空日志/ }));
    expect(clearMock).not.toHaveBeenCalled();
    await user.click(await screen.findByRole("button", { name: "清空" }));
    await waitFor(() => expect(clearMock).toHaveBeenCalledTimes(1));
  });
});
