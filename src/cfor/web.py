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

# --- Flask ---
app = Flask(__name__)

PLUGIN_PACKAGE = "cfor.queries"
PLUGIN_DIR = Path(__file__).parent / "queries"
DEFAULT_PORT = 5180
SOURCE_URL = "https://github.com/SaveOregonSchools/CFOR"

# In-memory registry {key: module}
REGISTRY = {}
APP_METADATA = {}
LAST_RESULT = {
    "qkey": None,
    "form": None,
    "headers": None,
    "rows": None,
}

def load_plugins():
    """(Re)load all query plugins from queries/ directory."""
    loaded = {}
    if str(Path(__file__).parent) not in sys.path:
        sys.path.insert(0, str(Path(__file__).parent))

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

        except Exception as e:
            print(f"Failed to load plugin {module_name}: {e}", file=sys.stderr)
            traceback.print_exc()

    return loaded

def ensure_registry():
    global REGISTRY
    if not REGISTRY:
        REGISTRY = load_plugins()

def load_app_metadata():
    from cfor.common import connect_ro

    meta = {
        "source_data": "Oregon Secretary of State",
        "obtained_via": "Public Records Request",
        "date": "January 28, 2026",
        "earliest_transaction": "",
        "latest_transaction": "",
    }

    try:
        conn = connect_ro()

        row = conn.execute("""
            SELECT
                MIN(tran_date_iso),
                MAX(tran_date_iso)
            FROM transactions
        """).fetchone()

        if row:
            meta["earliest_transaction"] = row[0] or ""
            meta["latest_transaction"] = row[1] or ""

        conn.close()

    except Exception:
        pass

    return meta

APP_METADATA = load_app_metadata()

HTML = """
<!doctype html>
<title>Oregon Campaign Finance — Query Console</title>
<meta charset="utf-8">
<style>
  body { font-family: system-ui, Segoe UI, Arial; max-width: 1400px; margin: 24px auto; color:#222; }
  h1 { margin-bottom: 8px; }
  .subtitle { color:#666; margin-top:0; }
  .row { margin: 10px 0; }
  .toolbar { display:flex; gap:8px; align-items:center; flex-wrap:wrap; }
  table { border-collapse: collapse; width: 100%; font-size: 13px; }
  th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid #eee; vertical-align: top; }
  thead th { position: sticky; top: 0; background: #f6f6f6; border-bottom: 1px solid #ddd; z-index: 1; }
  input, select, textarea, button { font: inherit; }
  textarea { width:100%; }
  input[type="text"], input[type="number"], input[type="date"], select { padding: 4px 6px; }
  button { padding: 5px 10px; cursor: pointer; }
  .err { background:#ffecec; border:1px solid #f5b5b5; padding:8px; white-space:pre-wrap; margin: 10px 0; }
  .hint { color:#666; font-size: 90%; margin-top:4px; }
  .footer { color:#666; font-size: 12px; margin-top:20px; }
  .card { border:1px solid #ddd; border-radius:8px; padding:12px; background:#fafafa; }
  .source-box {
  position: absolute;
  top: 18px;
  right: 24px;
  border: 1px solid #ddd;
  background: #fafafa;
  padding: 8px 10px;
  border-radius: 8px;
  font-size: 12px;
  line-height: 1.4;
  color: #333;
}
</style>

<h1>Oregon Campaign Finance — Query Console</h1>
<div class="source-box">
  <div><b>Source Data:</b> {{ app_metadata.source_data }}</div>
  <div><b>Obtained via:</b> {{ app_metadata.obtained_via }}</div>
  <div><b>Date:</b> {{ app_metadata.date }}</div>
  <div><b>Earliest transaction:</b> {{ app_metadata.earliest_transaction }}</div>
  <div><b>Latest transaction:</b> {{ app_metadata.latest_transaction }}</div>
</div>

<form method="post" action="/select">
  <div class="toolbar">
    <label for="qkey"><b>Query:</b></label>

    <select name="qkey" id="qkey"
            onchange="this.form.requestSubmit(document.getElementById('loadBtn'))">
      {% for key, mod in registry.items() %}
        <option value="{{ key }}" {% if key == qkey %}selected{% endif %}>{{ mod.META["name"] }}</option>
      {% endfor %}
    </select>

    <button id="loadBtn" type="submit">Load</button>
    <button formaction="/refresh" formmethod="post" type="submit">Refresh Queries</button>
  </div>
</form>

{% if not registry %}
  <div class="err"><b>No query modules loaded.</b>\nMake sure .py query files exist in the queries folder.</div>
{% endif %}

{% if qkey %}
  <hr>
  <h2>{{ registry[qkey].META["name"] }}</h2>
  <p>{{ registry[qkey].META.get("description","") }}</p>

  <form method="post" action="/run">
    <input type="hidden" name="qkey" value="{{ qkey }}">
    <div class="card">
      {{ registry[qkey].render_fields(form or {}) | safe }}
    </div>

    <div class="toolbar" style="margin-top:12px;">
      <label>Preview row limit:</label>
      <input type="number" name="_limit" value="{{ (form or {}).get('_limit','500') }}" min="1" max="10000" style="width:100px">
      <button type="submit">Run Query</button>
      <button formaction="/export" formmethod="post">Export CSV (full result)</button>
    </div>
  </form>

  {% if error %}
    <div class="err"><b>Error:</b>\n{{ error }}</div>
  {% endif %}

  {% if headers and rows is not none %}
    <p>Showing up to <b>{{ (form or {}).get('_limit','500') }}</b> rows. Preview contains <b>{{ len(rows) }}</b> rows.</p>
    <div style="overflow:auto; max-height:65vh; border:1px solid #ddd;">
      <table>
        <thead><tr>{% for h in headers %}<th>{{ h }}</th>{% endfor %}</tr></thead>
        <tbody>
          {% for r in rows %}
            <tr>{% for v in r %}<td>{{ v }}</td>{% endfor %}</tr>
          {% endfor %}
        </tbody>
      </table>
    </div>
  {% endif %}
{% endif %}

<p class="footer">
  Copyright © 2026 Save Oregon Schools. CFOR is free software under the
  GNU AGPLv3. <a href="{{ source_url }}">Source code and license</a>.
</p>
"""

@app.route("/", methods=["GET"])
def home():
    ensure_registry()
    first_key = next(iter(REGISTRY.keys()), None)
    from cfor.common import current_db_path
    return render_template_string(
        HTML,
        registry=REGISTRY,
        qkey=first_key,
        form=None,
        headers=None,
        rows=None,
        error=None,
        len=len,
        db_path=current_db_path(),
        app_metadata=APP_METADATA,
        source_url=SOURCE_URL,
    )

@app.route("/refresh", methods=["POST"])
def refresh():
    global REGISTRY
    REGISTRY = load_plugins()
    return redirect(url_for("home"))

@app.route("/select", methods=["POST"])
def select():
    ensure_registry()
    qkey = request.form.get("qkey")
    if qkey not in REGISTRY:
        qkey = next(iter(REGISTRY.keys()), None)
    from cfor.common import current_db_path
    return render_template_string(
        HTML,
        registry=REGISTRY,
        qkey=qkey,
        form={},
        headers=None,
        rows=None,
        error=None,
        len=len,
        db_path=current_db_path(),
        app_metadata=APP_METADATA,
        source_url=SOURCE_URL,
    )

@app.route("/run", methods=["GET", "POST"])
def run():
    if request.method == "GET":
        return redirect(url_for("home"))
    ensure_registry()
    qkey = request.form.get("qkey")
    form = request.form.to_dict(flat=True)
    error = None
    headers, rows = None, None

    try:
        if qkey not in REGISTRY:
            raise ValueError(f"Unknown query key: {qkey}")

        headers, rows = REGISTRY[qkey].run(form)
        global LAST_RESULT
        LAST_RESULT = {
            "qkey": qkey,
            "form": dict(form),
            "headers": headers,
            "rows": rows,
        }

        try:
            lim = max(1, int(form.get("_limit", "500")))
        except Exception:
            lim = 500

        rows = rows[:lim]

    except Exception:
        error = traceback.format_exc()

    from cfor.common import current_db_path
    return render_template_string(
        HTML,
        registry=REGISTRY,
        qkey=qkey,
        form=form,
        headers=headers,
        rows=rows,
        error=error,
        len=len,
        db_path=current_db_path(),
        app_metadata=APP_METADATA,
        source_url=SOURCE_URL,
    )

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
        global LAST_RESULT

        if (
            LAST_RESULT.get("qkey") == qkey
            and LAST_RESULT.get("form") == form
            and LAST_RESULT.get("headers")
            and LAST_RESULT.get("rows") is not None
        ):
            headers = LAST_RESULT["headers"]
            rows = LAST_RESULT["rows"]
        else:
            headers = getattr(REGISTRY[qkey], "HEADERS", REGISTRY[qkey].META.get("headers"))
            rows = REGISTRY[qkey].export_rows(form)

        buf = io.StringIO(newline="")
        writer = csv.writer(buf, lineterminator="\r\n")
        writer.writerow(headers)
        yield buf.getvalue()

        for row in rows:
            buf = io.StringIO(newline="")
            writer = csv.writer(buf, lineterminator="\r\n")
            writer.writerow(row)
            yield buf.getvalue()

    ts = datetime.now().strftime("%m-%d-%Y_%H%M")
    base = REGISTRY[qkey].META.get("key", qkey)
    filename = f"{base}_{ts}.csv"

    return Response(
        generate(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )

def main() -> None:
    """Run CFOR's local development server."""
    host = os.getenv("CFOR_HOST", "127.0.0.1")
    port = int(os.getenv("CFOR_PORT", str(DEFAULT_PORT)))
    debug = os.getenv("CFOR_DEBUG", "").strip().lower() in {"1", "true", "yes", "on"}
    app.run(host=host, port=port, debug=debug, use_reloader=False)


if __name__ == "__main__":
    main()
