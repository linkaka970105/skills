#!/usr/bin/env python3
from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path


HERMES_HOME = Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes").expanduser().resolve()
HERMES_ENV = HERMES_HOME / ".env"
OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_OUTPUT_DIR = HERMES_HOME / "generated_images"
DEFAULT_MODEL = "gpt-image-2.6-sunburst"
IMAGE_MODELS = (DEFAULT_MODEL, "gpt-image-2.6-flare")
DEFAULT_SIZE = "1024x1024"
DEFAULT_OUTPUT_FORMAT = "png"


def _strip_yaml_scalar(value: str) -> str:
    value = value.strip()
    if not value:
        return value
    if value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def load_hermes_model_config() -> tuple[str, str]:
    # Match Hermes startup: the active profile overrides a stale shell export.
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if HERMES_ENV.is_file():
        for line in HERMES_ENV.read_text(encoding="utf-8").splitlines():
            name, sep, value = line.strip().removeprefix("export ").partition("=")
            if sep and name.strip() == "OPENAI_API_KEY":
                value = value.strip()
                if value.startswith(('"', "'")):
                    closing = value.find(value[0], 1)
                    if closing != -1:
                        value = value[:closing + 1]
                else:
                    value = value.split(" #", 1)[0]
                    if value.startswith("#"):
                        value = ""
                api_key = _strip_yaml_scalar(value).strip()
    if not api_key:
        raise RuntimeError(f"OPENAI_API_KEY is missing: set it in the environment or {HERMES_ENV}")
    return OPENAI_BASE_URL, api_key


def detect_format(path: Path, explicit: str | None) -> str:
    if explicit:
        return explicit.lower()
    suffix = path.suffix.lower().lstrip(".")
    if suffix in {"png", "jpg", "jpeg", "webp"}:
        return "jpeg" if suffix == "jpg" else suffix
    return DEFAULT_OUTPUT_FORMAT


def ensure_output_path(path_arg: str | None, mode: str, output_format: str) -> Path:
    if path_arg:
        path = Path(path_arg).expanduser().resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        return path
    DEFAULT_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return DEFAULT_OUTPUT_DIR / f"gpt-image-2-{mode}-{stamp}.{output_format}"


def file_to_data_url(path_arg: str) -> str:
    path = Path(path_arg).expanduser().resolve()
    data = path.read_bytes()
    mime, _ = mimetypes.guess_type(str(path))
    if not mime:
        mime = "application/octet-stream"
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def http_json(url: str, api_key: str, payload: dict) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=300) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace").replace(api_key, "[redacted]")
        raise RuntimeError(f"HTTP {exc.code}: {body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Connection failed: {exc}") from exc


def write_image_response(resp: dict, output_path: Path, model: str = DEFAULT_MODEL) -> dict:
    data = resp.get("data")
    if not isinstance(data, list) or not data:
        raise RuntimeError(f"Missing image data in response: {json.dumps(resp, ensure_ascii=False)}")
    first = data[0]
    b64_data = first.get("b64_json")
    if not b64_data:
        raise RuntimeError(f"Missing b64_json in response: {json.dumps(resp, ensure_ascii=False)}")
    output_path.write_bytes(base64.b64decode(b64_data))
    return {
        "ok": True,
        "model": model,
        "path": str(output_path),
        "revised_prompt": first.get("revised_prompt", ""),
        "size": resp.get("size", ""),
        "quality": resp.get("quality", ""),
        "background": resp.get("background", ""),
        "output_format": resp.get("output_format", detect_format(output_path, None)),
        "usage": resp.get("usage", {}),
    }


def cmd_generate(args: argparse.Namespace) -> int:
    base_url, api_key = load_hermes_model_config()
    output_format = detect_format(Path(args.out) if args.out else Path(f"x.{args.output_format or DEFAULT_OUTPUT_FORMAT}"), args.output_format)
    output_path = ensure_output_path(args.out, "generate", output_format)
    payload = {
        "model": args.model,
        "prompt": args.prompt,
        "size": args.size,
        "output_format": output_format,
    }
    if args.quality:
        payload["quality"] = args.quality
    if args.background:
        payload["background"] = args.background
    resp = http_json(f"{base_url}/images/generations", api_key, payload)
    result = write_image_response(resp, output_path, args.model)
    result["mode"] = "generate"
    print(json.dumps(result, ensure_ascii=False))
    return 0


def cmd_edit(args: argparse.Namespace) -> int:
    base_url, api_key = load_hermes_model_config()
    output_format = detect_format(Path(args.out) if args.out else Path(f"x.{args.output_format or DEFAULT_OUTPUT_FORMAT}"), args.output_format)
    output_path = ensure_output_path(args.out, "edit", output_format)
    payload = {
        "model": args.model,
        "prompt": args.prompt,
        "images": [{"image_url": file_to_data_url(p)} for p in args.image],
        "output_format": output_format,
    }
    if args.mask:
        payload["mask"] = {"image_url": file_to_data_url(args.mask)}
    if args.size:
        payload["size"] = args.size
    if args.quality:
        payload["quality"] = args.quality
    if args.background:
        payload["background"] = args.background
    resp = http_json(f"{base_url}/images/edits", api_key, payload)
    result = write_image_response(resp, output_path, args.model)
    result["mode"] = "edit"
    print(json.dumps(result, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Hermes GPT Image 2.6 via the official OpenAI API")
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="Generate an image")
    gen.add_argument("--prompt", required=True)
    gen.add_argument("--model", choices=IMAGE_MODELS, default=DEFAULT_MODEL)
    gen.add_argument("--size", default=DEFAULT_SIZE)
    gen.add_argument("--quality", default="")
    gen.add_argument("--background", default="")
    gen.add_argument("--output-format", default="")
    gen.add_argument("--out", default="")
    gen.set_defaults(func=cmd_generate)

    edit = sub.add_parser("edit", help="Edit an image")
    edit.add_argument("--prompt", required=True)
    edit.add_argument("--model", choices=IMAGE_MODELS, default=DEFAULT_MODEL)
    edit.add_argument("--image", action="append", required=True, help="Input image path; can be repeated")
    edit.add_argument("--mask", default="")
    edit.add_argument("--size", default=DEFAULT_SIZE)
    edit.add_argument("--quality", default="")
    edit.add_argument("--background", default="")
    edit.add_argument("--output-format", default="")
    edit.add_argument("--out", default="")
    edit.set_defaults(func=cmd_edit)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        return int(args.func(args))
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
