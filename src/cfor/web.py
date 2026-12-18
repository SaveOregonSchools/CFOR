import csv
import importlib
import io
import os
import pkgutil
import re
import sys
import traceback
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

from flask import Flask, Response, redirect, render_template_string, request, url_for

from cfor.module_help import get_module_help


app = Flask(__name__)

PLUGIN_PACKAGE = "cfor.queries"
PLUGIN_DIR = Path(__file__).parent / "queries"
DEFAULT_PORT = 5180
SOURCE_URL = "https://github.com/SaveOregonSchools/CFOR"
LICENSE_URL = f"{SOURCE_URL}/blob/main/LICENSE"
TRADEMARKS_URL = f"{SOURCE_URL}/blob/main/TRADEMARKS.md"
ORGANIZATION_URL = "https://www.saveoregonschools.com"

REGISTRY = {}
PLUGIN_FINGERPRINT = None
LAST_RESULT = {
    "qkey": None,
    "form": None,
    "headers": None,
    "rows": None,
}


def plugin_fingerprint():
    """Return a cheap signature of the query modules for automatic reloading."""
    return tuple(
        sorted(
            (path.name, path.stat().st_mtime_ns)
            for path in PLUGIN_DIR.glob("*.py")
            if not path.name.startswith("_")
        )
    )


def load_plugins():
    """Load all valid query modules from the queries package."""
    loaded = {}
    for info in pkgutil.iter_modules([str(PLUGIN_DIR)]):
        if info.name.startswith("_"):
            continue

        module_name = f"{PLUGIN_PACKAGE}.{info.name}"
        try:
            if module_name in sys.modules:
                mod = importlib.reload(sys.modules[module_name])
            else:
                mod = importlib.import_module(module_name)

            required = ["META", "render_fields", "run", "export_rows"]
            if all(hasattr(mod, name) for name in required):
                loaded[mod.META["key"]] = mod
        except Exception as exc:
            print(f"Failed to load query module {module_name}: {exc}", file=sys.stderr)
            traceback.print_exc()

    return loaded


def ensure_registry():
    global PLUGIN_FINGERPRINT, REGISTRY

    current_fingerprint = plugin_fingerprint()
    if not REGISTRY or current_fingerprint != PLUGIN_FINGERPRINT:
        REGISTRY = load_plugins()
        PLUGIN_FINGERPRINT = current_fingerprint


def load_app_metadata():
    from cfor.common import connect_ro

    metadata = {
        "source_data": "Oregon Secretary of State",
        "obtained_via": "Public Records Request",
        "date": "January 28, 2026",
        "earliest_transaction": "",
        "latest_transaction": "",
        "penalty_notice_count": 0,
        "penalty_coverage_start": "",
        "penalty_coverage_end": "",
        "penalty_source_url": (
            "https://data.oregon.gov/Administrative/"
            "Campaign-Finance-Penalty-Notices/fku5-vh2b"
        ),
    }
    conn = None

    try:
        conn = connect_ro()
        row = conn.execute(
            """
            SELECT MIN(tran_date_iso), MAX(tran_date_iso)
            FROM transactions
            """
        ).fetchone()
        if row:
            metadata["earliest_transaction"] = row[0] or ""
            metadata["latest_transaction"] = row[1] or ""
        penalty_row = conn.execute(
            """
            SELECT COUNT(*), MIN(final_order_date), MAX(final_order_date)
            FROM campaign_finance_penalties
            """
        ).fetchone()
        if penalty_row:
            metadata["penalty_notice_count"] = int(penalty_row[0] or 0)
            metadata["penalty_coverage_start"] = penalty_row[1] or ""
            metadata["penalty_coverage_end"] = penalty_row[2] or ""
    except Exception:
        pass
    finally:
        if conn is not None:
            conn.close()

    return metadata


APP_METADATA = load_app_metadata()

BASE_CSS = """
  :root {
    --border: #d8dde6;
    --ink: #202733;
    --muted: #647084;
    --panel: #f7f9fc;
    --primary: #1c78a6;
    --primary-dark: #125f85;
  }
  * { box-sizing: border-box; }
  body {
    font-family: system-ui, Segoe UI, Arial, sans-serif;
    color: var(--ink);
    max-width: 1400px;
    min-height: 100vh;
    margin: 0 auto;
    padding: 18px 24px 0;
    display: flex;
    flex-direction: column;
  }
  main { flex: 1; }
  a { color: var(--primary); }
  .site-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    padding-bottom: 14px;
    border-bottom: 1px solid var(--border);
  }
  .title-wrap {
    display: flex;
    align-items: center;
    gap: 10px;
    min-width: 0;
  }
  h1 { margin: 0; font-size: 26px; line-height: 1.15; }
  h2 { margin-top: 24px; }
  .home-link {
    width: 34px;
    height: 34px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    border: 1px solid var(--border);
    border-radius: 6px;
    color: var(--primary-dark);
    background: #fff;
    flex: 0 0 auto;
  }
  .home-link:hover { background: var(--panel); }
  .home-link svg { width: 20px; height: 20px; }
  .brand-link { display: inline-flex; flex: 0 0 auto; }
  .brand-logo { width: 118px; height: auto; flex: 0 0 auto; }
  .footer {
    margin-top: 32px;
    padding: 18px 0;
    border-top: 1px solid var(--border);
    color: var(--muted);
    font-size: 13px;
    text-align: center;
  }
  .home-overview {
    display: grid;
    grid-template-columns: minmax(260px, 1fr) minmax(500px, 2fr);
    gap: 24px;
    align-items: start;
    max-width: 1100px;
    margin-top: 24px;
  }
  .home-title-row {
    display: flex;
    align-items: baseline;
    gap: 14px;
    flex-wrap: wrap;
    margin: 0;
  }
  .home-title-row h2 { margin: 0; }
  .home-title-row .note { margin: 0; }
  .data-card {
    margin: 0;
    padding: 14px 16px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--panel);
  }
  .data-card h3 { margin: 0 0 10px; font-size: 18px; }
  .data-details {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
    gap: 8px 18px;
    font-size: 13px;
  }
  .data-label { color: var(--muted); }
  .module-section { max-width: 900px; margin-top: 26px; }
  .module-section h3 { margin: 0 0 8px; font-size: 18px; }
  .module-list { display: grid; gap: 10px; }
  .module-row {
    display: grid;
    grid-template-columns: minmax(230px, 310px) 1fr;
    gap: 14px;
    align-items: center;
    padding: 10px 0;
    border-bottom: 1px solid #eef1f5;
  }
  .module-button,
  button {
    border: 1px solid var(--primary-dark);
    background: var(--primary);
    color: #fff;
    border-radius: 6px;
    padding: 8px 12px;
    font: inherit;
    font-weight: 650;
    cursor: pointer;
    text-decoration: none;
    text-align: center;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    min-height: 36px;
  }
  .module-button:hover,
  button:hover { background: var(--primary-dark); }
  button.secondary {
    color: var(--primary-dark);
    background: #fff;
    border-color: var(--border);
  }
  button.secondary:hover { background: var(--panel); }
  .description { color: var(--muted); line-height: 1.35; }
  .query-title-row {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 18px;
    margin-top: 22px;
  }
  .query-title-row h2 { margin: 0 0 6px; }
  .query-title-row p { margin: 0; max-width: 1000px; line-height: 1.45; }
  .help-button { flex: 0 0 auto; gap: 6px; }
  .help-button-icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 20px;
    height: 20px;
    border: 1px solid currentColor;
    border-radius: 50%;
    font-size: 13px;
    line-height: 1;
  }
  .help-dialog {
    width: min(820px, calc(100vw - 32px));
    max-height: min(86vh, 900px);
    padding: 0;
    color: var(--ink);
    background: #fff;
    border: 1px solid var(--border);
    border-radius: 12px;
    box-shadow: 0 18px 60px rgba(22, 36, 48, .28);
  }
  .help-dialog::backdrop { background: rgba(20, 30, 40, .48); }
  .help-dialog-shell { display: flex; flex-direction: column; max-height: inherit; }
  .help-dialog-header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 16px;
    padding: 20px 22px 15px;
    border-bottom: 1px solid var(--border);
    background: var(--panel);
  }
  .help-dialog-header h2 { margin: 2px 0 0; font-size: 23px; }
  .help-dialog-header .eyebrow { text-transform: uppercase; letter-spacing: .08em; }
  .help-close { min-height: 34px; padding: 5px 10px; }
  .help-dialog-body { padding: 18px 22px 22px; overflow-y: auto; }
  .help-summary { margin: 0 0 20px; font-size: 17px; line-height: 1.5; }
  .help-section { margin-top: 22px; }
  .help-section h3 { margin: 0 0 8px; font-size: 18px; }
  .help-section ul { margin: 7px 0 0; padding-left: 22px; }
  .help-section li { margin: 6px 0; line-height: 1.45; }
  .help-examples { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
  .help-example {
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 14px;
    background: var(--panel);
  }
  .help-example h4 { margin: 0 0 9px; font-size: 16px; }
  .help-example b { display: block; margin-top: 9px; }
  .help-example ul { margin-top: 5px; }
  .help-example p { margin: 5px 0 0; line-height: 1.45; }
  .help-caution { border-left: 4px solid #d3a400; padding-left: 12px; }
  .note { color: var(--muted); }
  .row { margin: 10px 0; }
  .toolbar { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
  .query-card {
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 14px;
    background: var(--panel);
  }
  table { border-collapse: collapse; width: 100%; font-size: 13px; }
  th, td {
    text-align: left;
    padding: 6px 8px;
    border-bottom: 1px solid #eee;
    vertical-align: top;
  }
  thead th {
    position: sticky;
    top: 0;
    background: #f6f6f6;
    border-bottom: 1px solid #ddd;
    z-index: 1;
  }
  input, select, textarea, button { font: inherit; }
  textarea { width: 100%; }
  input[type="text"], input[type="number"], input[type="date"], select { padding: 4px 6px; }
  .err {
    background: #ffecec;
    border: 1px solid #f5b5b5;
    padding: 8px;
    white-space: pre-wrap;
    margin: 10px 0;
  }
  .success {
    background: #eaf7ed;
    border: 1px solid #9ccca8;
    padding: 8px;
    border-radius: 6px;
  }
  .dashboard-link {
    margin-top: 22px;
    display: inline-flex;
    align-items: center;
    gap: 8px;
    padding: 10px 14px;
    border: 1px solid var(--primary-dark);
    border-radius: 7px;
    background: var(--primary);
    color: #fff;
    font-weight: 700;
    text-decoration: none;
  }
  .dashboard-link:hover { background: var(--primary-dark); }
  .case-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(250px, 1fr));
    gap: 14px;
    margin: 16px 0 24px;
  }
  .case-card, .finding-card, .stat-card {
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 14px;
    background: #fff;
  }
  .case-card h3, .finding-card h3 { margin: 0 0 8px; }
  .case-card p { margin: 6px 0; }
  .case-meta, .eyebrow { color: var(--muted); font-size: 13px; }
  .status-pill, .label-pill {
    display: inline-block;
    padding: 2px 8px;
    border-radius: 999px;
    background: #e9f3f8;
    color: var(--primary-dark);
    font-size: 12px;
    font-weight: 700;
  }
  .stats-row { display: flex; flex-wrap: wrap; gap: 10px; margin: 16px 0; }
  .stat-card { min-width: 145px; }
  .stat-card b { display: block; font-size: 22px; }
  .case-form { display: grid; gap: 10px; }
  .case-form label { display: grid; gap: 3px; }
  .case-form input[type="text"], .case-form select, .case-form textarea { width: 100%; }
  .split-view {
    display: grid;
    grid-template-columns: minmax(280px, 0.8fr) minmax(500px, 1.8fr);
    gap: 18px;
    align-items: start;
  }
  .panel {
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 14px;
    margin: 16px 0;
    background: var(--panel);
  }
  .panel h2, .panel h3 { margin-top: 0; }
  .money-network { width: 100%; min-height: 320px; background: #fff; border-radius: 6px; }
  .money-network line { stroke: #6d91a4; opacity: .72; }
  .money-network marker path { fill: #6d91a4; }
  .network-node circle { fill: #e9f3f8; stroke: var(--primary-dark); stroke-width: 2; }
  .network-node text { text-anchor: middle; font-size: 11px; pointer-events: none; }
  .network-node .node-id { fill: var(--muted); font-size: 10px; }
  .finding-card { margin: 12px 0; }
  .finding-card.is-excluded { background: #f3f3f3; opacity: .82; }
  .finding-details { line-height: 1.45; }
  .ai-brief { white-space: pre-wrap; background: #f8fbfd; border-left: 4px solid var(--primary); padding: 12px; }
  .empty-state { color: var(--muted); font-style: italic; }
  .report-note { padding: 10px; background: #fff8d6; border: 1px solid #e6d37a; }
  .sql-result-heading {
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
    margin: 24px 0 8px;
  }
  .sql-result-heading h3 { margin: 0; }
  .sql-box {
    margin: 0 0 14px;
    padding: 12px;
    overflow: auto;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: #f7f7f8;
    color: #17202b;
    font-family: ui-monospace, SFMono-Regular, Consolas, "Liberation Mono", monospace;
    font-size: 13px;
    line-height: 1.45;
  }
  .review-form {
    display: grid;
    gap: 5px;
    min-width: 210px;
  }
  .review-form label { display: grid; gap: 2px; color: var(--muted); }
  .review-form input, .review-form select { width: 100%; }
  .review-form button { min-height: 30px; padding: 4px 8px; }
  .hint { color: var(--muted); font-size: 90%; margin-top: 4px; }
  .running-msg {
    display: none;
    margin: 10px 0;
    padding: 10px;
    background: #fff8d6;
    border: 1px solid #e6d37a;
    border-radius: 6px;
    font-weight: 600;
  }
  body.is-running .running-msg { display: block; }
  body.is-running button { opacity: 0.6; cursor: not-allowed; }
  @media (max-width: 900px) {
    .home-overview { grid-template-columns: 1fr; gap: 16px; }
    .split-view { grid-template-columns: 1fr; }
  }
  @media (max-width: 700px) {
    body { padding: 14px 14px 0; }
    .site-header { align-items: flex-start; }
    .brand-logo { width: 88px; }
    h1 { font-size: 22px; }
    .home-title-row { gap: 6px 12px; }
    .module-row { grid-template-columns: 1fr; gap: 6px; }
    .module-button { justify-content: center; }
    .query-title-row { align-items: flex-start; flex-direction: column; gap: 10px; }
    .help-examples { grid-template-columns: 1fr; }
    .help-dialog-header, .help-dialog-body { padding-left: 16px; padding-right: 16px; }
  }
"""

HOME_ICON = """
<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor"
     stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
  <path d="M3 11.5 12 4l9 7.5"></path>
  <path d="M5 10.5V20h5v-5h4v5h5v-9.5"></path>
</svg>
"""

LAYOUT_START = """
<!doctype html>
<title>{{ title or "CFOR - Query Console" }}</title>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>{{ css | safe }}</style>

<body>
<header class="site-header">
  <div class="title-wrap">
    {% if show_home_icon %}
      <a class="home-link" href="{{ url_for('home') }}" aria-label="Home" title="Home">{{ home_icon | safe }}</a>
    {% endif %}
    <h1>Oregon Campaign Finance &mdash; Query Console</h1>
  </div>
  <a class="brand-link" href="{{ organization_url }}" aria-label="Save Oregon Schools website">
    <img class="brand-logo" src="{{ url_for('static', filename='save-oregon-schools-logo.png') }}" alt="Save Oregon Schools">
  </a>
</header>
<main>
"""

LAYOUT_END = """
</main>
<footer class="footer">
  Copyright &copy; {{ year }} Save Oregon Schools, LLC.
  <a href="{{ organization_url }}">www.saveoregonschools.com</a>
  |
  <a href="{{ source_url }}">Source code</a>
  |
  <a href="{{ license_url }}">AGPLv3 license</a>
  |
  <a href="{{ trademarks_url }}">Trademark notice</a>
</footer>
</body>
"""

HOME_HTML = LAYOUT_START + """
<div class="home-overview">
  <div class="home-title-row">
    <h2>Home</h2>
    <p class="note">Select a query module from the list below</p>
  </div>

  <section class="data-card" aria-labelledby="data-details-heading">
    <h3 id="data-details-heading">About the data</h3>
    <div class="data-details">
      <div><span class="data-label">Source data:</span> <b>{{ app_metadata.source_data }}</b></div>
      <div><span class="data-label">Obtained via:</span> <b>{{ app_metadata.obtained_via }}</b></div>
      <div><span class="data-label">Data received:</span> <b>{{ app_metadata.date }}</b></div>
      <div><span class="data-label">Transaction coverage:</span> <b>{{ app_metadata.earliest_transaction }} through {{ app_metadata.latest_transaction }}</b></div>
      {% if app_metadata.penalty_notice_count %}
        <div><span class="data-label">Penalty notices:</span> <b>{{ "{:,}".format(app_metadata.penalty_notice_count) }} final-order cases</b></div>
        <div><span class="data-label">Penalty final orders:</span> <b>{{ app_metadata.penalty_coverage_start }} through {{ app_metadata.penalty_coverage_end }}</b></div>
        <div><span class="data-label">Penalty source:</span> <b><a href="{{ app_metadata.penalty_source_url }}">Oregon Open Data</a></b></div>
      {% endif %}
    </div>
  </section>
</div>

<section class="module-section" aria-labelledby="query-modules-heading">
  <a class="dashboard-link" href="{{ url_for('investigations') }}">Open Investigation Dashboard</a>
  <h3 id="query-modules-heading">Available Query Modules</h3>
  {% if modules %}
    <div class="module-list">
      {% for item in modules %}
        <div class="module-row">
          <a class="module-button" href="{{ item.href }}">{{ item.label }}</a>
          <div class="description">{{ item.description }}</div>
        </div>
      {% endfor %}
    </div>
  {% else %}
    <div class="err"><b>No query modules loaded.</b> Make sure the query package is available.</div>
  {% endif %}
</section>
""" + LAYOUT_END

INVESTIGATIONS_HTML = LAYOUT_START + """
<div class="toolbar" style="margin-top:24px; justify-content:space-between;">
  <div><h2 style="margin:0;">Investigation Dashboard</h2>
    <p class="note">Organize saved pattern leads, record decisions, and export evidence.</p>
  </div>
</div>

{% if request.args.get('created') %}<p class="success">Investigation created.</p>{% endif %}
<section class="panel">
  <h3>Start a case</h3>
  <form method="post" action="{{ url_for('create_investigation_route') }}" class="case-form">
    <label>Name<input type="text" name="name" maxlength="120" required placeholder="Example: 2026 committee transfer review"></label>
    <label>Scope or working question<textarea name="summary" rows="3" maxlength="4000" placeholder="What are you trying to understand?"></textarea></label>
    <div><button type="submit">Create investigation</button></div>
  </form>
</section>

<h3>Cases</h3>
{% if investigations %}
  <div class="case-grid">
    {% for item in investigations %}
      <article class="case-card">
        <div class="eyebrow"><span class="status-pill">{{ item.status }}</span></div>
        <h3><a href="{{ url_for('investigation_case', key=item.investigation_key) }}">{{ item.name }}</a></h3>
        <p>{{ item.summary or 'No scope note yet.' }}</p>
        <p class="case-meta">
          {{ item.finding_count }} finding(s) &middot;
          {{ item.follow_up_count or 0 }} follow-up &middot;
          {{ item.excluded_count or 0 }} excluded
        </p>
      </article>
    {% endfor %}
  </div>
{% else %}
  <p class="empty-state">No investigations have been created yet. Saving a detector finding also creates one automatically.</p>
{% endif %}

<section class="panel">
  <h3>Detector feedback</h3>
  <p class="note">These counts summarize your review judgments. CFOR does not automatically retune a detector until there is enough reviewed evidence to evaluate the change.</p>
  {% if feedback %}
    <div style="overflow:auto;"><table>
      <thead><tr><th>Pattern</th><th>Reviewed</th><th>Useful / follow-up</th><th>Explained</th><th>False positives</th><th>Excluded</th><th>False-positive rate</th></tr></thead>
      <tbody>{% for row in feedback %}<tr>
        <td>{{ row.pattern_type }}</td><td>{{ row.reviewed_count }}</td><td>{{ row.useful_count }}</td>
        <td>{{ row.explained_count }}</td><td>{{ row.false_positive_count }}</td><td>{{ row.excluded_count }}</td><td>{{ row.false_positive_pct }}%</td>
      </tr>{% endfor %}</tbody>
    </table></div>
  {% else %}<p class="empty-state">Feedback metrics will appear after findings are labeled or excluded.</p>{% endif %}
</section>
""" + LAYOUT_END

CASE_HTML = LAYOUT_START + """
<div class="toolbar" style="margin-top:24px; justify-content:space-between;">
  <div>
    <div class="eyebrow"><a href="{{ url_for('investigations') }}">Investigation Dashboard</a> / {{ case.investigation.status }}</div>
    <h2 style="margin:4px 0;">{{ case.investigation.name }}</h2>
    <p class="note">{{ case.investigation.summary or 'No scope note yet.' }}</p>
  </div>
  <div class="toolbar">
    <a class="module-button" href="{{ url_for('investigation_evidence', key=case.investigation.investigation_key) }}">Evidence CSV</a>
    <a class="module-button" href="{{ url_for('investigation_report', key=case.investigation.investigation_key) }}">Printable report</a>
  </div>
</div>
{% if request.args.get('saved') %}<p class="success">Changes saved.</p>{% endif %}
{% if request.args.get('error') %}<div class="err">{{ request.args.get('error') }}</div>{% endif %}

<div class="stats-row">
  <div class="stat-card"><b>{{ case.active_findings }}</b><span>active findings</span></div>
  <div class="stat-card"><b>{{ case.excluded_findings }}</b><span>excluded findings</span></div>
  <div class="stat-card"><b>{{ case.transactions|length }}</b><span>evidence rows</span></div>
  <div class="stat-card"><b>${{ "{:,.2f}".format(case.total_amount) }}</b><span>attached transaction value</span></div>
  <div class="stat-card"><b>{{ case.penalties|length }}</b><span>penalty records</span></div>
</div>

<div class="split-view">
  <section class="panel">
    <h3>Case details</h3>
    <form method="post" action="{{ url_for('update_investigation_route', key=case.investigation.investigation_key) }}" class="case-form">
      <label>Name<input type="text" name="name" maxlength="120" required value="{{ case.investigation.name }}"></label>
      <label>Status<select name="status">{% for status in ['open','paused','closed'] %}<option value="{{ status }}" {% if case.investigation.status == status %}selected{% endif %}>{{ status }}</option>{% endfor %}</select></label>
      <label>Scope or working question<textarea name="summary" rows="5" maxlength="4000">{{ case.investigation.summary or '' }}</textarea></label>
      <div><button type="submit">Save case</button></div>
    </form>
  </section>
  <section class="panel">
    <h3>Attached money movement</h3>
    <p class="hint">Arrows show direction. Line width represents the total value of attached evidence, not all transactions involving a committee.</p>
    {{ case.network_svg | safe }}
  </section>
</div>

<section class="panel">
  <h3>Timeline</h3>
  {% if case.timeline %}<div style="overflow:auto; max-height:480px;"><table>
    <thead><tr><th>Date</th><th>Event</th><th>ID</th><th>Description</th><th>Amount</th><th>Detail</th></tr></thead>
    <tbody>{% for row in case.timeline %}<tr><td>{{ row.date }}</td><td>{{ row.event_type }}</td><td>{{ row.identifier }}</td><td>{{ row.description }}</td><td>${{ "{:,.2f}".format(row.amount) }}</td><td>{{ row.detail }}</td></tr>{% endfor %}</tbody>
  </table></div>{% else %}<p class="empty-state">No transaction or penalty evidence is attached yet.</p>{% endif %}
</section>

<section aria-labelledby="findings-heading">
  <h2 id="findings-heading">Findings</h2>
  {% for finding in case.findings %}
    <article class="finding-card {% if finding.excluded %}is-excluded{% endif %}">
      <div class="eyebrow"><span class="label-pill">{{ finding.review_label }}</span> &middot; {{ finding.source_module }} &middot; score {{ finding.interest_score if finding.interest_score is not none else 'not scored' }}</div>
      <h3>{{ finding.pattern_type }}</h3>
      <p class="finding-details">{{ finding.explanation }}</p>
      <p class="case-meta">Dates: {{ finding.first_date }} through {{ finding.last_date }}<br>Committees: {{ finding.committee_ids }}<br>Transactions: {{ finding.transaction_ids or 'None attached' }}</p>
      <form method="post" action="{{ url_for('update_review_route', finding_id=finding.finding_id) }}" class="case-form">
        <input type="hidden" name="investigation_name" value="{{ case.investigation.name }}">
        <label>Review label<select name="review_label">{% for value, label in review_labels.items() %}<option value="{{ value }}" {% if finding.review_label == value %}selected{% endif %}>{{ label }}</option>{% endfor %}</select></label>
        <label>Investigator notes<textarea name="notes" rows="3" maxlength="4000">{{ finding.notes or '' }}</textarea></label>
        <label><span><input type="checkbox" name="excluded" value="1" {% if finding.excluded %}checked{% endif %}> Exclude this exact finding from future detector results</span></label>
        <label>Exclusion reason<input type="text" name="exclusion_reason" maxlength="1000" value="{{ finding.exclusion_reason or '' }}" placeholder="Why should this exact result be suppressed?"></label>
        <div><button type="submit">Save review</button></div>
      </form>
      {% if finding.ai_summary %}<h4>Local AI evidence brief</h4><div class="ai-brief">{{ finding.ai_summary }}</div><p class="case-meta">Model: {{ finding.ai_model }} &middot; generated {{ finding.ai_generated_at }}</p>{% endif %}
      <form method="post" action="{{ url_for('ai_brief_route', finding_id=finding.finding_id) }}" style="margin-top:10px;">
        <button type="submit" class="secondary">{{ 'Regenerate' if finding.ai_summary else 'Generate' }} local AI evidence brief</button>
      </form>
    </article>
  {% else %}<p class="empty-state">This investigation has no saved findings yet.</p>{% endfor %}
</section>
""" + LAYOUT_END

REPORT_HTML = """
<!doctype html><title>{{ case.investigation.name }} - CFOR Evidence Report</title>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<style>{{ css | safe }} @media print {.no-print{display:none} body{max-width:none;padding:0}.panel{break-inside:avoid}}</style>
<body><main>
<div class="no-print toolbar"><a href="{{ url_for('investigation_case', key=case.investigation.investigation_key) }}">Back to case</a><button onclick="window.print()">Print</button></div>
<h1>CFOR Evidence Report</h1><h2>{{ case.investigation.name }}</h2>
<p><b>Status:</b> {{ case.investigation.status }}<br><b>Scope:</b> {{ case.investigation.summary or 'Not recorded' }}<br><b>Generated:</b> {{ generated_at }}</p>
<p class="report-note"><b>Research aid:</b> Detector observations and interest scores identify records for human review. They are not legal conclusions. Penalty records are separately sourced context.</p>
<section class="panel"><h3>Summary</h3><p>{{ case.active_findings }} active finding(s), {{ case.excluded_findings }} excluded finding(s), {{ case.transactions|length }} attached transaction record(s), and {{ case.penalties|length }} related penalty record(s).</p></section>
<section class="panel"><h3>Findings</h3>{% for finding in case.findings %}<article><h4>{{ finding.pattern_type }}{% if finding.excluded %} (excluded){% endif %}</h4><p>{{ finding.explanation }}</p><p class="case-meta">Finding {{ finding.finding_id }}; label {{ finding.review_label }}; dates {{ finding.first_date }} through {{ finding.last_date }}; committees {{ finding.committee_ids }}; transactions {{ finding.transaction_ids or 'none' }}.</p>{% if finding.notes %}<p><b>Investigator notes:</b> {{ finding.notes }}</p>{% endif %}{% if finding.ai_summary %}<div class="ai-brief">{{ finding.ai_summary }}</div>{% endif %}</article>{% else %}<p>No findings.</p>{% endfor %}</section>
<section class="panel"><h3>Evidence timeline</h3>{% if case.timeline %}<table><thead><tr><th>Date</th><th>Type</th><th>ID</th><th>Description</th><th>Amount</th><th>Detail</th></tr></thead><tbody>{% for row in case.timeline %}<tr><td>{{ row.date }}</td><td>{{ row.event_type }}</td><td>{{ row.identifier }}</td><td>{{ row.description }}</td><td>${{ "{:,.2f}".format(row.amount) }}</td><td>{{ row.detail }}</td></tr>{% endfor %}</tbody></table>{% else %}<p>No evidence events.</p>{% endif %}</section>
</main></body>
"""

QUERY_HTML = LAYOUT_START + """
<form method="post" action="{{ url_for('select') }}">
  <div class="toolbar" style="margin-top:24px;">
    <label for="qkey"><b>Query:</b></label>
    <select name="qkey" id="qkey" onchange="this.form.submit()">
      {% for key, mod in query_options %}
        <option value="{{ key }}" {% if key == qkey %}selected{% endif %}>{{ mod.META["name"] }}</option>
      {% endfor %}
    </select>
  </div>
</form>

<hr>
<div class="query-title-row">
  <div>
    <h2>{{ registry[qkey].META["name"] }}</h2>
    <p>{{ registry[qkey].META.get("description", "") }}</p>
  </div>
  <button class="secondary help-button" type="button" id="module-help-button"
          aria-haspopup="dialog" aria-controls="module-help-dialog"
          onclick="openModuleHelp()">
    <span class="help-button-icon" aria-hidden="true">?</span> Help
  </button>
</div>

<dialog class="help-dialog" id="module-help-dialog" aria-labelledby="module-help-title">
  <div class="help-dialog-shell">
    <header class="help-dialog-header">
      <div>
        <div class="eyebrow">Module guide</div>
        <h2 id="module-help-title">{{ registry[qkey].META["name"] }}</h2>
      </div>
      <button class="secondary help-close" type="button" onclick="closeModuleHelp()"
              aria-label="Close module help">Close</button>
    </header>
    <div class="help-dialog-body">
      <p class="help-summary">{{ module_help.summary }}</p>

      <section class="help-section">
        <h3>How it works</h3>
        <ul>{% for item in module_help.how_it_works %}<li>{{ item }}</li>{% endfor %}</ul>
      </section>

      <section class="help-section">
        <h3>What it can help you find</h3>
        <ul>{% for item in module_help.useful_for %}<li>{{ item }}</li>{% endfor %}</ul>
      </section>

      <section class="help-section">
        <h3>Examples to try</h3>
        <div class="help-examples">
          {% for example in module_help.examples %}
            <article class="help-example">
              <h4>{{ loop.index }}. {{ example.title }}</h4>
              <b>Try these settings</b>
              <ul>{% for setting in example.settings %}<li>{{ setting }}</li>{% endfor %}</ul>
              <b>What to look for</b>
              <p>{{ example.look_for }}</p>
            </article>
          {% endfor %}
        </div>
      </section>

      <section class="help-section help-caution">
        <h3>Tips and limitations</h3>
        <ul>{% for item in module_help.tips %}<li>{{ item }}</li>{% endfor %}</ul>
      </section>
    </div>
  </div>
</dialog>

<form method="post" action="{{ url_for('query_page', qkey=qkey) }}" onsubmit="return showRunningMessage(event, this);">
  <input type="hidden" name="qkey" value="{{ qkey }}">
  <div class="query-card">
    {{ registry[qkey].render_fields(form or {}) | safe }}
    {% if registry[qkey].META.get('supports_record_scope') %}
      {% set scope_default = registry[qkey].META.get('default_record_scope', 'default') %}
      <div class="row" style="margin-top:14px;">
        <label for="record_scope"><b>Transaction record scope</b><br>
          <select name="record_scope" id="record_scope" style="min-width:320px;">
            <option value="default" {% if (form or {}).get('record_scope', scope_default) == 'default' %}selected{% endif %}>Complete, non-deleted records{% if scope_default == 'default' %} (default){% endif %}</option>
            <option value="non_deleted" {% if (form or {}).get('record_scope', scope_default) == 'non_deleted' %}selected{% endif %}>Include non-complete records{% if scope_default == 'non_deleted' %} (default){% endif %}</option>
            <option value="all" {% if (form or {}).get('record_scope', scope_default) == 'all' %}selected{% endif %}>Include all records, including deleted{% if scope_default == 'all' %} (default for this module){% endif %}</option>
          </select>
        </label>
        <div class="hint">{{ registry[qkey].META.get('record_scope_hint', 'Broader scopes preserve source records that are normally hidden from analysis.') }}</div>
      </div>
    {% endif %}
  </div>

  <div class="toolbar" style="margin-top:12px;">
    <label>Preview row limit:</label>
    <input type="number" name="_limit" value="{{ (form or {}).get('_limit','500') }}" min="1" max="10000" style="width:100px">
    <button type="submit">Run Query</button>
    <button formaction="{{ url_for('export') }}" formmethod="post">Export CSV (full result)</button>
  </div>

  <div class="running-msg">Running query. Please wait...</div>
</form>

{% if error %}
  <div class="err"><b>Error:</b>\n{{ error }}</div>
{% endif %}

{% if headers and rows is not none %}
  <p>Showing up to <b>{{ (form or {}).get('_limit','500') }}</b> rows. Preview contains <b>{{ len(rows) }}</b> rows.</p>
  {% if headers|length >= 2 and headers[0] == 'generated_sql' and headers[1] == 'sql_status' and rows|length > 0 %}
    <div class="sql-result-heading">
      <h3>Generated SQL</h3>
      <span class="status-pill">{{ rows[0][1] | replace('_', ' ') | title }}</span>
    </div>
    <pre class="sql-box">{{ rows[0][0] }}</pre>
    <div style="overflow:auto; max-height:65vh; border:1px solid var(--border);">
      <table>
        <thead><tr>{% for h in headers[2:] %}<th>{{ h }}</th>{% endfor %}</tr></thead>
        <tbody>
          {% for row in rows %}
            <tr>{% for value in row[2:] %}<td>{{ value }}</td>{% endfor %}</tr>
          {% endfor %}
        </tbody>
      </table>
    </div>
  {% else %}
    <div style="overflow:auto; max-height:65vh; border:1px solid var(--border);">
      <table>
        <thead><tr>{% for h in headers %}<th>{{ h }}</th>{% endfor %}</tr></thead>
        <tbody>
          {% for row in rows %}
            <tr>{% for value in row %}
              {% set column_name = headers[loop.index0] %}
              <td>{% if column_name in trusted_html_columns %}{{ value | safe }}{% else %}{{ value }}{% endif %}</td>
            {% endfor %}</tr>
          {% endfor %}
        </tbody>
      </table>
    </div>
  {% endif %}
{% endif %}

<script>
  let moduleHelpTrigger = null;

  function openModuleHelp() {
    const dialog = document.getElementById("module-help-dialog");
    moduleHelpTrigger = document.activeElement;
    if (typeof dialog.showModal === "function") {
      dialog.showModal();
    } else {
      dialog.setAttribute("open", "");
    }
  }

  function closeModuleHelp() {
    const dialog = document.getElementById("module-help-dialog");
    if (typeof dialog.close === "function") {
      dialog.close();
    } else {
      dialog.removeAttribute("open");
      if (moduleHelpTrigger) moduleHelpTrigger.focus();
    }
  }

  document.getElementById("module-help-dialog").addEventListener("close", function() {
    if (moduleHelpTrigger) moduleHelpTrigger.focus();
  });

  document.addEventListener("keydown", function(event) {
    const dialog = document.getElementById("module-help-dialog");
    if (event.key === "Escape" && dialog.open) {
      event.preventDefault();
      closeModuleHelp();
    }
  });

  function showRunningMessage(event, form) {
    document.body.classList.add("is-running");
    const submitter = event.submitter;
    const isExport = submitter && submitter.getAttribute("formaction") === "{{ url_for('export') }}";
    const buttons = form.querySelectorAll("button");
    buttons.forEach(function(button) { button.disabled = true; });

    if (isExport) {
      setTimeout(function() {
        document.body.classList.remove("is-running");
        buttons.forEach(function(button) { button.disabled = false; });
      }, 1500);
    }
    return true;
  }
</script>
""" + LAYOUT_END


def _template_context(**extra):
    context = {
        "css": BASE_CSS,
        "home_icon": HOME_ICON,
        "show_home_icon": False,
        "year": datetime.now().year,
        "organization_url": ORGANIZATION_URL,
        "source_url": SOURCE_URL,
        "license_url": LICENSE_URL,
        "trademarks_url": TRADEMARKS_URL,
    }
    context.update(extra)
    return context


def _query_options():
    return sorted(
        REGISTRY.items(),
        key=lambda item: item[1].META.get("name", item[0]).casefold(),
    )


def _build_home_modules():
    return [
        {
            "label": mod.META.get("name", key),
            "href": url_for("query_page", qkey=key),
            "description": mod.META.get("description", ""),
        }
        for key, mod in _query_options()
    ]


def _render_home():
    ensure_registry()
    return render_template_string(
        HOME_HTML,
        **_template_context(
            title="CFOR - Home",
            modules=_build_home_modules(),
            app_metadata=APP_METADATA,
        ),
    )


def _render_query(qkey, form=None, headers=None, rows=None, error=None):
    ensure_registry()
    module_name = REGISTRY[qkey].META.get("name", qkey)
    return render_template_string(
        QUERY_HTML,
        **_template_context(
            title=f"{module_name} - CFOR",
            registry=REGISTRY,
            query_options=_query_options(),
            qkey=qkey,
            form=form,
            headers=headers,
            rows=rows,
            error=error,
            module_help=get_module_help(qkey, REGISTRY[qkey].META),
            trusted_html_columns=set(
                REGISTRY[qkey].META.get("trusted_html_columns", [])
            ),
            len=len,
            show_home_icon=True,
        ),
    )


def _execute_query(qkey, form):
    error = None
    headers, rows = None, None

    try:
        headers, rows = REGISTRY[qkey].run(form)
        global LAST_RESULT
        LAST_RESULT = {
            "qkey": qkey,
            "form": dict(form),
            "headers": headers,
            "rows": rows,
        }

        try:
            limit = max(1, int(form.get("_limit", "500")))
        except Exception:
            limit = 500
        rows = rows[:limit]
    except Exception:
        error = traceback.format_exc()

    return _render_query(qkey, form=form, headers=headers, rows=rows, error=error)


def _run_query(qkey):
    return _execute_query(qkey, request.form.to_dict(flat=True))


@app.route("/", methods=["GET"])
def home():
    return _render_home()


@app.route("/query/<qkey>", methods=["GET", "POST"])
def query_page(qkey):
    ensure_registry()
    if qkey not in REGISTRY:
        return redirect(url_for("home"))
    if request.method == "POST":
        return _run_query(qkey)
    if REGISTRY[qkey].META.get("run_on_get"):
        return _execute_query(qkey, request.args.to_dict(flat=True))
    return _render_query(qkey, form={}, headers=None, rows=None, error=None)


@app.route("/reviews/save", methods=["POST"])
def save_review():
    from cfor.review_store import investigation_key, save_finding_review

    source_module = (request.form.get("source_module") or "").strip()
    if source_module not in {
        "investigation_patterns",
        "committee_activity_patterns",
        "coordination_patterns",
        "oregon_law_review",
        "reporting_review",
    }:
        return "Unknown review source module.", 400
    try:
        save_finding_review(
            finding_id=(request.form.get("finding_id") or "").strip(),
            source_module=source_module,
            finding_json=request.form.get("finding_json") or "{}",
            investigation_name=request.form.get("investigation_name") or "Unfiled",
            review_label=request.form.get("review_label") or "unreviewed",
            notes=request.form.get("notes") or "",
        )
    except (ValueError, TypeError) as exc:
        return f"Could not save review: {exc}", 400
    key = investigation_key(request.form.get("investigation_name") or "Unfiled")
    return redirect(url_for("investigation_case", key=key, saved="1"))


@app.route("/investigations", methods=["GET"])
def investigations():
    from cfor.review_store import feedback_summary, list_investigations

    return render_template_string(
        INVESTIGATIONS_HTML,
        **_template_context(
            title="Investigation Dashboard - CFOR",
            investigations=[dict(row) for row in list_investigations()],
            feedback=[dict(row) for row in feedback_summary()],
            show_home_icon=True,
        ),
    )


@app.route("/investigations/create", methods=["POST"])
def create_investigation_route():
    from cfor.review_store import create_investigation

    name = (request.form.get("name") or "").strip()
    if not name:
        return "Investigation name is required.", 400
    key = create_investigation(name, request.form.get("summary") or "")
    return redirect(url_for("investigation_case", key=key, created="1"))


@app.route("/investigations/<key>", methods=["GET"])
def investigation_case(key):
    from cfor.investigation_dashboard import build_case_data
    from cfor.review_store import REVIEW_LABELS

    case = build_case_data(key)
    if case is None:
        return "Investigation was not found.", 404
    return render_template_string(
        CASE_HTML,
        **_template_context(
            title=f"{case['investigation']['name']} - CFOR",
            case=case,
            review_labels=REVIEW_LABELS,
            show_home_icon=True,
        ),
    )


@app.route("/investigations/<key>/update", methods=["POST"])
def update_investigation_route(key):
    from cfor.review_store import update_investigation

    try:
        new_key = update_investigation(
            key,
            name=request.form.get("name") or "Unfiled",
            summary=request.form.get("summary") or "",
            status=request.form.get("status") or "open",
        )
    except ValueError as exc:
        return f"Could not update investigation: {exc}", 400
    return redirect(url_for("investigation_case", key=new_key, saved="1"))


@app.route("/reviews/<finding_id>/update", methods=["POST"])
def update_review_route(finding_id):
    from cfor.review_store import update_finding_review

    try:
        key = update_finding_review(
            finding_id,
            investigation_name=request.form.get("investigation_name") or "Unfiled",
            review_label=request.form.get("review_label") or "unreviewed",
            notes=request.form.get("notes") or "",
            excluded=request.form.get("excluded") == "1",
            exclusion_reason=request.form.get("exclusion_reason") or "",
        )
    except ValueError as exc:
        return f"Could not update finding: {exc}", 400
    return redirect(url_for("investigation_case", key=key, saved="1"))


@app.route("/reviews/<finding_id>/ai-brief", methods=["POST"])
def ai_brief_route(finding_id):
    from cfor.investigation_dashboard import generate_ai_brief
    from cfor.review_store import get_finding, investigation_key

    finding = get_finding(finding_id)
    if finding is None:
        return "Finding was not found.", 404
    key = investigation_key(finding["investigation_name"])
    try:
        generate_ai_brief(finding_id)
    except (ValueError, RuntimeError) as exc:
        query = urlencode({"error": f"Could not generate AI brief: {exc}"})
        return redirect(f"{url_for('investigation_case', key=key)}?{query}")
    return redirect(url_for("investigation_case", key=key, saved="1"))


@app.route("/investigations/<key>/evidence.csv", methods=["GET"])
def investigation_evidence(key):
    from cfor.investigation_dashboard import build_case_data, evidence_csv

    case = build_case_data(key)
    if case is None:
        return "Investigation was not found.", 404
    safe_name = re.sub(
        r"[^a-z0-9]+", "-", case["investigation"]["name"].lower()
    ).strip("-")[:60] or "investigation"
    return Response(
        evidence_csv(case),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename=cfor-{safe_name}-evidence.csv"},
    )


@app.route("/investigations/<key>/report", methods=["GET"])
def investigation_report(key):
    from cfor.investigation_dashboard import build_case_data

    case = build_case_data(key)
    if case is None:
        return "Investigation was not found.", 404
    return render_template_string(
        REPORT_HTML,
        css=BASE_CSS,
        case=case,
        generated_at=datetime.now().strftime("%B %-d, %Y %I:%M %p")
        if os.name != "nt"
        else datetime.now().strftime("%B %#d, %Y %#I:%M %p"),
    )


@app.route("/refresh", methods=["POST"])
def refresh():
    global PLUGIN_FINGERPRINT, REGISTRY

    qkey = request.form.get("qkey")
    REGISTRY = load_plugins()
    PLUGIN_FINGERPRINT = plugin_fingerprint()
    if qkey in REGISTRY:
        return redirect(url_for("query_page", qkey=qkey))
    return redirect(url_for("home"))


@app.route("/select", methods=["POST"])
def select():
    ensure_registry()
    qkey = request.form.get("qkey")
    if qkey not in REGISTRY:
        return redirect(url_for("home"))
    return redirect(url_for("query_page", qkey=qkey))


@app.route("/run", methods=["GET", "POST"])
def run():
    """Compatibility route for bookmarks or forms from the original app."""
    if request.method == "GET":
        return redirect(url_for("home"))
    ensure_registry()
    qkey = request.form.get("qkey")
    if qkey not in REGISTRY:
        return redirect(url_for("home"))
    return redirect(url_for("query_page", qkey=qkey), code=307)


@app.route("/export", methods=["GET", "POST"])
def export():
    if request.method == "GET":
        return redirect(url_for("home"))
    ensure_registry()
    qkey = request.form.get("qkey")
    form = request.form.to_dict(flat=True)

    if qkey not in REGISTRY:
        return "Unknown query key.", 400

    def generate():
        module = REGISTRY[qkey]
        if hasattr(module, "export_headers"):
            headers = module.export_headers(form)
            rows = module.export_rows(form)
        elif (
            LAST_RESULT.get("qkey") == qkey
            and LAST_RESULT.get("form") == form
            and LAST_RESULT.get("headers")
            and LAST_RESULT.get("rows") is not None
        ):
            headers = LAST_RESULT["headers"]
            rows = LAST_RESULT["rows"]
        else:
            headers = getattr(module, "HEADERS", module.META.get("headers"))
            rows = module.export_rows(form)

        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer, lineterminator="\r\n")
        writer.writerow(headers)
        yield buffer.getvalue()

        for row in rows:
            buffer = io.StringIO(newline="")
            writer = csv.writer(buffer, lineterminator="\r\n")
            writer.writerow(row)
            yield buffer.getvalue()

    timestamp = datetime.now().strftime("%m-%d-%Y_%H%M")
    base = REGISTRY[qkey].META.get("key", qkey)
    filename = f"{base}_{timestamp}.csv"

    return Response(
        generate(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


def main() -> None:
    """Run CFOR's local development server."""
    host = os.getenv("CFOR_HOST", "127.0.0.1")
    port = int(os.getenv("CFOR_PORT", str(DEFAULT_PORT)))
    debug = os.getenv("CFOR_DEBUG", "").strip().lower() in {"1", "true", "yes", "on"}
    app.run(host=host, port=port, debug=debug, use_reloader=False)


if __name__ == "__main__":
    main()
