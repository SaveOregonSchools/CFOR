import csv
import importlib
import io
import os
import pkgutil
import re
import sys
import traceback
from datetime import datetime
from itertools import chain
from pathlib import Path
from threading import Lock
from time import perf_counter
from urllib.parse import urlencode

from flask import Flask, Response, redirect, render_template, request, url_for

from cfor.db_statistics import statistics
from cfor.directory import FILTERS, ICONS, directory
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
_registry_lock = Lock()


def plugin_fingerprint():
    """Return a cheap signature of the query modules for automatic reloading."""
    return tuple(
        sorted(
            (path.name, path.stat().st_mtime_ns)
            for path in PLUGIN_DIR.glob("*.py")
            if not path.name.startswith("_")
        )
    )


def load_plugins(*, reload=False):
    """Load all valid query modules from the queries package."""
    loaded = {}
    for info in pkgutil.iter_modules([str(PLUGIN_DIR)]):
        if info.name.startswith("_"):
            continue

        module_name = f"{PLUGIN_PACKAGE}.{info.name}"
        try:
            if reload and module_name in sys.modules:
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


def ensure_registry(*, refresh=False):
    """Discover plugins once per worker. Check for edits in debug mode."""
    global PLUGIN_FINGERPRINT, REGISTRY
    if REGISTRY and not (app.debug or refresh):
        return
    with _registry_lock:
        fingerprint = plugin_fingerprint() if app.debug else None
        if refresh or not REGISTRY or fingerprint != PLUGIN_FINGERPRINT:
            REGISTRY = load_plugins(reload=bool(REGISTRY))
            PLUGIN_FINGERPRINT = fingerprint


@app.context_processor
def _template_context():
    return {
        "year": datetime.now().year,
        "organization_url": ORGANIZATION_URL,
        "source_url": SOURCE_URL,
        "license_url": LICENSE_URL,
        "trademarks_url": TRADEMARKS_URL,
    }


def _render_query(qkey, form, **results):
    module = REGISTRY[qkey]
    return render_template(
        "query.html",
        title=f"{module.META.get('name', qkey)} - CFOR",
        module=module,
        glyph=ICONS.get(qkey, "module"),
        query_options=sorted(
            REGISTRY.items(), key=lambda item: item[1].META["name"].casefold()
        ),
        qkey=qkey,
        form=form,
        module_help=get_module_help(qkey, module.META),
        trusted_html_columns=set(module.META.get("trusted_html_columns", [])),
        **results,
    )


def _execute_query(qkey, form):
    try:
        limit = min(10_000, max(1, int(form.get("_limit", "500"))))
    except (TypeError, ValueError):
        limit = 500
    form["_limit"] = str(limit)
    module = REGISTRY[qkey]
    start = perf_counter()
    try:
        # One extra row distinguishes a truncated preview without a COUNT query.
        if hasattr(module, "preview"):
            headers, rows = module.preview(form, limit + 1)
        else:
            headers, rows = module.run(form)
    except (ValueError, RuntimeError) as exc:
        return _render_query(qkey, form, error=str(exc))
    except Exception:
        app.logger.exception("Query failed for %s", qkey)
        return _render_query(
            qkey, form, error="Could not run the query. Check the database and application log."
        )
    elapsed = perf_counter() - start
    sql = None
    if qkey == "ask_database" and headers[:2] == ["generated_sql", "sql_status"] and rows:
        sql = {"text": rows[0][0], "status": rows[0][1]}
        headers = headers[2:]
        rows = [row[2:] for row in rows if len(row) > 2]
    return _render_query(
        qkey, form, headers=headers, rows=rows[:limit], more=len(rows) > limit, sql=sql,
        elapsed=f"{elapsed:.2f} s" if elapsed >= 1 else f"{elapsed * 1000:.0f} ms",
    )


@app.get("/")
def home():
    ensure_registry()
    groups, counts = directory(REGISTRY)
    return render_template(
        "home.html", title="Research Console - CFOR", groups=groups, counts=counts,
        filters=FILTERS, data=statistics(),
    )


@app.get("/statistics")
def stats_page():
    return render_template(
        "statistics.html", title="Database Statistics - CFOR", data=statistics(detailed=True)
    )


@app.route("/query/<qkey>", methods=["GET", "POST"])
def query_page(qkey):
    ensure_registry()
    if qkey not in REGISTRY:
        return redirect(url_for("home"))
    if request.method == "POST":
        return _execute_query(qkey, request.form.to_dict(flat=True))
    if REGISTRY[qkey].META.get("run_on_get"):
        return _execute_query(qkey, request.args.to_dict(flat=True))
    return _render_query(qkey, form={})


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

    return render_template(
        "investigations.html",
        title="Investigation Dashboard - CFOR",
        investigations=[dict(row) for row in list_investigations()],
        feedback=[dict(row) for row in feedback_summary()],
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
    return render_template(
        "case.html",
        title=f"{case['investigation']['name']} - CFOR",
        case=case,
        review_labels=REVIEW_LABELS,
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
    return render_template(
        "report.html",
        case=case,
        generated_at=datetime.now().strftime("%B %-d, %Y %I:%M %p")
        if os.name != "nt"
        else datetime.now().strftime("%B %#d, %Y %#I:%M %p"),
    )


@app.route("/refresh", methods=["POST"])
def refresh():
    qkey = request.form.get("qkey")
    ensure_registry(refresh=True)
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

    module = REGISTRY[qkey]
    try:
        headers = (
            module.export_headers(form) if hasattr(module, "export_headers")
            else getattr(module, "HEADERS", module.META.get("headers"))
        )
        rows = iter(module.export_rows(form))
        # Start lazy SQL before sending CSV headers so initial failures are visible.
        first = next(rows, None)
    except (ValueError, RuntimeError) as exc:
        return _render_query(qkey, form, error=str(exc)), 400
    except Exception:
        app.logger.exception("Export failed for %s", qkey)
        return _render_query(
            qkey, form, error="Could not export. Check the database and application log."
        ), 500

    def generate():
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer, lineterminator="\r\n")
        writer.writerow(headers)
        for row in chain(() if first is None else (first,), rows):
            writer.writerow(row)
            if buffer.tell() >= 64 * 1024:
                yield buffer.getvalue()
                buffer.seek(0)
                buffer.truncate()
        if buffer.tell():
            yield buffer.getvalue()

    timestamp = datetime.now().strftime("%m-%d-%Y_%H%M")
    base = REGISTRY[qkey].META.get("key", qkey)
    filename = f"{base}_{timestamp}.csv"

    response = Response(
        generate(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )
    if hasattr(rows, "close"):
        response.call_on_close(rows.close)
    return response


def main() -> None:
    """Run CFOR's local development server."""
    host = os.getenv("CFOR_HOST", "127.0.0.1")
    port = int(os.getenv("CFOR_PORT", str(DEFAULT_PORT)))
    debug = os.getenv("CFOR_DEBUG", "").strip().lower() in {"1", "true", "yes", "on"}
    app.run(host=host, port=port, debug=debug, use_reloader=False)


if __name__ == "__main__":
    main()
