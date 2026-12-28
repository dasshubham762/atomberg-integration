"""Optional local writes and bounded cloud readback for a Cloud API entry."""

import asyncio
import logging
import socket
import time
from datetime import timedelta
from ipaddress import IPv4Address

from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util.network import is_private
from icmplib import async_ping

from .const import (
    CONF_DELAY,
    CONF_HOSTS,
    CONF_LIMIT,
    CONF_POLL,
    CONF_RECONNECT,
    CONF_VERIFY,
    DEFAULT_DELAY,
    DEFAULT_LIMIT,
    DEFAULT_VERIFY,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)


async def resolve_host(host):
    """Resolve on each use, and never send fan commands to a public address."""
    if host:
        try:
            async with asyncio.timeout(2):
                results = await asyncio.get_running_loop().getaddrinfo(
                    host, None, family=socket.AF_INET, type=socket.SOCK_DGRAM
                )
            addresses = {IPv4Address(item[4][0]) for item in results}
            if len(addresses) == 1 and is_private(address := addresses.pop()):
                return str(address)
        except (OSError, TimeoutError, ValueError):
            pass
    raise HomeAssistantError("A unique local IPv4 address is required for this fan")


class HybridControl:
    """Share reads across all fans in one entry without replaying commands."""

    def __init__(self, coordinator, entry):
        """Keep the budget across restarts and changes to the options."""
        self.coordinator = coordinator
        self.options = entry.options
        self.hosts = self.options.get(CONF_HOSTS, {})
        self.verify = set(self.options.get(CONF_VERIFY, DEFAULT_VERIFY))
        self.limit = self.options.get(CONF_LIMIT, DEFAULT_LIMIT)
        self.store = Store(coordinator.hass, 1, f"{DOMAIN}.reads.{entry.entry_id}")
        self.calls = None
        self.lock = asyncio.Lock()
        self.pending = {}
        self.probing = False
        self.attempts = {}
        self.revision = {}
        self.cancel = None
        self.stopped = False
        entry.async_on_unload(self.stop)
        for option, seconds, handler in (
            (CONF_POLL, 60, self._poll),
            (CONF_RECONNECT, 1, self._probe),
        ):
            if interval := self.options.get(option):
                entry.async_on_unload(
                    async_track_time_interval(
                        coordinator.hass, handler, timedelta(seconds=interval * seconds)
                    )
                )

    @callback
    def stop(self):
        """Invalidate in-flight results and cancel delayed verification."""
        self.stopped = True
        if self.cancel:
            self.cancel()

    async def address(self, device):
        """Prefer an explicit address over a learned one."""
        return await resolve_host(self.hosts.get(device.id) or device.ip_address)

    @callback
    def sent(self, device, command):
        """Publish the requested state and debounce checks across fans."""
        self.revision[device.id] = object()
        if "power" in command:
            device.update_state({"power_pending": True})
        self.coordinator.async_set_updated_data({"local_update": True})
        kind = {"timer_hours": "timer", "brightness": "led", "light_mode": "led"}
        if any(kind.get(key, key) in self.verify for key in command):
            self.pending.setdefault(device.id, {}).update(command)
            if self.cancel:
                self.cancel()
            self.cancel = async_call_later(
                self.coordinator.hass,
                self.options.get(CONF_DELAY, DEFAULT_DELAY),
                self._verify,
            )

    @callback
    def received(self, device, state):
        """Cancel a speed check when a matching broadcast arrives."""
        self.revision[device.id] = object()
        self.attempts.pop(device.id, None)
        if self.pending.get(device.id) == {"speed": state["speed"]}:
            del self.pending[device.id]

    async def _verify(self, _now):
        self.cancel = None
        pending, self.pending = self.pending, {}
        if pending:
            await self.refresh(list(pending), verification=True)

    async def _poll(self, _now):
        if not self.lock.locked():
            await self.refresh([d.id for d in self.coordinator.devices])

    async def _reachable(self, device):
        try:
            address = await self.address(device)
            return (
                await async_ping(address, count=1, timeout=1, privileged=False)
            ).is_alive
        except (HomeAssistantError, OSError):
            return False

    async def _probe(self, _now):
        if self.probing or self.lock.locked() or self.stopped or not self.limit:
            return
        self.probing = True
        try:
            offline = [d for d in self.coordinator.devices if not d.state["is_online"]]
            replies = await asyncio.gather(
                *(self._reachable(d) for d in offline), return_exceptions=True
            )
            ids = []
            for device, reply in zip(offline, replies, strict=True):
                if reply is not True:
                    self.attempts.pop(device.id, None)
                elif (
                    not device.state["is_online"]
                    and self.attempts.get(device.id, 0) < 3
                ):
                    ids.append(device.id)
            # A reachable host with stale cloud data must not exhaust the daily budget.
            if ids and not self.lock.locked():
                for device_id in ids:
                    self.attempts[device_id] = self.attempts.get(device_id, 0) + 1
                await self.refresh(ids)
        finally:
            self.probing = False

    async def refresh(self, ids, *, verification=False):
        """Reserve a read before fetching. Ignore results superseded by local activity."""
        async with self.lock:
            if self.stopped or not self.limit:
                return
            if self.calls is None:
                self.calls = await self.store.async_load() or []
            now = time.time()
            self.calls = [ts for ts in self.calls if ts > now - 86400]
            if len(self.calls) >= self.limit or (
                not verification and self.calls and now - self.calls[-1] < 1
            ):
                return
            versions = self.revision.copy()
            self.calls.append(now)
            await self.store.async_save(self.calls)
            try:
                states = await self.coordinator.api.async_get_device_state(ids)
            except Exception as err:
                _LOGGER.warning(
                    "Unable to confirm Atomberg state (%s)", type(err).__name__
                )
                return
            if self.stopped:
                return
            by_id = {state["device_id"]: state for state in states or []}
            for device in self.coordinator.devices:
                state = by_id.get(device.id)
                if (
                    not state
                    or device.id in self.pending
                    or versions.get(device.id) is not self.revision.get(device.id)
                ):
                    continue
                if state.get("is_online") is False:
                    device.update_state({"is_online": False})
                    continue
                if state.get("is_online") is not True or not isinstance(
                    state.get("power"), bool
                ):
                    continue
                previous = device.state.get("ts_epoch_seconds")
                reported = state.get("ts_epoch_seconds")
                if previous and (not reported or reported < previous):
                    continue
                if (
                    previous
                    and reported == previous
                    and (
                        device.state.get("power_pending")
                        or not device.state["is_online"]
                    )
                ):
                    continue
                self.attempts.pop(device.id, None)
                device.update_state({**state, "power_pending": False})
            self.coordinator.async_set_updated_data({"local_update": True})
