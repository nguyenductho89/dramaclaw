// SPDX-License-Identifier: Elastic-2.0
// Copyright (c) 2026 ClaymoreLab
import { useId, useMemo, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import { AlertTriangle, Loader2, Trash2 } from "lucide-react";

import { confirmDialog } from "@/components/confirm-dialog-host";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { backendErrorToastMessage } from "@/lib/api-errors";
import {
  RestartTimeoutError,
  useApplyModelProfile,
  useDeleteModelProfile,
  useModelProfiles,
  type ApplyModelProfileInput,
  type ModelProfilesState,
} from "@/lib/queries/model-profiles";

// Same rule as the backend: the name becomes a file name.
const PROFILE_NAME = /^[a-z0-9][a-z0-9-]{0,39}$/;
const ERROR_CODES = [
  "tasks_running",
  "restarting",
  "invalid_name",
  "read_only",
  "in_use",
  "needs_vision",
  "gateway_only",
] as const;

interface Draft {
  /** Profile the edits start from. */
  source: string;
  edits: Record<string, string>;
  /** Null until the user types a name. */
  name: string | null;
}

export function ModelProfileSettings({ open }: { open: boolean }) {
  const { t } = useTranslation();
  const query = useModelProfiles(open);
  const state = query.data?.data;

  return (
    <section className="px-5 py-5">
      <h2 className="font-heading text-sm font-medium">{t("settings.profiles.title")}</h2>
      <p className="mt-1 max-w-[640px] text-xs text-muted-foreground">
        {t("settings.profiles.description")}
      </p>
      {state ? (
        <ProfileEditor state={state} />
      ) : query.isError ? (
        <p role="alert" className="mt-4 text-sm text-destructive">
          {t("settings.profiles.loadFailed")}
        </p>
      ) : (
        <Loader2 className="mt-4 size-4 animate-spin text-muted-foreground" aria-hidden />
      )}
    </section>
  );
}

function ProfileEditor({ state }: { state: ModelProfilesState }) {
  const { t } = useTranslation();
  const selectId = useId();
  const nameId = useId();
  const apply = useApplyModelProfile();
  const remove = useDeleteModelProfile();
  const [draft, setDraft] = useState<Draft>(() => ({
    source: state.active,
    edits: {},
    name: null,
  }));

  const source =
    state.profiles.find((profile) => profile.name === draft.source) ??
    state.profiles.find((profile) => profile.name === state.active) ??
    state.profiles[0];
  const models = useMemo(
    () => ({ ...source?.models, ...draft.edits }),
    [source, draft.edits],
  );
  if (!source) return null;

  const visionTasks = new Set(state.visionTasks);
  const gatewayOnly = new Set(state.gatewayOnlyTasks);
  const claude = new Set(state.claudeModels);
  const usesClaude = Object.values(models).some((model) => claude.has(model));
  const tasks = Object.keys(models).sort(
    // Tasks that can be changed come first.
    (a, b) => Number(visionTasks.has(a)) - Number(visionTasks.has(b)) || a.localeCompare(b),
  );
  const edited = tasks.some((task) => models[task] !== source.models[task]);
  // A built-in profile cannot be overwritten, so edits need a new name.
  const name = draft.name ?? (source.builtin ? "" : source.name);
  const nameTaken = state.profiles.some(
    (profile) => profile.name === name && profile.name !== source.name,
  );
  const nameValid =
    !edited ||
    (PROFILE_NAME.test(name) && !nameTaken && !(source.builtin && name === source.name));
  const switching = source.name !== state.active;
  // The saved choice has not been loaded by the running API yet.
  const pending = state.running !== "" && state.running !== state.active;
  const blockedByTasks = state.supervised && state.unfinishedTasks > 0;
  const busy = apply.isPending || remove.isPending;
  const canApply = !busy && !blockedByTasks && nameValid && (edited || switching || pending);
  const canDelete =
    !source.builtin && source.name !== state.active && source.name !== state.running;

  const errorMessage = (error: unknown) => {
    if (error instanceof RestartTimeoutError) return t("settings.profiles.errors.restart_timeout");
    const detail = (error as { data?: { detail?: { code?: string } } } | null)?.data?.detail;
    const code = ERROR_CODES.find((known) => known === detail?.code);
    return code ? t(`settings.profiles.errors.${code}`) : backendErrorToastMessage(error, t);
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!canApply) return;
    const input: ApplyModelProfileInput = edited
      ? { name, base: source.base, models }
      : { name: source.name };
    try {
      const result = await apply.mutateAsync(input);
      setDraft({ source: input.name, edits: {}, name: null });
      toast.success(
        t(result.restarted ? "settings.profiles.restarted" : "settings.profiles.savedNeedsRestart"),
      );
    } catch (error) {
      toast.error(errorMessage(error));
    }
  };

  const handleDelete = async () => {
    const confirmed = await confirmDialog({
      title: t("settings.profiles.delete.title"),
      description: t("settings.profiles.delete.description", { name: source.name }),
      confirmText: t("settings.profiles.delete.confirm"),
      cancelText: t("settings.profiles.delete.cancel"),
      confirmVariant: "destructive",
    });
    if (!confirmed) return;
    try {
      await remove.mutateAsync(source.name);
      setDraft({ source: state.active, edits: {}, name: null });
    } catch (error) {
      toast.error(errorMessage(error));
    }
  };

  // Sets every task that may run on the family; vision and gateway-only tasks keep what they can use.
  const setAll = (family: "deepseek" | "claude") =>
    setDraft((current) => {
      const edits = { ...current.edits };
      for (const task of tasks) {
        const choice =
          family === "claude"
            ? gatewayOnly.has(task)
              ? null
              : "sonnet"
            : visionTasks.has(task)
              ? state.visionModel
              : "deepseek-flash";
        if (choice) edits[task] = choice;
      }
      return { ...current, edits };
    });

  const warnings = [
    usesClaude && !state.claudeWrapperUp ? t("settings.profiles.wrapperDown") : null,
    state.running === "" ? t("settings.profiles.notLoaded") : null,
    state.running !== "" && !state.supervised ? t("settings.profiles.manualRestart") : null,
    pending && !apply.isPending
      ? t("settings.profiles.pending", { active: state.active, running: state.running })
      : null,
    blockedByTasks
      ? t("settings.profiles.tasksRunning", { total: state.unfinishedTasks })
      : null,
  ].filter((warning): warning is string => warning !== null);

  return (
    <form className="mt-4 max-w-[720px]" onSubmit={submit}>
      <div className="flex flex-wrap items-end gap-2">
        <div className="grid gap-1.5">
          <Label htmlFor={selectId}>{t("settings.profiles.profile")}</Label>
          <Select
            value={source.name}
            disabled={busy}
            onValueChange={(value) => {
              if (value) setDraft({ source: String(value), edits: {}, name: null });
            }}
          >
            <SelectTrigger id={selectId} className="min-w-64">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {state.profiles.map((profile) => (
                <SelectItem key={profile.name} value={profile.name}>
                  {profile.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="flex h-9 items-center gap-2">
          {source.builtin ? (
            <Badge variant="outline">{t("settings.profiles.builtin")}</Badge>
          ) : null}
          {source.name === state.running ? (
            <Badge variant="secondary">{t("settings.profiles.inUse")}</Badge>
          ) : null}
          {canDelete ? (
            <Button type="button" variant="ghost" size="sm" disabled={busy} onClick={handleDelete}>
              <Trash2 className="size-4" aria-hidden />
              {t("settings.profiles.delete.action")}
            </Button>
          ) : null}
        </div>
      </div>

      {warnings.map((warning) => (
        <p key={warning} className="mt-3 flex items-start gap-2 text-xs text-amber-500">
          <AlertTriangle className="mt-0.5 size-3.5 shrink-0" aria-hidden />
          {warning}
        </p>
      ))}

      <div className="mt-4 flex gap-2">
        <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => setAll("deepseek")}>
          {t("settings.profiles.setAllDeepseek")}
        </Button>
        <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => setAll("claude")}>
          {t("settings.profiles.setAllClaude")}
        </Button>
      </div>

      <ul className="mt-2 divide-y divide-border rounded-md border border-border">
        {tasks.map((task) => {
          const locked = visionTasks.has(task);
          return (
            <li key={task} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-1.5">
              <span className="min-w-0 flex-1 truncate font-mono text-xs" title={task}>
                {task}
              </span>
              {locked ? (
                <span className="text-xs text-muted-foreground">
                  {t("settings.profiles.sendsImages")}
                </span>
              ) : null}
              <div className="flex gap-1" role="group" aria-label={task}>
                {state.allowedModels.map((model) => {
                  const selected = models[task] === model;
                  return (
                    <Button
                      key={model}
                      type="button"
                      size="sm"
                      variant={selected ? "secondary" : "ghost"}
                      aria-pressed={selected}
                      disabled={
                        busy ||
                        (locked && !state.visionModels.includes(model)) ||
                        (gatewayOnly.has(task) && claude.has(model))
                      }
                      className={selected ? undefined : "text-muted-foreground"}
                      onClick={() =>
                        setDraft((current) => ({
                          ...current,
                          edits: { ...current.edits, [task]: model },
                        }))
                      }
                    >
                      {model}
                    </Button>
                  );
                })}
              </div>
            </li>
          );
        })}
      </ul>

      {/* Stays in view while the task list scrolls. */}
      <div className="sticky bottom-0 -mx-5 mt-4 flex flex-wrap items-end gap-3 border-t border-border bg-black px-5 py-3">
        {edited ? (
          <div className="grid gap-1.5">
            <Label htmlFor={nameId}>{t("settings.profiles.saveAs")}</Label>
            <Input
              id={nameId}
              value={name}
              maxLength={40}
              disabled={busy}
              aria-invalid={name !== "" && !nameValid}
              placeholder={t("settings.profiles.namePlaceholder")}
              className="w-64"
              onChange={(event) =>
                setDraft((current) => ({ ...current, name: event.target.value }))
              }
            />
          </div>
        ) : null}
        <Button type="submit" disabled={!canApply}>
          {apply.isPending ? <Loader2 className="size-4 animate-spin" aria-hidden /> : null}
          {t(
            apply.isPending
              ? "settings.profiles.applying"
              : state.supervised
                ? "settings.profiles.applyAndRestart"
                : "settings.profiles.save",
          )}
        </Button>
        {edited && !nameValid ? (
          <p className="pb-2 text-xs text-muted-foreground">
            {t(nameTaken ? "settings.profiles.nameTaken" : "settings.profiles.nameRule")}
          </p>
        ) : null}
      </div>
    </form>
  );
}
