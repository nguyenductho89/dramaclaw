// SPDX-License-Identifier: Elastic-2.0
// Copyright (c) 2026 ClaymoreLab
import type { Beat } from "@/types/episode";
import type { H3Take, H3TakeIssue, H3TakeKind } from "@/lib/queries/video";

export type H3TakeFilter = "all" | "warnings" | H3TakeKind;

export interface H3ListItem {
  /** The beat that carries the prompt and the clip (the take's first beat). */
  anchor: number;
  beats: Beat[];
  take: H3Take | null;
}

/** One list item per take; a beat outside every take (no plan yet) stands on its own. */
export function groupBeatsByTake(beats: Beat[], takes: H3Take[]): H3ListItem[] {
  const byBeat = new Map<number, H3Take>();
  for (const take of takes) for (const n of take.beats) byBeat.set(n, take);
  const items: H3ListItem[] = [];
  const seen = new Set<number>();
  for (const beat of beats) {
    const take = byBeat.get(beat.beat_number) ?? null;
    if (!take) {
      items.push({ anchor: beat.beat_number, beats: [beat], take: null });
      continue;
    }
    if (seen.has(take.anchor)) continue;
    seen.add(take.anchor);
    const members = beats.filter((b) => take.beats.includes(b.beat_number));
    items.push({ anchor: take.anchor, beats: members, take });
  }
  return items;
}

/** The remarks the model review left on a take (none when it was not reviewed or found nothing). */
export function takeIssues(take: H3Take | null | undefined): H3TakeIssue[] {
  return take?.review?.issues ?? [];
}

export function filterItems(items: H3ListItem[], filter: H3TakeFilter): H3ListItem[] {
  if (filter === "all") return items;
  if (filter === "warnings") return items.filter((item) => takeIssues(item.take).length > 0);
  return items.filter((item) => item.take?.kind === filter);
}

/** The anchor of the item a beat belongs to, so selecting any beat of a take selects the take. */
export function anchorOf(items: H3ListItem[], beatNum: number | null): number | null {
  if (beatNum === null) return null;
  return items.find((item) => item.beats.some((b) => b.beat_number === beatNum))?.anchor ?? beatNum;
}

export function takeSpan(take: H3Take): string {
  const first = take.beats[0];
  const last = take.beats[take.beats.length - 1];
  return first === last ? `#${first}` : `#${first}-${last}`;
}

export function takeSeconds(take: H3Take): number {
  return take.seconds * take.segments.length;
}
