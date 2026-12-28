"""Exercise both transports without contacting a fan or using credentials."""

from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.atomberg import IR_PLATFORMS, async_setup_entry
from custom_components.atomberg.api import AtombergCloudAPI
from custom_components.atomberg.config_flow import OptionsFlowHandler
from custom_components.atomberg.const import DOMAIN, ENTRIES
from custom_components.atomberg.coordinator import AtombergDataUpdateCoordinator
from custom_components.atomberg.device import AtombergDevice
from custom_components.atomberg.fan import AtombergFanEntity
from custom_components.atomberg.udp_listener import UDPListener


def fan_data(index):
    """Return synthetic inventory data with a stable device ID."""
    return {
        "device_id": f"{index:012d}",
        "name": f"Fan {index}",
        "series": "I3",
        "state": {"is_online": True, "power": True, "speed": 2, "ts_epoch_seconds": 10},
    }


class HybridTests(IsolatedAsyncioTestCase):
    """Verify the opt-in behavior on a real HA coordinator."""

    async def asyncSetUp(self):
        """Use a fake inventory and replace network and storage calls."""
        self.hass = HomeAssistant(self.enterContext(TemporaryDirectory()))
        self.api = AtombergCloudAPI(self.hass, "key", "token", hybrid=True)
        self.api.device_list = {d["device_id"]: d for d in map(fan_data, (1, 2))}
        self.entry = Mock(
            entry_id="test",
            options={
                "fan_hosts": {
                    k: f"192.168.1.{i}" for i, k in enumerate(self.api.device_list, 1)
                }
            },
        )
        self.entry.data = {"api_key": "key", "refresh_token": "token"}
        self.listener = UDPListener(self.hass)
        self.c = AtombergDataUpdateCoordinator(
            self.hass, self.api, self.listener, self.entry
        )
        self.a, self.b = self.c.devices
        self.h = self.c.hybrid
        self.addCleanup(self.h.stop)
        self.h.store = AsyncMock()
        self.h.store.async_load.return_value = []
        self.send = self.enterContext(
            patch.object(AtombergDevice, "_send_udp", return_value=True)
        )
        self.read = self.api.async_get_device_state = AsyncMock(return_value=[])
        self.schedule = self.enterContext(
            patch("custom_components.atomberg.hybrid.async_call_later")
        )
        self.fan = AtombergFanEntity(self.c, self.a)
        self.fan.async_schedule_update_ha_state = Mock()
        self.c.async_add_listener(self.fan._handle_coordinator_update)

    async def test_batch(self):
        """A burst across two fans needs only one read."""
        await self.fan.async_turn_off()
        assert self.fan.extra_state_attributes["power_pending"]
        await self.b.async_set_speed(5)
        await self.b.async_set_speed(6)
        assert self.send.call_count == 3
        assert self.schedule.call_args.args[1] == 3
        self.read.return_value = [
            {
                "device_id": self.a.id,
                "is_online": True,
                "power": False,
                "ts_epoch_seconds": 11,
            }
        ]
        await self.h._verify(None)
        self.read.assert_awaited_once_with([self.a.id, self.b.id])
        assert not self.fan.is_on
        assert not self.fan.extra_state_attributes["power_pending"]

    async def test_speed_and_led(self):
        """Skip light checks and cancel a speed check on matching feedback."""
        await self.a.async_send_light_command({"led": True})
        self.schedule.assert_not_called()
        await self.a.async_set_speed(4)
        self.c.async_set_updated_data({"device_id": self.a.id, "state_string": "20"})
        await self.h._verify(None)
        self.read.assert_not_called()

    async def test_no_fallback(self):
        """An invalid address cannot cause a cloud write."""
        self.h.hosts[self.a.id] = "127.0.0.1"
        with pytest.raises(HomeAssistantError):
            await self.a.async_turn_on()
        with pytest.raises(HomeAssistantError):
            await self.api.async_send_command(self.a.id, {"power": True})
        self.send.assert_not_called()

    async def test_manual_retry(self):
        """An explicit update requests fresh power without sending a command."""
        self.a.update_state({"is_online": False})
        self.read.return_value = [
            {
                "device_id": self.a.id,
                "is_online": True,
                "power": False,
                "ts_epoch_seconds": 11,
            }
        ]
        await self.fan.async_update()
        self.read.assert_awaited_once_with([self.a.id])
        assert self.fan.available
        assert not self.fan.is_on
        self.send.assert_not_called()

    async def test_stale_result(self):
        """A response in flight must not roll back a later command."""

        async def later(_ids):
            await self.a.async_turn_on()
            return [
                {
                    "device_id": self.a.id,
                    "is_online": True,
                    "power": False,
                    "ts_epoch_seconds": 12,
                }
            ]

        self.read.side_effect = later
        await self.a.async_turn_off()
        await self.h._verify(None)
        assert self.fan.is_on
        assert self.fan.extra_state_attributes["power_pending"]

    async def test_budget(self):
        """Respect persisted usage even after restart."""
        self.h.store.async_load.return_value = [100]
        self.h.limit = 1
        with patch("custom_components.atomberg.hybrid.time.time", return_value=200):
            await self.fan.async_update()
            self.read.assert_not_called()
        with patch("custom_components.atomberg.hybrid.time.time", return_value=86600):
            await self.fan.async_update()
            self.read.assert_awaited_once()
            self.h.store.async_save.assert_awaited_once()

    async def test_legacy(self):
        """A cloud entry without hybrid enabled retains cloud fallback."""
        api = AtombergCloudAPI(self.hass, "key", "token")
        api.async_send_command = AsyncMock(return_value=True)
        d = AtombergDevice(fan_data(1), api)
        await d.async_turn_off()
        api.async_send_command.assert_awaited_once_with(d.id, {"power": False})
        self.send.assert_not_called()

    async def test_options(self):
        """Expose address fields by device ID and keep hybrid opt-in."""
        self.hass.data[DOMAIN] = {ENTRIES: {"test": self.c}}
        flow = OptionsFlowHandler()
        flow.hass = self.hass
        flow.handler = "test"
        self.hass.config_entries = Mock()
        self.hass.config_entries.async_get_known_entry.return_value = self.entry
        init = await flow.async_step_init()
        assert not init["data_schema"]({})["hybrid"]
        form = await flow.async_step_init({"hybrid": True, "use_cloud_control": False})
        assert form["step_id"] == "hybrid"
        values = form["data_schema"]({"fan_hosts": {self.a.id: "fan.example"}})
        result = await flow.async_step_hybrid(values)
        assert result["data"]["fan_hosts"][self.a.id] == "fan.example"

    async def test_offline_probes(self):
        """Only a reachable offline fan can trigger a bounded recovery read."""
        self.a.update_state({"is_online": False})
        with patch.object(self.h, "_reachable", return_value=False):
            await self.h._probe(None)
            self.read.assert_not_awaited()
        with (
            patch.object(self.h, "_reachable", return_value=True),
            patch.object(self.h, "refresh") as check,
        ):
            for _ in range(5):
                await self.h._probe(None)
            assert check.await_count == 3
            check.assert_awaited_with([self.a.id])
        self.send.assert_not_called()

    async def test_old_read_does_not_restore_cached_power(self):
        """Reconnecting alone cannot resurrect a stale on reading."""
        self.a.update_state({"is_online": False})
        self.read.return_value = [
            {
                "device_id": self.a.id,
                "power": True,
                "is_online": True,
                "ts_epoch_seconds": 10,
            }
        ]
        await self.fan.async_update()
        assert not self.fan.available

    async def test_cloud_error_never_replays_command(self):
        """Keep local controls usable when verification fails."""
        self.read.side_effect = TimeoutError
        await self.a.async_turn_off()
        await self.h._verify(None)
        self.send.assert_called_once()
        assert self.fan.available and self.fan.extra_state_attributes["power_pending"]

    async def test_custom_checks(self):
        """Verify only the selected controls and use the configured delay."""
        self.h.verify = {"led", "timer"}
        self.h.options["verify_delay"] = 7
        await self.a.async_turn_on_sleep_mode()
        self.schedule.assert_not_called()
        await self.a.async_set_timer(1)
        await self.b.async_send_light_command({"led": True})
        assert self.schedule.call_args.args[1] == 7
        await self.h._verify(None)
        self.read.assert_awaited_once_with([self.a.id, self.b.id])

    async def test_standalone_local(self):
        """Standalone local fans keep using the discovered address without an API."""
        d = AtombergDevice(fan_data(1), None)
        d.update_ip_address("192.168.1.5")
        await d.async_turn_on()
        self.send.assert_called_once_with("192.168.1.5", {"power": True})
        self.read.assert_not_awaited()

    async def test_ir_entry(self):
        """IR fans continue to use their own platforms without cloud setup."""
        entry = Mock(data={"control_method": "ir"})
        hass = Mock()
        forward = hass.config_entries.async_forward_entry_setups = AsyncMock()
        assert await async_setup_entry(hass, entry)
        forward.assert_awaited_once_with(entry, IR_PLATFORMS)

    async def test_cloud_availability(self):
        """Only opt-in entries trust online status from the API."""
        response = Mock()
        response.json.return_value = {
            "status": "Success",
            "message": {
                "device_state": [
                    {
                        "device_id": "example",
                        "is_online": True,
                        "last_recorded_speed": 3,
                        "sleep_mode": False,
                    }
                ]
            },
        }
        for hybrid in (True, False):
            api = AtombergCloudAPI(self.hass, "key", "token", hybrid=hybrid)
            api.async_make_request = AsyncMock(return_value=response)
            states = await api.async_get_device_state()
            assert states[0]["is_online"] is hybrid
