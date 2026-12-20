"""Shared browser-shell assets for the explorer and platform map."""

from __future__ import annotations

COMMON_HTML = """
<noscript><p class="banner">JavaScript is required for this interactive operations shell. The API, chain bridge and evidence remain available without JavaScript.</p></noscript>
"""

ACCESS_HTML = """
<section class="access-panel" id="access-panel" aria-labelledby="access-heading">
  <h2 id="access-heading">Audit access</h2>
  <p class="muted">The explorer and platform map read cross-participant records. Use a local bearer token with <strong>audit.read</strong> or <strong>reconciliation.run</strong>.</p>
  <form id="access-form">
    <div class="field">
      <label for="token-input">Local API bearer token</label>
      <div class="control-row">
        <input id="token-input" type="password" autocomplete="off" spellcheck="false" placeholder="Paste an audit token">
        <button class="btn" type="submit">Open view</button>
      </div>
    </div>
  </form>
  <p class="hint">Create a token with <code>.venv/bin/python -m agora.cli token issue ACT-AUDITOR</code>. The token stays in this browser tab and is never embedded in page source.</p>
  <p class="error-line" id="access-error" role="alert" hidden></p>
  <button class="btn ghost small" id="access-cancel" type="button" hidden>Cancel token change</button>
</section>
"""

TOKEN_BUTTONS_HTML = """
<button class="btn ghost small" id="change-token" type="button">Change token</button>
<button class="btn ghost small" id="forget-token" type="button">Forget token</button>
"""

COMMON_JS = r"""
const TOKEN_KEY = "agora_token";
const accessPanel = document.getElementById("access-panel");
const accessForm = document.getElementById("access-form");
const accessError = document.getElementById("access-error");
const accessCancel = document.getElementById("access-cancel");
const tokenInput = document.getElementById("token-input");
const workspace = document.getElementById("workspace");
const statusRegion = document.getElementById("status-region");
const errorRegion = document.getElementById("error-region");
let currentToken = sessionStorage.getItem(TOKEN_KEY) || "";
let onReadyCallback = null;
let onForgetCallback = null;

function clearElement(node) {
  if (node) node.replaceChildren();
}

function h(tag, attrs = {}, text = "") {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key === "dataset") Object.assign(node.dataset, value);
    else if (key === "onclick") node.addEventListener("click", value);
    else if (value === true) node.setAttribute(key, "");
    else node.setAttribute(key, String(value));
  }
  if (text !== "" && text !== null && text !== undefined) node.textContent = text;
  return node;
}

function svgEl(tag, attrs = {}, text = "") {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    node.setAttribute(key, String(value));
  }
  if (text !== "" && text !== null && text !== undefined) node.textContent = text;
  return node;
}

function add(parent, ...children) {
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    parent.append(child);
  }
  return parent;
}

function textValue(value) {
  return value === null || value === undefined || value === "" ? "None" : String(value);
}

function utc(value) {
  if (!value) return "None";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toISOString().replace("T", " ").replace(/\.\d+Z$/, "Z").replace(/Z$/, " UTC");
}

function shortValue(value, head = 10, tail = 6) {
  const stringValue = String(value ?? "");
  if (stringValue.length <= head + tail + 3) return stringValue;
  return stringValue.slice(0, head) + "..." + stringValue.slice(-tail);
}

function amountText(amount) {
  if (!amount) return "None";
  if (typeof amount === "string") return amount;
  if (amount.formatted) return amount.formatted;
  return amount.currency + " " + Number(amount.minor) / 100;
}

function toneFor(value) {
  const upper = String(value || "").toUpperCase();
  if (["SETTLED", "FINAL", "COMPLETED", "APPROVED", "CONFIRMED", "VALID", "OK", "MATCHED"].includes(upper)) return "ok";
  if (["BOOKED", "PENDING", "AWAITING_QUOTE", "RESERVED", "PROCESSING", "QUOTE_ACCEPTED", "EVIDENCE_ATTESTED", "INCOMPLETE"].includes(upper)) return "warn";
  if (["REJECTED", "FAILED", "CANCELLED", "DENIED", "REVOKED", "EXPIRED", "INVALID", "UNAVAILABLE", "MISMATCH"].includes(upper)) return "bad";
  return "sim";
}

function pill(text, tone = "") {
  return h("span", { class: "pill" + (tone ? " " + tone : "") }, text || "UNKNOWN");
}

function statusBadge(value) {
  return pill(String(value || "UNKNOWN"), toneFor(value));
}

function setStatus(message, tone = "") {
  if (!statusRegion) return;
  statusRegion.textContent = message || "";
  if (tone) statusRegion.dataset.tone = tone;
  else delete statusRegion.dataset.tone;
}

function setError(message) {
  if (!errorRegion) return;
  if (!message) {
    errorRegion.textContent = "";
    errorRegion.hidden = true;
    return;
  }
  errorRegion.textContent = message;
  errorRegion.hidden = false;
}

function clearToken() {
  currentToken = "";
  sessionStorage.removeItem(TOKEN_KEY);
}

function saveToken(value) {
  currentToken = value;
  sessionStorage.setItem(TOKEN_KEY, value);
}

function showAccess(message = "") {
  accessPanel.hidden = false;
  workspace.hidden = true;
  accessCancel.hidden = !currentToken;
  if (message) {
    accessError.textContent = message;
    accessError.hidden = false;
  } else {
    accessError.textContent = "";
    accessError.hidden = true;
  }
  tokenInput.focus();
}

function hideAccess() {
  accessPanel.hidden = true;
  workspace.hidden = false;
  accessError.hidden = true;
  accessError.textContent = "";
}

async function apiCall(path) {
  const response = await fetch(path, {
    headers: {
      "Accept": "application/json",
      "Authorization": "Bearer " + currentToken,
    },
  });
  let payload = null;
  try {
    payload = await response.json();
  } catch (_error) {
    payload = null;
  }
  if (!response.ok) {
    let message = "Request failed with status " + response.status;
    if (payload && payload.error && payload.error.message) message = payload.error.message;
    else if (payload && payload.detail) message = String(payload.detail);
    const error = new Error(message);
    error.status = response.status;
    throw error;
  }
  if (payload === null) {
    const error = new Error("The server returned an empty response");
    error.status = response.status;
    throw error;
  }
  return payload;
}

function chainLink(baseUrl, kind, value, label = null) {
  const text = label || textValue(value);
  if (!value) return h("span", { class: "muted" }, "None");
  if (!baseUrl) return h("span", { class: "mono hash" }, text);
  return h(
    "a",
    {
      class: "mono hash",
      href: baseUrl + "/" + kind + "/" + encodeURIComponent(value),
      target: "_blank",
      rel: "noreferrer",
      title: "Open in the configured chain explorer",
    },
    text,
  );
}

function kvList(items) {
  const dl = h("dl", { class: "kv" });
  for (const [label, value] of items) {
    dl.append(h("dt", {}, label));
    const dd = h("dd");
    if (value instanceof Node) dd.append(value);
    else dd.textContent = textValue(value);
    dl.append(dd);
  }
  return dl;
}

function tableBlock(caption, columns, rows) {
  const wrap = h("div", { class: "table-wrap" });
  const table = h("table");
  if (caption) table.append(h("caption", {}, caption));
  const thead = h("thead");
  const headRow = h("tr");
  for (const column of columns) {
    headRow.append(h("th", { scope: "col" }, column));
  }
  thead.append(headRow);
  table.append(thead);
  const tbody = h("tbody");
  for (const row of rows) {
    const rowNode = h("tr");
    for (const cell of row) {
      const td = h("td");
      if (cell instanceof Node) td.append(cell);
      else td.textContent = textValue(cell);
      rowNode.append(td);
    }
    tbody.append(rowNode);
  }
  table.append(tbody);
  wrap.append(table);
  return wrap;
}

function jsonPre(value) {
  return h("pre", {}, JSON.stringify(value, null, 2));
}

function rawDetails(label, value) {
  const details = h("details");
  details.append(h("summary", {}, label), jsonPre(value));
  return details;
}

function emptyBlock(message) {
  return h("div", { class: "empty" }, message);
}

function initAuth(onReady, onForget) {
  onReadyCallback = onReady;
  onForgetCallback = onForget;
  accessForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const value = tokenInput.value.trim();
    if (!value) {
      accessError.textContent = "Enter the local audit token first.";
      accessError.hidden = false;
      tokenInput.focus();
      return;
    }
    saveToken(value);
    tokenInput.value = "";
    hideAccess();
    if (onReadyCallback) onReadyCallback();
  });
  accessCancel.addEventListener("click", () => {
    if (!currentToken) return;
    hideAccess();
  });
  const changeButton = document.getElementById("change-token");
  if (changeButton) {
    changeButton.addEventListener("click", () => {
      tokenInput.value = "";
      accessCancel.hidden = false;
      showAccess("");
    });
  }
  const forgetButton = document.getElementById("forget-token");
  if (forgetButton) {
    forgetButton.addEventListener("click", () => {
      clearToken();
      if (onForgetCallback) onForgetCallback();
      showAccess("");
    });
  }
  if (currentToken) {
    hideAccess();
    if (onReadyCallback) onReadyCallback();
  } else {
    showAccess("");
  }
}

function authFailure(error) {
  if (error && (error.status === 401 || error.status === 403)) {
    clearToken();
    showAccess(error.message || "This view needs an audit.read or reconciliation.run token.");
    return true;
  }
  return false;
}
"""
