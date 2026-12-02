"""MiniMax H3 multishot graph (ComfyUI-H3-Multishot pack) for takes longer than one clip.

Ported from ad-with-skills `vendor/novelvideo/generators/runpod_minimax_h3_multishot_video.py`
(`build_h3_multishot_graph`, `join_shots_script`, `multishot_sampling_plan`), reduced to the one configuration this
gateway uses: the ref2va checkpoint with the turbo LoRA (euler + beta, 8 steps) and the realism LoRA, no PDD, no
chain normalisation. One `H3MultishotSampler` renders every segment and relays the last frame of segment k into
the first frame of segment k+1 inside the node, so the take comes back as one continuous video.
"""
from __future__ import annotations

import json
import os
import re

from . import h3_graph

CHECKPOINT = os.environ.get("RUNPOD_H3_UNET_REF2VA", "minimax_h3_ref2va_pruned_int8_convrot.safetensors")
TURBO_LORA = os.environ.get("RUNPOD_H3_MULTISHOT_TURBO_LORA", "lightx2v_hybrid-4to8step-full-fusion_Turbo_pruned.safetensors")
REALISM_LORA = h3_graph.V16["loras"][0]  # same realism LoRA and strength as the single-clip graph
TURBO_STEPS = int(os.environ.get("RUNPOD_H3_MULTISHOT_TURBO_STEPS", "8"))
MAX_SEGMENTS = 4  # the pack's author advises about four joins: texture sharpens with every one
MAX_IMAGES = 3  # reference images are batched once and shared by every segment
MAX_VOICES = h3_graph.MAX_VOICES
MULTISHOT_NODES = ("H3ModelLoaderAny", "H3ClipLoaderAny", "H3LoraStack", "H3MultishotSampler")


def join_shots_script(prompts: list[str]) -> str:
    """`H3MultishotSampler.script` in the node's JSON form. Every H3 prompt starts with `[Shot 1]`, so the plain
    `---` form would be taken for JSON by the node (it decides by the first character) and fail."""
    return json.dumps({"prompts": [p.strip() for p in prompts]}, ensure_ascii=False)


def build_multishot_graph(
    prompts: list[str], frames: list[int], ratio: str, image_names: list[str], voice_names: list[str], seed: int
) -> dict:
    """`frames[k]` is the 17k+5 length of segment k. The node takes one `frames_per_shot`, so all segments must have
    the same length (the caller plans equal segments); anything else is refused instead of rendering the wrong cut times."""
    assert 2 <= len(prompts) <= MAX_SEGMENTS, f"multishot takes 2-{MAX_SEGMENTS} segments"
    assert len(frames) == len(prompts)
    assert 1 <= len(image_names) <= MAX_IMAGES, f"multishot takes 1-{MAX_IMAGES} reference images"
    assert len(voice_names) <= MAX_VOICES
    assert len(set(frames)) == 1, f"multishot segments must have the same length, got {frames}"
    for n in frames:
        assert (n - 5) % 17 == 0 and n <= h3_graph.MAX_FRAMES, f"{n} frames is not a legal segment length"
    width, height = h3_graph.resolution(ratio)
    wf = h3_graph.V16
    g: dict = {
        "1": {"class_type": "H3ModelLoaderAny", "inputs": {"model_name": CHECKPOINT, "activation_reserve_gb": 0.0}},
        "2": {"class_type": "H3ClipLoaderAny", "inputs": {"clip_name": h3_graph.TEXT_ENCODER, "type": "minimax"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": h3_graph.VIDEO_VAE}},
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": h3_graph.AUDIO_VAE}},
        # Turbo first, realism second, as in the single-clip graph.
        "7": {"class_type": "H3LoraStack", "inputs": {
            "model": ["1", 0],
            "lora_1": TURBO_LORA, "strength_1": 1.0,
            "lora_2": REALISM_LORA[0], "strength_2": float(REALISM_LORA[1]),
            "lora_3": "None", "strength_3": 1.0, "lora_4": "None", "strength_4": 1.0}},
        "10": {"class_type": "H3MultishotSampler", "inputs": {
            "model": ["7", 0], "clip": ["2", 0], "video_vae": ["3", 0], "audio_vae": ["4", 0],
            "script": join_shots_script(prompts), "shot_count": len(prompts), "width": width, "height": height,
            "frames_per_shot": frames[0], "seed": int(seed), "steps": TURBO_STEPS, "seed_per_shot": True,
            "sampler_name": "euler", "scheduler": "beta", "self_anchor_voice": bool(voice_names),
            "save_every_shot": True}},  # always on: host-RAM OOM was seen on long chains without it
        "30": {"class_type": "CreateVideo", "inputs": {
            "images": ["10", 0], "audio": ["10", 1], "fps": h3_graph.FPS, "bit_depth": "auto",
            "color_space": "sRGB", "codec": "none"}},
        "31": {"class_type": "SaveVideo", "inputs": {
            "video": ["30", 0], "filename_prefix": "photoreal_multishot", "format": "mp4", "format.codec": "h264",
            "format.codec.encoding": "re-encode", "format.codec.encoding.crf": float(wf["crf"]), "codec": "auto"}},
    }
    for k, name in enumerate(image_names):
        g[str(110 + k)] = {"class_type": "LoadImage", "inputs": {"image": name}}
    batched = ["110", 0]
    for k in range(1, len(image_names)):  # ImageBatch folds two images per node
        g[str(120 + k)] = {"class_type": "ImageBatch", "inputs": {"image1": batched, "image2": [str(110 + k), 0]}}
        batched = [str(120 + k), 0]
    g["10"]["inputs"]["reference_images"] = batched
    for k, (name, slot) in enumerate(zip(voice_names, ("voice_ref", "voice_ref_2", "voice_ref_3"))):
        g[str(200 + k)] = {"class_type": "LoadAudio", "inputs": {"audio": name}}
        g["10"]["inputs"][slot] = [str(200 + k), 0]
    return g


def preflight(graph: dict, object_info: dict) -> None:
    """The pack must be installed with the nodes this graph uses; a different pack version fails here, not mid-render."""
    for nid in sorted(graph, key=int):
        ct = graph[nid]["class_type"]
        if ct not in object_info:
            hint = " (setup_h3_box.sh --workflow-v8 installs the pack)" if ct in MULTISHOT_NODES else ""
            raise RuntimeError(f"node {nid} {ct} is not installed on this server{hint}")
    spec = json.dumps(object_info["H3MultishotSampler"])
    for needle in ("script", "frames_per_shot", "reference_images", "voice_ref", "save_every_shot", "seed_per_shot"):
        if needle not in spec:
            raise RuntimeError(f"H3MultishotSampler on this server has no {needle!r}: the pack version differs from the one this graph was written for")
    ls = json.dumps(object_info["H3LoraStack"])
    if "lora_1" not in ls or not re.search(r"strength_1", ls):
        raise RuntimeError("H3LoraStack on this server has no lora_1/strength_1 slots")
