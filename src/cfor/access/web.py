"""Closed route policy shared by loopback standalone and protected CFOR."""
import os
import re
import secrets
import sqlite3
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

from flask import abort, current_app, g, has_request_context, request, session
from markupsafe import Markup
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from cfor import workspaces

from . import APP_ID, MOUNT, ConfigurationError, provision
from .state import LIFETIME, States

COOKIE = "cfor_session"
LOCAL = {"127.0.0.1", "::1", "localhost"}


def _secret(name):
    path = Path(os.environ[name])
    if not path.is_absolute() or (os.name == "posix" and path.stat().st_mode & 0o077):
        raise ValueError
    value = path.read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{43}", value):
        raise ValueError
    return value


def _app_origin(manager_origin):
    """Only the public HTTPS port may differ from the validated UserMgr origin."""
    origin = os.getenv("CFOR_ORIGIN", manager_origin)
    host = urlsplit(manager_origin).hostname
    if ":" in host:
        host = f"[{host}]"
    port = urlsplit(origin).port
    suffix = f":{port}" if port and port != 443 else ""
    if origin != f"https://{host}{suffix}":
        raise ValueError
    return origin


class Gateway:
    """UserMgr alone authenticates. The separate ingress key pins the proxy hop."""

    def __init__(self):
        self.provision_socket = provision.configured_socket()
        try:
            from usermgr_client import Revalidator, trusted_session
        except (ImportError, SyntaxError):
            raise ConfigurationError("Install the session-aware UserMgr client.") from None
        try:
            self.manager_origin = os.environ["USERMGR_ORIGIN"].removesuffix("/")
            check_key = _secret("CFOR_RECHECK_KEY_FILE")
            self._proxy_key = _secret("CFOR_PROXY_KEY_FILE")
            if check_key == self._proxy_key:
                raise ValueError
            self.checker = Revalidator(self.manager_origin, APP_ID, check_key)
            self.app_origin = _app_origin(self.manager_origin)
            self._parse = trusted_session
        except (KeyError, ValueError, OSError):
            raise ConfigurationError("Check UserMgr and CFOR origins and private CFOR key files.") from None

    def authenticate(self):
        headers = request.headers
        if (not secrets.compare_digest(headers.get("X-CFOR-Proxy", "").encode(), self._proxy_key.encode())
                or request.scheme != "https" or headers.get("X-Forwarded-Proto") != "https"
                or headers.get("Host") != self.app_origin.removeprefix("https://")
                or headers.get("X-Forwarded-Prefix") != MOUNT or request.script_root != MOUNT
                or "Authorization" in headers or set(request.cookies) - {COOKIE}
                or len(request.cookies.getlist(COOKIE)) > 1):
            abort(403)
        identity = self._parse(headers, APP_ID)
        if identity is None:
            abort(403)
        if not self.active(identity):
            abort(403)
        return identity

    def active(self, identity):
        try:
            return self.checker.is_active(identity) is True
        except Exception:
            return False


def state_id():
    return g.get("state_id") if has_request_context() else None


def principal():
    return g.state.identity if state_id() else None


def is_admin():
    return bool(state_id() and (principal() is None or principal().role == "Admin"))


def personal_reviews():
    return bool(state_id() and g.state.selected == g.state.personal)


def _active(states, key, gateway):
    state = states.get(key)
    if not state:
        return False
    if gateway and not gateway.active(state.identity):
        states.discard(key)
        return False
    return states.get(key) is state


def still_active():
    return bool(state_id() and _active(g.states, g.state_id, g.gateway))


def guard_sql(connection):
    """Interrupt long queries on revocation. Ask installs its own deadline-aware guard."""
    if not state_id() or not g.gateway:
        return
    states, key, gateway = g.states, g.state_id, g.gateway
    next_check = monotonic() + 1

    def interrupted():
        nonlocal next_check
        if monotonic() < next_check:
            return False
        if not _active(states, key, gateway):
            return True
        next_check = monotonic() + 1
        return False

    connection.set_progress_handler(interrupted, 10000)


def authorize_commit():
    if not still_active():
        abort(403)
    if principal() and workspaces.binding_path(g.state.base, principal().user_id) != g.state.personal:
        abort(403)


def _clear():
    if g.states.discard(session.get("state")):
        session.clear()


def _start(identity, base, personal, selected):
    g.state_id, g.state = g.states.start(identity, base, personal, selected)
    session.clear()
    session.update(state=g.state_id, csrf=secrets.token_urlsafe(32))


def change_workspace(choice):
    if not is_admin() or not principal() or not still_active():
        abort(403)
    if choice not in ("personal", "shared"):
        abort(400)
    state = g.state
    selected = state.personal if choice == "personal" else state.base
    workspaces.require_database(selected)
    # Only one concurrent submit may consume this state. A late response
    # must not erase a successor's cookie.
    if not g.states.discard(g.state_id):
        abort(403)
    _start(state.identity, state.base, state.personal, selected)


def _check_first_get(identity, base):
    """Check dynamic GET targets before requesting a new personal workspace."""
    if request.content_length or request.stream.read(1):
        abort(400)
    if request.endpoint == "query_page":
        from cfor import web

        key = request.view_args["qkey"]
        if identity.role == "User" and key not in web.USER_QUERIES:
            abort(403)
        web.ensure_registry()
        if key not in web.REGISTRY:
            abort(404)
    elif "key" in request.view_args:
        # New users have no private cases yet. Only an administrator can
        # already have a valid link into the shared case database.
        if identity.role != "Admin":
            abort(404)
        with workspaces.readonly(base) as db:
            if not db.execute("SELECT 1 FROM investigations WHERE investigation_key=?",
                              (request.view_args["key"],)).fetchone():
                abort(404)


def _bind(identity, base):
    workspaces.require_database(base, standalone=identity is None)
    if (identity and g.gateway.provision_socket and request.method == "GET"
            and provision.missing_binding(base, identity.user_id)):
        _check_first_get(identity, base)
        provision.request_workspace(g.gateway.provision_socket, identity)
        if not g.gateway.active(identity):
            _clear()
            abort(403)
    personal = workspaces.personal_path(base, identity.user_id) if identity else None
    previous = g.states.get(session.get("state"))
    if (previous and previous.identity == identity and previous.base == base
            and previous.personal == personal):
        g.state, g.state_id = previous, session["state"]
        return
    _clear()
    if request.method == "POST":
        abort(403, "Form expired. Reload the page and try again.")
    selected = personal if identity and identity.role == "User" else base
    _start(identity, base, personal, selected)


def csrf_field():
    if not state_id():
        return ""
    return Markup('<input type="hidden" name="csrf_token" value="{}">').format(session["csrf"])


def _validate_post():
    origin = request.headers.get("Origin")
    expected_origin = g.gateway.app_origin if g.gateway else request.host_url.rstrip("/")
    if (g.gateway or origin is not None) and origin != expected_origin:
        abort(403)
    if request.mimetype not in ("application/x-www-form-urlencoded", "multipart/form-data"):
        abort(415)
    if request.files or request.args:
        abort(400)
    tokens = request.form.getlist("csrf_token")
    expected = session.get("csrf")
    if len(tokens) != 1 or not expected or not secrets.compare_digest(tokens[0].encode(), expected.encode()):
        abort(403, "Form expired. Reload the page and try again.")
    if any(len(request.form.getlist(key)) != 1 for key in request.form):
        abort(400)


def _guard_stream(chunks, states, key, gateway):
    """Recheck after producing each batch, before delivering any of it."""
    try:
        for data in chunks:
            if not _active(states, key, gateway):
                return
            yield data
    except Exception:
        raise RuntimeError("Report interrupted. Reload and retry.") from None
    finally:
        if hasattr(chunks, "close"):
            chunks.close()


def _headers(response):
    if state_id() and response.status_code <= 400:
        if not still_active():
            response.close()
            response = current_app.response_class("Access expired. Reload to continue.", status=403)
            _clear()
        elif response.is_streamed:
            response.response = _guard_stream(response.response, g.states, g.state_id, g.gateway)
    response.headers.update({
        "Cache-Control": "private, no-store",
        "Referrer-Policy": "same-origin",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Content-Security-Policy": "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; "
                                   "object-src 'none'; script-src 'self'; connect-src 'self'; img-src 'self' data:",
    })
    return response


def install(app, routes, validate):
    mode = os.getenv("CFOR_ACCESS_MODE")
    if mode not in ("standalone", "usermgr"):
        raise ConfigurationError("Set CFOR_ACCESS_MODE explicitly to standalone or usermgr.")
    base = Path(os.getenv("CFOR_REVIEWS_DB_PATH", "")).expanduser()
    if not base.is_absolute():
        raise ConfigurationError("Set an absolute CFOR_REVIEWS_DB_PATH.")
    gateway = Gateway() if mode == "usermgr" else None
    if gateway:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=0, x_proto=1, x_prefix=1)
    states = States()
    app.config.update(
        SECRET_KEY=secrets.token_bytes(32), CFOR_ACCESS_MODE=mode,
        SESSION_COOKIE_NAME=COOKIE, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=bool(gateway), PREFERRED_URL_SCHEME="https" if gateway else "http",
        SESSION_COOKIE_PATH=MOUNT + "/" if gateway else "/", PERMANENT_SESSION_LIFETIME=LIFETIME,
        MAX_CONTENT_LENGTH=4 * 1024 * 1024,
    )
    app.jinja_env.globals.update(
        csrf_field=csrf_field, current_user=principal, is_admin=is_admin,
        manager=gateway.manager_origin if gateway else None,
    )
    permissions = {}
    for path, methods, view, role in routes:
        app.add_url_rule(path, view_func=view, methods=methods.split(), provide_automatic_options=False)
        for method in methods.split():
            permissions[view.__name__, method] = role

    @app.before_request
    def authorize():
        g.states, g.gateway = states, gateway
        if gateway:
            try:
                identity = gateway.authenticate()
            except HTTPException:
                _clear()
                raise
        else:
            if (request.remote_addr not in {"127.0.0.1", "::1"}
                    or urlsplit(request.host_url).hostname not in LOCAL
                    or any(k.lower().startswith(("x-forwarded-", "x-usermgr-")) for k, _ in request.headers)
                    or "Forwarded" in request.headers):
                abort(403)
            identity = None
        method = "GET" if request.method == "HEAD" else request.method
        if request.endpoint is None:
            return  # Flask's own 404 or 405
        if request.endpoint == "static":
            if method != "GET":
                abort(403)
            return
        required = permissions.get((request.endpoint, method))
        if required not in ("User", "Admin"):
            abort(403)
        if required == "Admin" and identity and identity.role != "Admin":
            abort(403)
        if any(len(request.args.getlist(key)) > 1 for key in request.args):
            abort(400)
        _bind(identity, base)
        if method == "POST":
            _validate_post()
        validate()

    @app.errorhandler(Exception)
    def safe_failure(error):
        if isinstance(error, HTTPException):
            return error
        app.logger.error("Request failed (%s, %s)", request.endpoint, type(error).__name__)
        if isinstance(error, (workspaces.WorkspaceError, sqlite3.Error, OSError)):
            _clear()
            return "Service unavailable. Contact the administrator.", 503
        return "Request could not be completed. Contact the administrator.", 500

    app.after_request(_headers)
