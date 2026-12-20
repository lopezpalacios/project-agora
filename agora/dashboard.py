"""Small operational dashboard and read-only dashboard snapshots."""

from __future__ import annotations

import html
import json
from collections import Counter
from typing import Any

from agora.app import AgoraApp
from agora.ids import isoformat_utc, utcnow
from agora.webui import NAV_CSS, render_nav


def dashboard_snapshot(app: AgoraApp) -> dict[str, Any]:
    payments = app.store.list_payments()
    states = Counter(p.state.value for p in payments)
    flows = Counter(p.flow.value for p in payments)
    runs = app.store.query_all(
        "SELECT id,status,payload_json,created_at FROM reconciliation_runs ORDER BY created_at DESC LIMIT 20"
    )
    confirmation_rows = app.store.query_all("SELECT payload_json FROM booking_confirmations")
    evidence_rows = app.store.query_all("SELECT payload_json FROM attestations")
    top_payments = []
    for payment in list(reversed(payments))[:30]:
        top_payments.append(
            {
                "id": payment.id,
                "transaction_id": payment.transaction_id,
                "flow": payment.flow.value,
                "state": payment.state.value,
                "source_currency": payment.instruction.source_currency.value,
                "source_amount_minor": payment.source_amount_minor,
                "delivery_currency": payment.instruction.delivery_currency.value,
                "delivery_amount_minor": payment.delivery_amount_minor,
                "created_at": payment.created_at.isoformat(),
                "rejection_reason": payment.rejection_reason,
            }
        )
    reconciliation_runs = []
    for row in runs:
        payload = json.loads(row["payload_json"])
        reconciliation_runs.append(
            {
                "id": payload.get("id", row["id"]),
                "status": payload.get("status", row["status"]),
                "scope": payload.get("scope"),
                "finding_count": payload.get("finding_count", 0),
                "transaction_count": payload.get("transaction_count", 0),
                "completed_at": payload.get("completed_at", row["created_at"]),
            }
        )
    return {
        "environment": app.config.environment,
        "generated_at": isoformat_utc(utcnow()),
        "health": app.health(),
        "payments": {
            "total": len(payments),
            "by_state": dict(states),
            "by_flow": dict(flows),
            "recent": top_payments,
        },
        "booking_confirmations": {
            "total": len(confirmation_rows),
            "by_status": dict(
                Counter(
                    json.loads(row["payload_json"]).get("settlement_status", "UNKNOWN")
                    for row in confirmation_rows
                )
            ),
        },
        "attestations": {
            "total": len(evidence_rows),
            "by_mode": dict(
                Counter(json.loads(row["payload_json"]).get("mode", "UNKNOWN") for row in evidence_rows)
            ),
        },
        "reconciliation": {
            "runs": reconciliation_runs,
            "latest_status": reconciliation_runs[0]["status"] if reconciliation_runs else "NONE",
        },
        "legal_issuers": [
            {
                "id": issuer.id,
                "currency": issuer.currency.value,
                "booking_centre_id": issuer.booking_centre_id,
                "notary_identity": issuer.notary_identity,
                "auto_finality": issuer.auto_finality,
            }
            for issuer in app.store.list_legal_issuers()
        ],
        "note": "Synthetic PoC data. Chain confirmation, accounting booking and legal discharge are distinct.",
    }


def render_dashboard_html(data: dict[str, Any]) -> str:
    def rows(items: list[dict[str, Any]], columns: list[str]) -> str:
        if not items:
            return f"<tr><td colspan='{len(columns)}'>No records</td></tr>"
        body = []
        for item in items:
            cells = "".join(
                f"<td>{html.escape(str(item.get(column, '') if item.get(column) is not None else ''))}</td>"
                for column in columns
            )
            body.append(f"<tr>{cells}</tr>")
        return "".join(body)

    payload = html.escape(json.dumps(data, indent=2))
    cards = [
        ("Payments", data["payments"]["total"]),
        ("Booking confirmations", data["booking_confirmations"]["total"]),
        ("Attestations", data["attestations"]["total"]),
        ("Latest reconciliation", data["reconciliation"]["latest_status"]),
    ]
    card_html = "".join(
        f"<div class='card'><div class='label'>{html.escape(str(label))}</div><div class='value'>{html.escape(str(value))}</div></div>"
        for label, value in cards
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Project Agora - Reconciliation and Operations</title>
<style>
:root {{ --ink:#15231d; --muted:#5a6b62; --line:#d9e2dc; --bg:#f5f3ec; --card:#fffdf7; --accent:#8b5e1f; --green:#174b36; }}
* {{ box-sizing:border-box; }}
body {{ margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; background:var(--bg); color:var(--ink); }}
header {{ padding:24px 32px; border-bottom:1px solid var(--line); background:var(--card); }}
h1 {{ margin:0 0 4px; font-size:22px; letter-spacing:-0.02em; }}
.small {{ color:var(--muted); font-size:13px; }}
main {{ max-width:1280px; margin:0 auto; padding:28px 32px 60px; }}
.banner {{ border:1px solid var(--accent); background:#fff8e9; color:#56350c; padding:12px 14px; border-radius:6px; font-size:13px; margin-bottom:20px; }}
.cards {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(180px,1fr)); gap:12px; margin-bottom:24px; }}
.card {{ background:var(--card); border:1px solid var(--line); border-radius:6px; padding:16px; }}
.label {{ font-size:11px; text-transform:uppercase; letter-spacing:.05em; color:var(--muted); }}
.value {{ font-size:24px; margin-top:6px; color:var(--green); }}
section {{ margin-top:28px; }}
h2 {{ font-size:15px; text-transform:uppercase; letter-spacing:.04em; color:var(--muted); border-bottom:1px solid var(--line); padding-bottom:8px; }}
table {{ border-collapse:collapse; width:100%; background:var(--card); font-size:13px; }}
th, td {{ border-bottom:1px solid var(--line); padding:9px 10px; text-align:left; vertical-align:top; }}
th {{ color:var(--muted); font-weight:600; }}
pre {{ background:#0f1b16; color:#def2e6; padding:16px; border-radius:6px; overflow:auto; font-size:12px; max-height:360px; }}
</style>
</head>
<body>
<header>
  <h1>Project Agora</h1>
  <div class="small">Synthetic institutional tokenised deposit network &middot; environment: {html.escape(str(data.get("environment", "")))} &middot; generated {html.escape(str(data.get("generated_at", "")))}</div>
</header>
<main>
  <div class="banner">Synthetic proof-of-concept data. Token confirmation, accounting booking, booking-centre finality and legal payment discharge are separate events. This is not a live bank, central bank money or real customer infrastructure.</div>
  <div class="cards">{card_html}</div>
  <section>
    <h2>Recent payments</h2>
    <table>
      <thead><tr><th>Transaction</th><th>Flow</th><th>State</th><th>Source</th><th>Delivery</th><th>Rejection</th></tr></thead>
      <tbody>{rows(data["payments"]["recent"], ["transaction_id", "flow", "state", "source_currency", "source_amount_minor", "delivery_currency", "delivery_amount_minor", "rejection_reason"])}</tbody>
    </table>
  </section>
  <section>
    <h2>Reconciliation runs</h2>
    <table>
      <thead><tr><th>Run</th><th>Status</th><th>Scope</th><th>Transactions</th><th>Findings</th><th>Completed</th></tr></thead>
      <tbody>{rows(data["reconciliation"]["runs"], ["id", "status", "scope", "transaction_count", "finding_count", "completed_at"])}</tbody>
    </table>
  </section>
  <section>
    <h2>Legal issuer registry</h2>
    <table>
      <thead><tr><th>Issuer</th><th>Currency</th><th>Booking centre</th><th>Notary</th><th>Auto finality</th></tr></thead>
      <tbody>{rows(data["legal_issuers"], ["id", "currency", "booking_centre_id", "notary_identity", "auto_finality"])}</tbody>
    </table>
  </section>
  <section>
    <h2>Machine-readable snapshot</h2>
    <pre>{payload}</pre>
  </section>
</main>
</body>
</html>
"""


def render_dashboard_shell() -> str:
    """An unauthenticated HTML shell that never embeds data. Data requires a bearer token."""
    shell = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Project Agora - Operations</title>
<style>
:root { --ink:#15231d; --muted:#5a6b62; --line:#d9e2dc; --bg:#f5f3ec; --card:#fffdf7; --accent:#8b5e1f; --green:#174b36; }
* { box-sizing:border-box; }
body { margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; background:var(--bg); color:var(--ink); }
header { padding:24px 32px; border-bottom:1px solid var(--line); background:var(--card); }
h1 { margin:0 0 4px; font-size:22px; }
.small { color:var(--muted); font-size:13px; }
main { max-width:1200px; margin:0 auto; padding:28px 32px 60px; }
.banner { border:1px solid var(--accent); background:#fff8e9; color:#56350c; padding:12px 14px; border-radius:6px; font-size:13px; margin-bottom:20px; }
.controls { display:flex; gap:8px; margin-bottom:20px; flex-wrap:wrap; }
input { flex:1; min-width:240px; padding:10px 12px; border:1px solid var(--line); border-radius:4px; font:inherit; }
button { padding:10px 16px; border:1px solid var(--green); background:var(--green); color:white; border-radius:4px; cursor:pointer; }
.cards { display:grid; grid-template-columns:repeat(auto-fit,minmax(180px,1fr)); gap:12px; margin-bottom:24px; }
.card { background:var(--card); border:1px solid var(--line); border-radius:6px; padding:16px; }
.label { font-size:11px; text-transform:uppercase; letter-spacing:.05em; color:var(--muted); }
.value { font-size:24px; margin-top:6px; color:var(--green); }
table { border-collapse:collapse; width:100%; background:var(--card); font-size:13px; margin:12px 0 28px; }
th, td { border-bottom:1px solid var(--line); padding:9px 10px; text-align:left; vertical-align:top; }
th { color:var(--muted); font-weight:600; }
pre { background:#0f1b16; color:#def2e6; padding:16px; border-radius:6px; overflow:auto; font-size:12px; max-height:360px; }
.error { color:#8a1c1c; font-size:13px; margin-bottom:12px; }
</style>
</head>
<body>
<header>
  <h1>Project Agora</h1>
  <div class="small">Synthetic institutional tokenised deposit network &middot; operational dashboard</div>
</header>
<main>
  <div class="banner">Synthetic proof-of-concept data. Token confirmation, accounting booking, booking-centre finality and legal payment discharge are separate events. This is not a live bank, central bank money or real customer infrastructure.</div>
  <div class="controls">
    <input id="token" type="password" autocomplete="off" placeholder="Local API bearer token (agora_...)">
    <button id="load">Load dashboard</button>
  </div>
  <div id="error" class="error"></div>
  <div id="report"></div>
</main>
<script>
const el = (tag, attrs = {}, text = "") => {
  const node = document.createElement(tag);
  Object.entries(attrs).forEach(([k, v]) => node.setAttribute(k, v));
  if (text) node.textContent = text;
  return node;
};
const esc = (v) => String(v ?? "");
function table(title, columns, rows) {
  const section = el("section");
  section.appendChild(el("h2", {}, title));
  const t = el("table");
  const thead = el("thead"); const hr = el("tr");
  columns.forEach((c) => hr.appendChild(el("th", {}, c)));
  thead.appendChild(hr); t.appendChild(thead);
  const tbody = el("tbody");
  if (!rows.length) { const tr = el("tr"); const td = el("td", {colspan: String(columns.length)}, "No records"); tr.appendChild(td); tbody.appendChild(tr); }
  rows.forEach((row) => {
    const tr = el("tr");
    columns.forEach((c) => tr.appendChild(el("td", {}, esc(row[c]))));
    tbody.appendChild(tr);
  });
  t.appendChild(tbody); section.appendChild(t);
  return section;
}
async function load() {
  const token = document.getElementById("token").value.trim();
  sessionStorage.setItem("agora_token", token);
  document.getElementById("error").textContent = "";
  const report = document.getElementById("report");
  report.replaceChildren();
  try {
    const res = await fetch("/dashboard/data", { headers: { Authorization: "Bearer " + token } });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error?.message || data.detail || "request failed");
    const cards = el("div", {class: "cards"});
    [["Payments", data.payments.total], ["Booking confirmations", data.booking_confirmations.total], ["Attestations", data.attestations.total], ["Latest reconciliation", data.reconciliation.latest_status]].forEach(([label, value]) => {
      const card = el("div", {class: "card"});
      card.appendChild(el("div", {class: "label"}, label));
      card.appendChild(el("div", {class: "value"}, String(value)));
      cards.appendChild(card);
    });
    report.appendChild(cards);
    report.appendChild(table("Recent payments", ["transaction_id","flow","state","source_currency","source_amount_minor","delivery_currency","delivery_amount_minor","rejection_reason"], data.payments.recent));
    report.appendChild(table("Reconciliation runs", ["id","status","scope","transaction_count","finding_count","completed_at"], data.reconciliation.runs));
    report.appendChild(table("Legal issuer registry", ["id","currency","booking_centre_id","notary_identity","auto_finality"], data.legal_issuers));
    const raw = el("section"); raw.appendChild(el("h2", {}, "Machine-readable snapshot"));
    raw.appendChild(el("pre", {}, JSON.stringify(data, null, 2))); report.appendChild(raw);
    document.getElementById("token").value = "";
  } catch (err) {
    document.getElementById("error").textContent = String(err.message || err);
  }
}
document.getElementById("load").addEventListener("click", load);
document.getElementById("token").value = sessionStorage.getItem("agora_token") || "";
</script>
</body>
</html>
"""
    return shell.replace("<style>", "<style>\n" + NAV_CSS, 1).replace(
        "</header>", render_nav("dashboard") + "\n</header>", 1
    )
