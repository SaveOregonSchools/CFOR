import csv
import importlib
import io
import os
import pkgutil
import sys
import traceback
from datetime import datetime
from pathlib import Path

from flask import Flask, Response, redirect, render_template_string, request, url_for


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
  }
  @media (max-width: 700px) {
    body { padding: 14px 14px 0; }
    .site-header { align-items: flex-start; }
    .brand-logo { width: 88px; }
    h1 { font-size: 22px; }
    .home-title-row { gap: 6px 12px; }
    .module-row { grid-template-columns: 1fr; gap: 6px; }
    .module-button { justify-content: center; }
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
<h2>{{ registry[qkey].META["name"] }}</h2>
<p>{{ registry[qkey].META.get("description", "") }}</p>

<form method="post" action="{{ url_for('query_page', qkey=qkey) }}" onsubmit="return showRunningMessage(event, this);">
  <input type="hidden" name="qkey" value="{{ qkey }}">
  <div class="query-card">
    {{ registry[qkey].render_fields(form or {}) | safe }}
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

<script>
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
    from cfor.review_store import save_finding_review

    source_module = (request.form.get("source_module") or "").strip()
    if source_module not in {"investigation_patterns", "committee_activity_patterns"}:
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
    return redirect(url_for("query_page", qkey="saved_findings", saved="1"))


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
