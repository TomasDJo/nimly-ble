# Nimly BLE Lock Management for Home Assistant

A Home Assistant custom integration for managing [Nimly](https://nimly.io/) smart door locks (by Onesti Products AS) over Bluetooth Low Energy.

This fills the gap left by Zigbee integrations (ZHA, Zigbee2MQTT) which only support basic lock/unlock and PIN codes. Over BLE, you get full lock management: fingerprints, RFID tags, master codes, and more.

## Features

Each lock gets a device with:

- a **lock** entity (lock and unlock; the state is the last one seen over Bluetooth, not live)
- **sensors** for battery, users, last result and signal strength
- a **refresh battery** button
- **last unlocked by** and an **unlock event**, when linked to the same lock in Zigbee2MQTT

Home Assistant connects only when you do something, then disconnects. Nothing polls the lock.

### Dashboard card

The card is included and loads by itself. Edit a dashboard, choose **Add card** and search for "Nimly". It shows status, battery and who has access, and lets administrators add and remove PINs, fingerprints and tags for each person.

```yaml
type: custom:nimly-ble-card
entity: lock.front_door            # any entity of the Nimly BLE lock
title: Front door                  # optional
```

If the card is missing right after installing, reload the browser page.

### People

Every PIN, fingerprint and tag belongs to a Home Assistant person. Add guests as persons too; they do not need a login. The lock cannot list what is on it, so the list is Home Assistant's own. For something added at the keypad, in Zigbee2MQTT or in another app, tick **It is already on the lock** in the card and enter its ID. That only adds it to the person; nothing changes on the lock. For new fingerprints and tags the first free ID is used, and IDs the lock reports as taken show up in the list so you can choose a person. The lock does not report this for PINs: saving to an ID that already has a PIN replaces it.

### Who unlocked (Zigbee2MQTT)

Choose the same physical lock from Zigbee2MQTT during setup, or later under **Configure** on the integration. This integration then only reads the action sensors Zigbee2MQTT already has; it changes nothing there.

- `sensor.*_last_unlocked_by` shows the person's name. Attributes: `person`, `method` (`pin`, `fingerprint`, `rfid`), `slot`, `assigned`, `at`.
- `event.*_unlock` fires on every unlock, also when the same person unlocks twice. Use this one in automations; it has the same attributes plus `name`.

Without a Zigbee2MQTT lock everything else still works. Bluetooth alone cannot tell who unlocked, because Home Assistant is only connected while it is changing something.

### Actions (administrators only)

| Action | Description |
|--------|-------------|
| `nimly_ble.set_pin` | Add or change a user PIN (slots 800-899) |
| `nimly_ble.set_master_pin` | Change the master PIN |
| `nimly_ble.enroll_fingerprint` | Add a fingerprint (slots 150-199) |
| `nimly_ble.enroll_rfid` | Add a tag (slots 900-999) |
| `nimly_ble.clear_slot` | Delete whatever is in a slot |
| `nimly_ble.assign` | Say who something already on the lock belongs to |
| `nimly_ble.unassign` | Take it off the list; it keeps working on the lock |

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
- **Lock with an owner** (set up by an app, hub or another Home Assistant): paste the enrollment JSON for that exact lock. Without it you can still see who unlocks, but adding and removing needs a reset first (see below). If you already added it, choose **Reconfigure** on the integration after the reset.

You choose the name in Home Assistant when you add the lock. Closing the window and opening it again starts over and checks the lock again.

### Resetting a lock that has an owner

1. Take the inside unit off so you can reach the Connect Module, the small Zigbee and Bluetooth board. Leave the batteries in.
2. Hold the button **on the module** for 10-15 seconds. The lock's own Reset button did not remove the Bluetooth owner on the Code PRO this was tested on.
3. Add the lock in Home Assistant.
4. Check that it still works in Zigbee2MQTT. If not, pair it again and give it the same name as before; the link to this integration comes back by itself.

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
