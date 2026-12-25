const TYPES = {
  pin: { label: "PIN code", icon: "mdi:dialpad", slots: [800, 899] },
  fingerprint: {
    label: "Fingerprint",
    icon: "mdi:fingerprint",
    slots: [150, 199],
    service: "enroll_fingerprint",
    wait: "Touch the sensor again and again until the lock confirms (about 6 to 8 times).",
  },
  rfid: {
    label: "Tag",
    icon: "mdi:tag",
    slots: [900, 999],
    service: "enroll_rfid",
    wait: "Hold the tag against the lock.",
  },
  master: { label: "Master PIN", icon: "mdi:shield-key" },
};
const UNKNOWN = ["unknown", "unavailable", "", undefined, null];

const el = (tag, props = {}, ...children) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
};
const icon = (name) => {
  const node = document.createElement("ha-icon");
  node.setAttribute("icon", name);
  return node;
};

const STYLE = `
  .body { padding: 16px; display: grid; gap: 16px; }
  .row { display: flex; align-items: center; gap: 12px; }
  .grow { flex: 1; min-width: 0; overflow-wrap: anywhere; }
  .title { font-size: 1.25em; font-weight: 500; }
  .sub { color: var(--secondary-text-color); font-size: 0.9em; }
  .error { color: var(--error-color); }
  .users { display: grid; gap: 8px; }
  ha-icon { color: var(--secondary-text-color); }
  button {
    font: inherit; cursor: pointer; min-height: 40px; padding: 0 16px; border-radius: 8px;
    border: 1px solid var(--divider-color); background: none; color: var(--primary-text-color);
  }
  button.primary { background: var(--primary-color); border-color: var(--primary-color); color: var(--text-primary-color); }
  button.danger { background: var(--error-color); border-color: var(--error-color); color: #fff; }
  button:disabled { opacity: 0.5; cursor: default; }
  button:focus-visible, input:focus-visible, select:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
  form { display: grid; gap: 12px; }
  label { display: grid; gap: 4px; font-size: 0.9em; color: var(--secondary-text-color); }
  input, select {
    font: inherit; font-size: 16px; min-height: 40px; padding: 0 10px; border-radius: 8px; width: 100%; box-sizing: border-box;
    border: 1px solid var(--divider-color); background: var(--card-background-color); color: var(--primary-text-color);
  }
  [hidden] { display: none !important; }
`;

class NimlyBleCard extends HTMLElement {
  static getConfigForm() {
    return {
      schema: [
        { name: "entity", required: true, selector: { entity: { integration: "nimly_ble", domain: "lock" } } },
        { name: "title", selector: { text: {} } },
        { name: "status_entity", selector: { entity: { domain: "lock" } } },
        { name: "last_user_entity", selector: { entity: { domain: "sensor" } } },
        { name: "last_source_entity", selector: { entity: { domain: "sensor" } } },
      ],
      computeLabel: (field) =>
        ({
          entity: "Lock (Nimly BLE)",
          title: "Title",
          status_entity: "Live status from another integration, such as Zigbee2MQTT",
          last_user_entity: "Last unlock user (slot number)",
          last_source_entity: "Last unlock method",
        })[field.name],
    };
  }

  static getStubConfig(hass) {
    const found = Object.values(hass.entities).find((e) => e.platform === "nimly_ble" && e.entity_id.startsWith("lock."));
    return { entity: found?.entity_id ?? "" };
  }

  setConfig(config) {
    if (!config.entity) throw new Error("Choose a Nimly BLE lock");
    this._config = config;
    this._busy = false;
    this._confirming = null;
    this._build();
    if (this._hass) this._update();
  }

  set hass(hass) {
    this._hass = hass;
    if (this._config) this._update();
  }

  getCardSize() {
    return 5;
  }

  _build() {
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this._title = el("div", { className: "title" });
    this._status = el("div", { className: "sub" });
    this._lockIcon = icon("mdi:lock");
    this._lockButton = el("button", { textContent: "Lock", onclick: () => this._operate("lock") });
    this._unlockButton = el("button", { textContent: "Unlock", onclick: () => this._operate("unlock") });
    this._users = el("div", { className: "users" });
    this._message = el("div");
    this._message.setAttribute("role", "status");

    this._type = el("select", { onchange: () => this._updateForm() });
    for (const [value, type] of Object.entries(TYPES)) this._type.append(el("option", { value, textContent: type.label }));
    this._name = el("input", { type: "text", maxLength: 40, autocomplete: "off" });
    this._pin = el("input", { type: "password", inputMode: "numeric", autocomplete: "new-password", maxLength: 8 });
    this._slot = el("input", { type: "number", inputMode: "numeric" });
    this._nameField = el("label", {}, "Name", this._name);
    this._pinField = el("label", {}, "PIN, 4 to 8 digits", this._pin);
    this._slotField = el("label", {}, "Slot", this._slot);
    this._slotHint = el("div", {
      className: "sub",
      textContent: "The lock cannot list its users. If this slot is already in use on the lock, it may be overwritten.",
    });
    this._submit = el("button", { type: "submit", className: "primary", textContent: "Save to lock" });
    this._form = el(
      "form",
      { hidden: true },
      el("label", {}, "Type", this._type),
      this._nameField,
      this._pinField,
      this._slotField,
      this._slotHint,
      el(
        "div",
        { className: "row" },
        this._submit,
        el("button", { type: "button", textContent: "Cancel", onclick: () => this._toggleForm(false) }),
      ),
    );
    this._form.addEventListener("submit", (event) => {
      event.preventDefault();
      this._add();
    });
    this._addButton = el("button", { textContent: "Add user", onclick: () => this._toggleForm(true) });

    this.shadowRoot.replaceChildren(
      el("style", { textContent: STYLE }),
      el(
        "ha-card",
        {},
        el(
          "div",
          { className: "body" },
          el("div", { className: "row" }, this._lockIcon, el("div", { className: "grow" }, this._title, this._status)),
          el("div", { className: "row" }, this._lockButton, this._unlockButton),
          this._users,
          this._addButton,
          this._form,
          this._message,
        ),
      ),
    );
    this._usersKey = undefined;
  }

  _sibling(key) {
    const deviceId = this._deviceId();
    const entry = Object.values(this._hass.entities).find(
      (e) => e.platform === "nimly_ble" && e.device_id === deviceId && e.translation_key === key,
    );
    return entry && this._hass.states[entry.entity_id];
  }

  _deviceId() {
    return this._hass.entities[this._config.entity]?.device_id;
  }

  _battery() {
    const deviceId = this._deviceId();
    return Object.values(this._hass.entities)
      .filter((e) => e.platform === "nimly_ble" && e.device_id === deviceId)
      .map((e) => this._hass.states[e.entity_id])
      .find((s) => s?.attributes.device_class === "battery")?.state;
  }

  _userList() {
    return this._sibling("users")?.attributes.users ?? [];
  }

  _update() {
    const own = this._hass.states[this._config.entity];
    const live = this._config.status_entity && this._hass.states[this._config.status_entity];
    const state = (live || own)?.state;
    this._title.textContent = this._config.title || own?.attributes.friendly_name || this._config.entity;

    const text = { locked: "Locked", unlocked: "Unlocked" }[state] ?? "Status unknown";
    const parts = [live || UNKNOWN.includes(state) ? text : `${text} (last known)`];
    const battery = this._battery();
    if (!UNKNOWN.includes(battery)) parts.push(`Battery ${battery}%`);
    const last = this._lastUser();
    if (last) parts.push(`Last unlocked by ${last}`);
    this._status.textContent = own ? parts.join(" · ") : "Lock not found";
    this._lockIcon.setAttribute("icon", state === "unlocked" ? "mdi:lock-open-variant" : "mdi:lock");

    this._renderUsers();
    this._updateBusy();
  }

  _lastUser() {
    const slot = this._hass.states[this._config.last_user_entity]?.state;
    const source = this._hass.states[this._config.last_source_entity]?.state;
    if (UNKNOWN.includes(slot)) return null;
    const method = UNKNOWN.includes(source) || source === "unattributed" ? "" : source.replace("sensor", "");
    const user = this._userList().find((u) => u.slot === Number(slot));
    // Slot 0 is the master PIN on the keypad, and "nobody" for anything else.
    const who = user?.name ?? (Number(slot) === 0 ? (method === "keypad" ? "master PIN" : null) : `slot ${slot}`);
    return who && (method && who !== "master PIN" ? `${who} (${method})` : who);
  }

  _renderUsers() {
    const users = this._userList();
    const admin = this._hass.user?.is_admin;
    const key = JSON.stringify([users, this._confirming, this._busy, admin]);
    if (key === this._usersKey) return;
    this._usersKey = key;
    this._addButton.hidden = !admin || !this._form.hidden;
    if (!users.length) {
      this._users.replaceChildren(el("div", { className: "sub", textContent: "No users added from Home Assistant yet." }));
      return;
    }
    this._users.replaceChildren(
      ...users.map((user) => {
        const type = TYPES[user.type];
        const row = el(
          "div",
          { className: "row" },
          icon(type.icon),
          el(
            "div",
            { className: "grow" },
            el("div", { textContent: user.name }),
            el("div", { className: "sub", textContent: `${type.label} · slot ${user.slot}` }),
          ),
        );
        if (admin) {
          const confirming = this._confirming === user.slot;
          const remove = el("button", {
            textContent: confirming ? "Confirm" : "Remove",
            className: confirming ? "danger" : "",
            disabled: this._busy,
            onclick: () => this._remove(user),
          });
          remove.setAttribute("aria-label", `${confirming ? "Confirm removing" : "Remove"} ${user.name}`);
          row.append(remove);
          if (confirming) {
            row.append(el("button", { textContent: "Keep", onclick: () => this._confirm(null) }));
          }
        }
        return row;
      }),
    );
  }

  _confirm(slot) {
    this._confirming = slot;
    this._renderUsers();
  }

  _toggleForm(open) {
    this._form.hidden = !open;
    this._addButton.hidden = open;
    this._pin.value = "";
    if (open) {
      this._name.value = "";
      this._say("");
      this._updateForm();
      this._type.focus();
    }
  }

  _updateForm() {
    const type = this._type.value;
    const slots = TYPES[type].slots;
    this._nameField.hidden = !slots;
    this._slotField.hidden = !slots;
    this._slotHint.hidden = !slots;
    this._pinField.hidden = Boolean(TYPES[type].service);
    if (slots) {
      const used = new Set(this._userList().map((u) => u.slot));
      let free = slots[0];
      while (used.has(free) && free < slots[1]) free++;
      this._slot.min = slots[0];
      this._slot.max = slots[1];
      this._slot.value = free;
    }
    // Hidden fields must not block submitting the form.
    this._name.required = Boolean(slots);
    this._slot.required = Boolean(slots);
    this._slot.disabled = !slots;
    this._pin.disabled = this._pinField.hidden;
    this._pin.required = !this._pinField.hidden;
    this._pin.pattern = "[0-9]{4,8}";
  }

  _updateBusy() {
    for (const button of [this._lockButton, this._unlockButton, this._submit, this._addButton]) button.disabled = this._busy;
  }

  _say(text, error = false) {
    this._message.textContent = text;
    this._message.className = error ? "error" : "sub";
  }

  async _task(progress, done, run) {
    if (this._busy) return false;
    this._busy = true;
    this._say(progress);
    this._update();
    try {
      await run();
      this._say(done);
      return true;
    } catch (err) {
      this._say(err?.message || "Something went wrong. Try again.", true);
      return false;
    } finally {
      this._busy = false;
      this._update();
    }
  }

  _service(service, data) {
    // The card shows its own errors, so the default toast is off.
    return this._hass.callService("nimly_ble", service, { device_id: this._deviceId(), ...data }, undefined, false);
  }

  _operate(service) {
    return this._task("Connecting to the lock…", service === "lock" ? "Lock command sent." : "Unlock command sent.", () =>
      this._hass.callService("lock", service, {}, { entity_id: this._config.entity }, false),
    );
  }

  _remove(user) {
    if (this._confirming !== user.slot) return this._confirm(user.slot);
    this._confirming = null;
    return this._task("Removing from the lock…", `${user.name} removed.`, () =>
      this._service("clear_slot", { slot: user.slot }),
    );
  }

  async _add() {
    const type = this._type.value;
    const { service, wait, label } = TYPES[type];
    const name = this._name.value.trim();
    const slot = Number(this._slot.value);
    const pin = this._pin.value;
    const ok = await this._task(
      wait ? `Connecting, this can take a few seconds. When the lock responds: ${wait}` : "Saving to the lock…",
      type === "master" ? "Master PIN changed." : `${label} saved for ${name}.`,
      () => {
        if (service) return this._service(service, { name, slot });
        const message = { type: "nimly_ble/set_pin", device_id: this._deviceId(), pin };
        return this._hass.callWS(type === "master" ? { ...message, master: true } : { ...message, name, slot });
      },
    );
    this._pin.value = "";
    if (ok) this._toggleForm(false);
  }
}

if (!customElements.get("nimly-ble-card")) {
  customElements.define("nimly-ble-card", NimlyBleCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "nimly-ble-card",
    name: "Nimly BLE lock",
    description: "Status, users, PINs, fingerprints and tags for a Nimly lock.",
    documentationURL: "https://github.com/TomasDJo/nimly-ble",
  });
}
