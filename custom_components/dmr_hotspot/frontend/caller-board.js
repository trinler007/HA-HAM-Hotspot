/* SPDX-License-Identifier: GPL-3.0-only */

const TAG = "ham-radio-caller-board";
const LABELS = {
  de: {
    active: "Aktiv", last: "Letzter Ruf", ready: "Bereit", offline: "Offline",
    unconfigured: "Entitäten prüfen", unavailable: "Keine Verbindung",
    noCall: "Noch kein Ruf", noPage: "Noch keine Aussendung", page: "Aussendung",
    target: "Ziel", source: "Quelle", duration: "Dauer", loss: "Paketverlust",
    heard: "Gehört", lastPage: "Letzte Aktivität", net: "Netz", rf: "Funk",
  },
  en: {
    active: "Active", last: "Last call", ready: "Ready", offline: "Offline",
    unconfigured: "Check entities", unavailable: "Connection unavailable",
    noCall: "No calls yet", noPage: "No page yet", page: "Transmission",
    target: "Target", source: "Source", duration: "Duration", loss: "Packet loss",
    heard: "Heard", lastPage: "Last activity", net: "Network", rf: "RF",
  },
};
const SUFFIXES = {
  status: "status",
  ts1_current: "ts1_current_caller",
  ts1_last: "ts1_last_caller",
  ts2_current: "ts2_current_caller",
  ts2_last: "ts2_last_caller",
  pocsag: "pocsag_last_heard",
};

const STYLE = // css
`:host {
  display: block;
  color-scheme: dark;
  --board-ink: #f7efe0;
  --board-muted: #b6aea2;
  --board-line: #3a3832;
  --board-amber: #ffba68;
  --board-mono: "IBM Plex Mono", "Cascadia Mono", Consolas, monospace;
}
ha-card {
  display: block;
  background: #171815;
  color: var(--board-ink);
  overflow: hidden;
  border: 1px solid #47433a;
  border-radius: 12px;
}
.board { container-type: inline-size; padding: 18px; }
.board-header, .slot header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}
.board-header { margin-bottom: 14px; }
h2, h3, p, dl, dd { margin: 0; }
h2 { font-size: 19px; line-height: 1.25; overflow-wrap: anywhere; }
.connection, .phase {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--board-muted);
  font-size: 12px;
}
.connection i, .phase i {
  border-radius: 50%;
  width: 7px;
  height: 7px;
  flex: 0 0 7px;
  background: currentColor;
}
.connection i { color: #a4d5a5; }
.connection.inactive i { color: #fb9d8b; }
.slots { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.slot {
  container-type: inline-size;
  background: #20211d;
  border: 1px solid var(--board-line);
  border-top: 3px solid #7d6d57;
  border-radius: 9px;
  padding: clamp(12px, 2.4cqi, 24px);
}
.slot.live { background: #302619; border-color: #9c6838; border-top-color: var(--board-amber); }
.slot.live .phase { color: #21180d; background: var(--board-amber); border-radius: 4px; padding: 4px 8px; font-weight: 700; }
.slot h3, .pager h3 { font: 600 14px/1.2 var(--board-mono); color: var(--board-muted); }
.slot h3 span { color: var(--board-amber); }
.identity { margin: 15px 0 14px; min-height: 74px; }
.callsign {
  color: var(--board-amber);
  font: 750 clamp(32px, 12cqi, 102px)/1 var(--board-mono);
  letter-spacing: -.055em;
  overflow-wrap: anywhere;
}
.live .callsign { color: #ffd29a; }
.operator { color: var(--board-ink); margin-top: 7px; overflow-wrap: anywhere; }
dl { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 9px 14px; }
.slot dl:not(:empty) { border-top: 1px solid #544739; padding-top: 12px; }
dt { color: var(--board-muted); font-size: 12px; }
dd { font: 550 14px/1.35 var(--board-mono); margin-top: 3px; overflow-wrap: anywhere; }
footer { color: var(--board-muted); margin-top: 12px; font-size: 12px; }
footer b { color: var(--board-ink); font-family: var(--board-mono); margin-inline-start: 4px; overflow-wrap: anywhere; }
.pager {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  margin-top: 12px;
  gap: 10px 24px;
  border: 1px solid var(--board-line);
  border-inline-start: 3px solid #b98e64;
  border-radius: 9px;
  background: #20211d;
  padding: 12px 16px;
}
.pager h3 { color: var(--board-amber); }
.pager-label { color: var(--board-muted); font-size: 12px; }
.pager p { font: 650 17px/1.3 var(--board-mono); overflow-wrap: anywhere; }
.pager dl { display: flex; flex-wrap: wrap; }
.empty { color: var(--board-muted); font: inherit; letter-spacing: normal; }
p.notice { padding: 14px 0; color: var(--board-muted); overflow-wrap: anywhere; }
@container (max-width: 580px) {
  .slots, .pager { grid-template-columns: minmax(0, 1fr); }
}`;

const escapeHTML = (value) => String(value).replace(/[&<>"']/g, (char) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]);

function valueOf(value) {
  if (typeof value !== "string" && typeof value !== "number") return "";
  const text = String(value).trim();
  return /^(unknown|unavailable|[-—]+)$/i.test(text) ? "" : text;
}

function readCall(entity) {
  const callsign = valueOf(entity?.state);
  return callsign ? { ...(entity.attributes ?? {}), callsign } : null;
}

function callTime(timestamp) {
  const value = valueOf(timestamp);
  if (!value) return null;
  let iso = value.replace(" ", "T");
  // WPSD's time_utc is often a timezone-less UTC timestamp.
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?$/.test(iso)) iso += "Z";
  const milliseconds = Date.parse(iso);
  return Number.isFinite(milliseconds) ? milliseconds : null;
}

function datum(label, value, elapsed = null) {
  const text = valueOf(value);
  if (!text && elapsed === null) return "";
  const start = elapsed === null ? "" : ' data-start="' + elapsed + '"';
  return "<div><dt>" + escapeHTML(label) + "</dt><dd" + start + ">"
    + escapeHTML(text) + "</dd></div>";
}

function timeslot(number, current, last, words, formatTime) {
  const call = current ?? last;
  const phase = current ? "live" : call ? "last" : "idle";
  const phaseText = current ? words.active : call ? words.last : words.ready;
  const started = callTime(call?.timestamp);
  const duration = valueOf(call?.duration);
  const seconds = /^\d+(?:[.,]\d+)?$/.test(duration) ? duration + " s" : duration;
  const source = sourceLabel(call?.source, words);
  const identity = [valueOf(call?.name), valueOf(call?.country)].filter(Boolean);
  return '<section class="slot ' + phase + '" aria-labelledby="slot-' + number + '">'
    + '<header><h3 id="slot-' + number + '">DMR <span>TS' + number + '</span></h3>'
    + '<span class="phase"><i aria-hidden="true"></i>' + phaseText + '</span></header>'
    + '<div class="identity"><p class="callsign' + (call ? "" : " empty") + '">'
    + escapeHTML(call?.callsign ?? words.noCall) + "</p>"
    + (identity.length ? '<p class="operator">' + identity.map(escapeHTML).join(" · ") + "</p>" : "")
    + "</div><dl>"
    + datum(words.target, call?.talkgroup)
    + datum(words.source, source)
    + (current && started !== null ? datum(words.duration, "", started) : datum(words.duration, seconds))
    + datum(words.loss, call?.loss)
    + datum("BER", valueOf(call?.ber) ? valueOf(call.ber).replace(/%$/, "") + " %" : "")
    + (!current ? datum(words.heard, formatTime(started)) : "")
    + "</dl>"
    + (current && last ? '<footer>' + words.last + ' <b>' + escapeHTML(last.callsign) + '</b></footer>' : "")
    + "</section>";
}

function sourceLabel(source, words) {
  const value = valueOf(source);
  if (/^(net|network)$/i.test(value)) return words.net;
  if (/^rf$/i.test(value)) return words.rf;
  return value;
}

function pageActivity(call, words, formatTime) {
  // Many WPSD versions put "DAPNET" in the callsign for every page, including local ones.
  const label = call?.callsign && !/^dapnet$/i.test(call.callsign) ? call.callsign : words.page;
  return '<section class="pager" aria-labelledby="pager-heading">'
    + '<div><h3 id="pager-heading">POCSAG</h3><span class="pager-label">' + words.lastPage
    + '</span></div><p' + (call ? "" : ' class="empty"') + '>'
    + escapeHTML(call ? label : words.noPage) + '</p><dl>'
    + datum(words.target, call?.talkgroup)
    + datum(words.heard, formatTime(callTime(call?.timestamp)))
    + "</dl></section>";
}

class HamRadioCallerBoard extends HTMLElement {
  static getStubConfig() {
    return { entity_prefix: "sensor.dmr_hotspot" };
  }

  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    const style = document.createElement("style");
    style.textContent = STYLE;
    this.content = document.createElement("div");
    this.shadowRoot.append(style, this.content);
    this.updateElapsed = this.updateElapsed.bind(this);
  }

  setConfig(config) {
    const prefix = config.entity_prefix ?? "sensor.dmr_hotspot";
    this.entities = Object.fromEntries(Object.entries(SUFFIXES).map(([field, suffix]) =>
      [field, config.entities?.[field] ?? prefix + "_" + suffix]));
    this.title = config.title ?? "Live Caller Board";
    this.render();
  }

  set hass(hass) {
    const previous = this.homeAssistant;
    this.homeAssistant = hass;
    if (!previous || previous.language !== hass.language || previous.locale !== hass.locale
        || previous.config?.time_zone !== hass.config?.time_zone
        || Object.values(this.entities ?? {}).some((id) => previous.states[id] !== hass.states[id])) {
      this.render();
    }
  }

  connectedCallback() {
    this.render();
  }

  disconnectedCallback() {
    this.stopTimer();
  }

  getCardSize() {
    return 7;
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6, rows: "auto" };
  }

  render() {
    this.stopTimer();
    if (!this.homeAssistant || !this.entities) return;
    const { states, language, locale, config } = this.homeAssistant;
    const words = language?.startsWith("de") ? LABELS.de : LABELS.en;
    const timeFormat = new Intl.DateTimeFormat(language || undefined, {
      hour: "2-digit", minute: "2-digit", second: "2-digit",
      timeZone: locale?.time_zone === "server" ? config?.time_zone : undefined,
    });
    const formatTime = (time) => time === null ? "" : timeFormat.format(time);
    const entities = Object.fromEntries(Object.entries(this.entities).map(([key, id]) => [key, states[id]]));
    const missing = !Object.values(entities).some(Boolean);
    const offline = entities.status?.state === "unavailable"
      || /^disconnected$/i.test(entities.status?.state ?? "")
      || (!entities.status && Object.values(entities).some(Boolean)
          && Object.values(entities).every((entity) => !entity || entity.state === "unavailable"));
    const status = missing ? words.unconfigured : offline ? words.offline : words.ready;

    let board;
    if (missing || offline) {
      board = '<p class="notice">' + escapeHTML(offline ? words.unavailable : Object.values(this.entities)[0]) + "</p>";
    } else {
      board = '<div class="slots">'
        + timeslot(1, readCall(entities.ts1_current), readCall(entities.ts1_last), words, formatTime)
        + timeslot(2, readCall(entities.ts2_current), readCall(entities.ts2_last), words, formatTime)
        + '</div>' + pageActivity(readCall(entities.pocsag), words, formatTime);
    }
    this.content.innerHTML = '<ha-card><div class="board"><header class="board-header"><h2>'
      + escapeHTML(this.title) + '</h2><span class="connection' + (missing || offline ? " inactive" : "")
      + '"><i aria-hidden="true"></i>' + status + '</span></header>' + board + '</div></ha-card>';
    this.elapsed = this.content.querySelectorAll("[data-start]");
    if (this.elapsed.length && this.isConnected) {
      this.updateElapsed();
      this.timer = window.setInterval(this.updateElapsed, 1000);
    }
  }

  stopTimer() {
    if (this.timer !== undefined) {
      window.clearInterval(this.timer);
      this.timer = undefined;
    }
  }

  updateElapsed() {
    const now = Date.now();
    for (const element of this.elapsed) {
      const seconds = Math.max(0, Math.floor((now - Number(element.dataset.start)) / 1000));
      element.textContent = seconds + " s";
    }
  }
}

if (!customElements.get(TAG)) {
  customElements.define(TAG, HamRadioCallerBoard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: TAG,
    name: "HAM-Radio Live Caller Board",
    description: "Current and last DMR callers on TS1 and TS2, plus POCSAG activity.",
  });
}

