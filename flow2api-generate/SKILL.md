---
name: flow2api-generate
description: Generate images or videos through the local Flow2API service, list available Flow2API models, and troubleshoot local Flow2API generation. Use when a Hermes user asks to create images, make videos, use Google Flow, Veo, Gemini image generation, or inspect the local Flow2API service.
version: 1.0.0
author: local
prerequisites:
  commands: [python3, docker]
metadata:
  hermes:
    tags: [Media, Image, Video, Flow2API, Gemini, Veo]
---

# Flow2API Generate

Use the local Flow2API service at `http://127.0.0.1:38000` for image and video generation.

## Current Local Setup

- Service container: `flow2api`
- Service URL: `http://127.0.0.1:38000`
- Captcha mode: `personal`
- Default image model: `gemini-3.1-flash-image-landscape`
- Gemini 3.0 Pro image models are available, including: `gemini-3.0-pro-image-landscape`, `gemini-3.0-pro-image-portrait`, `gemini-3.0-pro-image-square`, `gemini-3.0-pro-image-four-three`, `gemini-3.0-pro-image-three-four`
- Video models include: `veo_3_1_t2v_fast_landscape`, `veo_3_1_i2v_s_fast_fl_landscape`, `veo_3_1_r2v_fast_portrait`
- API key source: prefer `FLOW2API_API_KEY`; otherwise read `/home/linkaka/flow2api/data/flow.db`; fallback to local default

Do not reveal Flow cookies, ST/AT tokens, captcha provider keys, or full API keys in chat. Mask secrets in status reports.

## Commands

Update the local headed service from upstream while preserving local working-tree patches:

```bash
cd /home/linkaka/flow2api
# If local modifications exist, stash them first and re-apply after the fast-forward.
git fetch --prune origin
git stash push -m "pre-update-flow2api-$(date +%Y%m%d-%H%M%S)" -- src/api/admin.py  # only when needed
git merge --ff-only origin/main
git stash apply stash@{0}  # only if stashed; drop the stash after confirming the patch is restored

# Build headed image. BuildKit may be unavailable in this environment; use the legacy builder.
# Use host networking so 127.0.0.1 proxy build args point at the host proxy, not the build container.
DOCKER_BUILDKIT=0 docker build --network=host \
  --build-arg HTTP_PROXY=http://127.0.0.1:8889/ \
  --build-arg HTTPS_PROXY=http://127.0.0.1:8889/ \
  --build-arg http_proxy=http://127.0.0.1:8889/ \
  --build-arg https_proxy=http://127.0.0.1:8889/ \
  --build-arg ALL_PROXY=socks5://127.0.0.1:1089 \
  --build-arg all_proxy=socks5://127.0.0.1:1089 \
  --build-arg NO_PROXY=localhost,127.0.0.0/8,::1 \
  --build-arg no_proxy=localhost,127.0.0.0/8,::1 \
  -f Dockerfile.headed -t flow2api:headed .

# Recreate the runtime container with the known working headed/personal-captcha settings.
docker rm -f flow2api || true
docker run -d --name flow2api \
  --restart unless-stopped \
  --network host \
  --shm-size 2g \
  -v /home/linkaka/flow2api/config/setting.toml:/app/config/setting.toml \
  -v /home/linkaka/flow2api/data:/app/data \
  -v /home/linkaka/flow2api/tmp:/app/tmp \
  -e PYTHONUNBUFFERED=1 \
  -e ALLOW_DOCKER_HEADED_CAPTCHA=true \
  -e DISPLAY=:99 \
  -e XVFB_SCREEN=1440x900x24 \
  -e PERSONAL_BROWSER_HEADLESS=0 \
  -e HTTP_PROXY=http://127.0.0.1:8889/ \
  -e http_proxy=http://127.0.0.1:8889/ \
  -e HTTPS_PROXY=http://127.0.0.1:8889/ \
  -e https_proxy=http://127.0.0.1:8889/ \
  -e ALL_PROXY=socks5://127.0.0.1:1089 \
  -e all_proxy=socks5://127.0.0.1:1089 \
  -e NO_PROXY=localhost,127.0.0.0/8,::1 \
  -e no_proxy=localhost,127.0.0.0/8,::1 \
  flow2api:headed
```

Verify after update:

```bash
python3 /home/linkaka/.hermes/skills/media/flow2api-generate/scripts/flow2api_client.py status
python3 /home/linkaka/.hermes/skills/media/flow2api-generate/scripts/flow2api_client.py models --limit 20
docker logs --tail 80 flow2api
```

Check service:

```bash
python3 /home/linkaka/.hermes/skills/media/flow2api-generate/scripts/flow2api_client.py status
```

List models:

```bash
python3 /home/linkaka/.hermes/skills/media/flow2api-generate/scripts/flow2api_client.py models --limit 20
```

Dry-run an image request without consuming credits:

```bash
python3 /home/linkaka/.hermes/skills/media/flow2api-generate/scripts/flow2api_client.py generate \
  --prompt "一只可爱的猫咪在花园里玩耍" \
  --dry-run
```

Generate an image:

```bash
python3 /home/linkaka/.hermes/skills/media/flow2api-generate/scripts/flow2api_client.py generate \
  --model gemini-3.1-flash-image-landscape \
  --prompt "一只可爱的猫咪在花园里玩耍" \
  --timeout 900
```

When invoking this through Hermes `terminal`, keep the tool-level `timeout` at `600` or below for foreground runs. If you need longer wall-clock time, use `background=true`; the script's own `--timeout` can still be higher.

Generate a video:

```bash
python3 /home/linkaka/.hermes/skills/media/flow2api-generate/scripts/flow2api_client.py generate \
  --model veo_3_1_t2v_fast_landscape \
  --prompt "一只小猫在草地上追逐蝴蝶，电影感镜头，阳光柔和，镜头平滑推进" \
  --timeout 1800
```

Generate an image-to-video clip from a reference image:

```bash
python3 /home/linkaka/.hermes/skills/media/flow2api-generate/scripts/flow2api_client.py generate \
  --model veo_3_1_i2v_s_landscape \
  --image /absolute/path/reference.jpg \
  --prompt "基于这张图生成 5-8 秒短视频，镜头缓慢推进，人物或主体只有轻微自然动作，保持原图构图和风格一致" \
  --timeout 1800
```

Generate from reference images:

```bash
python3 /home/linkaka/.hermes/skills/media/flow2api-generate/scripts/flow2api_client.py generate \
  --model gemini-3.1-flash-image-landscape \
  --prompt "将这张图片变成水彩画风格" \
  --image /absolute/path/reference.jpg \
  --timeout 900
```

## Workflow

1. Run `status` before real generation unless the service was checked in the same session.
2. Use `--dry-run` for prompt/payload checks and debugging that should not consume Flow credits. Do **not** treat `status` or `--dry-run` as proof that the Flow token pool can actually generate; they only prove service reachability and request shape.
3. When the user asks whether Flow2API is currently "usable" / "available", run a low-cost end-to-end generation probe with a tiny/simple prompt after `status`/`dry-run`, unless the user wants a no-credit check. Report both service health and actual generation result.
4. For normal image requests, use `gemini-3.1-flash-image-landscape` unless the user asks for portrait, square, video, or a specific model.
4. If the user explicitly asks for a `3.0 pro` model, honor that request by selecting the matching `gemini-3.0-pro-image-*` variant for the desired aspect ratio. For text-heavy educational posters, labeled diagrams, or infographic-style outputs, prefer `gemini-3.0-pro-image-four-three` unless the user asks for another shape.
5. Be careful with 2K/4K model IDs: the size suffix comes at the end, e.g. `gemini-3.0-pro-image-landscape-2k`, `gemini-3.0-pro-image-landscape-4k`, `gemini-3.1-flash-image-landscape-2k`. Do not invent names like `gemini-3.0-pro-image-2k-landscape`; if unsure, run `models` and copy the exact ID.
6. For video requests, use a video model and set `--timeout 1800` or higher.
7. For image-to-video requests, prefer a listed `veo_3_1_i2v_*` model that matches the source art orientation unless the user asks for a faster/lite variant. Run `models --limit 200` when unsure and copy the exact model ID verbatim; Flow model suffix order changes across variants and guessed IDs waste credits/time. Keep prompts conservative: slow camera motion, subtle natural movement, preserve composition/style, avoid extra characters.
8. If real video generation fails even though `status` and `models` work, distinguish service health from token/model availability. See `references/video-token-and-model-access.md` for the triage/reporting pattern.
9. Return the JSON `primary_url`, elapsed time, model, and concise status. Do not paste full streamed logs unless asked.
9. If the user wants the generated media delivered in chat, do not stop at the remote `primary_url`. Download the image or video to a stable local path first, then send/embed the local file directly in the chat surface. Avoid replying with only an expiring URL unless the user explicitly asks for a link.
10. For phone wallpaper requests, prefer a portrait 2K model such as `gemini-3.0-pro-image-portrait-2k` when available. Include the target device/aspect in the prompt (for iPhone 14 Pro: vertical wallpaper, 9:19.5, 2556x1179-friendly composition), ask for clean top space for the lock-screen clock, no text, and generate batches sequentially rather than in parallel to reduce captcha failures. Save outputs under a stable descriptive folder such as `/home/linkaka/generated/wallpapers/<theme>_<date>/`, then verify dimensions with `identify` or `file` before sending. If the user complains that earlier wallpapers are too gloomy/overcast or asks for good weather, make the weather constraints explicit and redundant: use phrases like `clear sunny winter day`, `bluebird sky`, `bright sunshine`, `sparkling snow`, and add negatives such as `no overcast sky`, `no gloomy clouds`, `no fog`, `no storm`; pick naturally bright snowy locations/scenes and mention cheerful daylight instead of polar twilight/night.
11. For very small UI/banner assets such as `320x50`, do not try to generate the final tiny file directly. Generate a high-resolution landscape source, prompt for thin-banner composition, then crop/contact-sheet/select, add exact text locally, and export a PNG at the requested size. If the user asks for真人/real people or full-body subjects, explicitly prompt `photorealistic`, `no anime/cartoon`, `full body head-to-toe`, and shrink people/props rather than cropping tighter. See `references/tiny-banner-production.md`.
12. Some **2K image variants** may return a local cached URL like `http://127.0.0.1:38000/tmp/..._2K.jpg` instead of a public `storage.googleapis.com` URL. If the user needs a stable copy, save it immediately to a non-temporary local path. If the user explicitly needs an external link, prefer a non-2K image variant.
12. For Feishu delivery, do **not** use `[image:/absolute/path]` or `[video:/absolute/path]`; those are rendered as text and do not trigger native upload. Use the Hermes gateway media path: put `MEDIA:/absolute/path/to/file.jpg` in the assistant response so the Feishu channel extracts it and calls the adapter's native `send_image_file` flow (`/im/v1/images` upload -> `image_key` -> `msg_type=image`). If sending programmatically, call the Feishu adapter/send pipeline with the local file as media; do not use `lark-cli` unless the user explicitly asks.
13. Gemini 3.0 Pro **4K** image variants may require an **Ult** account in this environment. If a 4K request fails with an Ult-account error, retry with the matching **2K** variant, tell the user plainly that 4K is unavailable in the current account tier, and deliver the 2K result instead of stopping.
14. If Flow2API returns only a signed `flow-content.google` URL, save/download the file immediately before the wrapper or logs sanitize `Signature=...` to `Signature=***`. A sanitized signed URL is unusable for later download, so do not claim deliverable success until a stable local file exists. See `references/session-2026-05-12-expiring-url-and-recaptcha.md` for details.

## Troubleshooting

- Service unreachable: run `docker ps --filter name=flow2api` and `docker logs --tail 120 flow2api`.
- Captcha errors: keep `personal` mode first; this local setup was tested faster than `yescaptcha`.
- `PUBLIC_ERROR_UNUSUAL_ACTIVITY` / `reCAPTCHA evaluation failed`: this can be intermittent, but it can also persist across model variants (`gemini-*`, `imagen-*`) after a successful run. If the service is otherwise healthy, retry the same generation once before deeper debugging; a second attempt may succeed. If the retry also fails, stop hammering Flow2API, avoid parallel bursts, and switch provider or ask for Flow session/token recovery. For batches of still images, prefer sequential generation over parallel bursts — parallel requests increased captcha failures in this environment.
- A request may return `ok: true` but still fail the **2K upscale** step. In that case Flow2API can fall back to an official remote image URL and return the original image instead of the 2K cached file. Do not assume success means 2K. After download, verify the actual dimensions with `file` or equivalent and tell the user plainly if the result is only 1024x1024 (or other non-2K size).
- Video generation can fail with service/model listing still healthy because the selected Veo tier is not permitted or the video token pool is unavailable. Before reporting failure, try one reasonable lower-tier/lite or orientation-matched fallback, then stop hammering and preserve the source image plus retry prompt. See `references/video-token-and-model-access.md`.
- `generation_failed` with message `没有可用的Token进行图片生成。所有Token都处于禁用、冷却、锁定或已过期状态。`: first verify whether the token is merely disabled or is being auto-disabled during validation. In this environment, `POST /api/tokens/{id}/enable` can temporarily flip `is_active=true`, but the next generation attempt may immediately set it back to false if `ensure_valid_token()` fails AT refresh / ST refresh. Diagnose in this order:
  1. Admin login: `POST /api/admin/login` with the configured admin creds.
  2. Check `/api/tokens` and `/api/stats` before generation.
  3. If needed, call `POST /api/tokens/{id}/enable`.
  4. Run exactly one generation test.
  5. Re-check `/api/tokens` and `/api/stats` immediately.
  If `active_tokens` drops from 1 back to 0 after the test, the real issue is token validation/refresh, not the manual enable flag. Likely causes: expired/near-expiry AT, failed ST->AT refresh, or failed personal-browser ST refresh. Do not keep hammering Flow2API in that state.
- Manual DB edits may fail because `/home/linkaka/flow2api/data/flow.db` can be owned by `root:root` and effectively read-only from the current shell. Prefer the admin API over direct SQLite writes when toggling token state.
- If the token re-disables itself after a single test or Flow2API returns `没有可用的Token进行图片生成`, do not keep hammering Flow2API. For still-image tasks, switch to an available still-image fallback before stopping. Prefer `gpt-image-2` when the user has mentioned it or when OpenAI-compatible image generation is acceptable; otherwise use `doubao-seedream` if available. Save the fallback output to a stable local file and deliver it with `MEDIA:/absolute/path`. If the task specifically requires reference-image editing or a Flow-only model capability, explain that the local Flow token pool is auto-failing validation and ask whether to wait, retry later with a refreshed session token, or debug Flow2API itself.
- 2K outputs may return a local cached URL like `http://127.0.0.1:38000/tmp/..._2K.jpg` instead of a Google storage URL. That is expected in this setup.
- Network errors: verify the container still uses host networking and proxy settings point to `127.0.0.1:8889`.
- Invalid API key: set `FLOW2API_API_KEY` or inspect the local DB without printing the full value.

For deployment notes, see `references/service.md`.
