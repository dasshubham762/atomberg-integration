"""Config flow for Atomberg integration."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.components.infrared import (
    DOMAIN as INFRARED_DOMAIN,
)
from homeassistant.components.infrared import (
    async_get_emitters,
)
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    ObjectSelector,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)

from .api import AtombergCloudAPI, CannotConnect, InvalidAuth
from .const import (
    CONF_CONTROL_METHOD,
    CONF_DELAY,
    CONF_DEVICE_ID,
    CONF_DEVICE_SERIES,
    CONF_DISPLAY_NAME,
    CONF_FAN_MODEL,
    CONF_HOSTS,
    CONF_HYBRID,
    CONF_IP_ADDRESS,
    CONF_IR_EMITTER_ENTITY,
    CONF_LIMIT,
    CONF_POLL,
    CONF_RECONNECT,
    CONF_REFRESH_TOKEN,
    CONF_USE_CLOUD_CONTROL,
    CONF_VERIFY,
    DEFAULT_DELAY,
    DEFAULT_LIMIT,
    DEFAULT_VERIFY,
    DOMAIN,
    ENTRIES,
    FAN_MODEL_NAMES,
    UNKNOWN_SERIES,
    ControlMethod,
    FanModel,
)

_LOGGER = logging.getLogger(__name__)

CLOUD_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_API_KEY): cv.string,
        vol.Required(CONF_REFRESH_TOKEN): cv.string,
    }
)

OPTIONS_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USE_CLOUD_CONTROL, default=False): cv.boolean,
        vol.Required(CONF_HYBRID, default=False): cv.boolean,
    }
)


async def validate_cloud_input(
    hass: HomeAssistant, data: dict[str, Any]
) -> dict[str, Any]:
    """Validate cloud API input."""
    api_key = data[CONF_API_KEY]
    refresh_token = data[CONF_REFRESH_TOKEN]

    api = AtombergCloudAPI(hass, api_key, refresh_token)
    await api.test_connection()

    title = "Atomberg Integration"
    if hass.data.get(DOMAIN):
        title += f" {len(hass.data[DOMAIN][ENTRIES]) + 1}"

    return {"title": title}


class ConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Atomberg."""

    VERSION = 1

    def __init__(self) -> None:
        """Init config flow."""
        super().__init__()
        self._discovery_info: dict[str, Any] = {}

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: ConfigEntry,
    ) -> OptionsFlowHandler:
        """Create the options flow."""
        return OptionsFlowHandler()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> Any:
        """Handle the initial step - select control method."""
        if user_input is not None:
            control_method = user_input[CONF_CONTROL_METHOD]
            if control_method == ControlMethod.CLOUD:
                return await self.async_step_cloud()
            if control_method == ControlMethod.IR:
                return await self.async_step_ir()
            return await self.async_step_local_discovery()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_CONTROL_METHOD): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                ControlMethod.LOCAL_DISCOVERY.value,
                                ControlMethod.CLOUD.value,
                                ControlMethod.IR.value,
                            ],
                            translation_key=CONF_CONTROL_METHOD,
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    ),
                }
            ),
        )

    async def async_step_cloud(self, user_input: dict[str, Any] | None = None) -> Any:
        """Handle cloud API setup."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                info = await validate_cloud_input(self.hass, user_input)
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except InvalidAuth:
                errors["base"] = "invalid_auth"
            except Exception:  # pylint: disable=broad-except
                _LOGGER.exception("Unexpected exception")
                errors["base"] = "unknown"
            else:
                return self.async_create_entry(
                    title=info["title"],
                    data={
                        **user_input,
                        CONF_CONTROL_METHOD: ControlMethod.CLOUD,
                    },
                )

        return self.async_show_form(
            step_id="cloud",
            data_schema=CLOUD_DATA_SCHEMA,
            errors=errors,
        )

    async def async_step_local_discovery(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        """Handle local discovery bootstrap setup."""
        await self.async_set_unique_id("atomberg_local_discovery")
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title="Atomberg Local Discovery",
            data={
                CONF_CONTROL_METHOD: ControlMethod.LOCAL_DISCOVERY,
            },
        )

    async def async_step_ir(self, user_input: dict[str, Any] | None = None) -> Any:
        """Handle IR setup."""
        emitter_entity_ids = async_get_emitters(self.hass)
        if not emitter_entity_ids:
            return self.async_abort(reason="no_ir_emitters")

        if user_input is not None:
            entity_id = user_input[CONF_IR_EMITTER_ENTITY]
            fan_model = user_input[CONF_FAN_MODEL]

            ent_reg = er.async_get(self.hass)
            entry = ent_reg.async_get(entity_id)
            entity_name = (
                entry.name or entry.original_name or entity_id if entry else entity_id
            )
            model_name = FAN_MODEL_NAMES.get(fan_model, "Fan")
            title = f"Atomberg {model_name} via {entity_name}"

            await self.async_set_unique_id(f"atomberg_ir_{entity_id}_{fan_model}")
            self._abort_if_unique_id_configured()

            return self.async_create_entry(
                title=title,
                data={
                    **user_input,
                    CONF_CONTROL_METHOD: ControlMethod.IR,
                },
            )

        return self.async_show_form(
            step_id="ir",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_FAN_MODEL): SelectSelector(
                        SelectSelectorConfig(
                            options=[model.value for model in FanModel],
                            translation_key=CONF_FAN_MODEL,
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    ),
                    vol.Required(CONF_IR_EMITTER_ENTITY): EntitySelector(
                        EntitySelectorConfig(
                            domain=INFRARED_DOMAIN,
                            include_entities=async_get_emitters(self.hass),
                        )
                    ),
                }
            ),
        )

    async def async_step_integration_discovery(
        self, discovery_info: dict[str, Any]
    ) -> Any:
        """Handle a device discovered via UDP broadcast."""
        device_id = discovery_info[CONF_DEVICE_ID]

        await self.async_set_unique_id(f"atomberg_local_{device_id}")
        self._abort_if_unique_id_configured()

        self._discovery_info = discovery_info
        return await self.async_step_local_confirm()

    async def async_step_local_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        """Confirm adding a locally-discovered device."""
        device_id = self._discovery_info[CONF_DEVICE_ID]
        device_series = self._discovery_info.get(CONF_DEVICE_SERIES)
        ip_address = self._discovery_info.get(CONF_IP_ADDRESS, "")
        display_name = f"Atomberg Fan {device_id[-4:].upper()}"

        if user_input is not None:
            return self.async_create_entry(
                title=display_name,
                data={
                    CONF_CONTROL_METHOD: ControlMethod.LOCAL_UDP,
                    CONF_DEVICE_ID: device_id,
                    CONF_DEVICE_SERIES: device_series or UNKNOWN_SERIES,
                    CONF_DISPLAY_NAME: display_name,
                    CONF_IP_ADDRESS: ip_address,
                },
            )

        return self.async_show_form(
            step_id="local_confirm",
            data_schema=vol.Schema({}),
            description_placeholders={
                "device_id": device_id,
                "ip_address": ip_address or "unknown",
                "display_name": display_name,
            },
        )


class OptionsFlowHandler(OptionsFlowWithReload):
    """Handle options flow for Atomberg."""

    VERSION = 1

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        """Manage the options."""
        if not (
            self.config_entry.data.get(CONF_API_KEY)
            and self.config_entry.data.get(CONF_REFRESH_TOKEN)
        ):
            return self.async_abort(reason="not_supported_for_entry")

        errors = {}
        if user_input is not None:
            if user_input[CONF_HYBRID] and user_input[CONF_USE_CLOUD_CONTROL]:
                errors["base"] = "conflicting_modes"
            elif user_input[CONF_HYBRID]:
                self._options = user_input
                return await self.async_step_hybrid()
            else:
                return self.async_create_entry(
                    data={**self.config_entry.options, **user_input}
                )

        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                OPTIONS_SCHEMA, user_input or self.config_entry.options
            ),
            errors=errors,
        )

    async def async_step_hybrid(self, user_input=None):
        """Configure local addresses and the budget for optional state reads."""
        coordinator = (
            self.hass.data.get(DOMAIN, {})
            .get(ENTRIES, {})
            .get(self.config_entry.entry_id)
        )
        if coordinator is None:
            return self.async_abort(reason="not_loaded")
        fields = {
            d.id: {"label": d.name, "selector": TextSelector()}
            for d in coordinator.devices
        }
        errors = {}
        if user_input is not None:
            hosts = {
                key: value.strip()
                for key, value in user_input.get(CONF_HOSTS, {}).items()
                if key in fields and value and value.strip()
            }
            if len({host.lower().rstrip(".") for host in hosts.values()}) != len(hosts):
                errors[CONF_HOSTS] = "duplicate_host"
            elif any(any(c in host for c in "/: @") for host in hosts.values()):
                errors[CONF_HOSTS] = "invalid_host"
            else:
                return self.async_create_entry(
                    data={**self._options, **user_input, CONF_HOSTS: hosts}
                )

        schema = vol.Schema(
            {
                vol.Optional(CONF_HOSTS, default=dict): ObjectSelector(
                    {"fields": fields}
                ),
                vol.Required(CONF_VERIFY, default=list(DEFAULT_VERIFY)): SelectSelector(
                    SelectSelectorConfig(
                        options=[*DEFAULT_VERIFY, "led"],
                        multiple=True,
                        translation_key="verify_commands",
                    )
                ),
                vol.Required(CONF_DELAY, default=DEFAULT_DELAY): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=60)
                ),
                vol.Required(CONF_LIMIT, default=DEFAULT_LIMIT): vol.All(
                    vol.Coerce(int), vol.Range(min=0, max=10000)
                ),
                vol.Required(CONF_POLL, default=0): vol.All(
                    vol.Coerce(int), vol.Range(min=0, max=1440)
                ),
                vol.Required(CONF_RECONNECT, default=0): vol.All(
                    vol.Coerce(int), vol.Range(min=0, max=3600)
                ),
            }
        )
        return self.async_show_form(
            step_id="hybrid",
            data_schema=self.add_suggested_values_to_schema(
                schema, user_input or self.config_entry.options
            ),
            errors=errors,
        )
