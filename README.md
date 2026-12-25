# Nimly BLE Lock Management for Home Assistant

A Home Assistant custom integration for managing [Nimly](https://nimly.io/) smart door locks (by Onesti Products AS) over Bluetooth Low Energy.

This fills the gap left by Zigbee integrations (ZHA, Zigbee2MQTT) which only support basic lock/unlock and PIN codes. Over BLE, you get full lock management: fingerprints, RFID tags, master codes, and more.

## Features

Each lock gets a device with:

- a **lock** entity (lock and unlock; the state is the last one seen over Bluetooth, not live)
- **sensors** for battery, users, last result and signal strength
- a **refresh battery** button

Home Assistant connects only when you do something, then disconnects. Nothing polls the lock.

### Dashboard card

The card is included and loads by itself. Edit a dashboard, choose **Add card** and search for "Nimly". It shows status, battery and users, and lets administrators add and remove PINs, fingerprints and tags.

```yaml
type: custom:nimly-ble-card
entity: lock.front_door            # the Nimly BLE lock
title: Front door                  # optional
# Optional: live status and "last unlocked by" from Zigbee2MQTT or ZHA
status_entity: lock.front_door_zigbee
last_user_entity: sensor.front_door_last_unlock_user
last_source_entity: sensor.front_door_last_unlock_source
```

If the card is missing right after installing, reload the browser page.

### The user list

The lock cannot list its PINs, fingerprints or tags, so the list is Home Assistant's own. Users added at the keypad or in another app are not in it. Add their names with `nimly_ble.name_slot`. Saving to a slot that is already in use on the lock may overwrite it.

### Actions (administrators only)

| Action | Description |
|--------|-------------|
| `nimly_ble.set_pin` | Add or change a user PIN (slots 800-899) |
| `nimly_ble.set_master_pin` | Change the master PIN |
| `nimly_ble.enroll_fingerprint` | Add a fingerprint (slots 150-199) |
| `nimly_ble.enroll_rfid` | Add a tag (slots 900-999) |
| `nimly_ble.clear_slot` | Delete whatever is in a slot |
| `nimly_ble.name_slot` | Change only the name in the list |

Home Assistant can record action data, PINs included. The card sends PINs another way that is not recorded, so prefer the card for PINs.

## Supported Locks

- Nimly Code PRO (with Connect Module ZMNC010)

Other Nimly/Onesti locks with the Connect Module may work but are untested.

## Requirements

- Home Assistant with the [Bluetooth integration](https://www.home-assistant.io/integrations/bluetooth/) enabled
- Home Assistant 2026.10 or newer
- A Bluetooth adapter on the HA host, **or** an [ESPHome Bluetooth Proxy](https://esphome.io/components/bluetooth_proxy.html) within range of the lock

## Installation

### Marketplace (recommended)

1. Add this repository as a custom repository in the Home Assistant Marketplace
2. Install "Nimly BLE Lock Management"
3. Restart Home Assistant

### Manual

1. Copy the `custom_components/nimly_ble` directory to your Home Assistant `custom_components/` directory
2. Restart Home Assistant

## Setup

Locks in range are discovered. Otherwise go to **Settings > Devices & services > Add integration > Nimly BLE Lock Management**.

- **Factory-reset lock:** Home Assistant claims it and creates its owner key. If the connection drops midway, submit again to continue.
- **Lock with an owner** (set up by an app, hub or another Home Assistant): paste the enrollment JSON for that exact lock. Without it, the lock needs a factory reset first.

### The owner key

The key is stored in `.storage/nimly_ble.key.<address>` and is part of Home Assistant backups. It stays there when you remove the integration, so the lock can be added again. Losing it means a factory reset. Anyone who has it can open the lock.

## ESP32 Bluetooth Proxy

The lock's BLE range is limited (~10m). If your HA server isn't close enough, place an ESP32 running ESPHome with the [Bluetooth Proxy](https://esphome.io/components/bluetooth_proxy.html) component near the door. No special configuration needed — HA routes BLE connections through the nearest proxy automatically.

## Coexistence with Zigbee

This integration works alongside Zigbee2MQTT or ZHA. Use Zigbee for daily lock/unlock events and automations, and BLE for advanced management (fingerprints, PINs, RFID). The lock supports both protocols simultaneously.

## Tests

`pip install pytest-homeassistant-custom-component`, install the requirements of Home Assistant's `bluetooth`, `usb` and `frontend` integrations, then run `pytest` on Linux.

## Credits

The BLE protocol library is from [onesti-lock](https://github.com/fredrik-lindseth/onesti-lock) by Fredrik Lindseth, which reverse-engineered the Nimly BLE protocol. This integration wraps that library with a standalone Home Assistant Bluetooth bridge, adding support for direct BLE connections and ESP32 Bluetooth Proxies without requiring ZHA.

## License

MIT — see [LICENSE](LICENSE).
