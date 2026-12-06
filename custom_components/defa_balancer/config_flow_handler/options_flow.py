"""Options flow for DEFA Balancer."""

from typing import Any

from homeassistant import config_entries

from .schemas import get_options_schema


class DEFABalancerOptionsFlow(config_entries.OptionsFlowWithReload):
    """Change the phase voltage; Home Assistant reloads the entry when the options change."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Show the options form, or save the submitted options."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        return self.async_show_form(
            step_id="init",
            data_schema=get_options_schema(self.config_entry.options),
        )


__all__ = ["DEFABalancerOptionsFlow"]
