// SPDX-License-Identifier: Elastic-2.0
// Copyright (c) 2026 ClaymoreLab
import { useTranslation } from "react-i18next";

import { cn } from "@/lib/utils";

import { parseH3ShotConfig } from "./h3-shot-config";
import { Button } from "@/components/ui/button";

import { filterItems, takeIssues, takeSeconds, takeSpan, type H3ListItem, type H3TakeFilter } from "./h3-takes";

interface H3BeatListProps {
  items: H3ListItem[];
  selected: number | null;
  filter: H3TakeFilter;
  onFilter: (filter: H3TakeFilter) => void;
  onSelect: (beatNum: number) => void;
  onReview: () => void;
  reviewing: boolean;
}

const FILTERS: H3TakeFilter[] = ["all", "warnings", "dialogue", "continuous", "long_move", "montage"];

function Chip({ active, children }: { active: boolean; children: React.ReactNode }) {
  return (
    <span
      className={cn(
        "rounded-full border px-1.5 py-0.5 text-[10px] leading-none",
        active
          ? "border-primary/40 bg-primary/10 text-foreground/85"
          : "border-border/60 text-muted-foreground",
      )}
    >
      {children}
    </span>
  );
}

export function H3BeatList({ items, selected, filter, onFilter, onSelect, onReview, reviewing }: H3BeatListProps) {
  const { t } = useTranslation();
  const visible = filterItems(items, filter);
  return (
    <div className="flex flex-col gap-2">
      <Button
        type="button"
        size="sm"
        variant="outline"
        className="h-7 self-start text-xs"
        disabled={reviewing}
        onClick={onReview}
        data-testid="h3-review-takes"
      >
        {reviewing ? t("episode.h3Shots.reviewing") : t("episode.h3Shots.reviewTakes")}
      </Button>
      <div className="flex flex-wrap gap-1" role="group" aria-label={t("episode.h3Shots.filterLabel")}>
        {FILTERS.map((value) => (
          <button
            key={value}
            type="button"
            aria-pressed={filter === value}
            onClick={() => onFilter(value)}
            data-testid={`h3-filter-${value}`}
            className={cn(
              "rounded-full border px-2 py-0.5 text-[10px]",
              filter === value ? "border-primary/50 bg-primary/10" : "border-border/60 text-muted-foreground",
            )}
          >
            {value === "warnings" ? t("episode.h3Shots.filterWarnings") : t(`episode.h3Shots.kind.${value}`)}
          </button>
        ))}
      </div>
      <ul className="flex flex-col gap-1.5" aria-label={t("episode.h3Shots.listLabel")}>
        {visible.map((item) => {
          const anchorBeat = item.beats[0];
          const config = parseH3ShotConfig(anchorBeat.seedance2_config_json);
          const hasPrompt = config.assetsOnly && config.finalPrompt.trim().length > 0;
          const take = item.take;
          const issues = takeIssues(take);
          return (
            <li key={item.anchor}>
              <button
                type="button"
                onClick={() => onSelect(item.anchor)}
                data-testid={`h3-beat-${item.anchor}`}
                className={cn(
                  "flex w-full flex-col gap-1 rounded-lg border px-2.5 py-2 text-left transition-colors",
                  selected === item.anchor
                    ? "border-primary/50 bg-primary/10"
                    : "border-border/50 hover:bg-muted/40",
                )}
              >
                <span className="text-xs font-medium">
                  {take ? `${takeSpan(take)} · ${takeSeconds(take)}s` : `#${item.anchor}`}
                </span>
                <span className="line-clamp-2 text-[11px] text-muted-foreground">
                  {take?.note || anchorBeat.narration_segment || anchorBeat.visual_description}
                </span>
                <span className="flex flex-wrap gap-1">
                  {take ? (
                    <>
                      <Chip active>{t(`episode.h3Shots.kind.${take.kind}`)}</Chip>
                      <Chip active={take.engine === "multishot"}>
                        {take.engine === "multishot"
                          ? t("episode.h3Shots.multishot", { n: take.segments.length })
                          : t("episode.h3Shots.singleClip")}
                      </Chip>
                    </>
                  ) : null}
                  {issues.length > 0 ? (
                    <span
                      className="rounded-full border border-amber-500/50 bg-amber-500/10 px-1.5 py-0.5 text-[10px] leading-none"
                      title={issues.map((i) => i.note).join("\n")}
                      data-testid={`h3-issues-${item.anchor}`}
                    >
                      {`⚠ ${issues.length}`}
                    </span>
                  ) : null}
                  <Chip active={hasPrompt}>
                    {hasPrompt ? t("episode.h3Shots.promptReady") : t("episode.h3Shots.promptEmpty")}
                  </Chip>
                  <Chip active={Boolean(anchorBeat.video_url)}>{t("episode.h3Shots.videoReady")}</Chip>
                </span>
                {take && take.split_reason !== "start" ? (
                  <span className="text-[10px] text-muted-foreground">
                    {t("episode.h3Shots.splitReason", {
                      reason: t(`episode.h3Shots.split.${take.split_reason}`),
                    })}
                  </span>
                ) : null}
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
