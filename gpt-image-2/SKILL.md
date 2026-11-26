---
name: gpt-image-2
description: Use when making images. Generate or edit with OpenAI.
metadata:
  version: 1.2.0
  author: local
  hermes:
    tags: [Media, Image, OpenAI, gpt-image-2.6]
---

# GPT Image 2.6

## When to Use

Use for OpenAI image generation and edits, including posters, icons, covers, and explicit `gpt-image-2` requests. Use the official OpenAI API with the same `OPENAI_API_KEY` used by Hermes. Default model: `gpt-image-2.6-sunburst` (detail and precise edits). Use `--model gpt-image-2.6-flare` when speed matters. The skill name and script path remain `gpt-image-2` for compatibility.

The wrapper writes generated files to `${HERMES_HOME:-$HOME/.hermes}/generated_images/` by default and returns JSON with the saved local path.

Do not reveal API keys, auth tokens, or full local config contents in chat.

## Current Local Setup

- Base URL: `https://api.openai.com/v1` (fixed; independent of the chat model provider)
- Share the active Hermes `openai-api` credential: resolve `OPENAI_API_KEY` from `${HERMES_HOME:-$HOME/.hermes}/.env` first, then the inherited environment if the profile does not define it. Run with the intended `HERMES_HOME` when using a named profile. Do not use a standalone image key file or pass credentials as arguments. Never send this key to a custom base URL or follow HTTP redirects. If chat has been switched to another provider, OAuth, or a different credential source, verify parity before claiming it.
- Native Hermes image tool: `image_gen.provider: openai`, `image_gen.model: gpt-image-2.6-sunburst`. When asked to upgrade, verify the model ID against the [official model catalog](https://developers.openai.com/api/docs/models); keep the pinned default if it is still the latest quality model.
- Expected API shape: OpenAI-compatible
- Primary endpoints:
  - `POST /v1/images/generations`
  - `POST /v1/images/edits`

## Commands

Set `SKILL_DIR` to the absolute `skill_dir` from `skill_view(name='gpt-image-2')`. Resolve paths from the active profile and skill location, not a fixed username or default install path, so examples work after migration or under another profile.

Generate an image:

```bash
python3 "$SKILL_DIR/scripts/gpt_image_2.py" generate \
  --prompt "一只戴墨镜的柴犬，极简矢量图标，白色背景" \
  --size 1024x1024
```

Generate with custom output path:

```bash
python3 "$SKILL_DIR/scripts/gpt_image_2.py" generate \
  --prompt "A clean SaaS hero illustration in blue and white" \
  --size 1536x1024 \
  --out "${HERMES_HOME:-$HOME/.hermes}/generated_images/saas-hero.png"
```

Edit an existing image:

```bash
python3 "$SKILL_DIR/scripts/gpt_image_2.py" edit \
  --image /absolute/path/input.png \
  --prompt "Replace the background with pure white and make the subject more polished"
```


Edit with a mask:

```bash
python3 "$SKILL_DIR/scripts/gpt_image_2.py" edit \
  --image /absolute/path/input.png \
  --mask /absolute/path/mask.png \
  --prompt "Only change the masked region into a blue rounded button"
```

## Workflow

1. Use this skill when the user explicitly wants image generation or image editing through `gpt-image-2`, or when they ask Hermes to make an image and no other image skill/provider is preferred.
2. For generation, call `generate` with a concrete prompt. Honor explicit `size`, `quality`, `background`, or `output_format` requests.
3. For poster/cover requests, choose an aspect ratio that matches the medium rather than the default square: use `1024x1536` for vertical posters/book covers/phone-like promo art, `1536x1024` for landscape banners, and `1024x1024` only when square is requested or appropriate. Save to a stable descriptive path with `--out` before delivery.
4. For fan-art or IP-inspired poster requests (e.g. a new-season anime/game/movie poster), capture the vibe while avoiding official logos, title text, exact character likenesses, and other directly identifiable IP elements unless the user explicitly provides rights/asks for direct use. Prompt with “原创/同气质/不要官方 logo/不要文字/不要可识别官方角色”.
5. For phone wallpaper requests, choose a portrait size such as `1024x1536` unless the user specifies otherwise. Include the target device/aspect in the prompt, ask for clean top space for the lock-screen clock, no text, and a composition that survives phone cropping. For batches, save to a stable descriptive folder such as `$HOME/generated/wallpapers/<theme>_<provider>_<batch>/` using `--out` for each file rather than leaving outputs in the default directory. If the user asks for a brighter/good-weather version after a gloomy batch, repeat the desired weather in the prompt (`clear sunny winter day`, `bright blue sky`, `direct sunlight`, `sparkling snow`) and explicitly exclude `overcast`, `fog`, `storm`, and `gloomy clouds`.
6. Generate batch images sequentially, capture the JSON result for each image, and write a small manifest when useful. After generation or editing, verify dimensions/readability with `identify` or `file` before sending. If `identify`/PIL is unavailable, `file /absolute/path` is sufficient for basic image validity and dimensions; do not report the task as failed solely because PIL is missing. Some edit providers may return a slightly different resolution than requested, especially for non-standard source dimensions; report or resize only if exact dimensions matter to the user.
7. For editing, call `edit` with at least one `--image`. Add `--mask` only when the user or task requires constrained edits.
8. Prefer saving to the default directory unless the user asks for a specific output path or the task benefits from a stable organized folder.
9. Use the exact saved path from the wrapper JSON for delivery and summarize the result briefly. Show the local path only if it helps the user.
10. For Feishu, deliver the image as a native attachment by default, not just a link or path. For chat surfaces that support it, use `MEDIA:/absolute/path/to/file.png` from an allowed root of the active Hermes install. If Feishu media delivery needs an explicit send, use the current-chat native image upload and verify the returned message ID resolves to an image. See [`references/media-delivery-allowed-roots.md`](references/media-delivery-allowed-roots.md) for path checks and recovery.
11. If only text arrives, check that the image path is in the active media allowlist before retrying; do not resend the same rejected path.
12. Do not paste raw base64 in chat.

## Output Contract

The script prints JSON like:

```json
{
  "ok": true,
  "mode": "generate",
  "model": "gpt-image-2.6-sunburst",
  "path": "/absolute/path/to/generated_images/example.png",
  "revised_prompt": "..."
}
```

On failure it prints JSON to stderr and exits non-zero.

## Troubleshooting

- `OPENAI_API_KEY is missing`: check the active profile with `hermes config env-path` and check presence (not the value) of `OPENAI_API_KEY`. Fix the shared Hermes credential; never add a separate skill key. Rotate the shared credential at its source; each wrapper invocation rereads it.
- `401` / `403`: verify the key and project access to the selected image model.
- `429`: check API quota/rate limits; do not retry repeatedly.
- Connection errors: check the existing HTTP(S) network proxy used to reach `api.openai.com`. The wrapper uses Python's standard proxy environment; the API endpoint stays official.
- Timeout / `5xx`: retry once with a shorter prompt or lower quality. Surface a repeated failure; do not switch to subscription-auth image endpoints.
- The official GPT image API returns base64 by default; omit the legacy `response_format` parameter. Edits use JSON `images: [{"image_url": "data:<mime>;base64,..."}]` and optional `mask: {"image_url": "data:..."}`.
- For native Hermes chat media delivery, see `references/media-delivery-allowed-roots.md`.
- Official API reference: https://developers.openai.com/api/reference/resources/images/methods/edit
