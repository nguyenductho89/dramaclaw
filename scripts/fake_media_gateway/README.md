# fake_media_gateway

Stand-in for the NewAPI gateway. dramaclaw sends its model requests to the configured gateway;
this server forwards text calls and renders images and video with Qwen-Image 2.1 and MiniMax H3 (v16) on a ComfyUI server.
The graph code is ported from `ad-with-skills` (`tools/comfy_qwen.py`, `qwen_images.py`, `h3_workflow_graph.py`).

## Run

```
COMFY_URL=http://127.0.0.1:8188 uv run python -m scripts.fake_media_gateway --port 8790
```

**The usual way to run it is `scripts/start-gpu-stack.sh`** (see `docs/vi/gpu-stack.md`).

dramaclaw side: Community Edition does **not** read `NEWAPI_BASE_URL`. It reads the gateway from
`state/local/settings.db`, which `novelvideo gateway use-local` writes. (`NEWAPI_BASE_URL` / `NEWAPI_API_KEY`
apply to the enterprise edition only.) `profiles/deepseek-qwen-h3.env` holds the model, image, video and relay settings.

A command-line start forwards text to DeepSeek when `DEEPSEEK_API_KEY` is in the environment or the OS secret
store, and then requires the `FAKE_GATEWAY_API_KEY` token. The key is only sent to `api.deepseek.com` over HTTPS.
The gateway does not read `.env`. In Claude Code, `/rent-gpu` rents and sets up the GPU pod.

Text calls (prompt composers and other agents) are forwarded when `FAKE_GATEWAY_TEXT_UPSTREAM_URL` and
`FAKE_GATEWAY_TEXT_UPSTREAM_KEY` are set. If that upstream is a direct provider rather than a real NewAPI gateway,
also set `FAKE_GATEWAY_TEXT_MODEL` to one of its model names: every `DC-*-LLM` alias is rewritten to it, so
dramaclaw needs no per-task `*_MODEL` variables. Other model names pass through unchanged. The one replacement
model also receives the vision aliases, so calls that send images need a model that accepts them.

H3 Shots also needs `MiniMax-H3` in `NEWAPI_VIDEO_MODELS` and a media relay the gateway can reach. The profile
sets both; the relay is the gateway's own `/relay` route (`relay.py`), so no external storage is needed.

ComfyUI runs on a rented Vast.ai GPU pod, reached through `ssh -L 8188:127.0.0.1:8188`. How the pod is chosen and
set up lives in the private `nguyenductho89/ad-with-skills` repository; in Claude Code, `/rent-gpu` runs the whole
cycle from a local clone of it. `GET /healthz` checks that ComfyUI answers. The H3 path through this gateway has
not been run on a real pod yet.

## Contract

| Endpoint | Behaviour |
| --- | --- |
| `POST /images/generations`, `/images/edits` | Synchronous. Output is `data[0].b64_json`. Image 1 is a grey canvas of the requested ratio (`metadata.ratio` or `width`/`height`), so the output has that ratio; reference images (`image: [url]` or `images: [{image_url}]`) follow as image 2.. (at most 9). |
| `POST /video/generations` | Queued, one render at a time. `duration` 4-15 s (`auto` = 5). Needs 1-9 images (`image` + `metadata.reference_images`), up to 3 `metadata.reference_audios`. `last_frame_image` and `reference_videos` are rejected with 400. Lengths are clamped to 345 frames (14.375 s). The seed comes from `metadata.seed`, else from `metadata.dc_context`, so a rerun of the same beat renders the same take. `metadata.segments` (`[{prompt, seconds}]`, 2-4 entries of equal length, at most 3 reference images) renders one multishot clip with the ComfyUI-H3-Multishot pack (`setup_h3_box.sh --workflow-v8`); the last frame of each segment starts the next. The model stack is the single-clip one by default (`v16`: Cobijada checkpoint, realism 0.7 + turbo 0.75, er_sde with the 10 manual sigmas, SigmaShift, sparse attention) so takes look like the v16 clips; `metadata.multishot_profile` or `FAKE_GATEWAY_MULTISHOT_PROFILE` = `ref2va` selects the pack's own stack (ref2va checkpoint, lightx2v hybrid turbo, euler + beta), the one verified on a pod. The `v16` profile has not been rendered on a pod yet: run a short 2-segment take first and compare faces with a v16 clip. |
| `GET /video/generations/{id}` | `status` is `queued`, `in_progress`, `completed` or `failed`; `result_url` points at `/files/{id}.mp4`; `error` on failure. |

References must be http(s) or `data:` URLs. Local files go through dramaclaw's `MEDIA_RELAY_PROVIDER` first, as with the real gateway.
Output is written to `output/fake_media_gateway/` (gitignored). Qwen-Image 2.1 is research/evaluation only: test output only.

## GPU cost (Vast.ai)

The cost of a render batch is the Vast account credit before renting minus the credit after the instance is deleted, so boot time,
idle time and storage are included. It is split over the renders in proportion to their GPU time (`gpu_seconds`, wall time of each render)
and attributed to beats through `metadata.dc_context` (`project`, `episode`, `beat_num`), which dramaclaw sends for MiniMax-H3.
Recording only; nothing is charged. Needs `VAST_API_KEY` (or pass the balance by hand with `--credit-before` / `--credit-after`).

```
uv run python -m scripts.fake_media_gateway billing start    # 1. before renting the instance
# 2. rent the instance, run the gateway, render, fetch every video, delete the instance
uv run python -m scripts.fake_media_gateway billing close    # 3. after it is deleted: prints a per-beat cost table
uv run python -m scripts.fake_media_gateway billing report [SESSION_ID]
```

- Ledgers are JSON files in `output/fake_media_gateway_billing/` (outside `/files`, gitignored). One session is open at a time; renders finishing while none is open are not billed.
- A failed render is billed too: it held the GPU. `close` refuses a negative total (a top-up in between): restart the session with the balance after the top-up.
- `GET /billing/tasks/{id}` gives `gpu_seconds` straight away and `usd` once the session is closed; the task status carries `usage.gpu_seconds`.
- The `credit` field of `GET https://console.vast.ai/api/v0/users/current/` is the balance read.

Tests: `uv run pytest tests/test_fake_media_gateway.py` (stub ComfyUI, no GPU).
