"""Schemas for the setup and reconfigure steps of the DEFA Balancer config flow."""

import probatio

from custom_components.defa_balancer.const import CONF_RELAY_SOURCE
from homeassistant.helpers.selector import TextSelector

RELAY_SCHEMA = probatio.Schema({probatio.Required(CONF_RELAY_SOURCE): TextSelector()})

__all__ = ["RELAY_SCHEMA"]
