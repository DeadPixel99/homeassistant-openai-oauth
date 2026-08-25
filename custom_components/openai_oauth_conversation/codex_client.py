"""Small async client for ChatGPT/Codex OAuth Responses backend."""

from __future__ import annotations

import base64
import json
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

import aiohttp
import voluptuous as vol
from voluptuous_openapi import convert

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.json import json_dumps

from .const import (
    CLIENT_ID,
    CODEX_MODELS_URL,
    CODEX_RESPONSES_URL,
    CONF_ACCESS_TOKEN,
    CONF_EXPIRES,
    CONF_REFRESH_TOKEN,
    LOGGER,
    TOKEN_URL,
)

MAX_TOOL_ITERATIONS = 10

# aiohttp's default StreamReader line iterator rejects lines over 512 KiB.
# Image-generation SSE events can contain multi-megabyte base64 payloads in a
# single data line, so the stream is chunked manually with an explicit cap.
MAX_SSE_LINE_BYTES = 64 * 1024 * 1024


@dataclass
class CodexResponse:
    text: str
    raw_events: list[dict[str, Any]]


@dataclass
class CodexImageResponse:
    """Image data returned by the Responses image-generation tool."""

    images: list[bytes]
    raw_events: list[dict[str, Any]]


@dataclass
class CodexTurn:
    text: str
    function_calls: list[llm.ToolInput]
    raw_events: list[dict[str, Any]]


class OpenAIOAuthError(Exception):
    """OpenAI OAuth backend error."""


async def list_models(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, str]:
    """Return the models available to the authenticated ChatGPT account."""
    token = await refresh_token(hass, entry)
    session = async_get_clientsession(hass)
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    async with session.get(
        CODEX_MODELS_URL,
        params={"client_version": "0.1.0"},
        headers=headers,
        timeout=aiohttp.ClientTimeout(total=30),
    ) as resp:
        body = await resp.text()
        if resp.status >= 400:
            raise OpenAIOAuthError(
                f"Could not fetch Codex models ({resp.status}): {body[:300]}"
            )
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as err:
            raise OpenAIOAuthError("Codex models response was not valid JSON") from err

    models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(models, list):
        raise OpenAIOAuthError("Codex models response did not contain a model list")

    choices: dict[str, str] = {}
    for model in sorted(
        (item for item in models if isinstance(item, dict)),
        key=lambda item: (item.get("priority", 9999), item.get("slug", "")),
    ):
        slug = model.get("slug")
        if isinstance(slug, str) and slug:
            display_name = model.get("display_name")
            choices[slug] = (
                f"{display_name} ({slug})"
                if isinstance(display_name, str) and display_name != slug
                else slug
            )
    if not choices:
        raise OpenAIOAuthError("Codex returned no available models")
    return choices


def _now_ms() -> int:
    return int(time.time() * 1000)


async def refresh_token(hass: HomeAssistant, entry: ConfigEntry) -> str:
    """Refresh access token if needed and persist rotated credentials."""
    access = entry.data.get(CONF_ACCESS_TOKEN)
    refresh = entry.data.get(CONF_REFRESH_TOKEN)
    expires = int(entry.data.get(CONF_EXPIRES) or 0)
    if access and expires > _now_ms() + 5 * 60 * 1000:
        return access
    if not refresh:
        raise OpenAIOAuthError("Missing refresh token; reconfigure the integration")

    session = async_get_clientsession(hass)
    data = {
        "grant_type": "refresh_token",
        "refresh_token": refresh,
        "client_id": CLIENT_ID,
    }
    async with session.post(
        TOKEN_URL, data=data, timeout=aiohttp.ClientTimeout(total=30)
    ) as resp:
        text = await resp.text()
        if resp.status >= 400:
            try:
                entry.async_start_reauth(hass)
            except Exception:
                pass
            raise OpenAIOAuthError(
                f"OAuth refresh failed ({resp.status}): {text[:300]}"
            )
        payload = json.loads(text)

    new_access = payload.get("access_token")
    new_refresh = payload.get("refresh_token")
    expires_in = payload.get("expires_in")
    if not new_access or not new_refresh or not isinstance(expires_in, int):
        raise OpenAIOAuthError("OAuth refresh response was missing token fields")

    new_data = dict(entry.data)
    new_data[CONF_ACCESS_TOKEN] = new_access
    new_data[CONF_REFRESH_TOKEN] = new_refresh
    new_data[CONF_EXPIRES] = _now_ms() + expires_in * 1000
    hass.config_entries.async_update_entry(entry, data=new_data)
    LOGGER.info("Refreshed OpenAI OAuth token for %s", entry.title)
    return new_access


def text_part(text: str) -> dict[str, str]:
    return {"type": "input_text", "text": text}


def image_url_part(url: str) -> dict[str, str]:
    return {"type": "input_image", "image_url": url}


def image_bytes_part(data: bytes, mime_type: str = "image/jpeg") -> dict[str, str]:
    encoded = base64.b64encode(data).decode("ascii")
    return image_url_part(f"data:{mime_type};base64,{encoded}")


async def _iter_sse(
    resp: aiohttp.ClientResponse,
) -> AsyncIterator[tuple[str | None, dict[str, Any]]]:
    event: str | None = None
    data_lines: list[str] = []
    pending = bytearray()

    async for chunk in resp.content.iter_any():
        pending.extend(chunk)

        while (newline_index := pending.find(b"\n")) != -1:
            raw = bytes(pending[:newline_index])
            del pending[: newline_index + 1]

            if len(raw) > MAX_SSE_LINE_BYTES:
                raise OpenAIOAuthError("SSE event exceeds the 64 MiB safety limit")

            line = raw.decode("utf-8", "replace").rstrip("\r")
            if not line:
                if data_lines:
                    data = "\n".join(data_lines)
                    try:
                        yield event, json.loads(data)
                    except json.JSONDecodeError:
                        LOGGER.debug("Skipping non-json SSE payload: %s", data[:200])
                event = None
                data_lines = []
                continue
            if line.startswith(":"):
                continue
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())

        if len(pending) > MAX_SSE_LINE_BYTES:
            raise OpenAIOAuthError("SSE event exceeds the 64 MiB safety limit")

    if pending:
        line = bytes(pending).decode("utf-8", "replace").rstrip("\r")
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].strip())

    if data_lines:
        data = "\n".join(data_lines)
        try:
            yield event, json.loads(data)
        except json.JSONDecodeError:
            LOGGER.debug("Skipping non-json SSE payload: %s", data[:200])


def _format_tool(
    tool: llm.Tool, custom_serializer: Callable[[Any], Any] | None
) -> dict[str, Any]:
    """Format an HA LLM tool for OpenAI Responses."""
    return {
        "type": "function",
        "name": tool.name,
        "description": tool.description,
        "parameters": convert(tool.parameters, custom_serializer=custom_serializer),
        "strict": False,
    }


def _parse_tool_args(arguments: Any) -> dict[str, Any]:
    if isinstance(arguments, dict):
        return arguments
    if isinstance(arguments, str) and arguments.strip():
        try:
            parsed = json.loads(arguments)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            return {}
    return {}


def _extract_function_call(item: dict[str, Any]) -> llm.ToolInput | None:
    if item.get("type") != "function_call":
        return None
    name = item.get("name")
    if not isinstance(name, str):
        return None
    call_id = item.get("call_id") or item.get("id")
    return llm.ToolInput(
        id=str(call_id),
        tool_name=name,
        tool_args=_parse_tool_args(item.get("arguments")),
    )


async def _create_turn(
    hass: HomeAssistant,
    entry: ConfigEntry,
    *,
    model: str,
    instructions: str | None,
    input_items: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
) -> CodexTurn:
    token = await refresh_token(hass, entry)
    session = async_get_clientsession(hass)
    payload: dict[str, Any] = {
        "model": model,
        "input": input_items,
        "instructions": instructions or None,
        "stream": True,
        "store": False,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }
    timeout = aiohttp.ClientTimeout(total=180)
    async with session.post(
        CODEX_RESPONSES_URL, json=payload, headers=headers, timeout=timeout
    ) as resp:
        if resp.status >= 400:
            body_preview = await resp.text()
            raise OpenAIOAuthError(
                f"Codex response failed ({resp.status}): {body_preview[:500]}"
            )
        chunks: list[str] = []
        calls: list[llm.ToolInput] = []
        events: list[dict[str, Any]] = []
        async for _event, data in _iter_sse(resp):
            typ = data.get("type")
            if typ == "response.image_generation_call.partial_image":
                continue
            events.append(data)
            if typ == "response.output_text.delta":
                chunks.append(str(data.get("delta") or ""))
            elif typ == "response.output_text.done" and not chunks:
                chunks.append(str(data.get("text") or ""))
            elif typ == "response.output_item.done":
                item = data.get("item")
                if isinstance(item, dict) and (call := _extract_function_call(item)):
                    calls.append(call)
            elif typ == "response.failed":
                raise OpenAIOAuthError(f"Codex response failed: {data}")
        return CodexTurn(
            text="".join(chunks).strip(), function_calls=calls, raw_events=events
        )


async def create_response(
    hass: HomeAssistant,
    entry: ConfigEntry,
    *,
    model: str,
    instructions: str | None,
    content: list[dict[str, Any]],
    max_output_tokens: int | None = None,
) -> CodexResponse:
    """Create a streaming Codex response and collect text."""
    turn = await _create_turn(
        hass,
        entry,
        model=model,
        instructions=instructions,
        input_items=[{"role": "user", "content": content}],
    )
    return CodexResponse(text=turn.text, raw_events=turn.raw_events)


async def create_image_response(
    hass: HomeAssistant,
    entry: ConfigEntry,
    *,
    model: str,
    prompt: str,
) -> CodexImageResponse:
    """Generate images with the Responses API image-generation tool."""
    turn = await _create_turn(
        hass,
        entry,
        model=model,
        instructions=None,
        input_items=[{"role": "user", "content": [text_part(prompt)]}],
        tools=[{"type": "image_generation", "action": "generate"}],
    )
    images: list[bytes] = []
    for event in turn.raw_events:
        if event.get("type") != "response.output_item.done":
            continue
        item = event.get("item")
        if not isinstance(item, dict) or item.get("type") != "image_generation_call":
            continue
        result = item.get("result")
        if isinstance(result, str) and result:
            try:
                images.append(base64.b64decode(result, validate=True))
            except ValueError as err:
                raise OpenAIOAuthError("Image response contained invalid base64 data") from err
    if not images:
        raise OpenAIOAuthError("The response did not contain a generated image")
    return CodexImageResponse(images=images, raw_events=turn.raw_events)


async def create_tool_response(
    hass: HomeAssistant,
    entry: ConfigEntry,
    *,
    model: str,
    instructions: str,
    user_text: str,
    llm_api: llm.APIInstance,
) -> CodexResponse:
    """Create a response with HA LLM tools enabled."""
    tools = [_format_tool(tool, llm_api.custom_serializer) for tool in llm_api.tools]
    input_items: list[dict[str, Any]] = [
        {"role": "user", "content": [{"type": "input_text", "text": user_text}]}
    ]
    all_events: list[dict[str, Any]] = []

    for _ in range(MAX_TOOL_ITERATIONS):
        turn = await _create_turn(
            hass,
            entry,
            model=model,
            instructions=instructions,
            input_items=input_items,
            tools=tools,
        )
        all_events.extend(turn.raw_events)
        if not turn.function_calls:
            return CodexResponse(text=turn.text, raw_events=all_events)

        for call in turn.function_calls:
            input_items.append(
                {
                    "type": "function_call",
                    "name": call.tool_name,
                    "arguments": json_dumps(call.tool_args),
                    "call_id": call.id,
                }
            )
            try:
                result = await llm_api.async_call_tool(call)
            except (
                Exception,
                vol.Invalid,
            ) as err:  # HA upstream also reports tool errors to model
                result = {"error": type(err).__name__, "error_text": str(err)}
            input_items.append(
                {
                    "type": "function_call_output",
                    "call_id": call.id,
                    "output": json_dumps(result),
                }
            )

    raise OpenAIOAuthError("Too many tool iterations")
