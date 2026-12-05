"""Options flow for DEFA Balancer."""

import ipaddress
from typing import Any

from homeassistant import config_entries

from custom_components.defa_balancer.const import CONF_RELAY_SOURCE

from .schemas import get_options_schema


def _valid_relay_source(value: str) -> bool:
    """Return True for a single IPv4 unicast address."""
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    return ip.version == 4 and not (ip.is_multicast or ip.is_loopback or ip.is_unspecified)


class DEFABalancerOptionsFlow(config_entries.OptionsFlowWithReload):
    """Change phase voltage and relay source; Home Assistant reloads the entry when the options change."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> config_entries.ConfigFlowResult:
        """Show the options form, or save the submitted options."""
        errors: dict[str, str] = {}

        if user_input is not None:
            relay = (user_input.get(CONF_RELAY_SOURCE) or "").strip()
            if relay and not _valid_relay_source(relay):
                errors[CONF_RELAY_SOURCE] = "invalid_relay_source"
            else:
                user_input[CONF_RELAY_SOURCE] = relay
                return self.async_create_entry(title="", data=user_input)

        return self.async_show_form(
            step_id="init",
            data_schema=get_options_schema(user_input or self.config_entry.options),
            errors=errors,
        )


__all__ = ["DEFABalancerOptionsFlow"]
