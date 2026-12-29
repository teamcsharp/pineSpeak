from __future__ import annotations

import asyncio
import logging
import re
from typing import Literal

from aiohttp import ClientError, ClientResponseError

from homeassistant.components import conversation
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import intent
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import PromptManager
from .const import (
    CONF_API_KEY,
    CONF_BASE_URL,
    CONF_MAX_TOKENS,
    CONF_MODEL,
    DEFAULT_MAX_TOKENS,
)

_LOGGER = logging.getLogger(__name__)

# #839: the shouts that mean "get the station back NO MATTER WHAT" —
# matched HERE as well as in the agent, because this rung exists for
# the moment the agent itself is dead.
_RESCUE = re.compile(
    r"\b(?:radio|station|pine\s*fm|broadcast|djs?|deejays?|hosts?|banter)\b[\s\S]{0,50}?"
    r"\b(?:where|down|dead|gone|missing|broke|broken|offline|quiet|"
    r"silent|bro|wtf|fuck|fix|restore|back|at|up)\b"
    r"|\b(?:where|dead|fix|restore|down)\b[\s\S]{0,50}?"
    r"\b(?:radio|station|pine\s*fm|broadcast)\b", re.IGNORECASE)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities,
) -> None:
    """Set up the Spark Agent conversation entity."""
    async_add_entities(
        [
            SparkAgentConversationEntity(
                entry,
                entry.runtime_data,
            )
        ]
    )


class SparkAgentConversationEntity(
    conversation.ConversationEntity,
):
    """Native Home Assistant conversation agent for Spark Agent."""

    _attr_has_entity_name = True
    _attr_name = "Spark Agent"
    _attr_should_poll = False
    _attr_supports_streaming = False

    def __init__(
        self,
        entry: ConfigEntry,
        prompt_manager: PromptManager,
    ) -> None:
        self.entry = entry
        self.prompt_manager = prompt_manager
        self._attr_unique_id = entry.entry_id

    @property
    def supported_languages(self) -> list[str] | Literal["*"]:
        return MATCH_ALL

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        conversation.async_set_agent(
            self.hass,
            self.entry,
            self,
        )

    async def async_will_remove_from_hass(self) -> None:
        conversation.async_unset_agent(
            self.hass,
            self.entry,
        )
        await super().async_will_remove_from_hass()

    @staticmethod
    def _quiet_result(user_input, chat_log) -> conversation.ConversationResult:
        """The words were taken as dictation: say nothing."""
        chat_log.async_add_assistant_content_without_tools(
            conversation.AssistantContent(
                agent_id=user_input.agent_id,
                content="",
            )
        )
        response = intent.IntentResponse(language=user_input.language)
        response.async_set_speech("")
        return conversation.ConversationResult(
            conversation_id=user_input.conversation_id,
            response=response,
            continue_conversation=False,
        )

    async def _async_handle_message(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
    ) -> conversation.ConversationResult:
        # PineLink Nabu Dictation Mode: when toggled via 3 button presses on the
        # Nabu Voice PE, bypass the assistant LLM completely and route the spoken
        # text straight to PineSpeak/PineLink history + active PC text injection.
        nabu = getattr(self.prompt_manager, "nabu_dictation", None)
        if nabu is not None and nabu.should_intercept(user_input):
            spoken = (user_input.text or "").strip()
            # stt.py normally delivered the words already, before any assistant step.
            if spoken and not nabu.already_delivered(spoken):
                ok, err = await nabu.async_send_dictation(spoken)
                if not ok:
                    _LOGGER.warning("PineSpeak Nabu dictation ingest failed: %s", err)
                    return self._error_result(
                        user_input,
                        "Dictation could not reach PineLink.",
                    )
            return self._quiet_result(user_input, chat_log)
        # stt.py has already sent the words; the open Notebook page has them.
        if nabu is not None and await nabu.async_page_listens():
            return self._quiet_result(user_input, chat_log)

        base_url = self.entry.data[CONF_BASE_URL].rstrip("/")
        api_key = self.entry.data[CONF_API_KEY]
        model = self.entry.data[CONF_MODEL]
        max_tokens = int(
            self.entry.options.get(
                CONF_MAX_TOKENS,
                DEFAULT_MAX_TOKENS,
            )
        )

        payload = {
            "model": model,
            "stream": False,
            "max_tokens": max_tokens,
            "messages": [
                {
                    "role": "user",
                    "content": user_input.text,
                },
            ],
        }

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        session = async_get_clientsession(self.hass)

        # #795: spark-agent restarts leave a short window where the port
        # refuses connections; a single POST turned every such moment into
        # "I couldn't reach Spark Agent" spoken at the operator. Ride the
        # window out: three attempts, three seconds apart. HTTP errors
        # (a real answer, just an unhappy one) do not retry.
        try:
            attempt = 0
            while True:
                attempt += 1
                try:
                    async with session.post(
                        f"{base_url}/chat/completions",
                        headers=headers,
                        json=payload,
                        timeout=180,
                    ) as response:
                        response.raise_for_status()
                        result = await response.json()
                    break
                except ClientResponseError:
                    raise
                except (ClientError, TimeoutError) as err:
                    if attempt >= 3:
                        raise
                    _LOGGER.warning(
                        "Spark Agent not answering (attempt %s/3): %s",
                        attempt,
                        err,
                    )
                    await asyncio.sleep(3)

        except ClientResponseError as err:
            _LOGGER.exception(
                "Spark Agent returned HTTP %s",
                err.status,
            )
            return self._error_result(
                user_input,
                f"Spark Agent returned error {err.status}.",
            )

        except (ClientError, TimeoutError, ValueError):
            _LOGGER.exception("Could not obtain Spark Agent response")
            # #839: THE RUNG BELOW THE BRAIN. If the operator is asking
            # where the station went and the agent itself is the thing
            # that died, the lifeboat (systemd on the host, :8099,
            # outside docker) restarts it — then the same question goes
            # back in, and the agent's own deep repair takes over.
            result = None
            if _RESCUE.search(user_input.text or ""):
                _LOGGER.warning(
                    "Rescue shout with the agent down — lifeboat rung")
                result = await self._lifeboat_and_retry(
                    session, base_url, headers, payload, api_key)
            if result is None:
                return self._error_result(
                    user_input,
                    "I couldn't reach Spark Agent."
                    + (" The lifeboat is restarting the station's "
                       "brain — ask me again in half a minute."
                       if _RESCUE.search(user_input.text or "") else ""),
                )

        try:
            text = result["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            _LOGGER.error(
                "Invalid Spark Agent response: %s",
                result,
            )
            return self._error_result(
                user_input,
                "Spark Agent returned an invalid response.",
            )

        if not isinstance(text, str) or not text.strip():
            return self._error_result(
                user_input,
                "Spark Agent returned an empty response.",
            )

        text = text.strip()

        chat_log.async_add_assistant_content_without_tools(
            conversation.AssistantContent(
                agent_id=user_input.agent_id,
                content=text,
            )
        )

        response = intent.IntentResponse(
            language=user_input.language,
        )
        response.async_set_speech(text)

        return conversation.ConversationResult(
            conversation_id=user_input.conversation_id,
            response=response,
            continue_conversation=False,
        )

    async def _lifeboat_and_retry(
        self,
        session,
        base_url: str,
        headers: dict,
        payload: dict,
        api_key: str,
    ):
        """#839: restart spark-agent through the lifeboat, wait for its
        pulse, and re-ask the original question once. None = the rung
        failed too and the caller speaks the honest error."""
        root = base_url[:-3] if base_url.endswith("/v1") else base_url
        lifeboat = root.rsplit(":", 1)[0] + ":8099"
        try:
            async with session.post(
                f"{lifeboat}/restart/spark-agent",
                headers={"X-Lifeboat-Key": api_key},
                timeout=45,
            ) as reply:
                if reply.status >= 300:
                    return None
        except (ClientError, TimeoutError):
            return None
        for _ in range(15):
            await asyncio.sleep(5)
            try:
                async with session.get(
                    f"{root}/healthz", timeout=5,
                ) as pulse:
                    if pulse.status < 300:
                        break
            except (ClientError, TimeoutError):
                continue
        else:
            return None
        try:
            async with session.post(
                f"{base_url}/chat/completions",
                headers=headers,
                json=payload,
                timeout=180,
            ) as response:
                response.raise_for_status()
                return await response.json()
        except (ClientError, TimeoutError, ValueError):
            return None

    def _error_result(
        self,
        user_input: conversation.ConversationInput,
        message: str,
    ) -> conversation.ConversationResult:
        response = intent.IntentResponse(
            language=user_input.language,
        )
        response.async_set_error(
            intent.IntentResponseErrorCode.UNKNOWN,
            message,
        )
        response.async_set_speech(message)

        return conversation.ConversationResult(
            conversation_id=user_input.conversation_id,
            response=response,
            continue_conversation=False,
        )
