"""The whole integration in Home Assistant, against a simulated lock."""
import hashlib
import json
import time

import pytest
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from homeassistant.components import bluetooth
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.setup import async_setup_component

from custom_components.nimly_ble import ha_bluetooth
from custom_components.nimly_ble.ble import ADVERTISING_UUID, Enrollment
from custom_components.nimly_ble.const import DOMAIN
from custom_components.nimly_ble.keystore import async_load

from .fake_lock import CommandId, FakeLock, Status

ADDRESS = "AA:BB:CC:DD:EE:01"
OTHER = "AA:BB:CC:DD:EE:02"
T, M = "person.tomas", "person.marianne"


@pytest.fixture(autouse=True)
def _enable(enable_custom_integrations, enable_bluetooth, tmp_path, hass):
    hass.config.config_dir = str(tmp_path)
    hass.states.async_set(T, "home", {"friendly_name": "Tomas"})
    hass.states.async_set(M, "home", {"friendly_name": "Marianne"})


@pytest.fixture
def lock(monkeypatch):
    fake = FakeLock()
    fake.links = []
    fake.prepare = lambda link: None

    async def connect(hass, found):
        link = fake.connect()
        fake.prepare(link)
        fake.links.append(link)
        return link

    monkeypatch.setattr(ha_bluetooth, "async_connect", connect)
    return fake


def info(device_id=None, address=ADDRESS, name="Hoveddør"):
    seed = b"\xc0\xde"
    data = bytes(2) + b"123456" if device_id is None else seed + hashlib.sha1(seed + device_id).digest()[:6]
    service_data = {ADVERTISING_UUID: data}
    return bluetooth.BluetoothServiceInfoBleak(
        name=name, address=address, rssi=-60, manufacturer_data={}, service_data=service_data,
        service_uuids=[ADVERTISING_UUID], source=bluetooth.SOURCE_LOCAL,
        device=BLEDevice(address=address, name=name, details={}),
        advertisement=AdvertisementData(name, {}, service_data, [ADVERTISING_UUID], None, -60, ()),
        connectable=True, time=time.monotonic(), tx_power=None,
    )


async def advertise(hass, **kwargs):
    assert await async_setup_component(hass, "bluetooth", {})
    bluetooth.async_get_advertisement_callback(hass)(info(**kwargs))


async def start(hass, **kwargs):
    await advertise(hass, **kwargs)
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info(**kwargs)
    )
    assert flow["step_id"] == "confirm"
    return flow


async def submit(hass, flow, data=None):
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], data or {})
    await hass.async_block_till_done()
    return result


async def added(hass, lock):
    result = await submit(hass, await start(hass))
    assert result["type"] == "create_entry", result
    enrollment = Enrollment.from_dict(result["data"]["enrollment"])
    await advertise(hass, device_id=enrollment.device_id)
    return result["result"], enrollment


def lock_entity(hass):
    return next(s.entity_id for s in hass.states.async_all("lock"))


def users(hass):
    return next(s for s in hass.states.async_all("sensor") if "users" in s.attributes).attributes["users"]


def result_text(hass):
    return next(s.state for s in hass.states.async_all("sensor") if s.entity_id.endswith("last_result"))


async def test_enroll_factory_lock_with_non_ascii_name(hass, lock):
    entry, enrollment = await added(hass, lock)
    assert enrollment.complete and lock.owner_key == enrollment.owner_key
    assert entry.state.value == "loaded"


@pytest.mark.parametrize("lost", ["DEVICE_ID_SET", "CURRENT_TIME_SET", "SERVER_KEY_UPDATE", "DEVICE_NAME_SET"])
@pytest.mark.parametrize("still_looks_factory", [True, False])
async def test_link_lost_during_enrollment_keeps_the_key(hass, lock, lost, still_looks_factory):
    real_write = {}

    def prepare(link):
        real_write["write"] = link.write
        handler = f"_on_{lost.lower()}"
        setattr(link, handler, lambda *args: link.drop_link())

    lock.prepare = prepare
    flow = await start(hass)
    result = await submit(hass, flow)
    assert result["errors"] == {"base": "enroll_failed"}
    saved = await async_load(hass, ADDRESS)
    assert saved is not None and saved.owner_key == lock.owner_key and not saved.complete

    lock.prepare = lambda link: None
    if not still_looks_factory:
        await advertise(hass, device_id=saved.device_id)
    result = await submit(hass, flow)
    assert result["type"] == "create_entry", result
    assert Enrollment.from_dict(result["data"]["enrollment"]).owner_key == lock.owner_key


async def test_remove_and_add_again_reuses_the_key(hass, lock):
    entry, enrollment = await added(hass, lock)
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    count = len(lock.links)
    result = await submit(hass, await start(hass, device_id=enrollment.device_id))
    assert result["type"] == "create_entry"
    assert len(lock.links) == count


async def test_reset_lock_is_enrolled_afresh(hass, lock):
    entry, enrollment = await added(hass, lock)
    await hass.config_entries.async_remove(entry.entry_id)
    fresh = FakeLock()
    lock.owner_key, lock.device_id = fresh.owner_key, fresh.device_id
    result = await submit(hass, await start(hass))
    assert result["type"] == "create_entry"
    assert Enrollment.from_dict(result["data"]["enrollment"]).owner_key != enrollment.owner_key


async def test_import_rejects_the_key_of_another_lock(hass, lock):
    _, enrollment = await added(hass, lock)
    theirs = json.dumps(enrollment.to_dict())
    flow = await start(hass, device_id=b"abcdef", address=OTHER)
    form = await submit(hass, flow)
    assert form["step_id"] == "import_enrollment"
    for text, error in ((theirs, "wrong_lock"), ("[]", "invalid_enrollment"), ("{", "invalid_enrollment"), ("{}", "invalid_enrollment")):
        assert (await submit(hass, flow, {"enrollment_json": text}))["errors"] == {"enrollment_json": error}


async def reopen(hass, flow):
    """What the frontend does when the dialog of a discovered lock is opened again."""
    return await hass.config_entries.flow.async_configure(flow["flow_id"])


async def test_reopening_starts_over_and_sees_a_reset(hass, lock):
    flow = await start(hass, device_id=b"abcdef")
    assert (await submit(hass, flow))["step_id"] == "import_enrollment"
    assert (await reopen(hass, flow))["step_id"] == "confirm"
    assert (await submit(hass, flow))["step_id"] == "import_enrollment"
    await advertise(hass)
    assert (await reopen(hass, flow))["step_id"] == "confirm"
    assert (await submit(hass, flow))["type"] == "create_entry"


@pytest.mark.parametrize("heard_again", [True, False])
async def test_reopening_after_the_lock_was_claimed(hass, lock, heard_again):
    zigbee_lock(hass)
    flow = await start(hass)
    assert (await submit(hass, flow))["step_id"] == "zigbee"
    if heard_again:
        await advertise(hass, device_id=(await async_load(hass, ADDRESS)).device_id)
    assert (await reopen(hass, flow))["step_id"] == "confirm"
    assert (await submit(hass, flow))["step_id"] == "zigbee"
    result = await submit(hass, flow, {"zigbee_lock": ZIGBEE})
    assert result["type"] == "create_entry"
    assert Enrollment.from_dict(result["data"]["enrollment"]).owner_key == lock.owner_key


async def test_name_is_chosen(hass, lock):
    flow = await start(hass, name="Hoveddø")
    lock.prepare = lambda link: setattr(link, "closed", True)
    form = await submit(hass, flow, {"name": " Hoveddør "})
    assert form["errors"] == {"base": "enroll_failed"}
    assert form["data_schema"]({}) == {"name": "Hoveddør"}
    lock.prepare = lambda link: None
    result = await submit(hass, flow)
    assert (result["title"], result["data"]["name"]) == ("Hoveddør", "Hoveddør")


async def test_import_and_manual_pick(hass, lock):
    entry, enrollment = await added(hass, lock)
    await hass.config_entries.async_remove(entry.entry_id)
    from custom_components.nimly_ble import keystore
    import os
    os.remove(keystore._path(hass, ADDRESS))
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert flow["step_id"] == "user"
    await submit(hass, flow, {"address": ADDRESS})
    assert (await submit(hass, flow))["step_id"] == "import_enrollment"
    result = await submit(hass, flow, {"enrollment_json": json.dumps(enrollment.to_dict())})
    assert result["type"] == "create_entry"


async def test_lock_unlock_and_battery(hass, lock):
    await added(hass, lock)
    entity = lock_entity(hass)
    lock.prepare = lambda link: link.payload_overrides.update({CommandId.BATT_INFO_GET: bytes([0, 0, 0, 117])})
    for service, state in (("unlock", "unlocked"), ("lock", "locked")):
        await hass.services.async_call("lock", service, {"entity_id": entity}, blocking=True)
        assert hass.states.get(entity).state == state
    battery = next(s for s in hass.states.async_all("sensor") if s.attributes.get("device_class") == "battery")
    assert battery.state == "100"
    assert lock.links[-1].closed


async def test_users(hass, lock):
    entry, _ = await added(hass, lock)
    call = lambda service, data: hass.services.async_call(DOMAIN, service, data, blocking=True)
    await call("enroll_fingerprint", {"person": T})
    await call("enroll_rfid", {"person": T})
    await call("assign", {"type": "fingerprint", "slot": 151, "person": M})
    await call("enroll_fingerprint", {"person": T})
    assert [(u["slot"], u["name"]) for u in users(hass)] == [
        (150, "Tomas"), (151, "Marianne"), (152, "Tomas"), (900, "Tomas"),
    ]
    await call("clear_slot", {"slot": 150})
    await call("unassign", {"type": "fingerprint", "slot": 151})
    assert [u["slot"] for u in users(hass)] == [152, 900]
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert [u["slot"] for u in users(hass)] == [152, 900]


async def test_failed_scan_is_not_listed(hass, lock):
    await added(hass, lock)
    lock.prepare = lambda link: link.payload_overrides.update({CommandId.FINGERPRINT_SCAN: bytes([150, 0, 5])})
    with pytest.raises(HomeAssistantError, match="NO_SPACE_LEFT"):
        await hass.services.async_call(DOMAIN, "enroll_fingerprint", {"person": T}, blocking=True)
    assert users(hass) == []
    assert result_text(hass).startswith("Failed")


async def test_battery_failure_does_not_fail_the_action(hass, lock):
    await added(hass, lock)
    lock.prepare = lambda link: link.status_overrides.update({CommandId.BATT_INFO_GET: Status.FAILED})
    await hass.services.async_call("lock", "unlock", {"entity_id": lock_entity(hass)}, blocking=True)
    button = next(s.entity_id for s in hass.states.async_all("button"))
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)


async def test_bad_input_never_connects(hass, lock):
    await added(hass, lock)
    count = len(lock.links)
    for service, data in (
        ("set_pin", {"pin": "12", "person": T}), ("set_pin", {"pin": "1234", "slot": 150, "person": T}), ("set_pin", {"pin": "1234", "person": "person.nobody"}),
        ("set_master_pin", {"pin": "abcd"}), ("clear_slot", {"slot": 0}), ("clear_slot", {"slot": 1, "device_id": "x"}),
    ):
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(DOMAIN, service, data, blocking=True)
    assert len(lock.links) == count


async def test_pin_over_websocket_leaves_no_trace(hass, lock, hass_ws_client, hass_read_only_access_token, caplog):
    entry, _ = await added(hass, lock)
    from homeassistant.helpers import device_registry as dr
    device = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)[0]
    events = []
    hass.bus.async_listen("call_service", lambda event: events.append(event))
    message = {"type": "nimly_ble/set_pin", "device_id": device.id, "pin": "83174629", "person": T}
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(message)
    assert (await client.receive_json())["result"] == {"slot": 800}
    await client.send_json_auto_id({**message, "master": True})
    assert (await client.receive_json())["result"] == {"slot": 0}
    await client.send_json_auto_id({**message, "pin": "1"})
    assert (await client.receive_json())["success"] is False
    assert lock.pins[800] == "83174629" and lock.pins[0] == "83174629"
    assert not events
    assert "83174629" not in str([s.as_dict() for s in hass.states.async_all()])
    guest = await hass_ws_client(hass, hass_read_only_access_token)
    await guest.send_json_auto_id(message)
    assert (await guest.receive_json())["error"]["code"] == "unauthorized"


async def test_card_is_served(hass, lock, hass_client):
    await added(hass, lock)
    client = await hass_client()
    response = await client.get("/nimly_ble/nimly-ble-card.js")
    assert response.status == 200 and "nimly-ble-card" in await response.text()


IEEE = "0xf4ce36d62edc7be3"
ZIGBEE = f"{IEEE}_lock_zigbee2mqtt"


def zigbee_lock(hass):
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    mqtt = MockConfigEntry(domain="mqtt")
    mqtt.add_to_hass(hass)
    registry = er.async_get(hass)
    entity = registry.async_get_or_create("lock", "mqtt", ZIGBEE, suggested_object_id="z", config_entry=mqtt).entity_id
    sensors = {
        key: registry.async_get_or_create(
            "sensor", "mqtt", f"{IEEE}_{key}_zigbee2mqtt", suggested_object_id=f"z_{key}", config_entry=mqtt
        ).entity_id
        for key in ("action", "action_user", "action_source_name")
    }
    hass.states.async_set(entity, "locked")
    for sensor in sensors.values():
        hass.states.async_set(sensor, "")
    return sensors


async def zigbee_says(hass, sensors, action, user, source):
    """In the order Zigbee2MQTT entities were seen to update."""
    for values in (("", "", ""), (source, user, action)):
        for key, value in zip(("action_source_name", "action_user", "action"), values):
            hass.states.async_set(sensors[key], value)
    await settled(hass)


async def settled(hass):
    import asyncio
    await hass.async_block_till_done()
    await asyncio.sleep(0.3)
    await hass.async_block_till_done()


def last_unlock(hass):
    return next(s for s in hass.states.async_all("sensor") if s.entity_id.endswith("last_unlocked_by"))


async def linked(hass, lock, key=True):
    sensors = zigbee_lock(hass)
    if key:
        form = await submit(hass, await start(hass))
    else:
        flow = await start(hass, device_id=b"abcdef")
        await submit(hass, flow)
        form = await submit(hass, flow, {})
    assert form["step_id"] == "zigbee"
    result = await submit(hass, form, {"zigbee_lock": ZIGBEE})
    assert result["type"] == "create_entry", result
    if key:
        await advertise(hass, device_id=Enrollment.from_dict(result["data"]["enrollment"]).device_id)
    return result["result"], sensors


async def test_who_unlocked(hass, lock):
    entry, sensors = await linked(hass, lock)
    call = lambda service, data: hass.services.async_call(DOMAIN, service, data, blocking=True)
    await call("assign", {"type": "pin", "slot": 1, "person": "person.tomas"})
    await call("enroll_fingerprint", {"person": "person.tomas"})
    event = next(s.entity_id for s in hass.states.async_all("event"))

    seen = []
    for user, source, name, person in (
        ("1", "keypad", "Tomas", "person.tomas"),
        ("1", "keypad", "Tomas", "person.tomas"),
        ("150", "fingerprintsensor", "Tomas", "person.tomas"),
        ("1", "fingerprintsensor", "Fingerprint 1", None),
        ("0", "keypad", "Master PIN", None),
        ("0", "unattributed", "Not identified", None),
    ):
        await zigbee_says(hass, sensors, "unlock", user, source)
        state = last_unlock(hass)
        assert (state.state, state.attributes["person"]) == (name, person)
        assert hass.states.get(event).attributes["name"] == name
        seen.append(hass.states.get(event).state)
        await zigbee_says(hass, sensors, "lock", "0", "unattributed")
        assert last_unlock(hass).state == name
    assert len(set(seen)) == 6

    await zigbee_says(hass, sensors, "unlock", "1", "keypad")
    with pytest.raises(ServiceValidationError):
        await call("assign", {"type": "pin", "slot": 2, "person": "person.nobody"})


async def test_restart_is_not_an_unlock(hass, lock):
    entry, sensors = await linked(hass, lock)
    await zigbee_says(hass, sensors, "unlock", "1", "keypad")
    before = last_unlock(hass).attributes["at"]
    event = next(s.entity_id for s in hass.states.async_all("event"))
    fired = hass.states.get(event).state
    for old in ("unavailable", "unknown"):
        for sensor in sensors.values():
            hass.states.async_set(sensor, old)
        for key, value in (("action_source_name", "keypad"), ("action_user", "2"), ("action", "unlock")):
            hass.states.async_set(sensors[key], value)
        await settled(hass)
        assert last_unlock(hass).attributes["at"] == before
        assert hass.states.get(event).state == fired


async def test_lock_without_key_then_reset(hass, lock):
    entry, sensors = await linked(hass, lock, key=False)
    assert not lock.links and not [s for s in hass.states.async_all("lock") if s.entity_id != "lock.z"]
    call = lambda service, data: hass.services.async_call(DOMAIN, service, data, blocking=True)
    await call("assign", {"type": "pin", "slot": 3, "person": M})
    await zigbee_says(hass, sensors, "unlock", "3", "keypad")
    assert last_unlock(hass).state == "Marianne"
    with pytest.raises(ServiceValidationError, match="Bluetooth key"):
        await call("set_pin", {"pin": "1234", "person": T})
    assert not lock.links

    await advertise(hass)
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id}
    )
    result = await submit(hass, flow)
    assert result["reason"] == "reconfigure_successful", result
    assert entry.data["enrollment"] and [u["name"] for u in users(hass)] == ["Marianne"]
    await advertise(hass, device_id=Enrollment.from_dict(entry.data["enrollment"]).device_id)
    await call("set_pin", {"pin": "1234", "person": T})
    assert lock.pins == {800: "1234"}


async def test_link_can_be_changed_and_follows_renames(hass, lock):
    from homeassistant.helpers import entity_registry as er
    entry, _ = await added(hass, lock)
    assert not hass.states.async_all("event")
    sensors = zigbee_lock(hass)
    form = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(form["flow_id"], {"zigbee_lock": ZIGBEE})
    await hass.async_block_till_done()
    er.async_get(hass).async_update_entity(sensors["action"], new_entity_id="sensor.renamed")
    await hass.async_block_till_done()
    sensors["action"] = "sensor.renamed"
    hass.states.async_set("sensor.renamed", "")
    await zigbee_says(hass, sensors, "unlock", "7", "rfid")
    assert last_unlock(hass).state == "Tag 7"
    form = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(form["flow_id"], {})
    await hass.async_block_till_done()
    assert entry.runtime_data.zigbee_lock is None


async def test_link_returns_when_the_lock_is_paired_again(hass, lock):
    from homeassistant.helpers import entity_registry as er
    entry, sensors = await linked(hass, lock)
    registry = er.async_get(hass)
    for entity in ("lock.z", *sensors.values()):
        registry.async_remove(entity)
        hass.states.async_remove(entity)
    await hass.async_block_till_done()
    assert entry.runtime_data.zigbee_lock is None
    sensors = zigbee_lock(hass)
    await hass.async_block_till_done()
    assert entry.runtime_data.zigbee_lock == "lock.z"
    await zigbee_says(hass, sensors, "unlock", "7", "rfid")
    assert last_unlock(hass).state == "Tag 7"


async def test_old_user_list_is_kept(hass, lock, hass_storage):
    entry, _ = await added(hass, lock)
    await hass.config_entries.async_unload(entry.entry_id)
    key = f"{DOMAIN}.users.{entry.entry_id}"
    hass_storage[key] = {"version": 1, "minor_version": 1, "key": key, "data": {"150": "Tomas"}}
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert users(hass) == [{"type": "fingerprint", "slot": 150, "person": None, "name": "Tomas"}]


async def test_occupied_slots(hass, lock):
    """As a real Code PRO answers: OK at once, then SLOT_OCCUPIED, and no scan."""
    await added(hass, lock)
    lock.fingerprints |= {150, 151}
    call = lambda service, data: hass.services.async_call(DOMAIN, service, data, blocking=True)
    with pytest.raises(HomeAssistantError, match="already in use"):
        await call("enroll_fingerprint", {"person": T, "slot": 151})
    assert [(u["slot"], u["name"]) for u in users(hass)] == [(151, "")]
    await call("enroll_fingerprint", {"person": T})
    assert [(u["slot"], u["name"]) for u in users(hass)] == [(150, ""), (151, ""), (152, "Tomas")]
    await call("assign", {"type": "fingerprint", "slot": 150, "person": M})
    with pytest.raises(HomeAssistantError, match="already in use"):
        await call("enroll_fingerprint", {"person": T, "slot": 150})
    assert users(hass)[0]["name"] == "Marianne"

    await call("set_pin", {"pin": "1111", "person": T})
    with pytest.raises(ServiceValidationError, match="belongs to Tomas"):
        await call("set_pin", {"pin": "2222", "person": M, "slot": 800})
    await call("set_pin", {"pin": "3333", "person": T, "slot": 800})
    assert lock.pins == {800: "3333"}
