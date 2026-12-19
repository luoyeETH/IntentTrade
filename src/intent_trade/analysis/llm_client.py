"""LLM client for IntentTrade — Anthropic-compatible API (e.g. grok-4.5 via base URL)."""

from __future__ import annotations

import base64
import json
import os
import re
from typing import Any, Callable, Optional
from urllib.parse import urlparse

import httpx


_MAX_IMAGE_BYTES = 20 * 1024 * 1024
_TRUSTED_IMAGE_HOSTS = {"pbs.twimg.com"}


def llm_enabled() -> bool:
    return bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("INTENT_TRADE_LLM_KEY"))


def default_model() -> str:
    return (
        os.getenv("INTENT_TRADE_LLM_MODEL")
        or os.getenv("ANTHROPIC_MODEL")
        or "grok-4.5"
    )


def image_source_from_url(
    url: str,
    *,
    timeout: float = 20.0,
    max_bytes: int = _MAX_IMAGE_BYTES,
) -> dict[str, str]:
    """Download a trusted X image and return an Anthropic base64 source."""
    parsed = urlparse(url)
    hostname = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or hostname not in _TRUSTED_IMAGE_HOSTS:
        raise ValueError(f"untrusted image URL host: {hostname or 'missing'}")

    headers = {"User-Agent": "IntentTrade/1.0", "Accept": "image/jpeg,image/png"}
    chunks: list[bytes] = []
    size = 0
    with httpx.stream(
        "GET",
        url,
        headers=headers,
        timeout=timeout,
        follow_redirects=False,
    ) as response:
        response.raise_for_status()
        declared_size = response.headers.get("content-length")
        if declared_size and int(declared_size) > max_bytes:
            raise ValueError(f"image exceeds {max_bytes} byte limit")
        for chunk in response.iter_bytes():
            size += len(chunk)
            if size > max_bytes:
                raise ValueError(f"image exceeds {max_bytes} byte limit")
            chunks.append(chunk)

    data = b"".join(chunks)
    if data.startswith(b"\xff\xd8\xff"):
        media_type = "image/jpeg"
    elif data.startswith(b"\x89PNG\r\n\x1a\n"):
        media_type = "image/png"
    else:
        raise ValueError("image response is not a supported JPEG or PNG")
    return {
        "type": "base64",
        "media_type": media_type,
        "data": base64.b64encode(data).decode("ascii"),
    }


def chat_json(
    system: str,
    user: str,
    *,
    model: Optional[str] = None,
    max_tokens: int = 1200,
    timeout: Optional[float] = None,
    max_retries: Optional[int] = None,
) -> dict[str, Any]:
    """Call chat model and parse a JSON object from the response."""
    return chat_json_content(
        system,
        user,
        model=model,
        max_tokens=max_tokens,
        timeout=timeout,
        max_retries=max_retries,
    )


def _anthropic_base_url() -> Optional[str]:
    """Normalize ANTHROPIC_BASE_URL so trailing '/v1' won't become '/v1/v1/messages'."""
    raw = (os.getenv("ANTHROPIC_BASE_URL") or "").strip().rstrip("/")
    if not raw:
        return None
    if raw.endswith("/v1"):
        raw = raw[:-3].rstrip("/")
    return raw or None


def _make_anthropic_client(api_key: str, *, timeout: float, max_retries: int):
    import anthropic

    kwargs: dict[str, Any] = {
        "api_key": api_key,
        "timeout": timeout,
        "max_retries": max(0, max_retries),
    }
    base_url = _anthropic_base_url()
    if base_url:
        kwargs["base_url"] = base_url
    return anthropic.Anthropic(**kwargs)


def chat_json_content(
    system: str,
    content: str | list[dict[str, Any]],
    *,
    model: Optional[str] = None,
    max_tokens: int = 1200,
    timeout: Optional[float] = None,
    max_retries: Optional[int] = None,
) -> dict[str, Any]:
    """Call the model with text or native multimodal content and parse JSON."""
    api_key = os.getenv("ANTHROPIC_API_KEY") or os.getenv("INTENT_TRADE_LLM_KEY")
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY not set")

    timeout = timeout if timeout is not None else float(
        os.getenv("INTENT_TRADE_LLM_TIMEOUT", "60")
    )
    max_retries = (
        max_retries
        if max_retries is not None
        else int(os.getenv("INTENT_TRADE_LLM_MAX_RETRIES", "0"))
    )
    client = _make_anthropic_client(
        api_key, timeout=timeout, max_retries=max_retries
    )
    msg = client.messages.create(
        model=model or default_model(),
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": content}],
    )
    raw = ""
    for block in msg.content:
        if hasattr(block, "text"):
            raw += block.text
    return _parse_json_object(raw)


def chat_json_agent(
    system: str,
    user: str | list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]],
    execute_tool: Callable[[str, dict[str, Any]], dict[str, Any]],
    model: Optional[str] = None,
    max_tokens: int = 1600,
    max_rounds: int = 6,
    timeout: Optional[float] = None,
    max_retries: Optional[int] = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Run an Anthropic-compatible tool loop (text or multimodal) and parse the final JSON object."""

    api_key = os.getenv("ANTHROPIC_API_KEY") or os.getenv("INTENT_TRADE_LLM_KEY")
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY not set")
    import anthropic

    timeout = timeout if timeout is not None else float(
        os.getenv("INTENT_TRADE_LLM_TIMEOUT", "60")
    )
    max_retries = (
        max_retries
        if max_retries is not None
        else int(os.getenv("INTENT_TRADE_LLM_MAX_RETRIES", "0"))
    )
    client = _make_anthropic_client(
        api_key, timeout=timeout, max_retries=max_retries
    )
    messages: list[dict[str, Any]] = [{"role": "user", "content": user}]
    trace: list[dict[str, Any]] = []

    for round_index in range(1, max(1, max_rounds) + 1):
        msg = client.messages.create(
            model=model or default_model(),
            max_tokens=max_tokens,
            system=system,
            tools=tools,
            messages=messages,
        )
        blocks = [_content_block_dict(block) for block in msg.content]
        tool_uses = [block for block in blocks if block.get("type") == "tool_use"]
        if not tool_uses:
            raw = "".join(
                str(block.get("text") or "")
                for block in blocks
                if block.get("type") == "text"
            )
            return _parse_json_object(raw), trace

        messages.append({"role": "assistant", "content": blocks})
        results: list[dict[str, Any]] = []
        for block in tool_uses:
            tool_name = str(block.get("name") or "")
            tool_input = block.get("input") or {}
            if not isinstance(tool_input, dict):
                tool_input = {"value": tool_input}
            output = execute_tool(tool_name, tool_input)
            trace.append(
                {
                    "round": round_index,
                    "tool": tool_name,
                    "input": tool_input,
                    "output": output,
                }
            )
            results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": str(block.get("id") or ""),
                    "content": json.dumps(output, ensure_ascii=False, default=str),
                    "is_error": output.get("ok") is False,
                }
            )
        messages.append({"role": "user", "content": results})

    # Give the model one tool-free turn to synthesize what it already learned.
    # This prevents repeated synonym searches from discarding successful calls.
    msg = client.messages.create(
        model=model or default_model(),
        max_tokens=max_tokens,
        system=(
            system
            + "\n\n工具调用预算已用完。不得再请求工具；请立即基于已有工具结果输出最终 JSON。"
        ),
        messages=messages,
    )
    raw = "".join(
        str(block.get("text") or "")
        for block in (_content_block_dict(item) for item in msg.content)
        if block.get("type") == "text"
    )
    return _parse_json_object(raw), trace


def _content_block_dict(block: Any) -> dict[str, Any]:
    if isinstance(block, dict):
        return dict(block)
    if hasattr(block, "model_dump"):
        return block.model_dump(mode="json", exclude_none=True)
    block_type = str(getattr(block, "type", ""))
    if block_type == "text":
        return {"type": "text", "text": str(getattr(block, "text", ""))}
    if block_type == "tool_use":
        return {
            "type": "tool_use",
            "id": str(getattr(block, "id", "")),
            "name": str(getattr(block, "name", "")),
            "input": getattr(block, "input", {}) or {},
        }
    return {"type": block_type or "unknown"}


def _parse_json_object(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    if not text:
        raise ValueError("empty LLM response")
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass
    # extract first {...}
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        raise ValueError(f"no JSON object in LLM response: {text[:200]}")
    data = json.loads(m.group(0))
    if not isinstance(data, dict):
        raise ValueError("JSON root is not an object")
    return data
