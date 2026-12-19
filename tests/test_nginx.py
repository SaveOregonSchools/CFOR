"""Linux opt-in test. Set CFOR_USERMGR_SOURCE to a reviewed UserMgr checkout.

Run python tests/test_nginx.py with OpenSSL and Nginx on PATH, or point
USERMGR_NGINX_BIN to an Nginx executable. No elevated privileges required.
"""

import os
import secrets
import socket
import socketserver
import ssl
import subprocess
import time
from contextlib import ExitStack, closing
from http.client import HTTPSConnection
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import SkipTest
from uuid import uuid4

LOCAL = "127.0.0.1"
DEPLOY = Path(__file__).resolve().parents[1] / "deploy" / "nginx"


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.server.calls.append((self.path, self.headers, body))
        if isinstance(self.server, HTTPServer):
            cookie = SimpleCookie(self.headers.get("Cookie", "")).get("__Host-usermgr")
            status = {"active": 204, "offline": 503}.get(cookie.value, 403) if cookie else 401
            self.send_response(status)
            if status == 204:
                for key, value in self.server.verified.items():
                    self.send_header(key, value)
        else:
            self.send_response(200)
            # The gateway must discard arbitrary cookies and rebuild CFOR's flags.
            cookie = {"/clear": "cfor_session=;", "/other": "__Host-usermgr=invalid;"}
            self.send_header("Set-Cookie", cookie.get(self.path, "cfor_session=new.A-b_1; Path=/"))
        self.end_headers()

    do_POST = do_GET


def _serve(stack, server):
    stack.enter_context(server)
    server.calls = []
    Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
    stack.callback(server.shutdown)
    return server


def _gateway(stack, root, proxy, port, manager, backend, key):
    authority = f"{LOCAL}:{port}"
    subprocess.run([
        "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
        "-subj", f"/CN={LOCAL}", "-addext", f"subjectAltName=IP:{LOCAL}",
        "-out", "fullchain.pem", "-keyout", "privkey.pem",
    ], cwd=root, check=True, stderr=subprocess.PIPE)
    # Replace the two sample apps with the actual CFOR locations. Keep the manager
    # subrequest, host checks, Origin policy and anonymous navigation handling.
    site, separator, _ = (proxy / "site.conf").read_text().partition("location = /documents ")
    assert separator and site.count("listen 443 ssl;") == 1
    site = site.replace("listen 443 ssl;", f"listen {authority} ssl;")
    site = site.replace("server_name manager.example.invalid;", f"server_name {LOCAL};")
    site = site.replace("manager.example.invalid", authority).replace("/etc/nginx/usermgr/", "")
    site = site.replace(f"{LOCAL}:5190/", f"{LOCAL}:{manager.server_port}/")
    site += "include cfor-location.conf; location / { return 404; } }"
    (root / "site.conf").write_text(site)
    (root / "app.conf").write_bytes((proxy / "app.conf").read_bytes())
    (root / "cfor-http.conf").write_bytes((DEPLOY / "cfor-http.conf").read_bytes())
    locations = (DEPLOY / "cfor-location.conf").read_text()
    locations = locations.replace("/etc/nginx/usermgr/", "").replace("/etc/nginx/cfor/", "")
    assert "/run/cfor/cfor.sock" in locations
    (root / "cfor-location.conf").write_text(
        locations.replace("/run/cfor/cfor.sock", backend.server_address)
    )
    (root / "proxy-key.conf").write_text(f'proxy_set_header X-CFOR-Proxy "{key}";')
    (root / "test.conf").write_text("""
        daemon off;
        master_process off;
        pid test.pid;
        error_log test.log crit;
        events {}
        http {
            access_log off;
            client_body_temp_path body;
            proxy_temp_path proxy;
            fastcgi_temp_path fastcgi;
            uwsgi_temp_path uwsgi;
            scgi_temp_path scgi;
            include cfor-http.conf;
            include site.conf;
        }
    """)
    nginx = os.getenv("USERMGR_NGINX_BIN", "nginx")
    cmd = [nginx, "-p", str(root), "-c", "test.conf", "-e", "stderr"]
    subprocess.run([*cmd, "-t"], check=True)
    process = stack.enter_context(subprocess.Popen(cmd))
    stack.callback(process.terminate)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(root / "fullchain.pem")
    for _ in range(100):
        if process.poll() is not None:
            raise RuntimeError("Nginx test listener exited early.")
        try:
            with socket.create_connection((LOCAL, port), timeout=1):
                return context
        except ConnectionRefusedError:
            time.sleep(0.03)
    raise TimeoutError("Nginx test listener did not start.")


def test_nginx():
    if not os.getenv("CFOR_USERMGR_SOURCE"):
        raise SkipTest("Set CFOR_USERMGR_SOURCE for the Linux proxy test.")
    if not __debug__:
        raise RuntimeError("Run this test without Python optimization.")
    proxy = Path(os.environ["CFOR_USERMGR_SOURCE"]) / "proxy"
    with ExitStack() as stack:
        root = Path(stack.enter_context(TemporaryDirectory())).resolve()
        manager_lifetime = stack.enter_context(ExitStack())
        manager = _serve(manager_lifetime, HTTPServer((LOCAL, 0), Stub))
        manager.verified = {
            "X-UserMgr-Id": str(uuid4()), "X-UserMgr-App": "cfor",
            "X-UserMgr-Role": "User", "X-UserMgr-Session": secrets.token_urlsafe(32),
        }
        backend = _serve(stack, socketserver.UnixStreamServer(str(root / "cfor.sock"), Stub))
        key = secrets.token_urlsafe(32)
        with socket.socket() as sock:
            sock.bind((LOCAL, 0))
            port = sock.getsockname()[1]
        authority = f"{LOCAL}:{port}"
        origin = f"https://{authority}"
        context = _gateway(stack, root, proxy, port, manager, backend, key)

        def request(path, status, headers=None, body=None):
            with closing(HTTPSConnection(LOCAL, port, context=context, timeout=5)) as conn:
                conn.request("POST" if body else "GET", path, body, headers or {})
                response = conn.getresponse()
                response.read()
                assert response.status == status, (path, status, response.status)
                return response.headers

        fake = {
            **dict.fromkeys(manager.verified, "untrusted"), "X-UserMgr-Role": "Admin",
            "X-CFOR-Proxy": "untrusted", "Authorization": "Bearer untrusted",
            "X-Forwarded-Prefix": "/wrong", "X-Forwarded-Proto": "http",
            "X-Original-URI": "/wrong", "Content-Type": "application/x-www-form-urlencoded",
        }
        request("/_usermgr_check", 404)
        request("/internal/check/cfor", 404)
        assert request("/cfor", 308)["Location"] == "/cfor/"
        nav = request("/cfor/", 302, {"Accept": "text/html"})
        assert nav["Location"] == "/usermgr/launch/cfor"
        request("/cfor/", 401, fake)
        request("/cfor/", 403, {**fake, "Cookie": "__Host-usermgr=denied"})
        request("/cfor/", 500, {**fake, "Cookie": "__Host-usermgr=offline"})
        auth = {**fake, "Cookie": "__Host-usermgr=active; cfor_session=.A-b_1; other=private"}
        request("/cfor/", 403, auth, "csrf_token=form")
        request("/cfor/", 403, {**auth, "Origin": "https://wrong.invalid"}, "csrf_token=form")
        assert not backend.calls
        result = request("/cfor/run", 200, {**auth, "Origin": origin}, "csrf_token=form")
        target, check, empty = manager.calls[-1]
        assert target == "/internal/check/cfor" and empty == b""
        assert check["X-Original-URI"] == "/cfor/run" and check["Cookie"] == auth["Cookie"]
        assert "Authorization" not in check and "X-UserMgr-Id" not in check
        path, forwarded, body = backend.calls.pop()
        assert path == "/run" and body == b"csrf_token=form"
        expected = {
            **manager.verified, "X-CFOR-Proxy": key, "X-Forwarded-Prefix": "/cfor",
            "X-Forwarded-Proto": "https", "Host": authority, "Origin": origin,
            "Cookie": "cfor_session=.A-b_1", "Content-Type": fake["Content-Type"],
        }
        for name, value in expected.items():
            assert forwarded.get_all(name) == [value], name
        assert "Authorization" not in forwarded and "X-Original-URI" not in forwarded
        flags = "Path=/cfor/; Secure; HttpOnly; SameSite=Lax"
        assert result.get_all("Set-Cookie") == [f"cfor_session=new.A-b_1; {flags}"]
        assert "no-store" in result["Cache-Control"]
        clear = request("/cfor/clear", 200, auth)
        assert clear.get_all("Set-Cookie") == [f"cfor_session=; Max-Age=0; {flags}"]
        other = request("/cfor/other", 200, {"Cookie": "__Host-usermgr=active"})
        assert "Set-Cookie" not in other and "Cookie" not in backend.calls[-1][1]
        manager_lifetime.close()
        backend.calls.clear()
        request("/cfor/run", 500, {**auth, "Origin": origin}, "csrf_token=form")
        assert not backend.calls


if __name__ == "__main__":
    test_nginx()
    print("CFOR HTTPS proxy checks passed.")
