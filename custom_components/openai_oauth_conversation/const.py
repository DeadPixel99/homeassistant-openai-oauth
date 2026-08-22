"""Constants for OpenAI OAuth Conversation."""

from __future__ import annotations

import logging

DOMAIN = "openai_oauth_conversation"
LOGGER = logging.getLogger(__package__)

CONF_ACCESS_TOKEN = "access_token"
CONF_REFRESH_TOKEN = "refresh_token"
CONF_EXPIRES = "expires"
CONF_MODEL = "model"
CONF_PROMPT = "prompt"
CONF_MAX_OUTPUT_TOKENS = "max_output_tokens"

DEFAULT_NAME = "OpenAI OAuth (ChatGPT Plus)"
DEFAULT_MODEL = "gpt-5.5"
DEFAULT_PROMPT = "You are a helpful voice assistant for Home Assistant. Answer concisely and naturally."
DEFAULT_MAX_OUTPUT_TOKENS = 1000

CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
TOKEN_URL = "https://auth.openai.com/oauth/token"
CODEX_RESPONSES_URL = "https://chatgpt.com/backend-api/codex/responses"
CODEX_MODELS_URL = "https://chatgpt.com/backend-api/codex/models"

AUTHORIZE_URL = "https://auth.openai.com/oauth/authorize"
SCOPE = "openid profile email offline_access"
ORIGINATOR = "pi"
