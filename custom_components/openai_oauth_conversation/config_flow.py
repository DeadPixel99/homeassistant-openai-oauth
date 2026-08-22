"""Config flow for OpenAI OAuth Conversation."""

from __future__ import annotations

import secrets
import time
from typing import Any
from urllib.parse import parse_qs

import aiohttp
import voluptuous as vol
from yarl import URL

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult

from .codex_client import create_response, list_models, text_part
from .const import (
    AUTHORIZE_URL,
    CLIENT_ID,
    CONF_ACCESS_TOKEN,
    CONF_EXPIRES,
    CONF_MAX_OUTPUT_TOKENS,
    CONF_MODEL,
    CONF_PROMPT,
    CONF_REFRESH_TOKEN,
    DEFAULT_MAX_OUTPUT_TOKENS,
    DEFAULT_MODEL,
    DEFAULT_NAME,
    DEFAULT_PROMPT,
    DOMAIN,
    LOGGER,
    ORIGINATOR,
    SCOPE,
    TOKEN_URL,
)

REDIRECT_URI = "http://localhost:1455/auth/callback"


def _generate_code_verifier(length: int = 128) -> str:
    return secrets.token_urlsafe(96)[:length]


def _compute_code_challenge(code_verifier: str) -> str:
    import base64
    import hashlib

    hashed = hashlib.sha256(code_verifier.encode("ascii")).digest()
    encoded = base64.urlsafe_b64encode(hashed)
    return encoded.decode("ascii").replace("=", "")


def _parse_authorization_input(value: str) -> tuple[str | None, str | None]:
    value = value.strip()
    if not value:
        return None, None

    try:
        url = URL(value)
        return url.query.get("code"), url.query.get("state")
    except Exception:
        pass

    if "code=" in value:
        params = parse_qs(value)
        return (params.get("code") or [None])[0], (params.get("state") or [None])[0]

    if "#" in value:
        code, state = value.split("#", 1)
        return code or None, state or None

    return value, None


class OpenAIOAuthConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle config flow."""

    VERSION = 2

    _oauth_input: dict[str, Any]
    _oauth_state: str
    _code_verifier: str
    _authorize_url: str
    _pending_data: dict[str, Any]

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Start flow."""
        if user_input is not None:
            self._oauth_input = {
                CONF_PROMPT: user_input.get(CONF_PROMPT, DEFAULT_PROMPT),
                CONF_MAX_OUTPUT_TOKENS: user_input.get(
                    CONF_MAX_OUTPUT_TOKENS, DEFAULT_MAX_OUTPUT_TOKENS
                ),
                "name": user_input.get("name", DEFAULT_NAME),
            }
            return await self.async_step_auth_manual()

        schema = vol.Schema(
            {
                vol.Optional("name", default=DEFAULT_NAME): str,
                vol.Optional(CONF_PROMPT, default=DEFAULT_PROMPT): str,
                vol.Optional(
                    CONF_MAX_OUTPUT_TOKENS, default=DEFAULT_MAX_OUTPUT_TOKENS
                ): int,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)

    async def async_step_auth_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manual OAuth flow compatible with remote browsers."""
        if user_input is not None:
            callback_value = user_input.get("callback_url", "")
            code, returned_state = _parse_authorization_input(callback_value)
            if not code:
                return self.async_show_form(
                    step_id="auth_manual",
                    data_schema=vol.Schema(
                        {
                            vol.Required(
                                "openai_login_url", default=self._authorize_url
                            ): str,
                            vol.Required("callback_url"): str,
                        }
                    ),
                    errors={"base": "missing_code"},
                    description_placeholders={"authorize_url": self._authorize_url},
                )
            if returned_state and returned_state != self._oauth_state:
                return self.async_show_form(
                    step_id="auth_manual",
                    data_schema=vol.Schema(
                        {
                            vol.Required(
                                "openai_login_url", default=self._authorize_url
                            ): str,
                            vol.Required("callback_url"): str,
                        }
                    ),
                    errors={"base": "state_mismatch"},
                    description_placeholders={"authorize_url": self._authorize_url},
                )
            return await self._async_finish_manual_oauth(code)

        self._code_verifier = _generate_code_verifier()
        self._oauth_state = secrets.token_urlsafe(24)
        self._authorize_url = str(
            URL(AUTHORIZE_URL).with_query(
                {
                    "response_type": "code",
                    "client_id": CLIENT_ID,
                    "redirect_uri": REDIRECT_URI,
                    "scope": SCOPE,
                    "code_challenge": _compute_code_challenge(self._code_verifier),
                    "code_challenge_method": "S256",
                    "state": self._oauth_state,
                    "id_token_add_organizations": "true",
                    "codex_cli_simplified_flow": "true",
                    "originator": ORIGINATOR,
                }
            )
        )
        return self.async_show_form(
            step_id="auth_manual",
            data_schema=vol.Schema(
                {
                    vol.Required("openai_login_url", default=self._authorize_url): str,
                    vol.Required("callback_url"): str,
                }
            ),
            description_placeholders={"authorize_url": self._authorize_url},
        )

    async def _async_finish_manual_oauth(self, code: str) -> ConfigFlowResult:
        session = aiohttp.ClientSession()
        try:
            async with session.post(
                TOKEN_URL,
                data={
                    "grant_type": "authorization_code",
                    "client_id": CLIENT_ID,
                    "code": code,
                    "code_verifier": self._code_verifier,
                    "redirect_uri": REDIRECT_URI,
                },
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                text = await resp.text()
                if resp.status >= 400:
                    return self.async_abort(
                        reason="oauth_failed",
                        description_placeholders={"details": text[:200]},
                    )
                token = await resp.json()
        finally:
            await session.close()

        access = token.get("access_token")
        refresh = token.get("refresh_token")
        expires_in = token.get("expires_in")
        if not access or not refresh or expires_in is None:
            return self.async_abort(reason="oauth_error")
        try:
            expires_in = int(expires_in)
        except (TypeError, ValueError):
            return self.async_abort(reason="oauth_error")

        self._pending_data = {
            CONF_ACCESS_TOKEN: access,
            CONF_REFRESH_TOKEN: refresh,
            CONF_EXPIRES: int((time.time() + expires_in) * 1000),
            CONF_PROMPT: self._oauth_input.get(CONF_PROMPT, DEFAULT_PROMPT),
            CONF_MAX_OUTPUT_TOKENS: self._oauth_input.get(
                CONF_MAX_OUTPUT_TOKENS, DEFAULT_MAX_OUTPUT_TOKENS
            ),
        }

        if self.context.get("source") == "reauth":
            entry = self._get_reauth_entry()
            new_data = dict(entry.data)
            new_data.update(self._pending_data)
            return self.async_update_reload_and_abort(entry, data_updates=new_data)

        return await self.async_step_model()

    async def async_step_model(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose a model from the authenticated account's Codex catalog."""
        temp_entry = type(
            "TempEntry",
            (),
            {
                "data": self._pending_data,
                "title": self._oauth_input.get("name", DEFAULT_NAME),
            },
        )()
        if user_input is None:
            try:
                models = await list_models(
                    self.hass,
                    temp_entry,  # type: ignore[arg-type]
                )
            except Exception as err:
                LOGGER.warning("Could not load available Codex models: %s", err)
                return self.async_abort(reason="cannot_fetch_models")
            return self.async_show_form(
                step_id="model",
                data_schema=vol.Schema({vol.Required(CONF_MODEL): vol.In(models)}),
            )

        model = user_input[CONF_MODEL]
        try:
            await create_response(
                self.hass,
                temp_entry,  # type: ignore[arg-type]
                model=model,
                instructions="Reply with exactly: ok",
                content=[text_part("ok")],
            )
        except Exception:
            return self.async_abort(reason="cannot_connect")

        self._pending_data[CONF_MODEL] = model
        return self.async_create_entry(
            title=self._oauth_input.get("name", DEFAULT_NAME), data=self._pending_data
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Update non-secret settings only."""
        entry = self._get_reconfigure_entry()

        if user_input is not None:
            new_data = dict(entry.data)
            new_data[CONF_MODEL] = user_input.get(
                CONF_MODEL, entry.data.get(CONF_MODEL, DEFAULT_MODEL)
            )
            new_data[CONF_PROMPT] = user_input.get(
                CONF_PROMPT, entry.data.get(CONF_PROMPT, DEFAULT_PROMPT)
            )
            new_data[CONF_MAX_OUTPUT_TOKENS] = user_input.get(
                CONF_MAX_OUTPUT_TOKENS,
                entry.data.get(CONF_MAX_OUTPUT_TOKENS, DEFAULT_MAX_OUTPUT_TOKENS),
            )
            return self.async_update_reload_and_abort(
                entry,
                data_updates=new_data,
                title=user_input.get("name", entry.title),
            )

        try:
            models = await list_models(self.hass, entry)
        except Exception as err:
            LOGGER.warning("Could not refresh available Codex models: %s", err)
            models = {
                entry.data.get(CONF_MODEL, DEFAULT_MODEL): entry.data.get(
                    CONF_MODEL, DEFAULT_MODEL
                )
            }

        current_model = entry.data.get(CONF_MODEL, DEFAULT_MODEL)
        models.setdefault(current_model, current_model)
        schema = vol.Schema(
            {
                vol.Optional("name", default=entry.title): str,
                vol.Optional(
                    CONF_MODEL, default=entry.data.get(CONF_MODEL, DEFAULT_MODEL)
                ): vol.In(models),
                vol.Optional(
                    CONF_PROMPT, default=entry.data.get(CONF_PROMPT, DEFAULT_PROMPT)
                ): str,
                vol.Optional(
                    CONF_MAX_OUTPUT_TOKENS,
                    default=entry.data.get(
                        CONF_MAX_OUTPUT_TOKENS, DEFAULT_MAX_OUTPUT_TOKENS
                    ),
                ): int,
            }
        )
        return self.async_show_form(step_id="reconfigure", data_schema=schema)

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        """Reauthenticate existing entry."""
        self._oauth_input = {
            CONF_MODEL: entry_data.get(CONF_MODEL, DEFAULT_MODEL),
            CONF_PROMPT: entry_data.get(CONF_PROMPT, DEFAULT_PROMPT),
            CONF_MAX_OUTPUT_TOKENS: entry_data.get(
                CONF_MAX_OUTPUT_TOKENS, DEFAULT_MAX_OUTPUT_TOKENS
            ),
            "name": self._get_reauth_entry().title,
        }
        return await self.async_step_auth_manual()

    @staticmethod
    def async_get_options_flow(config_entry: ConfigEntry):
        return None
