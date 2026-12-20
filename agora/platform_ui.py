"""Live logical platform map page."""

from __future__ import annotations

from agora.ui_shared import ACCESS_HTML, COMMON_HTML, COMMON_JS, TOKEN_BUTTONS_HTML
from agora.webui import render_page

PLATFORM_CSS = """
.kpi-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:10px; margin:0 0 18px; }
.kpi { background:var(--card); border:1px solid var(--line); border-radius:6px; padding:14px; min-width:0; }
.kpi-label { color:var(--muted); font-size:11px; text-transform:uppercase; letter-spacing:.045em; font-weight:750; }
.kpi-value { margin-top:4px; font-size:23px; font-weight:750; letter-spacing:-.02em; font-variant-numeric:tabular-nums; overflow-wrap:anywhere; }
.kpi-value .pill { font-size:11px; }
.kpi-note { margin-top:4px; color:var(--muted); font-size:11.5px; overflow-wrap:anywhere; }
.flow { display:flex; flex-wrap:wrap; align-items:stretch; margin:8px 0 14px; }
.flow-node { flex:1 1 190px; min-width:190px; background:var(--card); border:1px solid var(--line); border-radius:6px; padding:12px 14px; }
.flow-kicker { color:var(--muted); text-transform:uppercase; letter-spacing:.045em; font-size:10.5px; font-weight:750; }
.flow-title-row { display:flex; flex-wrap:wrap; gap:7px; align-items:center; justify-content:space-between; margin:3px 0 8px; }
.flow-title-row h3 { margin:0; font-size:14px; }
.flow-node p { margin:4px 0 0; }
.flow-arrow { display:flex; align-items:center; justify-content:center; width:28px; color:var(--muted); font-size:19px; flex:0 0 28px; }
.node-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(240px,1fr)); gap:10px; margin:8px 0 14px; }
.node-card { background:var(--card); border:1px solid var(--line); border-radius:6px; padding:12px 14px; min-width:0; }
.node-head { display:flex; flex-wrap:wrap; gap:8px; justify-content:space-between; align-items:center; }
.node-metric { font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; font-size:12px; margin-top:4px; }
.node-card p { margin:6px 0 0; }
.graph-wrap { overflow-x:auto; border:1px solid var(--line); border-radius:6px; background:var(--card); margin:8px 0 12px; }
.graph-wrap svg { display:block; width:100%; min-width:960px; height:auto; }
.graph .node-box { fill:var(--card); stroke:var(--line); stroke-width:1.2; }
.graph .node-title { fill:var(--ink); font-size:13px; font-weight:750; }
.graph .node-sub { fill:var(--muted); font-size:10.5px; }
.graph-node { cursor:pointer; transition:opacity .12s ease; }
.graph-node:focus { outline:none; }
.graph-node:hover .node-box, .graph-node.highlight .node-box { stroke:var(--green); stroke-width:1.8; }
.graph-node:focus-visible .node-box { stroke:var(--accent); stroke-width:2.4; }
.graph .edge { fill:none; stroke-width:1.4; opacity:.18; vector-effect:non-scaling-stroke; }
.graph .edge.highlight { opacity:.95; stroke-width:2.5; }
.graph.has-focus .graph-node:not(.highlight) { opacity:.32; }
.graph.has-focus .edge:not(.highlight) { opacity:.05; }
.graph-legend { display:flex; flex-wrap:wrap; gap:8px 16px; align-items:center; margin:6px 0 10px; font-size:12px; color:var(--muted); }
.legend-item { display:inline-flex; align-items:center; gap:5px; }
.legend-swatch { display:inline-block; width:10px; height:10px; border-radius:50%; }
.graph-detail { margin-top:12px; border:1px solid var(--line); border-radius:6px; background:var(--card); padding:14px; min-height:82px; }
.graph-detail h3 { margin:0 0 8px; }
.graph-detail p { margin:0 0 8px; }
.service-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(280px,1fr)); gap:10px; margin-top:12px; }
.service-card { background:var(--card); border:1px solid var(--line); border-radius:6px; padding:14px; min-width:0; }
.service-card h3 { margin:0 0 8px; }
.service-card .kv { font-size:12.5px; }
.section-note { color:var(--muted); font-size:12.5px; margin:0 0 10px; }
@media (max-width: 900px) { .flow-arrow { display:none; } .flow-node { flex-basis:100%; } }
"""

PLATFORM_BODY = (
    """
<div class="banner">Synthetic proof-of-concept platform view. The topology is assembled live from the control-plane store and bridge metadata. In real mode the node rows are JSON-RPC chain-ID and block-number checks, not consensus-health telemetry.</div>
"""
    + COMMON_HTML
    + ACCESS_HTML
    + """
<section id="workspace" aria-label="Platform map" hidden>
  <div class="toolbar">
    <div class="toolbar-title">
      <h2>Platform map</h2>
      <span id="last-updated" class="small" aria-live="off"></span>
    </div>
    <div class="toolbar-actions">
      <button class="btn secondary small" id="refresh-now" type="button">Refresh now</button>
      <button class="btn ghost small" id="live-toggle" type="button" aria-pressed="true">Live updates: on</button>
      """
    + TOKEN_BUTTONS_HTML
    + """
    </div>
  </div>
  <div id="status-region" class="status" role="status" aria-live="polite"></div>
  <div id="error-region" class="error-line" role="alert" hidden></div>
  <div id="kpi-region"></div>
  <section id="network-region" class="section" aria-label="Live network path">
    <div class="empty">Loading the live platform map...</div>
  </section>
  <section id="topology-region" class="section" aria-label="Issuer and holder topology">
    <div class="empty">Loading the issuer and holder topology...</div>
  </section>
  <section id="contracts-region" class="section" aria-label="Contracts, evidence and privacy">
    <div class="empty">Loading contract and evidence metadata...</div>
  </section>
</section>
<p class="footer-note">Synthetic data only. The map shows configured and observed relationships, not legal finality. Live updates poll every 20 seconds and pause while the browser tab is hidden. See <a href="/docs">the API documentation</a> for the underlying read-only endpoints.</p>
"""
)


def render_platform_page() -> str:
    return render_page(
        title="Platform map",
        subtitle="Synthetic deposit network | live logical topology, node checks and holder relationships",
        active="platform",
        body=PLATFORM_BODY,
        css=PLATFORM_CSS,
        script=COMMON_JS + PLATFORM_JS,
    )


PLATFORM_JS = r"""
const refreshButton = document.getElementById("refresh-now");
const lastUpdated = document.getElementById("last-updated");
const liveToggleButton = document.getElementById("live-toggle");
const kpiRegion = document.getElementById("kpi-region");
const networkRegion = document.getElementById("network-region");
const topologyRegion = document.getElementById("topology-region");
const contractsRegion = document.getElementById("contracts-region");
const CURRENCY_COLORS = { EUR: "#8b5e1f", USD: "#174b36", CHF: "#385a78" };
const MONO_FONT = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace";
let snapshot = null;
let liveUpdates = true;
let fetchCounter = 0;
let refreshing = false;

function countText(value) {
  return Number(value ?? 0).toLocaleString("en-US");
}

function clipText(value, maximum = 38) {
  const text = String(value ?? "");
  return text.length > maximum ? text.slice(0, maximum - 3) + "..." : text;
}

function networkTone(status) {
  if (status === "ok") return "ok";
  if (status === "degraded") return "warn";
  if (status === "unavailable") return "bad";
  return "sim";
}

function setLiveButton() {
  liveToggleButton.setAttribute("aria-pressed", liveUpdates ? "true" : "false");
  liveToggleButton.textContent = liveUpdates ? "Live updates: on" : "Live updates: off";
}

function renderEmptyTopology(message) {
  kpiRegion.replaceChildren();
  networkRegion.replaceChildren(h("div", { class: "empty" }, message));
  topologyRegion.replaceChildren(h("div", { class: "empty" }, message));
  contractsRegion.replaceChildren(h("div", { class: "empty" }, message));
}

function resetPlatform() {
  fetchCounter += 1;
  snapshot = null;
  refreshing = false;
  if (refreshButton) refreshButton.disabled = false;
  if (kpiRegion) kpiRegion.replaceChildren();
  if (networkRegion) networkRegion.replaceChildren();
  if (topologyRegion) topologyRegion.replaceChildren();
  if (contractsRegion) contractsRegion.replaceChildren();
  setError("");
  setStatus("");
  if (lastUpdated) lastUpdated.textContent = "";
}

function handleFailure(error) {
  if (authFailure(error)) {
    resetPlatform();
    return;
  }
  setError(error && error.message ? error.message : "Platform map request failed");
}

async function refreshTopology(announce = true) {
  if (!currentToken || refreshing) return;
  fetchCounter += 1;
  const sequence = fetchCounter;
  refreshing = true;
  refreshButton.disabled = true;
  setError("");
  if (announce) setStatus(snapshot ? "Refreshing live platform map..." : "Loading live platform map...", "load");
  try {
    const data = await apiCall("/platform/topology");
    if (sequence !== fetchCounter) return;
    snapshot = data;
    renderTopology(data);
    if (lastUpdated) lastUpdated.textContent = "Last snapshot " + utc(data.generated_at);
    if (announce) setStatus("Snapshot refreshed. Live updates are a 20-second poll.", "ok");
  } catch (error) {
    if (sequence !== fetchCounter) return;
    if (authFailure(error)) {
      resetPlatform();
      return;
    }
    setError(error && error.message ? error.message : "Platform map request failed");
    if (announce) {
      setStatus("Refresh failed. " + (snapshot ? "Showing the last successful snapshot." : "No snapshot is available."), "bad");
    }
    if (!snapshot) {
      renderEmptyTopology("No topology snapshot could be loaded. Check the error above and the local chain bridge.");
    }
  } finally {
    if (sequence === fetchCounter) {
      refreshing = false;
      refreshButton.disabled = false;
    }
  }
}

function kpiCard(label, value, note) {
  const card = h("div", { class: "kpi" });
  card.append(h("div", { class: "kpi-label" }, label));
  const valueNode = h("div", { class: "kpi-value" });
  if (value instanceof Node) valueNode.append(value);
  else valueNode.textContent = textValue(value);
  card.append(valueNode);
  if (note) card.append(h("div", { class: "kpi-note" }, note));
  return card;
}

function renderKpis(data) {
  const participants = data.participants || [];
  const holders = participants.filter((participant) => participant.account_count > 0).length;
  const reconciliation = data.latest_reconciliation;
  const networkStatus = data.network.simulated
    ? pill("SIMULATED", "sim")
    : pill(String(data.network.status || "unknown").toUpperCase(), networkTone(data.network.status));
  const grid = h("div", { class: "kpi-grid" });
  grid.append(
    kpiCard("Payments", countText(data.payments && data.payments.total), "Synthetic records in the control plane"),
    kpiCard("Active holders", countText(holders), countText(participants.length) + " configured participants"),
    kpiCard("Legal issuers", countText((data.issuers || []).length), "Per-currency booking centres"),
    kpiCard("Token operations", countText(data.token_operations && data.token_operations.total), "Mint, burn, transfer and PvP legs"),
    kpiCard(
      "Latest reconciliation",
      reconciliation ? pill(String(reconciliation.status || "UNKNOWN").toUpperCase(), toneFor(reconciliation.status)) : "None",
      reconciliation
        ? "Run " + textValue(reconciliation.id) + " | " + countText(reconciliation.finding_count) + " findings"
        : "No reconciliation run recorded",
    ),
    kpiCard("Network", networkStatus, "Adapter " + textValue(data.network.adapter)),
  );
  kpiRegion.replaceChildren(grid);
}

function flowCard(title, kicker, statusText, tone, lines) {
  const card = h("div", { class: "flow-node" });
  card.append(h("div", { class: "flow-kicker" }, kicker));
  const titleRow = h("div", { class: "flow-title-row" });
  titleRow.append(h("h3", {}, title), pill(statusText, tone));
  card.append(titleRow);
  for (const line of lines) {
    card.append(h("p", { class: "small" }, line));
  }
  return card;
}

function buildFlow(cards) {
  const flow = h("div", { class: "flow", role: "group", "aria-label": "Live network path" });
  cards.forEach((card, index) => {
    if (index > 0) flow.append(h("span", { class: "flow-arrow", "aria-hidden": "true" }, "→"));
    flow.append(card);
  });
  return flow;
}

function nodeCard(node) {
  const card = h("div", { class: "node-card" });
  const head = h("div", { class: "node-head" });
  head.append(h("strong", {}, node.id), pill(String(node.status || "unknown").toUpperCase(), networkTone(node.status)));
  card.append(head);
  if (node.block_number !== null && node.block_number !== undefined) {
    card.append(h("div", { class: "node-metric" }, "Block " + countText(node.block_number)));
  }
  if (node.chain_id !== null && node.chain_id !== undefined) {
    card.append(h("div", { class: "node-metric" }, "Chain ID " + textValue(node.chain_id)));
  }
  if (node.latency_ms !== null && node.latency_ms !== undefined) {
    card.append(h("div", { class: "node-metric" }, "RPC latency " + textValue(node.latency_ms) + " ms"));
  }
  const roles = [];
  if (node.orchestrator) roles.push("orchestrator");
  if (node.notaries && node.notaries.length) roles.push("notary: " + node.notaries.join(", "));
  if (node.participants && node.participants.length) roles.push("participants: " + node.participants.join(", "));
  card.append(h("p", { class: "small" }, roles.length ? roles.join(" | ") : "No control-plane role mapped."));
  if (node.error) card.append(h("p", { class: "error-line" }, node.error));
  return card;
}

function renderNetwork(data) {
  networkRegion.replaceChildren();
  const head = h("div", { class: "section-head" });
  head.append(h("h2", {}, "Live network path"));
  head.append(h("span", { class: "small" }, "Environment " + textValue(data.environment) + " | adapter " + textValue(data.network.adapter)));
  networkRegion.append(head);
  if (data.network.simulated) {
    networkRegion.append(h("div", { class: "notice" }, "Simulated token adapter selected. No chain nodes, bridge health or contract addresses are presented as live evidence."));
    networkRegion.append(buildFlow([
      flowCard("Control plane", "Agora API", "SERVING", "ok", ["FastAPI + SQLite control plane", "Synthetic payment, token and evidence services"]),
      flowCard("Simulated Noto", "Token adapter", "SIMULATED", "sim", ["Single-ledger simulation", "No Besu/Paladin transaction hash is produced"]),
      flowCard("Evidence backend", "Mode " + textValue(data.evidence.mode), "LOCAL", "sim", ["Attestations mirrored locally", "No on-chain EAS claim"]),
    ]));
    networkRegion.append(h("p", { class: "section-note" }, "Run the Paladin Noto + Pente and EAS backends to populate chain nodes, contract addresses and live node checks."));
    return;
  }
  const bridge = data.network.bridge;
  const adapter = bridge && bridge.adapter ? bridge.adapter : null;
  const nodes = data.nodes || [];
  const onlineNodes = nodes.filter((node) => node.status === "ok").length;
  const chainId = nodes.length && nodes[0].chain_id !== undefined ? nodes[0].chain_id : null;
  const bridgeStatus = bridge && bridge.status ? String(bridge.status).toUpperCase() : "UNAVAILABLE";
  const paladinStatus = adapter ? "REPORTED" : "UNKNOWN";
  let chainLabel = "UNKNOWN";
  let chainTone = "warn";
  if (nodes.length) {
    if (onlineNodes === nodes.length) {
      chainLabel = "ALL NODES OK";
      chainTone = "ok";
    } else if (onlineNodes > 0) {
      chainLabel = onlineNodes + "/" + nodes.length + " NODES";
      chainTone = "warn";
    } else {
      chainLabel = "NODES UNAVAILABLE";
      chainTone = "bad";
    }
  }
  networkRegion.append(buildFlow([
    flowCard("Control plane", "SERVICE", "SERVING", "ok", ["FastAPI + SQLite control plane", "Audit roles and payment services"]),
    flowCard("Chain bridge", "ROUTER", bridgeStatus, bridge ? networkTone(bridge.status) : "bad", [
      bridge ? textValue(bridge.token_count) + " tokens | " + textValue(bridge.pvp_handles) + " PvP handles" : "No bridge health response",
      bridge ? "Pente groups " + textValue(bridge.pente_groups) + " | EAS deployed " + (bridge.eas_deployed ? "yes" : "no") : "Chain and evidence routes unavailable",
    ]),
    flowCard("Paladin network", "NOTO + PENTE", paladinStatus, adapter ? "ok" : "warn", [
      adapter ? "Paladin " + textValue(adapter.paladin) + " | Noto " + (adapter.noto ? "yes" : "no") + " | Pente " + (adapter.pente ? "yes" : "no") : "Adapter report unavailable",
      "Atomic PvP " + (data.network.atomic_pvp ? "advertised" : "not advertised") + " | Evidence EAS " + (adapter && adapter.eas ? "reported" : "not reported"),
    ]),
    flowCard("Shared Besu ledger", "SETTLEMENT", chainLabel, chainTone, [
      chainId !== null ? "Chain ID " + textValue(chainId) : "Chain ID not reported",
      nodes.length ? onlineNodes + " of " + nodes.length + " node checks responded" : "No node checks returned",
    ]),
  ]));
  if (data.network.errors && data.network.errors.length) {
    networkRegion.append(rawDetails("Adapter errors", data.network.errors));
  }
  if (nodes.length) {
    networkRegion.append(h("h3", {}, "Live node checks"));
    networkRegion.append(h("p", { class: "section-note" }, "Each node is checked through Besu JSON-RPC eth_chainId and eth_blockNumber. This is not consensus-health telemetry."));
    const grid = h("div", { class: "node-grid" });
    for (const node of nodes) grid.append(nodeCard(node));
    networkRegion.append(grid);
  } else {
    networkRegion.append(h("div", { class: "empty" }, "No node telemetry returned by the chain bridge."));
  }
  if (data.notices && data.notices.length) {
    networkRegion.append(h("p", { class: "section-note" }, data.notices.join(" ")));
  }
}

function showGraphDetail(kind, id, data, panel, base) {
  panel.replaceChildren();
  if (kind === "participant") {
    const participant = (data.participants || []).find((item) => item.id === id);
    if (!participant) return;
    panel.append(h("h3", {}, "Participant " + participant.id));
    panel.append(h("p", { class: "small" }, textValue(participant.name) + " | type " + textValue(participant.type) + " | legal entity " + textValue(participant.legal_entity_id) + " | primary centre " + textValue(participant.primary_booking_centre)));
    if (!participant.accounts.length) {
      panel.append(emptyBlock("No accounts configured for this participant."));
      return;
    }
    panel.append(tableBlock(
      "Accounts held",
      ["Account", "Currency", "Legal issuer", "Booked deposit"],
      participant.accounts.map((account) => [
        h("span", { class: "mono" }, account.account_id),
        account.currency,
        account.legal_issuer_id,
        account.booked_deposit ? account.booked_deposit.formatted : "None",
      ]),
    ));
    return;
  }
  if (kind === "issuer") {
    const issuer = (data.issuers || []).find((item) => item.id === id);
    if (!issuer) return;
    panel.append(h("h3", {}, "Legal issuer " + issuer.id));
    panel.append(kvList([
      ["Currency", issuer.currency],
      ["Booking centre", issuer.booking_centre_id],
      ["Notary identity", issuer.notary_identity],
      ["Token name", issuer.token_name],
      ["Token symbol", issuer.token_symbol],
      ["Contract address", issuer.token_address ? chainLink(base, "address", issuer.token_address) : "Not contract-deployed"],
      ["Supply", issuer.supply ? issuer.supply.formatted : "None"],
      ["Accounts", textValue(issuer.account_count)],
    ]));
    return;
  }
}

function renderTopologyGraph(data) {
  topologyRegion.replaceChildren();
  const base = data.block_explorer && data.block_explorer.base_url ? data.block_explorer.base_url : null;
  const head = h("div", { class: "section-head" });
  head.append(h("h2", {}, "Issuer and holder topology"));
  head.append(h("span", { class: "small" }, "Issuer tokens and account relationships"));
  topologyRegion.append(head);
  topologyRegion.append(h("p", { class: "section-note" }, "Edges show accounts held by a participant at that legal issuer. They are not payment events or fund flows."));
  const issuers = data.issuers || [];
  const participants = (data.participants || []).filter((participant) => participant.account_count > 0).sort((a, b) => a.id.localeCompare(b.id));
  if (!issuers.length && !participants.length) {
    topologyRegion.append(emptyBlock("No issuers or account holders are configured."));
    return;
  }
  const legend = h("div", { class: "graph-legend" });
  for (const issuer of issuers) {
    const legendItem = h("span", { class: "legend-item" });
    legendItem.append(h("span", { class: "legend-swatch", style: "background:" + (CURRENCY_COLORS[issuer.currency] || "#5a6b62") }));
    legendItem.append(document.createTextNode(issuer.currency + " accounts"));
    legend.append(legendItem);
  }
  legend.append(h("span", {}, "Hover or focus a node to isolate its edges; select a node for detail."));
  topologyRegion.append(legend);

  const width = 1080;
  const participantWidth = 250;
  const participantHeight = 64;
  const participantX = 20;
  const participantGap = 16;
  const issuerWidth = 280;
  const issuerHeight = 78;
  const issuerX = 750;
  const issuerGap = 26;
  const height = Math.max(380, 24 + participants.length * (participantHeight + participantGap) + 16);
  const issuerTotal = issuers.length * issuerHeight + Math.max(0, issuers.length - 1) * issuerGap;
  const issuerTop = Math.max(24, (height - issuerTotal) / 2);
  const graph = svgEl("svg", {
    class: "graph",
    viewBox: "0 0 " + width + " " + height,
    role: "group",
    "aria-label": "Issuer and participant account-relationship graph. The accounts table below contains the same data.",
  });
  graph.append(svgEl("title", {}, "Issuer and participant account relationships"));
  graph.append(svgEl("desc", {}, "Edges represent accounts held by participants at legal issuers. Use the accounts table below for a text representation."));
  const edgeLayer = svgEl("g");
  const nodeLayer = svgEl("g");
  const edges = [];
  const nodeElements = new Map();
  const participantPositions = new Map();
  const issuerPositions = new Map();
  const issuerIndex = new Map();
  issuers.forEach((issuer, index) => {
    const y = issuerTop + index * (issuerHeight + issuerGap);
    issuerPositions.set(issuer.id, y);
    issuerIndex.set(issuer.id, index);
  });
  participants.forEach((participant, index) => {
    const y = 24 + index * (participantHeight + participantGap);
    participantPositions.set(participant.id, y);
    for (const account of participant.accounts) {
      const issuerY = issuerPositions.get(account.legal_issuer_id);
      if (issuerY === undefined) continue;
      const indexInIssuers = issuerIndex.get(account.legal_issuer_id) || 0;
      const y1 = y + participantHeight / 2 + (indexInIssuers - (issuers.length - 1) / 2) * 5;
      const y2 = issuerY + issuerHeight / 2;
      const x1 = participantX + participantWidth;
      const x2 = issuerX;
      const path = svgEl("path", {
        class: "edge",
        d: "M " + x1 + " " + y1 + " C " + (x1 + 160) + " " + y1 + ", " + (x2 - 160) + " " + y2 + ", " + x2 + " " + y2,
        stroke: CURRENCY_COLORS[account.currency] || "#5a6b62",
        "data-participant": participant.id,
        "data-issuer": account.legal_issuer_id,
      });
      edgeLayer.append(path);
      edges.push(path);
    }
  });
  for (const participant of participants) {
    const y = participantPositions.get(participant.id);
    const group = svgEl("g", {
      class: "graph-node",
      tabindex: "0",
      role: "button",
      "aria-label": "Participant " + participant.id + ", " + participant.account_count + " accounts. Select for account detail.",
      "data-kind": "participant",
      "data-id": participant.id,
    });
    group.setAttribute("transform", "translate(" + participantX + "," + y + ")");
    const titleNode = svgEl("title", {}, participant.id + " | " + textValue(participant.name));
    group.append(
      titleNode,
      svgEl("rect", { class: "node-box", width: participantWidth, height: participantHeight, rx: 6 }),
      svgEl("rect", { x: 14, y: 0, width: 40, height: 3, rx: 1.5, fill: "#174b36" }),
      svgEl("text", { x: 14, y: 23, class: "node-title" }, clipText(participant.id, 30)),
      svgEl("text", { x: 14, y: 41, class: "node-sub" }, clipText(participant.name, 38)),
      svgEl("text", { x: 14, y: 56, class: "node-sub" }, participant.account_count + " accounts | " + clipText(participant.primary_booking_centre || "no primary centre", 26)),
    );
    nodeLayer.append(group);
    nodeElements.set("participant:" + participant.id, group);
  }
  for (const issuer of issuers) {
    const y = issuerPositions.get(issuer.id);
    const color = CURRENCY_COLORS[issuer.currency] || "#5a6b62";
    const group = svgEl("g", {
      class: "graph-node",
      tabindex: "0",
      role: "button",
      "aria-label": "Legal issuer " + issuer.id + ", " + issuer.currency + " deposit, " + issuer.account_count + " accounts. Select for token detail.",
      "data-kind": "issuer",
      "data-id": issuer.id,
    });
    group.setAttribute("transform", "translate(" + issuerX + "," + y + ")");
    group.append(
      svgEl("title", {}, issuer.id + " | " + textValue(issuer.currency) + " deposit"),
      svgEl("rect", { class: "node-box", width: issuerWidth, height: issuerHeight, rx: 6 }),
      svgEl("rect", { x: 0, y: 12, width: 4, height: issuerHeight - 24, rx: 2, fill: color }),
      svgEl("text", { x: 16, y: 23, class: "node-title" }, clipText(issuer.id, 30)),
      svgEl("text", { x: 16, y: 41, class: "node-sub" }, issuer.currency + " deposit | " + clipText(issuer.booking_centre_id, 20)),
      svgEl("text", { x: 16, y: 56, class: "node-sub" }, "Token " + clipText(issuer.token_symbol || "not reported", 14) + " | Supply " + clipText(issuer.supply ? issuer.supply.formatted : "not reported", 25)),
      svgEl("text", { x: 16, y: 70, class: "node-sub" }, issuer.token_address ? clipText(issuer.token_address, 40) : "Simulated | no contract address"),
    );
    nodeLayer.append(group);
    nodeElements.set("issuer:" + issuer.id, group);
  }
  graph.append(edgeLayer, nodeLayer);

  const clearHighlight = () => {
    graph.classList.remove("has-focus");
    for (const edge of edges) edge.classList.remove("highlight");
    for (const node of nodeElements.values()) node.classList.remove("highlight");
  };
  const highlight = (kind, id) => {
    clearHighlight();
    graph.classList.add("has-focus");
    const highlightedNodes = new Set([kind + ":" + id]);
    for (const edge of edges) {
      const matches = kind === "participant" ? edge.getAttribute("data-participant") === id : edge.getAttribute("data-issuer") === id;
      edge.classList.toggle("highlight", matches);
      if (matches) {
        if (kind === "participant") highlightedNodes.add("issuer:" + edge.getAttribute("data-issuer"));
        else highlightedNodes.add("participant:" + edge.getAttribute("data-participant"));
      }
    }
    for (const [key, node] of nodeElements.entries()) {
      node.classList.toggle("highlight", highlightedNodes.has(key));
    }
  };
  const detailPanel = h("div", { class: "graph-detail", id: "graph-detail", role: "region", "aria-label": "Selected topology node detail" });
  detailPanel.append(h("h3", {}, "Node detail"), h("p", { class: "small" }, "Select a participant or legal issuer in the graph to inspect its accounts or token details."));
  for (const [key, node] of nodeElements.entries()) {
    const kind = node.getAttribute("data-kind");
    const id = node.getAttribute("data-id");
    node.addEventListener("pointerenter", () => highlight(kind, id));
    node.addEventListener("pointerleave", clearHighlight);
    node.addEventListener("focus", () => highlight(kind, id));
    node.addEventListener("blur", clearHighlight);
    node.addEventListener("click", () => showGraphDetail(kind, id, data, detailPanel, base));
    node.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        showGraphDetail(kind, id, data, detailPanel, base);
      }
    });
  }
  const wrap = h("div", { class: "graph-wrap" });
  wrap.append(graph);
  topologyRegion.append(wrap, detailPanel);

  const accountRows = [];
  for (const participant of participants) {
    for (const account of participant.accounts) {
      accountRows.push([
        h("span", { class: "mono" }, participant.id),
        h("span", { class: "mono" }, account.account_id),
        account.currency,
        account.legal_issuer_id,
        account.booked_deposit ? account.booked_deposit.formatted : "None",
      ]);
    }
  }
  topologyRegion.append(h("h3", {}, "Account relationships (accessible table)"));
  if (accountRows.length) {
    topologyRegion.append(tableBlock(
      "Accounts by participant and legal issuer",
      ["Participant", "Account", "Currency", "Legal issuer", "Booked deposit"],
      accountRows,
    ));
  } else {
    topologyRegion.append(emptyBlock("No participant accounts configured."));
  }
}

function renderContracts(data) {
  contractsRegion.replaceChildren();
  const base = data.block_explorer && data.block_explorer.base_url ? data.block_explorer.base_url : null;
  const head = h("div", { class: "section-head" });
  head.append(h("h2", {}, "Contracts, evidence and privacy"));
  if (base) {
    head.append(h("a", { href: base, target: "_blank", rel: "noreferrer" }, "Open external chain explorer"));
  } else {
    head.append(h("span", { class: "small" }, "No external chain explorer URL configured"));
  }
  contractsRegion.append(head);
  contractsRegion.append(h("p", { class: "section-note" }, "Token addresses and supplies come from the bridge report. In real mode, transaction hashes link to the configured Blockscout instance when AGORA_BLOCKSCOUT_URL is set."));
  const issuerRows = (data.issuers || []).map((issuer) => [
    issuer.id,
    issuer.currency,
    textValue(issuer.token_name) + (issuer.token_symbol ? " (" + issuer.token_symbol + ")" : ""),
    issuer.token_address ? chainLink(base, "address", issuer.token_address) : "Simulated (no contract)",
    issuer.supply ? issuer.supply.formatted : "None",
    issuer.notary_identity,
    textValue(issuer.account_count),
  ]);
  contractsRegion.append(tableBlock(
    "Legal issuer token contracts",
    ["Legal issuer", "Currency", "Token", "Token contract", "Supply", "Notary identity", "Accounts"],
    issuerRows,
  ));

  const mode = data.evidence.mode;
  const evidenceCard = h("div", { class: "service-card" });
  evidenceCard.append(h("h3", {}, "Evidence"));
  evidenceCard.append(kvList([
    ["Mode", pill(String(mode || "UNKNOWN"), mode === "EAS_ONCHAIN" ? "info" : "sim")],
    ["EAS deployed", pill(data.evidence.deployed ? "YES" : "NO", data.evidence.deployed ? "ok" : "warn")],
    ["EAS contract", data.evidence.eas_address ? chainLink(base, "address", data.evidence.eas_address) : "Not reported"],
    ["Schema registry", data.evidence.schema_registry ? chainLink(base, "address", data.evidence.schema_registry) : "Not reported"],
    ["Schemas", countText(data.evidence.schema_count)],
  ]));
  if (data.evidence.schemas && data.evidence.schemas.length) {
    const details = h("details");
    details.append(h("summary", {}, "Registered evidence schemas (" + data.evidence.schemas.length + ")"));
    details.append(tableBlock(
      "Schemas",
      ["Schema", "Schema UID"],
      data.evidence.schemas.map((schema) => [schema.name, h("span", { class: "mono hash" }, schema.uid)]),
    ));
    evidenceCard.append(details);
  }
  const privacyCard = h("div", { class: "service-card" });
  privacyCard.append(h("h3", {}, "Privacy and PvP"));
  privacyCard.append(kvList([
    ["Pente groups", countText(data.privacy.pente_groups)],
    ["Atomic PvP", data.network.atomic_pvp ? "Advertised" : "Not advertised"],
    ["Network adapter", data.network.adapter],
    ["Network mode", data.network.mode],
  ]));
  const oracleCard = h("div", { class: "service-card" });
  oracleCard.append(h("h3", {}, "Signed oracle"));
  oracleCard.append(kvList([
    ["Algorithm", data.oracle.algorithm],
    ["Public key prefix", h("span", { class: "mono" }, data.oracle.public_key_prefix)],
    ["Datasets", (data.oracle.datasets || []).join(", ")],
  ]));
  const grid = h("div", { class: "service-grid" });
  grid.append(evidenceCard, privacyCard, oracleCard);
  contractsRegion.append(grid);
}

function renderTopology(data) {
  renderKpis(data);
  renderNetwork(data);
  renderTopologyGraph(data);
  renderContracts(data);
}

function bootPlatform() {
  resetPlatform();
  renderEmptyTopology("Loading the live platform map...");
  setLiveButton();
  refreshTopology();
}

refreshButton.addEventListener("click", () => refreshTopology());
liveToggleButton.addEventListener("click", () => {
  liveUpdates = !liveUpdates;
  setLiveButton();
  if (liveUpdates && currentToken) {
    setStatus("Live updates resumed. Refreshing now.", "load");
    refreshTopology();
  } else {
    setStatus("Live updates paused. Use Refresh now to fetch a new snapshot.", "warn");
  }
});
setLiveButton();
initAuth(bootPlatform, resetPlatform);
setInterval(() => {
  if (currentToken && liveUpdates && !document.hidden && !refreshing) refreshTopology(false);
}, 20000);
"""
