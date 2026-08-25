"""OpenAI OAuth Conversation custom integration."""
from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ENTITY_ID, Platform
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv, selector
from homeassistant.helpers.typing import ConfigType

from .codex_client import (
    create_image_response,
    create_response,
    image_bytes_part,
    image_url_part,
    text_part,
)
from .const import (
    CONF_MAX_OUTPUT_TOKENS,
    CONF_MODEL,
    CONF_PROMPT,
    DEFAULT_MAX_OUTPUT_TOKENS,
    DEFAULT_MODEL,
    DEFAULT_PROMPT,
    DOMAIN,
)


def _inject_model_context(instructions: str, model: str) -> str:
    return f"{instructions}\n\nCurrent backend model: {model}. If the user asks which model you are using, answer with that exact model name."

PLATFORMS = (Platform.CONVERSATION,)
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

SERVICE_GENERATE_CONTENT = "generate_content"
SERVICE_ANALYZE_IMAGE = "analyze_image"
SERVICE_GENERATE_IMAGE = "generate_image"


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up services."""

    async def generate_content(call: ServiceCall) -> ServiceResponse:
        entry = _get_entry(hass, call.data["config_entry"])
        model = call.data.get(CONF_MODEL) or entry.data.get(CONF_MODEL, DEFAULT_MODEL)
        instructions = call.data.get(CONF_PROMPT) or entry.data.get(CONF_PROMPT, DEFAULT_PROMPT)
        result = await create_response(
            hass,
            entry,
            model=model,
            instructions=_inject_model_context(instructions, model),
            content=[text_part(call.data[CONF_PROMPT])],
            max_output_tokens=call.data.get(CONF_MAX_OUTPUT_TOKENS),
        )
        return {"text": result.text}

    async def analyze_image(call: ServiceCall) -> ServiceResponse:
        entry = _get_entry(hass, call.data["config_entry"])
        prompt = call.data[CONF_PROMPT]
        content: list[dict[str, Any]] = [text_part(prompt)]

        for url in call.data.get("image_url", []) or []:
            content.append(image_url_part(url))
        for path in call.data.get("image_file", []) or []:
            content.append(await _image_part_from_file(hass, path))
        entity_ids = call.data.get(CONF_ENTITY_ID, []) or []
        for entity_id in entity_ids:
            content.append(await _image_part_from_entity(hass, entity_id))

        if len(content) == 1:
            raise ServiceValidationError("Provide image_file, image_url, or entity_id")

        model = call.data.get(CONF_MODEL) or entry.data.get(CONF_MODEL, DEFAULT_MODEL)
        instructions = call.data.get("system_prompt") or entry.data.get(CONF_PROMPT, DEFAULT_PROMPT)
        result = await create_response(
            hass,
            entry,
            model=model,
            instructions=_inject_model_context(instructions, model),
            content=content,
            max_output_tokens=call.data.get(CONF_MAX_OUTPUT_TOKENS),
        )
        return {"response_text": result.text, "text": result.text}

    async def generate_image(call: ServiceCall) -> ServiceResponse:
        entry = _get_entry(hass, call.data["config_entry"])
        model = call.data.get(CONF_MODEL) or entry.data.get(CONF_MODEL, DEFAULT_MODEL)
        result = await create_image_response(
            hass,
            entry,
            model=model,
            prompt=call.data[CONF_PROMPT],
        )
        filename = Path(call.data.get("filename") or "generated-image.png").name
        if not filename.lower().endswith(".png"):
            filename += ".png"
        relative_path = Path(DOMAIN) / filename
        output_path = Path(hass.config.path("media")) / relative_path
        await hass.async_add_executor_job(output_path.parent.mkdir, 0o755, True, True)
        await hass.async_add_executor_job(output_path.write_bytes, result.images[0])
        return {
            "path": str(output_path),
            "media_content_id": f"media-source://media_source/local/{relative_path.as_posix()}",
        }

    hass.services.async_register(
        DOMAIN,
        SERVICE_GENERATE_CONTENT,
        generate_content,
        schema=vol.Schema(
            {
                vol.Required("config_entry"): selector.ConfigEntrySelector({"integration": DOMAIN}),
                vol.Required(CONF_PROMPT): str,
                vol.Optional(CONF_MODEL): str,
                vol.Optional(CONF_MAX_OUTPUT_TOKENS): int,
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GENERATE_IMAGE,
        generate_image,
        schema=vol.Schema(
            {
                vol.Required("config_entry"): selector.ConfigEntrySelector(
                    {"integration": DOMAIN}
                ),
                vol.Required(CONF_PROMPT): str,
                vol.Optional(CONF_MODEL): str,
                vol.Optional("filename"): str,
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_ANALYZE_IMAGE,
        analyze_image,
        schema=vol.Schema(
            {
                vol.Required("config_entry"): selector.ConfigEntrySelector({"integration": DOMAIN}),
                vol.Required(CONF_PROMPT): str,
                vol.Optional("system_prompt"): str,
                vol.Optional(CONF_MODEL): str,
                vol.Optional("image_url", default=[]): cv.ensure_list,
                vol.Optional("image_file", default=[]): cv.ensure_list,
                vol.Optional(CONF_ENTITY_ID, default=[]): cv.ensure_list,
                vol.Optional(CONF_MAX_OUTPUT_TOKENS): int,
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
    return True




async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate old config entries."""
    if entry.version > 2:
        return False

    data = dict(entry.data)
    changed = False
    if CONF_MODEL not in data:
        data[CONF_MODEL] = DEFAULT_MODEL
        changed = True
    if CONF_PROMPT not in data:
        data[CONF_PROMPT] = DEFAULT_PROMPT
        changed = True
    if CONF_MAX_OUTPUT_TOKENS not in data:
        data[CONF_MAX_OUTPUT_TOKENS] = DEFAULT_MAX_OUTPUT_TOKENS
        changed = True

    if entry.version < 2 or changed:
        hass.config_entries.async_update_entry(entry, data=data, version=2)
    return True

async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up a config entry."""
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


def _get_entry(hass: HomeAssistant, entry_id: str) -> ConfigEntry:
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN:
        raise ServiceValidationError(f"Invalid config_entry: {entry_id}")
    return entry


async def _image_part_from_file(hass: HomeAssistant, raw_path: str) -> dict[str, str]:
    path = Path(raw_path)
    if not path.is_absolute():
        path = Path(hass.config.path(raw_path))
    try:
        data = await hass.async_add_executor_job(path.read_bytes)
    except OSError as err:
        raise HomeAssistantError(f"Could not read image file {raw_path}: {err}") from err
    mime = mimetypes.guess_type(str(path))[0] or "image/jpeg"
    return image_bytes_part(data, mime)


async def _image_part_from_entity(hass: HomeAssistant, entity_id: str) -> dict[str, str]:
    domain = entity_id.split(".", 1)[0]
    if domain == "camera":
        from homeassistant.components.camera import async_get_image

        image = await async_get_image(hass, entity_id, timeout=10)
        return image_bytes_part(image.content, image.content_type or "image/jpeg")
    if domain == "image":
        state = hass.states.get(entity_id)
        if state and (entity_picture := state.attributes.get("entity_picture")):
            from homeassistant.helpers.aiohttp_client import async_get_clientsession
            from homeassistant.helpers.network import get_url

            url = entity_picture
            if url.startswith("/"):
                url = get_url(hass) + url
            session = async_get_clientsession(hass)
            async with session.get(url) as resp:
                data = await resp.read()
                if resp.status >= 400:
                    raise HomeAssistantError(f"Could not fetch image entity {entity_id}: {resp.status}")
                return image_bytes_part(data, resp.headers.get("content-type", "image/jpeg"))
    raise ServiceValidationError(f"Unsupported image entity: {entity_id}")
