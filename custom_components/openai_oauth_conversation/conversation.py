"""Conversation entity for OpenAI OAuth."""
from __future__ import annotations

from typing import Literal

from homeassistant.components import conversation
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers import intent

from .codex_client import create_response, create_tool_response, text_part
from .const import CONF_MODEL, CONF_PROMPT, DEFAULT_MODEL, DEFAULT_PROMPT, DOMAIN

LLM_HASS_API = "assist"


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up conversation entity."""
    async_add_entities([OpenAIOAuthConversationEntity(config_entry)])


class OpenAIOAuthConversationEntity(
    conversation.ConversationEntity,
    conversation.AbstractConversationAgent,
):
    """OpenAI OAuth conversation agent."""

    _attr_supports_streaming = False
    _attr_supported_features = conversation.ConversationEntityFeature.CONTROL

    def __init__(self, entry: ConfigEntry) -> None:
        self.entry = entry
        self._attr_unique_id = entry.entry_id
        self._attr_name = entry.title

    @property
    def supported_languages(self) -> list[str] | Literal["*"]:
        return MATCH_ALL

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        conversation.async_set_agent(self.hass, self.entry, self)

    async def async_will_remove_from_hass(self) -> None:
        conversation.async_unset_agent(self.hass, self.entry)
        await super().async_will_remove_from_hass()

    async def _async_handle_message(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
    ) -> conversation.ConversationResult:
        model = self.entry.data.get(CONF_MODEL, DEFAULT_MODEL)
        base_prompt = self.entry.data.get(CONF_PROMPT, DEFAULT_PROMPT)
        prompt = f"{base_prompt}\n\nCurrent backend model: {model}. If the user asks which model you are using, answer with that exact model name."

        try:
            await chat_log.async_provide_llm_data(
                user_input.as_llm_context(DOMAIN),
                LLM_HASS_API,
                prompt,
                user_input.extra_system_prompt,
            )
        except conversation.ConverseError as err:
            return err.as_conversation_result()

        instructions = chat_log.content[0].content if chat_log.content else prompt
        if chat_log.llm_api:
            result = await create_tool_response(
                self.hass,
                self.entry,
                model=model,
                instructions=instructions or prompt,
                user_text=user_input.text,
                llm_api=chat_log.llm_api,
            )
        else:
            result = await create_response(
                self.hass,
                self.entry,
                model=model,
                instructions=instructions or prompt,
                content=[text_part(user_input.text)],
            )

        intent_response = intent.IntentResponse(language=user_input.language)
        intent_response.async_set_speech(result.text)
        return conversation.ConversationResult(
            response=intent_response, conversation_id=user_input.conversation_id
        )
