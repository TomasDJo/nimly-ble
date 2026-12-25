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
  .grow { flex: 1; min-width: 0; overflow-wrap: break-word; }
  .title { font-size: 1.25em; font-weight: 500; }
  .sub { color: var(--secondary-text-color); font-size: 0.9em; }
  .error { color: var(--error-color); }
  .users { display: grid; gap: 8px; }
  .owner { font-weight: 500; margin-top: 8px; }
  .check { display: flex; align-items: center; gap: 8px; }
  .check input { width: 20px; min-height: 20px; }
  ha-icon { color: var(--secondary-text-color); }
  button {
    font: inherit; cursor: pointer; min-height: 40px; padding: 0 16px; border-radius: 8px;
    border: 1px solid var(--divider-color); background: none; color: var(--primary-text-color);
  }
  .users .row { gap: 8px; }
  .users button { padding: 0 10px; }
  button.primary { background: var(--primary-color); border-color: var(--primary-color); color: var(--text-primary-color); }
  button.danger { background: var(--error-color); border-color: var(--error-color); color: #fff; }
  button:disabled { opacity: 0.5; cursor: default; }
  button:focus-visible, input:focus-visible, select:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
  a { color: var(--primary-color); }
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
        { name: "entity", required: true, selector: { entity: { integration: "nimly_ble" } } },
        { name: "title", selector: { text: {} } },
      ],
      computeLabel: (field) => ({ entity: "Any entity of the Nimly BLE lock", title: "Title" })[field.name],
    };
  }

  static getStubConfig(hass) {
    const own = Object.values(hass.entities).filter((e) => e.platform === "nimly_ble");
    const found = own.find((e) => e.entity_id.startsWith("lock.")) ?? own.find((e) => e.translation_key === "users");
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

    this._existing = el("input", { type: "checkbox", onchange: () => this._updateForm() });
    this._existingField = el("label", { className: "check" }, this._existing, "It is already on the lock, just add it to a person");
    this._who = el("select", { required: true });
    this._type = el("select", { onchange: () => this._updateForm() });
    for (const [value, type] of Object.entries(TYPES)) this._type.append(el("option", { value, textContent: type.label }));
    this._pin = el("input", { type: "password", inputMode: "numeric", autocomplete: "new-password", maxLength: 8 });
    this._slot = el("input", { type: "number", inputMode: "numeric" });
    this._whoField = el("label", {}, "Belongs to", this._who);
    this._whoHint = el(
      "div",
      { className: "sub" },
      "Not in the list? ",
      el("a", { href: "/config/person", textContent: "Add a person in Home Assistant" }),
      " first. They do not need a login.",
    );
    this._pinField = el("label", {}, "PIN, 4 to 8 digits", this._pin);
    this._existingHint = el("div", {
      className: "sub",
      textContent: "This only adds it to the person in Home Assistant. Nothing changes on the lock.",
    });
    this._slotField = el("label", {}, "ID on the lock", this._slot);
    this._slotHint = el("div", {
      className: "sub",
      textContent: "The lock cannot list its PINs. If this ID already has a PIN on the lock, it is replaced.",
    });
    this._submit = el("button", { type: "submit", className: "primary", textContent: "Save to lock" });
    this._form = el(
      "form",
      { hidden: true },
      this._existingField,
      this._existingHint,
      el("label", {}, "Type", this._type),
      this._whoField,
      this._whoHint,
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
    this._addButton = el("button", { textContent: "Add", onclick: () => this._toggleForm(true) });
    this._assignLast = el("button", { hidden: true, onclick: () => this._toggleForm(true, this._last()) });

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
          this._assignLast,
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

  _own(match) {
    const deviceId = this._deviceId();
    const entry = Object.values(this._hass.entities).find(
      (e) => e.platform === "nimly_ble" && e.device_id === deviceId && match(e, this._hass.states[e.entity_id]),
    );
    return entry && this._hass.states[entry.entity_id];
  }

  _info() {
    return this._sibling("users")?.attributes ?? {};
  }

  _userList() {
    return this._info().users ?? [];
  }

  // The linked Zigbee2MQTT lock is live and quicker, so it goes first.
  _lockState() {
    return this._hass.states[this._info().zigbee_lock] ?? this._own((e) => e.entity_id.startsWith("lock."));
  }

  _last() {
    const last = this._sibling("last_unlocked_by");
    return last && !UNKNOWN.includes(last.state) ? { name: last.state, ...last.attributes } : null;
  }

  _update() {
    const info = this._info();
    const lock = this._lockState();
    const live = Boolean(this._hass.states[info.zigbee_lock]);
    const device = this._hass.devices?.[this._deviceId()];
    this._title.textContent = this._config.title || device?.name_by_user || device?.name || this._config.entity;

    const text = { locked: "Locked", unlocked: "Unlocked" }[lock?.state] ?? "Status unknown";
    const parts = [live || UNKNOWN.includes(lock?.state) ? text : `${text} (last known)`];
    const battery = this._own((e, state) => state?.attributes.device_class === "battery")?.state;
    if (!UNKNOWN.includes(battery)) parts.push(`Battery ${battery}%`);
    const last = this._last();
    if (last) {
      const method = last.assigned && TYPES[last.method] ? ` (${TYPES[last.method].label.toLowerCase()})` : "";
      parts.push(`Last unlocked by ${last.method ? last.name + method : "someone not identified"}`);
    }
    this._status.textContent = this._deviceId() ? parts.join(" · ") : "Lock not found";
    this._lockIcon.setAttribute("icon", lock?.state === "unlocked" ? "mdi:lock-open-variant" : "mdi:lock");
    this._lockButton.hidden = this._unlockButton.hidden = !lock;

    const assignable = last?.method && !this._userList().some((u) => u.name && u.type === last.method && u.slot === last.slot);
    this._assignLast.hidden = !assignable || !this._hass.user?.is_admin || !this._form.hidden;
    if (assignable) this._assignLast.textContent = `Who is ${TYPES[last.method].label} ${last.slot}?`;

    this._renderUsers();
    this._updateBusy();
  }

  // Only what sits in the Bluetooth ranges can be deleted from the lock itself.
  _onLock(user) {
    const [first, final] = TYPES[user.type].slots;
    return Boolean(this._info().has_key) && user.slot >= first && user.slot <= final;
  }

  _renderUsers() {
    const users = this._userList();
    const admin = this._hass.user?.is_admin;
    const key = JSON.stringify([users, this._confirming, this._busy, admin, this._form.hidden, this._info().has_key]);
    if (key === this._usersKey) return;
    this._usersKey = key;
    this._addButton.hidden = !admin || !this._form.hidden;
    if (!users.length) {
      this._users.replaceChildren(el("div", { className: "sub", textContent: "Nobody is connected to this lock yet." }));
      return;
    }
    const owners = Map.groupBy(users, (user) => user.person ?? `name:${user.name}`);
    this._users.replaceChildren(
      ...[...owners.values()].flatMap((owned) => [
        el("div", { className: "owner", textContent: owned[0].name || "Already on the lock, not added to a person" }),
        ...owned.map((user) => this._userRow(user, admin)),
      ]),
    );
  }

  _userRow(user, admin) {
    const type = TYPES[user.type];
    const label = `${type.label} ${user.slot}`;
    const row = el("div", { className: "row" }, icon(type.icon), el("div", { className: "grow", textContent: label }));
    if (!admin) return row;
    const confirming = this._confirming === `${user.type}:${user.slot}`;
    const action = this._onLock(user) ? "Delete" : "Disconnect";
    if (!confirming) {
      const change = el("button", { textContent: user.name ? "Change" : "Add to person", disabled: this._busy, onclick: () => this._toggleForm(true, user) });
      change.setAttribute("aria-label", `Change who ${label} belongs to`);
      row.append(change);
    }
    const remove = el("button", {
      textContent: confirming ? "Confirm" : action,
      className: confirming ? "danger" : "",
      disabled: this._busy,
      onclick: () => this._remove(user),
    });
    remove.setAttribute("aria-label", `${confirming ? "Confirm: " : ""}${action} ${label}, ${user.name || "no person"}`);
    row.append(remove);
    if (confirming) row.append(el("button", { textContent: "Keep", onclick: () => this._confirm(null) }));
    return row;
  }

  _confirm(slot) {
    this._confirming = slot;
    this._renderUsers();
  }

  _toggleForm(open, existing = null) {
    this._form.hidden = !open;
    this._pin.value = "";
    if (open) {
      const people = Object.values(this._hass.states).filter((s) => s.entity_id.startsWith("person."));
      this._who.replaceChildren(
        el("option", { value: "", textContent: "Choose a person", disabled: true, selected: true }),
        ...people.map((s) => el("option", { value: s.entity_id, textContent: s.attributes.friendly_name ?? s.entity_id })),
      );
      const hasKey = Boolean(this._info().has_key);
      this._existing.checked = Boolean(existing) || !hasKey;
      this._existing.disabled = !hasKey;
      if (existing) this._type.value = existing.method ?? existing.type;
      this._who.value = existing?.person ?? "";
      this._say(hasKey ? "" : "Home Assistant has no Bluetooth key for this lock, so it can only connect people to IDs already on it.");
      this._updateForm();
      if (existing) this._slot.value = existing.slot;
      this._type.focus();
    }
    this._update();
  }

  _updateForm() {
    const existing = this._existing.checked;
    const master = this._type.querySelector('[value="master"]');
    master.disabled = existing;
    if (existing && this._type.value === "master") this._type.value = "pin";
    const type = this._type.value;
    const slots = TYPES[type].slots;
    this._whoField.hidden = !slots;
    this._whoHint.hidden = !slots;
    this._existingHint.hidden = !existing;
    // For fingerprints and tags the lock itself says which IDs are free.
    const askSlot = existing || type === "pin";
    this._slotField.hidden = !askSlot;
    this._slotHint.hidden = existing || type !== "pin";
    this._pinField.hidden = existing || Boolean(TYPES[type].service);
    this._submit.textContent = existing ? "Add to person" : "Save to lock";
    if (slots) {
      [this._slot.min, this._slot.max] = existing ? [0, 999] : slots;
      const used = new Set(this._userList().filter((u) => u.type === type).map((u) => u.slot));
      let free = slots[0];
      while (used.has(free) && free < slots[1]) free++;
      this._slot.value = existing ? "" : free;
    }
    // Hidden fields must not block submitting the form.
    this._who.disabled = !slots;
    this._slot.required = askSlot;
    this._slot.disabled = !askSlot;
    this._pin.disabled = this._pinField.hidden;
    this._pin.required = !this._pinField.hidden;
    this._pin.pattern = "[0-9]{4,8}";
  }

  _updateBusy() {
    for (const button of [this._lockButton, this._unlockButton, this._submit, this._addButton, this._assignLast]) button.disabled = this._busy;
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
    return this._task("Contacting the lock…", service === "lock" ? "Lock command sent." : "Unlock command sent.", () =>
      this._hass.callService("lock", service, {}, { entity_id: this._lockState().entity_id }, false),
    );
  }

  _remove(user) {
    const key = `${user.type}:${user.slot}`;
    if (this._confirming !== key) return this._confirm(key);
    this._confirming = null;
    const label = `${TYPES[user.type].label} ${user.slot}`;
    if (!this._onLock(user)) {
      return this._task("Saving…", `${label} is no longer in the list. It still works on the lock.`, () =>
        this._service("unassign", { type: user.type, slot: user.slot }),
      );
    }
    return this._task("Deleting from the lock…", `${label} deleted from the lock.`, () =>
      this._service("clear_slot", { slot: user.slot }),
    );
  }

  async _add() {
    const type = this._type.value;
    const existing = this._existing.checked;
    const { service, wait, label } = TYPES[type];
    const person = this._who.value;
    const name = this._who.selectedOptions[0]?.textContent;
    const slot = Number(this._slot.value);
    const pin = this._pin.value;
    let progress = "Saving to the lock…";
    if (existing) progress = "Saving…";
    else if (wait) progress = `Connecting, this can take a few seconds. When the lock responds: ${wait}`;
    const ok = await this._task(
      progress,
      type === "master" ? "Master PIN changed." : existing ? `${label} ${slot} added to ${name}.` : `${label} saved for ${name}.`,
      () => {
        if (existing) return this._service("assign", { type, slot, person });
        if (service) return this._service(service, { person });
        const message = { type: "nimly_ble/set_pin", device_id: this._deviceId(), pin };
        return this._hass.callWS(type === "master" ? { ...message, master: true } : { ...message, person, slot });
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
