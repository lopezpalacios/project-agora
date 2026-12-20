"""Browser shell for the platform explorer."""

from __future__ import annotations

from agora.ui_shared import ACCESS_HTML, COMMON_HTML, COMMON_JS, TOKEN_BUTTONS_HTML
from agora.webui import render_page

EXPLORER_CSS = """
.search-card { padding:18px; margin-bottom:16px; }
.search-card h2 { margin-top:0; }
.results-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(255px,1fr)); gap:10px; margin:8px 0 20px; }
.result { display:block; width:100%; text-align:left; border:1px solid var(--line); border-radius:6px; background:var(--card); color:var(--ink); padding:12px 14px; font:inherit; cursor:pointer; }
.result:hover { border-color:var(--green); background:#fff; }
.result.static { cursor:default; }
.result.static:hover { border-color:var(--line); background:var(--card); }
.result-title { display:block; font-weight:750; font-size:14px; overflow-wrap:anywhere; }
.result-subtitle { display:block; margin-top:3px; color:var(--muted); font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; font-size:11.5px; overflow-wrap:anywhere; }
.result-meta { display:flex; flex-wrap:wrap; gap:5px; margin-top:8px; }
.category { margin-top:16px; }
.category-head { display:flex; align-items:baseline; justify-content:space-between; gap:12px; border-bottom:1px solid var(--line); margin-bottom:8px; }
.category-head h3 { margin:0 0 7px; }
.category-head .small { margin:0 0 7px; }
.detail-head { display:flex; flex-wrap:wrap; gap:8px 12px; align-items:center; margin:6px 0 12px; }
.detail-head h2 { margin:0; font-size:20px; overflow-wrap:anywhere; }
.detail-head h2:focus { outline:none; }
.detail-subtitle { margin:-4px 0 14px; color:var(--muted); font-size:13px; overflow-wrap:anywhere; }
.detail-card { margin-top:14px; }
.detail-card h3 { margin-top:0; }
.evidence-card { border:1px solid var(--line); border-radius:6px; padding:12px 14px; background:#fffefa; margin-top:10px; }
.evidence-card h4 { margin:0; font-size:14px; }
.evidence-head { display:flex; flex-wrap:wrap; align-items:center; gap:7px; margin-bottom:8px; }
.evidence-line { display:flex; flex-wrap:wrap; gap:6px 10px; align-items:center; margin:5px 0; font-size:12.5px; }
.evidence-line strong { color:var(--muted); font-weight:700; }
.verification { margin:8px 0; font-size:12.5px; }
.timeline { list-style:none; margin:0; padding:0 0 0 18px; border-left:2px solid var(--line); }
.timeline li { position:relative; padding:0 0 16px 10px; }
.timeline li::before { content:""; position:absolute; left:-25px; top:4px; width:10px; height:10px; border-radius:50%; background:var(--green); border:2px solid var(--bg); }
.event-head { display:flex; flex-wrap:wrap; gap:7px 10px; align-items:center; }
.event-head time { color:var(--muted); font-size:12px; }
.event-type { font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; font-size:12px; }
.timeline details { margin-top:6px; }
.result-detail-button { margin-bottom:12px; }
.section-note { margin:0 0 10px; color:var(--muted); font-size:12.5px; }
"""

EXPLORER_BODY = (
    """
<div class="banner">Synthetic proof-of-concept record explorer. Payment, booking and ledger data is synthetic. Chain evidence is real in the configured backend, but no legal or production conclusion should be drawn.</div>
"""
    + COMMON_HTML
    + ACCESS_HTML
    + """
<section id="workspace" aria-label="Platform explorer" hidden>
  <div class="toolbar">
    <h2>Explorer</h2>
    <div class="toolbar-actions">
      """
    + TOKEN_BUTTONS_HTML
    + """
    </div>
  </div>
  <section class="card search-card" aria-labelledby="search-heading">
    <h2 id="search-heading">Search the platform</h2>
    <p class="hint">Find a payment, EAS attestation, token operation, ISO 20022 message, account or legal issuer. Searches are read-only and require an auditor/reconciliation role.</p>
    <form id="search-form" role="search">
      <div class="field">
        <label for="search-input">Search term</label>
        <div class="control-row">
          <input id="search-input" type="search" autocomplete="off" spellcheck="false" placeholder="Payment ID, transaction reference, EAS UID, token transaction hash, account, issuer">
          <button class="btn" type="submit" id="search-button">Search</button>
        </div>
      </div>
    </form>
    <p class="hint">Try a transaction reference or a 0x transaction hash. The same record can be found from a payment, token operation or attestation.</p>
    <div id="status-region" class="status" role="status" aria-live="polite"></div>
    <div id="error-region" class="error-line" role="alert" hidden></div>
  </section>
  <section id="results-region" aria-label="Search results"></section>
  <section id="detail-region" aria-label="Record details"></section>
</section>
<p class="footer-note">Synthetic data only. Chain confirmations, accounting booking, booking-centre finality and legal discharge are separate layers. See <a href="/docs">the API documentation</a> and the project README for boundaries.</p>
"""
)

EXPLORER_JS = r"""
const searchForm = document.getElementById("search-form");
const searchInput = document.getElementById("search-input");
const searchButton = document.getElementById("search-button");
const resultsRegion = document.getElementById("results-region");
const detailRegion = document.getElementById("detail-region");
const CATEGORY_ORDER = [
  ["payments", "Payments"],
  ["attestations", "EAS attestations"],
  ["token_operations", "Token operations"],
  ["iso_messages", "ISO 20022 messages"],
  ["accounts", "Accounts"],
  ["issuers", "Legal issuers"],
];
let searchCounter = 0;
let detailCounter = 0;

function minorText(minor, currency) {
  if (minor === null || minor === undefined) return "None";
  return String(currency || "") + " " + (Number(minor) / 100).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

function setLocation(kind, value) {
  const url = new URL(window.location.href);
  url.search = "";
  url.hash = "";
  url.searchParams.set(kind, value);
  window.history.replaceState(null, "", url.pathname + url.search);
}

function resetExplorer() {
  searchCounter += 1;
  detailCounter += 1;
  if (resultsRegion) resultsRegion.replaceChildren();
  if (detailRegion) detailRegion.replaceChildren();
  if (searchInput) searchInput.value = "";
  if (searchButton) {
    searchButton.disabled = false;
    searchButton.textContent = "Search";
  }
  setError("");
  setStatus("Ready. Search for a payment, attestation, token operation or ISO record.");
}

function handleFailure(error) {
  if (authFailure(error)) {
    resetExplorer();
    return;
  }
  setStatus("Request failed.", "bad");
  setError(error && error.message ? error.message : "Request failed");
}

function resultCard(item, extraPills, onClick) {
  const card = onClick
    ? h("button", { type: "button", class: "result" })
    : h("article", { class: "result static" });
  card.append(h("span", { class: "result-title" }, textValue(item.title || item.id)));
  card.append(h("span", { class: "result-subtitle" }, textValue(item.subtitle || "")));
  const meta = h("span", { class: "result-meta" });
  for (const badge of extraPills) {
    if (badge) meta.append(badge);
  }
  if (meta.childNodes.length) card.append(meta);
  if (onClick) card.addEventListener("click", onClick);
  return card;
}

function renderResults(data) {
  const fragment = document.createDocumentFragment();
  const heading = h("div", { class: "section-head" });
  heading.append(h("h2", {}, "Search results"));
  heading.append(h("span", { class: "small" }, data.total + " match" + (data.total === 1 ? "" : "es") + " for " + data.query));
  fragment.append(heading);
  if (!data.total) {
    fragment.append(emptyBlock("No matching payments, attestations, token operations, ISO messages, accounts or issuers. Try a transaction reference, a 0x hash, an EAS UID, or an account ID."));
    resultsRegion.replaceChildren(fragment);
    return;
  }
  for (const [key, label] of CATEGORY_ORDER) {
    const items = data.groups[key] || [];
    if (!items.length) continue;
    const category = h("section", { class: "category" });
    const categoryHead = h("div", { class: "category-head" });
    categoryHead.append(h("h3", {}, label), h("span", { class: "small" }, String(items.length)));
    category.append(categoryHead);
    const grid = h("div", { class: "results-grid" });
    for (const item of items) {
      let pills = [];
      let onClick = null;
      if (key === "payments") {
        pills = [statusBadge(item.state), pill(item.flow, "info")];
        onClick = () => loadPayment(item.id);
      } else if (key === "attestations") {
        pills = [pill(item.mode || "EVIDENCE", "info")];
        if (item.revoked_at) pills.push(pill("REVOKED", "bad"));
        onClick = () => loadEvidence(item.uid);
      } else if (key === "token_operations") {
        pills = [statusBadge(item.status)];
        onClick = () => loadTokenOperation(item.id);
      } else if (key === "iso_messages") {
        pills = [statusBadge(item.status), pill(item.direction, "info")];
        onClick = () => loadIso(item.record_id || item.id);
      } else if (key === "accounts") {
        pills = [pill(item.currency, "info"), pill(item.status, "sim")];
        if (item.booked_deposit && item.booked_deposit.formatted) pills.push(h("span", { class: "chip" }, item.booked_deposit.formatted));
      } else if (key === "issuers") {
        pills = [pill(item.currency, "info"), pill(item.status, "sim")];
      }
      grid.append(resultCard(item, pills, onClick));
    }
    category.append(grid);
    fragment.append(category);
  }
  resultsRegion.replaceChildren(fragment);
}

async function runSearch(event) {
  if (event) event.preventDefault();
  const query = searchInput.value.trim();
  if (query.length < 2) {
    setError("Enter at least two characters to search.");
    searchInput.focus();
    return;
  }
  searchCounter += 1;
  const sequence = searchCounter;
  detailCounter += 1;
  setError("");
  clearElement(resultsRegion);
  clearElement(detailRegion);
  setLocation("q", query);
  searchButton.disabled = true;
  searchButton.textContent = "Searching...";
  setStatus("Searching for " + query + "...", "load");
  try {
    const data = await apiCall("/explorer/search?q=" + encodeURIComponent(query));
    if (sequence !== searchCounter) return;
    renderResults(data);
    if (data.total) {
      setStatus(data.total + " match" + (data.total === 1 ? "" : "es") + " for " + data.query + ".", "ok");
    } else {
      setStatus("No matches for " + data.query + ".", "warn");
    }
  } catch (error) {
    if (sequence !== searchCounter) return;
    handleFailure(error);
  } finally {
    if (sequence === searchCounter) {
      searchButton.disabled = false;
      searchButton.textContent = "Search";
    }
  }
}

function addDetailHeader(root, title, subtitle, badges) {
  const header = h("div", { class: "detail-head" });
  const heading = h("h2", { tabindex: "-1" }, textValue(title));
  header.append(heading);
  for (const badge of badges) {
    if (badge) header.append(badge);
  }
  root.append(header);
  if (subtitle) root.append(h("p", { class: "detail-subtitle" }, subtitle));
  return heading;
}

function focusDetail() {
  if (!detailRegion) return;
  const heading = detailRegion.querySelector("h2");
  if (heading) heading.focus({ preventScroll: true });
  detailRegion.scrollIntoView({ block: "start" });
}

function renderPaymentDetail(data) {
  const base = data.block_explorer && data.block_explorer.base_url ? data.block_explorer.base_url : null;
  const summary = data.summary || {};
  const root = document.createDocumentFragment();
  const title = summary.transaction_id || summary.id || "Payment";
  const subtitle = "Payment " + textValue(summary.id) + " | " + textValue(summary.payment_reference);
  addDetailHeader(root, title, subtitle, [statusBadge(summary.state), pill(summary.flow, "info")]);

  const summaryCard = h("section", { class: "card detail-card" });
  summaryCard.append(h("h3", {}, "Payment summary"));
  const summaryList = kvList([
    ["Payment ID", h("span", { class: "mono" }, textValue(summary.id))],
    ["Transaction ID", h("span", { class: "mono" }, textValue(summary.transaction_id))],
    ["Correlation ID", h("span", { class: "mono" }, textValue(summary.correlation_id))],
    ["Flow", summary.flow],
    ["Reference", summary.payment_reference],
    ["Originator", summary.originating_corporate],
    ["Beneficiary", summary.beneficiary_corporate],
    ["Source issuer", summary.source_legal_issuer_id],
    ["Delivery issuer", summary.delivery_legal_issuer_id],
    ["Source account", summary.source_account_id],
    ["Beneficiary account", summary.beneficiary_account_id],
    ["Source amount", summary.source_amount ? summary.source_amount.formatted : "None"],
    ["Delivery amount", summary.delivery_amount ? summary.delivery_amount.formatted : (summary.flow === "SAME_CURRENCY" && summary.source_amount ? summary.source_amount.formatted + " (same currency)" : "None")],
    ["Created", utc(summary.created_at)],
    ["Updated", utc(summary.updated_at)],
  ]);
  if (summary.rejection_reason) summaryList.append(h("dt", {}, "Rejection reason"), h("dd", {}, summary.rejection_reason));
  summaryCard.append(summaryList);
  root.append(summaryCard);

  const compliance = data.compliance;
  if (compliance) {
    const complianceCard = h("section", { class: "card detail-card" });
    complianceCard.append(h("h3", {}, "Synthetic compliance decision"));
    const complianceTitle = compliance.approved === true ? "Approved" : compliance.approved === false ? "Rejected" : "Recorded";
    complianceCard.append(kvList([
      ["Decision", pill(complianceTitle, compliance.approved === true ? "ok" : compliance.approved === false ? "bad" : "warn")],
      ["Policy version", compliance.policy_version || "None"],
      ["Reasons", (compliance.reasons || []).length ? (compliance.reasons || []).join("; ") : "None"],
    ]));
    root.append(complianceCard);
  }

  const events = data.events || [];
  const timelineCard = h("section", { class: "card detail-card" });
  timelineCard.append(h("h3", {}, "State timeline"));
  if (!events.length) {
    timelineCard.append(emptyBlock("No state events recorded."));
  } else {
    const timeline = h("ol", { class: "timeline" });
    for (const event of events) {
      const item = h("li");
      const head = h("div", { class: "event-head" });
      head.append(statusBadge(event.state), h("span", { class: "event-type" }, textValue(event.event_type)), h("time", { datetime: event.created_at }, utc(event.created_at)));
      item.append(head);
      if (event.details && Object.keys(event.details).length) {
        const details = h("details");
        details.append(h("summary", {}, "Event data"), jsonPre(event.details));
        item.append(details);
      }
      timeline.append(item);
    }
    timelineCard.append(timeline);
  }
  root.append(timelineCard);

  const quote = data.quote;
  if (quote) {
    const quoteCard = h("section", { class: "card detail-card" });
    quoteCard.append(h("h3", {}, "FX quote"));
    quoteCard.append(kvList([
      ["Pair", quote.pair || textValue(quote.base_currency) + "/" + textValue(quote.quote_currency)],
      ["Executable rate", quote.executable_rate || quote.rate],
      ["Reference rate", quote.reference_rate],
      ["Fee (bps)", quote.fee_bps],
      ["Fixed fee", minorText(quote.fixed_fee_minor, quote.quote_currency)],
      ["Status", quote.status],
      ["Expires", utc(quote.expires_at)],
    ]));
    root.append(quoteCard);
  }

  if (data.pvp) {
    const pvpCard = h("section", { class: "card detail-card" });
    pvpCard.append(h("h3", {}, "Atomic PvP"));
    pvpCard.append(kvList([
      ["Handle ID", h("span", { class: "mono" }, textValue(data.pvp.handle_id))],
      ["Prepare status", data.pvp.prepare_status || (data.pvp.prepare && data.pvp.prepare.status) || "None"],
    ]));
    if (data.pvp.prepare) pvpCard.append(rawDetails("PvP prepare payload", data.pvp.prepare));
    root.append(pvpCard);
  }

  const tokenOps = data.token_operations || [];
  const tokenCard = h("section", { class: "card detail-card" });
  tokenCard.append(h("h3", {}, "Token operations"));
  if (!tokenOps.length) tokenCard.append(emptyBlock("No token operations recorded for this correlation."));
  else {
    const rows = tokenOps.map((op) => [
      op.operation,
      op.legal_issuer_id,
      h("span", { class: "mono" }, textValue(op.source_account_id)),
      h("span", { class: "mono" }, textValue(op.destination_account_id)),
      op.amount ? op.amount.formatted : "None",
      chainLink(base, "tx", op.external_ref, op.external_ref),
      statusBadge(op.status),
    ]);
    tokenCard.append(tableBlock("Token operations", ["Operation", "Issuer", "From", "To", "Amount", "Transaction hash", "Status"], rows));
  }
  root.append(tokenCard);

  const evidence = data.evidence || [];
  const evidenceCard = h("section", { class: "card detail-card" });
  evidenceCard.append(h("h3", {}, "EAS evidence chain"));
  evidenceCard.append(h("p", { class: "section-note" }, "Attestations record process evidence. They do not create token finality, bank booking or legal discharge."));
  if (!evidence.length) evidenceCard.append(emptyBlock("No evidence attestations recorded."));
  for (const item of evidence) {
    const card = h("article", { class: "evidence-card" });
    const head = h("div", { class: "evidence-head" });
    head.append(h("h4", {}, textValue(item.schema_name)), pill(item.mode || "EVIDENCE", item.mode === "EAS_ONCHAIN" ? "info" : "sim"));
    if (item.revoked_at) head.append(pill("REVOKED", "bad"));
    card.append(head);
    const uidLine = h("div", { class: "evidence-line" });
    uidLine.append(h("strong", {}, "UID"), h("span", { class: "mono hash" }, textValue(item.uid)));
    card.append(uidLine);
    if (item.tx_hash) {
      const txLine = h("div", { class: "evidence-line" });
      txLine.append(h("strong", {}, "Transaction"), chainLink(base, "tx", item.tx_hash));
      card.append(txLine);
    }
    const verifyButton = h("button", { type: "button", class: "btn secondary small" }, "Verify now");
    const verifyTarget = h("div", { class: "verification", role: "status", "aria-live": "polite" });
    verifyTarget.hidden = true;
    verifyButton.addEventListener("click", async () => {
      verifyButton.disabled = true;
      verifyButton.textContent = "Verifying...";
      verifyTarget.hidden = false;
      verifyTarget.replaceChildren(document.createTextNode("Verifying attestation..."));
      try {
        const result = await apiCall("/explorer/evidence/" + encodeURIComponent(item.uid));
        const verification = result.verification || {};
        let tone = "warn";
        let label = "Unverified";
        if (verification.valid === true) {
          tone = "ok";
          label = "Valid";
        } else if (verification.valid === false) {
          tone = "bad";
          label = "Invalid";
        }
        verifyTarget.replaceChildren(pill(label, tone));
        if (verification.error) verifyTarget.append(h("span", { class: "muted" }, " " + verification.error));
        if (Array.isArray(verification.reasons) && verification.reasons.length) {
          verifyTarget.append(h("span", { class: "muted" }, " Reasons: " + verification.reasons.join(", ")));
        }
      } catch (error) {
        if (authFailure(error)) {
          resetExplorer();
          return;
        }
        verifyTarget.replaceChildren(h("span", { class: "error-line" }, error.message || "Verification failed"));
      } finally {
        verifyButton.disabled = false;
        verifyButton.textContent = "Verify now";
      }
    });
    const actions = h("div", { class: "evidence-line" });
    actions.append(verifyButton);
    card.append(actions, verifyTarget);
    const meta = h("div", { class: "evidence-line" });
    meta.append(h("strong", {}, "Expires"), h("span", {}, utc(item.expires_at || null)));
    if (item.previous_uid) meta.append(h("strong", {}, "Previous"), h("span", { class: "mono" }, shortValue(item.previous_uid)));
    card.append(meta);
    if (item.data) card.append(rawDetails("Decoded EAS data", item.data));
    evidenceCard.append(card);
  }
  root.append(evidenceCard);

  const confirmations = data.confirmations || [];
  const confirmationCard = h("section", { class: "card detail-card" });
  confirmationCard.append(h("h3", {}, "Booking confirmations"));
  if (!confirmations.length) confirmationCard.append(emptyBlock("No booking confirmations."));
  else {
    const rows = confirmations.map((confirmation) => [
      h("span", { class: "mono" }, textValue(confirmation.leg_id)),
      confirmation.legal_issuer_id,
      confirmation.direction,
      statusBadge(confirmation.settlement_status),
      minorText(confirmation.amount_minor, confirmation.currency),
      h("span", { class: "mono" }, textValue(confirmation.account_code)),
      h("span", { class: "mono" }, textValue(confirmation.booking_reference)),
    ]);
    confirmationCard.append(tableBlock(
      "Booking confirmations",
      ["Leg", "Legal issuer", "Direction", "Status", "Amount", "Account", "Booking reference"],
      rows,
    ));
  }
  root.append(confirmationCard);

  const journals = data.journals || [];
  const journalCard = h("section", { class: "card detail-card" });
  journalCard.append(h("h3", {}, "Bank journals"));
  if (!journals.length) journalCard.append(emptyBlock("No bank journals."));
  else {
    const rows = journals.map((journal) => [
      h("span", { class: "mono" }, textValue(journal.id)),
      journal.legal_issuer_id,
      journal.event_type,
      h("span", { class: "mono" }, textValue(journal.debit_account)),
      h("span", { class: "mono" }, textValue(journal.credit_account)),
      minorText(journal.amount_minor, journal.currency),
      journal.reference,
    ]);
    journalCard.append(tableBlock(
      "Bank journals",
      ["Journal", "Legal issuer", "Event", "Debit", "Credit", "Amount", "Reference"],
      rows,
    ));
  }
  root.append(journalCard);

  const reconciliation = data.reconciliation || {};
  const last = reconciliation.last;
  const reconciliationCard = h("section", { class: "card detail-card" });
  reconciliationCard.append(h("h3", {}, "Reconciliation"));
  if (!last) reconciliationCard.append(emptyBlock("No reconciliation recorded."));
  else {
    const findingCount = reconciliation.run && Array.isArray(reconciliation.run.findings)
      ? reconciliation.run.findings.length
      : (last.finding_count ?? "None");
    reconciliationCard.append(kvList([
      ["Status", statusBadge(last.status)],
      ["Run", h("span", { class: "mono" }, textValue(last.run_id))],
      ["Findings", String(findingCount)],
    ]));
    if (reconciliation.run && Array.isArray(reconciliation.run.findings) && reconciliation.run.findings.length) {
      const findings = h("ul");
      for (const finding of reconciliation.run.findings) {
        findings.append(h("li", {}, (finding.check || "finding") + ": " + (finding.detail || finding.status || "")));
      }
      reconciliationCard.append(findings);
    }
  }
  root.append(reconciliationCard);

  if (data.metadata) {
    root.append(rawDetails("Raw payment metadata", data.metadata));
  }
  return root;
}

function renderEvidenceDetail(data) {
  const attestation = data.attestation || {};
  const verification = data.verification || {};
  const root = document.createDocumentFragment();
  const title = attestation.schema_name || data.uid || "Attestation";
  addDetailHeader(root, title, "EAS attestation " + textValue(attestation.uid), [pill(attestation.mode || "EVIDENCE", "info")]);
  const verificationCard = h("section", { class: "card detail-card" });
  verificationCard.append(h("h3", {}, "Verification"));
  let label = "Unverified";
  let tone = "warn";
  if (verification.valid === true) {
    label = "Valid";
    tone = "ok";
  } else if (verification.valid === false) {
    label = "Invalid";
    tone = "bad";
  }
  const verificationList = kvList([
    ["Status", pill(label, tone)],
    ["Backend", verification.backend || attestation.mode || "None"],
    ["Reasons", Array.isArray(verification.reasons) && verification.reasons.length ? verification.reasons.join(", ") : "None"],
  ]);
  verificationCard.append(verificationList);
  if (verification.error) verificationCard.append(h("p", { class: "error-line" }, verification.error));
  root.append(verificationCard);
  const fieldsCard = h("section", { class: "card detail-card" });
  fieldsCard.append(h("h3", {}, "Stored attestation"));
  fieldsCard.append(kvList([
    ["UID", h("span", { class: "mono hash" }, textValue(attestation.uid))],
    ["Schema UID", h("span", { class: "mono hash" }, textValue(attestation.schema_uid))],
    ["Transaction ID", h("span", { class: "mono" }, textValue(attestation.transaction_id))],
    ["Attestor", attestation.attestor],
    ["Recipient", attestation.recipient],
    ["Issuing entity", attestation.issuing_entity],
    ["Policy version", attestation.policy_version],
    ["Issued", utc(attestation.issued_at)],
    ["Expires", utc(attestation.expires_at)],
    ["Revoked", utc(data.stored && data.stored.revoked_at)],
    ["Previous UID", attestation.previous_uid ? h("span", { class: "mono hash" }, attestation.previous_uid) : "None"],
    ["Transaction", chainLink(data.block_explorer && data.block_explorer.base_url, "tx", attestation.tx_hash)],
  ]));
  root.append(fieldsCard);
  if (attestation.data) {
    const dataCard = h("section", { class: "card detail-card" });
    dataCard.append(h("h3", {}, "Decoded EAS data"));
    dataCard.append(jsonPre(attestation.data));
    root.append(dataCard);
  }
  if (data.payment) {
    const paymentButton = h("button", { type: "button", class: "btn secondary detail-card" }, "Open related payment " + data.payment.id);
    paymentButton.addEventListener("click", () => loadPayment(data.payment.id));
    root.append(paymentButton);
  }
  root.append(rawDetails("Raw attestation", attestation));
  return root;
}

function renderTokenOperationDetail(data) {
  const base = data.block_explorer && data.block_explorer.base_url ? data.block_explorer.base_url : null;
  const root = document.createDocumentFragment();
  addDetailHeader(root, data.operation + " " + data.legal_issuer_id, "Token operation " + textValue(data.id), [statusBadge(data.status)]);
  const summaryCard = h("section", { class: "card detail-card" });
  summaryCard.append(h("h3", {}, "Token operation"));
  summaryCard.append(kvList([
    ["Operation ID", h("span", { class: "mono" }, textValue(data.id))],
    ["Operation", data.operation],
    ["Legal issuer", data.legal_issuer_id],
    ["Correlation", h("span", { class: "mono" }, textValue(data.correlation_id))],
    ["Source account", h("span", { class: "mono" }, textValue(data.source_account_id))],
    ["Destination account", h("span", { class: "mono" }, textValue(data.destination_account_id))],
    ["Amount", data.amount ? data.amount.formatted : "None"],
    ["Adapter", data.adapter],
    ["External reference", chainLink(base, "tx", data.external_ref)],
    ["Status", statusBadge(data.status)],
    ["Created", utc(data.created_at)],
  ]));
  root.append(summaryCard);
  if (data.payment) {
    const paymentButton = h("button", { type: "button", class: "btn secondary detail-card" }, "Open related payment " + data.payment.id);
    paymentButton.addEventListener("click", () => loadPayment(data.payment.id));
    root.append(paymentButton);
  }
  if (data.metadata && Object.keys(data.metadata).length) {
    const metadataCard = h("section", { class: "card detail-card" });
    metadataCard.append(h("h3", {}, "Bridge metadata"));
    metadataCard.append(jsonPre(data.metadata));
    root.append(metadataCard);
  }
  if (data.journals && data.journals.length) {
    const journalCard = h("section", { class: "card detail-card" });
    journalCard.append(h("h3", {}, "Related bank journals"));
    journalCard.append(tableBlock(
      "Bank journals",
      ["Journal", "Issuer", "Event", "Debit", "Credit", "Amount"],
      data.journals.map((journal) => [
        h("span", { class: "mono" }, textValue(journal.id)),
        journal.legal_issuer_id,
        journal.event_type,
        h("span", { class: "mono" }, textValue(journal.debit_account)),
        h("span", { class: "mono" }, textValue(journal.credit_account)),
        minorText(journal.amount_minor, journal.currency),
      ]),
    ));
    root.append(journalCard);
  }
  return root;
}

function renderIsoDetail(data) {
  const record = data.record || {};
  const lifecycle = data.lifecycle || {};
  const recordValid = Boolean(record.validation && record.validation.valid);
  const root = document.createDocumentFragment();
  addDetailHeader(root, record.msg_type || "ISO 20022 message", "Message " + textValue(record.msg_id) + " | record " + textValue(record.id), [statusBadge(record.status)]);
  const summaryCard = h("section", { class: "card detail-card" });
  summaryCard.append(h("h3", {}, "Message summary"));
  summaryCard.append(kvList([
    ["Record", h("span", { class: "mono" }, textValue(record.id))],
    ["Message type", record.msg_type],
    ["Message ID", record.msg_id],
    ["Transaction ID", record.transaction_id],
    ["Direction", record.direction],
    ["Correlation", h("span", { class: "mono" }, textValue(record.correlation_id))],
    ["Valid", pill(recordValid ? "VALID" : "INVALID", recordValid ? "ok" : "bad")],
    ["Created", utc(record.created_at)],
    ["Issues", (lifecycle.issue_codes || []).join(", ") || "None"],
  ]));
  root.append(summaryCard);
  const lifecycleCard = h("section", { class: "card detail-card" });
  lifecycleCard.append(h("h3", {}, "Lifecycle"));
  lifecycleCard.append(kvList([
    ["Status", statusBadge(lifecycle.status)],
    ["Terminal", lifecycle.terminal ? "Yes" : "No"],
    ["Allowed transitions", (lifecycle.allowed_transitions || []).join(", ") || "None"],
  ]));
  root.append(lifecycleCard);
  if (Array.isArray(data.correlations) && data.correlations.length) {
    const correlationCard = h("section", { class: "card detail-card" });
    correlationCard.append(h("h3", {}, "Correlated messages"));
    correlationCard.append(tableBlock(
      "Correlated messages",
      ["Record", "Type", "Message ID", "Status"],
      data.correlations.map((message) => [
        h("span", { class: "mono" }, textValue(message.id)),
        message.msg_type,
        message.msg_id,
        statusBadge(message.status),
      ]),
    ));
    root.append(correlationCard);
  }
  if (record.validation) {
    const validationCard = h("section", { class: "card detail-card" });
    validationCard.append(h("h3", {}, "Validation detail"));
    validationCard.append(rawDetails("Validation JSON", record.validation));
    root.append(validationCard);
  }
  if (record.payload_xml) {
    const payloadCard = h("section", { class: "card detail-card" });
    payloadCard.append(h("h3", {}, "Original ISO 20022 XML"));
    const pre = h("pre", {}, record.payload_xml);
    payloadCard.append(pre);
    root.append(payloadCard);
  }
  return root;
}

async function loadPayment(paymentId) {
  detailCounter += 1;
  const sequence = detailCounter;
  detailRegion.replaceChildren();
  setError("");
  setLocation("payment", paymentId);
  setStatus("Loading payment " + paymentId + "...", "load");
  try {
    const data = await apiCall("/explorer/payments/" + encodeURIComponent(paymentId));
    if (sequence !== detailCounter) return;
    detailRegion.replaceChildren(renderPaymentDetail(data));
    setStatus("Payment " + (data.summary && data.summary.transaction_id ? data.summary.transaction_id : paymentId) + " loaded.", "ok");
    focusDetail();
  } catch (error) {
    if (sequence !== detailCounter) return;
    handleFailure(error);
  }
}

async function loadEvidence(uid) {
  detailCounter += 1;
  const sequence = detailCounter;
  detailRegion.replaceChildren();
  setError("");
  setLocation("evidence", uid);
  setStatus("Verifying and loading attestation " + uid + "...", "load");
  try {
    const data = await apiCall("/explorer/evidence/" + encodeURIComponent(uid));
    if (sequence !== detailCounter) return;
    detailRegion.replaceChildren(renderEvidenceDetail(data));
    setStatus("Attestation loaded and verified.", "ok");
    focusDetail();
  } catch (error) {
    if (sequence !== detailCounter) return;
    handleFailure(error);
  }
}

async function loadTokenOperation(operationId) {
  detailCounter += 1;
  const sequence = detailCounter;
  detailRegion.replaceChildren();
  setError("");
  setLocation("token_operation", operationId);
  setStatus("Loading token operation " + operationId + "...", "load");
  try {
    const data = await apiCall("/explorer/token-operations/" + encodeURIComponent(operationId));
    if (sequence !== detailCounter) return;
    detailRegion.replaceChildren(renderTokenOperationDetail(data));
    setStatus("Token operation loaded.", "ok");
    focusDetail();
  } catch (error) {
    if (sequence !== detailCounter) return;
    handleFailure(error);
  }
}

async function loadIso(recordId) {
  detailCounter += 1;
  const sequence = detailCounter;
  detailRegion.replaceChildren();
  setError("");
  setLocation("iso", recordId);
  setStatus("Loading ISO 20022 message " + recordId + "...", "load");
  try {
    const data = await apiCall("/explorer/iso/" + encodeURIComponent(recordId));
    if (sequence !== detailCounter) return;
    detailRegion.replaceChildren(renderIsoDetail(data));
    setStatus("ISO 20022 message loaded.", "ok");
    focusDetail();
  } catch (error) {
    if (sequence !== detailCounter) return;
    handleFailure(error);
  }
}

function bootExplorer() {
  resetExplorer();
  const params = new URLSearchParams(window.location.search);
  const payment = params.get("payment");
  const evidence = params.get("evidence");
  const tokenOperation = params.get("token_operation");
  const iso = params.get("iso");
  const query = params.get("q");
  if (payment) { loadPayment(payment); return; }
  if (evidence) { loadEvidence(evidence); return; }
  if (tokenOperation) { loadTokenOperation(tokenOperation); return; }
  if (iso) { loadIso(iso); return; }
  if (query) {
    searchInput.value = query;
    runSearch();
    return;
  }
  setStatus("Ready. Search for a payment, attestation, token operation or ISO record.");
}

searchForm.addEventListener("submit", runSearch);
initAuth(bootExplorer, resetExplorer);
"""


def render_explorer_page() -> str:
    return render_page(
        title="Platform explorer",
        subtitle="Synthetic deposit network | audit search, evidence trace and payment drill-down",
        active="explorer",
        body=EXPLORER_BODY,
        css=EXPLORER_CSS,
        script=COMMON_JS + EXPLORER_JS,
    )
