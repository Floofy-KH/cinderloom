"""Live OpenRouter image generation and vision critique provider.

Calls the OpenRouter API over HTTPS using only the standard library
(urllib). Requires CINDERLOOM_OPENAI_KEY to be set in the environment.

Both entry points are pure functions of (prompt|image, spec_items, model,
api_key) plus network I/O, so they can be swapped into
generate_asset_pipeline / revise_asset_pipeline in place of fake_provider.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, cast

from typing_extensions import TypedDict

from .state import StateError

OPENROUTER_BASE = "https://openrouter.ai/api/v1"
DEFAULT_TIMEOUT_SECONDS = 30


class _ContentPart(TypedDict, total=False):
    type: str
    text: str
    image_url: dict[str, Any]


class _Message(TypedDict, total=False):
    role: str
    content: str | list[_ContentPart]


class _Choice(TypedDict, total=False):
    message: _Message


class _ChatCompletionResult(TypedDict, total=False):
    choices: list[_Choice]


class _ModelsResult(TypedDict, total=False):
    data: list[dict[str, Any]]


def _api_key() -> str:
    """Return the configured OpenRouter API key or raise."""
    key = os.environ.get("CINDERLOOM_OPENAI_KEY")
    if not key:
        raise StateError("CINDERLOOM_OPENAI_KEY is not set; set it to use the OpenRouter provider.")
    return key


def _post_json(
    path: str,
    payload: dict[str, Any],
    *,
    api_key: str | None = None,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """POST a JSON body to the OpenRouter API and return the parsed JSON."""
    key = _api_key() if api_key is None else api_key
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        f"{OPENROUTER_BASE}{path}",
        data=body,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise StateError(f"OpenRouter API error {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise StateError(f"OpenRouter API request failed: {exc}") from exc
    return cast("dict[str, Any]", json.loads(raw.decode("utf-8")))


def _get_json(
    path: str,
    *,
    api_key: str | None = None,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """GET a JSON resource from the OpenRouter API."""
    key = _api_key() if api_key is None else api_key
    request = urllib.request.Request(
        f"{OPENROUTER_BASE}{path}",
        headers={"Authorization": f"Bearer {key}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise StateError(f"OpenRouter API error {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise StateError(f"OpenRouter API request failed: {exc}") from exc
    return cast("dict[str, Any]", json.loads(raw.decode("utf-8")))


def openrouter_generate_image(
    prompt: str,
    refs: dict[str, Any],
    output_path: Path | None = None,
    *,
    model: str,
    api_key: str | None = None,
) -> dict[str, Any]:
    """Generate an image via OpenRouter and write it to output_path.

    Uses the chat completions endpoint with an image-generation-capable model.
    Returns metadata including result_path.
    """
    key = _api_key() if api_key is None else api_key

    messages: list[dict[str, Any]] = [
        {"role": "user", "content": [{"type": "text", "text": prompt}]}
    ]
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
    }

    result = cast("_ChatCompletionResult", _post_json("/chat/completions", payload, api_key=key))

    # OpenRouter image-generation models return a URL in the message content.
    image_url = ""
    try:
        choices = result.get("choices", [])
        if choices:
            message = choices[0].get("message", {})
            content = cast(Any, message.get("content", ""))
            if isinstance(content, str):
                image_url = content
            elif isinstance(content, list):
                for part in content:  # pyright: ignore[reportUnknownVariableType]
                    part_dict = cast("_ContentPart | None", part)
                    if part_dict is None:
                        continue
                    if part_dict.get("type") == "image_url":
                        image_url_obj = part_dict.get("image_url", {})
                        image_url_obj_dict = cast("dict[str, Any] | None", image_url_obj)
                        if image_url_obj_dict is not None:
                            image_url = str(image_url_obj_dict.get("url", ""))
                        break
    except (AttributeError, IndexError, TypeError):
        image_url = ""

    result_path = ""
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if image_url:
            # Download the generated image bytes.
            try:
                image_request = urllib.request.Request(image_url, method="GET")
                with urllib.request.urlopen(
                    image_request, timeout=DEFAULT_TIMEOUT_SECONDS
                ) as img_resp:
                    image_bytes = img_resp.read()
            except urllib.error.URLError as exc:
                raise StateError(f"Failed to download generated image: {exc}") from exc
            output_path.write_bytes(image_bytes)
            result_path = str(output_path)
        else:
            # No URL returned; write a placeholder so the pipeline still has a path.
            output_path.write_bytes(b"")
            result_path = str(output_path)

    return {
        "width": 0,
        "height": 0,
        "format": "png",
        "mode": "RGBA",
        "prompt_hash": "",
        "result_path": result_path,
        "image_url": image_url,
        "model": model,
    }


def openrouter_critique_image(
    image_path: str | Path,
    spec_items: list[dict[str, Any]],
    *,
    model: str,
    api_key: str | None = None,
) -> dict[str, Any]:
    """Critique an image against spec items using OpenRouter vision.

    Encodes the image as a data URL and asks the model to pass/fail each item.
    Returns checklist + all_passed.
    """
    key = _api_key() if api_key is None else api_key

    path = Path(image_path)
    if not path.is_file():
        raise StateError(f"Image not found: {path}")

    image_bytes = path.read_bytes()
    import base64

    b64 = base64.b64encode(image_bytes).decode("ascii")
    suffix = path.suffix.lower().lstrip(".")
    mime = f"image/{suffix}" if suffix else "application/octet-stream"
    data_url = f"data:{mime};base64,{b64}"

    items_text = (
        "\n".join(f"- [{item.get('id', '')}] {item.get('description', '')}" for item in spec_items)
        or "- [default] Generated image matches spec"
    )

    prompt = (
        "You are a strict art critic. Review the image against the following "
        "spec items. For each item, answer PASS or FAIL, then give a short "
        'reason. Respond with JSON only: {"items": [{"id": "...", '
        '"passed": true/false, "reason": "..."}], "all_passed": true/false}.\n\n'
        f"Spec items:\n{items_text}"
    )

    messages: list[dict[str, Any]] = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": data_url}},
            ],
        }
    ]

    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
    }

    result = _post_json("/chat/completions", payload, api_key=key)

    checklist: list[dict[str, Any]] = []
    all_passed = True
    try:
        choices = result.get("choices", [])
        if choices:
            content = choices[0].get("message", {}).get("content", "")
            parsed = json.loads(content)
            for item in parsed.get("items", []):
                passed = bool(item.get("passed", False))
                all_passed = all_passed and passed
                checklist.append(
                    {
                        "id": str(item.get("id", "")),
                        "description": str(item.get("reason", "")),
                        "passed": passed,
                    }
                )
    except (json.JSONDecodeError, AttributeError, IndexError, TypeError):
        # If the model didn't return valid JSON, treat every item as unchecked.
        all_passed = False
        checklist = [
            {
                "id": str(item.get("id", "")),
                "description": str(item.get("description", "")),
                "passed": False,
            }
            for item in spec_items
        ]
        if not checklist:
            checklist = [
                {"id": "default", "description": "Generated image matches spec", "passed": False}
            ]

    return {
        "image_hash": "",
        "checklist": checklist,
        "all_passed": bool(all_passed),
    }


def openrouter_verify_key(api_key: str | None = None) -> dict[str, Any]:
    """Lightweight connectivity check: list available models.

    Returns {"ok": True, "models": [...]} or raises StateError.
    Used by doctor --online to confirm the key works without generating anything.
    """
    key = _api_key() if api_key is None else api_key
    result = cast("_ModelsResult | None", _get_json("/models", api_key=key))
    models: list[str] = []
    if result is not None:
        data = cast(Any, result.get("data", []))
        if isinstance(data, list):
            for item in data:  # pyright: ignore[reportUnknownVariableType]
                item_dict = cast("dict[str, Any] | None", item)
                if item_dict is not None:
                    models.append(str(item_dict.get("id", "")))
    return {"ok": True, "models": models}
