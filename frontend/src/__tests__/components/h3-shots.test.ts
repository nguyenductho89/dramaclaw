import { describe, expect, it } from "vitest";

import {
  h3FallbackReason,
  parseH3ShotConfig,
  serializeH3ShotConfig,
} from "@/components/episode/h3-shots/h3-shot-config";
import {
  referenceNumber,
  tokenizeH3Prompt,
  usedImageNumbers,
} from "@/components/episode/h3-shots/h3-prompt-preview";
import { topTabForPathname } from "@/lib/episode-nav";

describe("h3 shots", () => {
  it("routes /h3-shots to its own tab", () => {
    expect(topTabForPathname("/projects/x/episodes/1/h3-shots")).toBe("h3shots");
    expect(topTabForPathname("/projects/x/episodes/1/beats")).toBe("beats");
  });

  it("tokenizes H3 labels and editor markers", () => {
    const tokens = tokenizeH3Prompt("<Subject 1> is in <Picture 2>, voice <Audio 1>, 见@图片1 和 图片3");
    const refs = tokens.flatMap((t) => (t.kind === "ref" ? [`${t.media}:${t.n}`] : []));
    expect(refs).toEqual(["image:2", "audio:1", "image:1", "image:3"]);
    expect(usedImageNumbers(tokens)).toEqual([1, 2, 3]);
  });

  it("drops the fallback notice once the prompt is edited by hand", () => {
    const config = parseH3ShotConfig(
      JSON.stringify({ final_prompt: "draft", prompt_source: "fallback", prompt_fallback_reason: "why" }),
    );
    expect(h3FallbackReason(config)).toBe("why");
    const edited = { ...config, finalPrompt: "mine" };
    expect(h3FallbackReason(edited)).toBeNull();
    expect(JSON.parse(serializeH3ShotConfig(edited)).prompt_source).toBe("edited");
    expect(JSON.parse(serializeH3ShotConfig(config)).prompt_source).toBe("fallback");
  });

  it("reads the number out of a reference label", () => {
    expect(referenceNumber("图片2")).toBe(2);
    expect(referenceNumber("未发送")).toBe(0);
  });

  it("serializes with the assets-only flag and keeps unknown fields", () => {
    const cfg = parseH3ShotConfig(JSON.stringify({ custom: 1, duration: 40, ratio: "9:16" }));
    expect(cfg.duration).toBe(15);
    const out = JSON.parse(
      serializeH3ShotConfig({ ...cfg, finalPrompt: "p", promptGuidance: " g " }),
    );
    expect(out).toMatchObject({
      custom: 1,
      mode: "multimodal_reference",
      final_prompt: "p",
      prompt_guidance: "g",
      ratio: "9:16",
      h3_assets_only: true,
    });
  });
});

import { anchorOf, filterItems, groupBeatsByTake, takeSeconds, takeSpan } from "@/components/episode/h3-shots/h3-takes";
import type { H3Take } from "@/lib/queries/video";
import type { Beat } from "@/types/episode";

const beat = (n: number): Beat => ({ beat_number: n, narration_segment: "", visual_description: `b${n}` }) as Beat;
const take = (anchor: number, beats: number[], kind: H3Take["kind"] = "continuous"): H3Take => ({
  anchor,
  beats,
  segments: [beats],
  seconds: 12,
  engine: "v16",
  kind,
  split_reason: "start",
  note: "",
  references: [],
});

describe("h3 takes", () => {
  const beats = [1, 2, 3, 4, 5].map(beat);
  const takes = [take(1, [1, 2, 3]), take(4, [4], "long_move")];

  it("makes one list item per take and keeps unplanned beats single", () => {
    const items = groupBeatsByTake(beats, takes);
    expect(items.map((i) => [i.anchor, i.beats.length, i.take?.kind ?? null])).toEqual([
      [1, 3, "continuous"],
      [4, 1, "long_move"],
      [5, 1, null],
    ]);
  });

  it("selects the take when any of its beats is selected", () => {
    const items = groupBeatsByTake(beats, takes);
    expect(anchorOf(items, 3)).toBe(1);
    expect(anchorOf(items, 5)).toBe(5);
    expect(anchorOf(items, null)).toBeNull();
  });

  it("filters by kind, leaving unplanned beats out of a kind filter", () => {
    const items = groupBeatsByTake(beats, takes);
    expect(filterItems(items, "long_move").map((i) => i.anchor)).toEqual([4]);
    expect(filterItems(items, "all")).toHaveLength(3);
  });

  it("describes a take by its beat range and total length", () => {
    expect(takeSpan(takes[0])).toBe("#1-3");
    expect(takeSpan(takes[1])).toBe("#4");
    expect(takeSeconds({ ...takes[0], segments: [[1], [2], [3]] })).toBe(36);
  });
});

import { takeIssues } from "@/components/episode/h3-shots/h3-takes";

describe("h3 take review remarks", () => {
  const reviewed: H3Take = {
    ...take(1, [1, 2, 3]),
    review: {
      reviewed_at: "2026-12-04T00:00:00+00:00",
      issues: [{ code: "space_change", beats: [2], note: "the bottom and the top of the stairs" }],
    },
  };
  const beats = [1, 2, 3, 4].map(beat);

  it("reads the remarks of a reviewed take and none from an unreviewed one", () => {
    expect(takeIssues(reviewed)).toHaveLength(1);
    expect(takeIssues(take(4, [4]))).toEqual([]);
    expect(takeIssues(null)).toEqual([]);
  });

  it("filters to the takes that carry remarks", () => {
    const items = groupBeatsByTake(beats, [reviewed, take(4, [4])]);
    expect(filterItems(items, "warnings").map((i) => i.anchor)).toEqual([1]);
    expect(filterItems(items, "all")).toHaveLength(2);
  });
});
