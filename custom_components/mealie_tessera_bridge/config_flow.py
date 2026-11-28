"""Config flow for Mealie Tessera Bridge."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant import config_entries

from .const import CONF_MEALIE_ENTRY, DOMAIN


class MealieTesseraBridgeConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Configure the bridge against one existing Home Assistant Mealie entry."""

    VERSION = 2

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Select the Mealie entry already configured in Home Assistant."""
        if self.hass.config_entries.async_entries(DOMAIN):
            return self.async_abort(reason="already_configured")

        entries = self.hass.config_entries.async_entries("mealie")
        if not entries:
            return self.async_abort(reason="mealie_not_configured")

        if user_input is not None:
            await self.async_set_unique_id(DOMAIN)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title="Mealie Tessera Bridge",
                data={CONF_MEALIE_ENTRY: user_input[CONF_MEALIE_ENTRY]},
            )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Required(CONF_MEALIE_ENTRY): vol.In({
                    entry.entry_id: entry.title for entry in entries
                }),
            }),
        )
