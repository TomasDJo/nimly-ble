"""Reads who unlocked from the same lock in Zigbee2MQTT. Never sends anything to it."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later, async_track_state_change_event

KEYS = ("action", "action_user", "action_source_name")
METHODS = {"keypad": "pin", "fingerprintsensor": "fingerprint", "rfid": "rfid"}
# The three sensors change one after another for a single unlock.
SETTLE_S = 0.2
SAME_UNLOCK = timedelta(seconds=1)


def find_sensors(hass: HomeAssistant, lock_unique_id: str) -> dict[str, str] | None:
    """The action sensors of a Zigbee2MQTT lock, whose unique ids are <ieee>_<key>_<base topic>."""
    ieee, found, base_topic = lock_unique_id.partition("_lock_")
    if not found:
        return None
    registry = er.async_get(hass)
    sensors = {}
    for key in KEYS:
        entity_id = registry.async_get_entity_id("sensor", "mqtt", f"{ieee}_{key}_{base_topic}")
        if entity_id is None or registry.entities[entity_id].disabled:
            return None
        sensors[key] = entity_id
    return sensors


def find_link(hass: HomeAssistant, lock_unique_id: str) -> tuple[str, dict[str, str]] | None:
    """The entity ids of the lock and its action sensors, or None unless all are there."""
    lock = er.async_get(hass).async_get_entity_id("lock", "mqtt", lock_unique_id)
    sensors = find_sensors(hass, lock_unique_id)
    return (lock, sensors) if lock and sensors else None


def linkable_locks(hass: HomeAssistant) -> dict[str, str]:
    """Zigbee2MQTT locks that report who unlocked, as unique id to label."""
    return {
        entry.unique_id: f"{state.name if (state := hass.states.get(entry.entity_id)) else entry.entity_id}"
        for entry in er.async_get(hass).entities.values()
        if entry.platform == "mqtt" and entry.domain == "lock" and find_sensors(hass, entry.unique_id)
    }


@callback
def track_unlocks(
    hass: HomeAssistant, sensors: dict[str, str], unlocked: Callable[[str | None, int | None], None]
) -> Callable[[], None]:
    """Call unlocked(method, id) for every unlock; both are None when the lock names nobody."""
    keys = {entity_id: key for key, entity_id in sensors.items()}
    seen: dict[str, tuple[str, datetime]] = {}
    pending: set[Callable[[], None]] = set()

    @callback
    def changed(event: Event[EventStateChangedData]) -> None:
        new, old = event.data["new_state"], event.data["old_state"]
        if new is None or new.state in ("", STATE_UNKNOWN, STATE_UNAVAILABLE):
            return
        key = keys[event.data["entity_id"]]
        seen[key] = (new.state, new.last_updated)
        # Straight after a restart this can be an old message, not someone at the door.
        if key != "action" or new.state != "unlock" or old is None or old.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
            return
        at = new.last_updated

        @callback
        def settle(_now: datetime) -> None:
            pending.discard(cancel)
            values = {k: v for k, (v, when) in seen.items() if abs(when - at) < SAME_UNLOCK}
            method = METHODS.get(values.get("action_source_name", ""))
            user = values.get("action_user", "")
            if method is None or not user.isdecimal():
                unlocked(None, None)
            else:
                unlocked(method, int(user))

        cancel = async_call_later(hass, SETTLE_S, settle)
        pending.add(cancel)

    stop = async_track_state_change_event(hass, list(keys), changed)

    @callback
    def unsubscribe() -> None:
        stop()
        for cancel in pending:
            cancel()

    return unsubscribe
