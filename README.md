# Nimly BLE Lock Management for Home Assistant

A Home Assistant custom integration for managing [Nimly](https://nimly.io/) smart door locks (by Onesti Products AS) over Bluetooth Low Energy.

This fills the gap left by Zigbee integrations (ZHA, Zigbee2MQTT) which only support basic lock/unlock and PIN codes. Over BLE, you get full lock management: fingerprints, RFID tags, master codes, and more.

## Features

| Service | Description |
|---------|-------------|
| `nimly_ble.set_master_pin` | Set the master PIN code |
| `nimly_ble.set_pin` | Set a user PIN code (slot 800–899) |
| `nimly_ble.clear_pin` | Clear a user PIN code |
| `nimly_ble.enroll_fingerprint` | Enroll a fingerprint (slot 150–199) |
| `nimly_ble.clear_fingerprint` | Clear a fingerprint |
| `nimly_ble.enroll_rfid` | Enroll an RFID tag (slot 900–999) |
| `nimly_ble.clear_rfid` | Clear an RFID tag |
| `nimly_ble.lock` | Lock the door via BLE |
| `nimly_ble.unlock` | Unlock the door via BLE |
| `nimly_ble.read_battery` | Read battery level |

A battery sensor entity is created for each lock and updates opportunistically when any service is called.

## Supported Locks

- Nimly Code PRO (with Connect Module ZMNC010)

Other Nimly/Onesti locks with the Connect Module may work but are untested.

## Requirements

- Home Assistant with the [Bluetooth integration](https://www.home-assistant.io/integrations/bluetooth/) enabled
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

### New lock (factory default)

1. Go to **Settings → Integrations → Add Integration → Nimly BLE Lock Management**
2. The lock should be discovered automatically if it's advertising (wake it by touching the keypad or doing a battery reset)
3. The integration will enroll as owner — this is a one-time process that generates encryption keys
4. **Back up the enrollment credentials** — without them, only a factory reset recovers the lock

### Previously enrolled lock

If you've already enrolled a lock (e.g., from testing), you can import the enrollment JSON:

1. Go to **Settings → Integrations → Add Integration → Nimly BLE Lock Management**
2. Choose "Import enrollment credentials"
3. Paste the enrollment JSON and the lock's Bluetooth address

## ESP32 Bluetooth Proxy

The lock's BLE range is limited (~10m). If your HA server isn't close enough, place an ESP32 running ESPHome with the [Bluetooth Proxy](https://esphome.io/components/bluetooth_proxy.html) component near the door. No special configuration needed — HA routes BLE connections through the nearest proxy automatically.

## Coexistence with Zigbee

This integration works alongside Zigbee2MQTT or ZHA. Use Zigbee for daily lock/unlock events and automations, and BLE for advanced management (fingerprints, PINs, RFID). The lock supports both protocols simultaneously.

## Credits

The BLE protocol library is from [onesti-lock](https://github.com/fredrik-lindseth/onesti-lock) by Fredrik Lindseth, which reverse-engineered the Nimly BLE protocol. This integration wraps that library with a standalone Home Assistant Bluetooth bridge, adding support for direct BLE connections and ESP32 Bluetooth Proxies without requiring ZHA.

## License

MIT — see [LICENSE](LICENSE).
