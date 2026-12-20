"""Shared HTML shell for the browser-based operations tools.

Design read: this is a dense institutional operations explorer for audit and
payment operators, with a trust-first warm-paper/green visual language. It uses
native CSS and SVG rather than a landing-page framework or motion system.
"""

from __future__ import annotations

import html

NAV_ITEMS = (
    ("dashboard", "/dashboard", "Operations"),
    ("explorer", "/explorer", "Explorer"),
    ("platform", "/platform", "Platform map"),
    ("docs", "/docs", "API docs"),
)

NAV_CSS = """
.topnav { display:flex; gap:4px; flex-wrap:wrap; align-items:center; margin-top:14px; }
.topnav a { color:var(--muted, #5a6b62); text-decoration:none; padding:7px 10px; border:1px solid transparent; border-radius:4px; font-size:13px; font-weight:600; }
.topnav a:hover { color:var(--ink, #15231d); border-color:var(--line, #d9e2dc); background:var(--card, #fffdf7); }
.topnav a[aria-current="page"] { color:var(--green, #174b36); border-color:var(--line, #d9e2dc); background:var(--card, #fffdf7); }
.topnav a:focus-visible { outline:2px solid var(--accent, #8b5e1f); outline-offset:2px; }
"""

PAGE_CSS = """
:root {
  --ink:#15231d; --muted:#5a6b62; --line:#d9e2dc; --bg:#f5f3ec; --card:#fffdf7;
  --accent:#8b5e1f; --green:#174b36; --green-soft:#e7f1eb; --gold-soft:#fbf1dc;
  --red:#8a1c1c; --red-soft:#f8e4e1; --blue:#385a78; --blue-soft:#e8eef4; --neutral-soft:#eceee9;
}
* { box-sizing:border-box; }
html { color-scheme:light; }
body { margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; background:var(--bg); color:var(--ink); line-height:1.45; }
[hidden], .hidden { display:none !important; }
a { color:var(--green); text-underline-offset:2px; }
a:hover { color:var(--accent); }
a:focus-visible, button:focus-visible, input:focus-visible, select:focus-visible, summary:focus-visible { outline:2px solid var(--accent); outline-offset:2px; }
.skip-link { position:absolute; left:12px; top:-60px; z-index:10; padding:9px 12px; background:var(--ink); color:#fff; border-radius:4px; }
.skip-link:focus { top:12px; }
header.site-head { padding:20px clamp(16px,3vw,32px); border-bottom:1px solid var(--line); background:var(--card); }
.head-row { display:flex; flex-wrap:wrap; justify-content:space-between; gap:12px 24px; align-items:flex-start; }
.site-head h1 { margin:0 0 4px; font-size:22px; letter-spacing:-.01em; }
.subtitle { margin:0; color:var(--muted); font-size:13px; }
main { max-width:1440px; margin:0 auto; padding:26px clamp(16px,3vw,32px) 64px; }
h2 { margin:26px 0 10px; font-size:18px; letter-spacing:-.005em; }
h3 { margin:16px 0 8px; font-size:15px; }
p { margin:0 0 10px; }
.small, .hint { color:var(--muted); font-size:12.5px; }
.banner { border:1px solid var(--accent); background:#fff8e9; color:#56350c; padding:11px 14px; border-radius:6px; font-size:13px; margin:0 0 18px; }
.card { background:var(--card); border:1px solid var(--line); border-radius:6px; padding:16px; }
.section { margin-top:24px; }
.section-head { display:flex; flex-wrap:wrap; gap:8px 16px; align-items:baseline; justify-content:space-between; margin:24px 0 10px; }
.section-head h2 { margin:0; }
.btn { display:inline-flex; align-items:center; justify-content:center; gap:6px; padding:9px 14px; border:1px solid var(--green); background:var(--green); color:#fff; border-radius:4px; font:inherit; font-weight:650; font-size:13px; cursor:pointer; text-decoration:none; white-space:nowrap; }
.btn:hover { background:#0f3b2a; color:#fff; }
.btn.secondary { background:var(--card); color:var(--green); }
.btn.secondary:hover { background:var(--green-soft); color:var(--green); }
.btn.ghost { background:transparent; color:var(--muted); border-color:var(--line); }
.btn.ghost:hover { color:var(--ink); background:var(--card); }
.btn.small { padding:6px 9px; font-size:12px; }
.btn[disabled] { opacity:.55; cursor:wait; }
.btn-row { display:flex; gap:8px; flex-wrap:wrap; align-items:center; }
input, select { font:inherit; color:var(--ink); background:#fff; border:1px solid var(--line); border-radius:4px; padding:9px 10px; min-width:0; }
input::placeholder { color:#78857e; }
label { display:block; margin:0 0 5px; font-size:12px; font-weight:700; letter-spacing:.01em; }
.field { margin-bottom:12px; }
.control-row { display:flex; flex-wrap:wrap; gap:8px; align-items:center; }
.control-row input { flex:1; min-width:220px; }
.mono, code, pre { font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,"Liberation Mono",monospace; }
code { background:var(--neutral-soft); padding:1px 4px; border-radius:3px; font-size:.92em; }
.hash { word-break:break-all; overflow-wrap:anywhere; }
.muted { color:var(--muted); }
.error-line { color:var(--red); background:var(--red-soft); border:1px solid #e6b9b4; border-radius:4px; padding:9px 11px; font-size:13px; margin:10px 0; }
.notice { background:var(--neutral-soft); border:1px solid var(--line); border-radius:4px; padding:9px 11px; font-size:13px; color:var(--ink); }
.status { min-height:20px; color:var(--muted); font-size:13px; margin:8px 0; }
.status[data-tone="ok"] { color:var(--green); }
.status[data-tone="warn"] { color:var(--accent); }
.status[data-tone="bad"] { color:var(--red); }
.status[data-tone="load"]::before { content:""; display:inline-block; width:8px; height:8px; border:2px solid var(--muted); border-top-color:transparent; border-radius:50%; margin-right:7px; vertical-align:-1px; animation:spin .9s linear infinite; }
@keyframes spin { to { transform:rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { *, *::before, *::after { animation:none !important; transition:none !important; scroll-behavior:auto !important; } }
.pill { display:inline-flex; align-items:center; gap:5px; padding:2px 7px; border-radius:999px; border:1px solid var(--line); background:var(--neutral-soft); color:var(--ink); font-size:11px; font-weight:700; white-space:nowrap; }
.pill.ok { background:var(--green-soft); border-color:#b9d4c5; color:var(--green); }
.pill.warn { background:var(--gold-soft); border-color:#e3cfa7; color:#56350c; }
.pill.bad { background:var(--red-soft); border-color:#e6b9b4; color:var(--red); }
.pill.info { background:var(--blue-soft); border-color:#c5d4e1; color:var(--blue); }
.pill.sim { background:var(--neutral-soft); border-color:var(--line); color:var(--muted); }
.table-wrap { overflow-x:auto; border:1px solid var(--line); border-radius:6px; background:var(--card); margin:8px 0 18px; }
table { border-collapse:collapse; width:100%; min-width:720px; font-size:13px; font-variant-numeric:tabular-nums; }
caption { text-align:left; padding:11px 12px; font-weight:700; color:var(--ink); border-bottom:1px solid var(--line); }
th, td { border-bottom:1px solid var(--line); padding:9px 11px; text-align:left; vertical-align:top; }
th { color:var(--muted); font-size:11px; text-transform:uppercase; letter-spacing:.045em; font-weight:750; background:#fcfaf3; }
tr:last-child td { border-bottom:0; }
td .pill { margin:1px 0; }
dl.kv { display:grid; grid-template-columns:minmax(150px, 200px) minmax(0,1fr); gap:7px 16px; margin:0; font-size:13px; }
dl.kv dt { color:var(--muted); }
dl.kv dd { margin:0; min-width:0; overflow-wrap:anywhere; }
.kv-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(230px,1fr)); gap:10px 18px; margin:0; font-size:13px; }
.kv-grid div { min-width:0; }
.kv-grid dt { color:var(--muted); font-size:11px; text-transform:uppercase; letter-spacing:.035em; font-weight:700; }
.kv-grid dd { margin:3px 0 0; overflow-wrap:anywhere; }
.empty { padding:16px; border:1px dashed var(--line); border-radius:6px; color:var(--muted); background:rgba(255,253,247,.6); font-size:13px; }
.chips { display:flex; flex-wrap:wrap; gap:6px; }
.chip { display:inline-flex; align-items:center; padding:2px 7px; background:var(--neutral-soft); border:1px solid var(--line); border-radius:4px; font-size:11.5px; color:var(--ink); }
details { border:1px solid var(--line); border-radius:4px; padding:8px 10px; background:var(--card); }
details summary { cursor:pointer; color:var(--green); font-weight:650; font-size:13px; }
details[open] summary { margin-bottom:8px; }
pre { margin:0; padding:12px; background:#0f1b16; color:#def2e6; border-radius:4px; overflow:auto; font-size:11.5px; line-height:1.45; max-height:400px; }
.toolbar { display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:10px; margin:0 0 16px; }
.toolbar h2 { margin:0; }
.toolbar-actions { display:flex; flex-wrap:wrap; gap:6px; }
.access-panel { background:var(--card); border:1px solid var(--line); border-radius:6px; padding:18px; max-width:760px; }
.access-panel h2 { margin:0 0 6px; }
.footer-note { margin-top:36px; padding-top:16px; border-top:1px solid var(--line); color:var(--muted); font-size:12px; }
@media (max-width: 700px) {
  .site-head h1 { font-size:20px; }
  dl.kv { grid-template-columns:1fr; }
}
"""


def render_nav(active: str = "") -> str:
    parts = ['<nav class="topnav" aria-label="Primary navigation">']
    for key, href, label in NAV_ITEMS:
        current = ' aria-current="page"' if key == active else ""
        parts.append(f'<a href="{html.escape(href, quote=True)}"{current}>{html.escape(label)}</a>')
    parts.append("</nav>")
    return "".join(parts)


def render_page(
    *,
    title: str,
    subtitle: str,
    active: str,
    body: str,
    css: str = "",
    script: str = "",
) -> str:
    escaped_title = html.escape(title)
    escaped_subtitle = html.escape(subtitle)
    return (
        "<!doctype html>\n"
        '<html lang="en">\n<head>\n'
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
        f"<title>{escaped_title} - Project Agora</title>\n"
        f"<style>{PAGE_CSS}{NAV_CSS}{css}</style>\n"
        "</head>\n<body>\n"
        '<a class="skip-link" href="#content">Skip to content</a>\n'
        '<header class="site-head"><div class="head-row"><div>'
        f'<h1>Project Agora</h1><p class="subtitle">{escaped_subtitle}</p>'
        "</div>"
        f"{render_nav(active)}"
        "</div></header>\n"
        f'<main id="content">\n{body}\n</main>\n'
        f"<script>\n{script}\n</script>\n"
        "</body>\n</html>\n"
    )
