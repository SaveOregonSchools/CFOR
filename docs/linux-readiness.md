# Hosting CFOR on Linux

Use the [access guide](accounts.md) and [migration procedure](workspace-migration.md)
together. The examples assume a private, single HTTPS origin with UserMgr,
Nginx and a restricted Unix socket. Adapt paths in private copies. Preserve
existing network and site-specific access controls.

## Prepare a release and its data

1. Record the current app, proxy, service configuration, versions, filesystem
   permissions and rollback targets. Confirm which review and campaign files
   the live process actually uses. Freeze edits before capturing a recovery set.
   Back up the legacy account store with the shared reviews, the entire
   adjacent `.users` directory and any existing map. Keep the manager's
   encrypted store and recovery key under its own backup procedure. Rehearse
   on isolated copies. Keep the previous release intact.
2. Use a clean versioned build directory and a new Python 3.10+ environment.
   Install CFOR and the reviewed UserMgr client wheel. The example service
   was tested with Gunicorn 27.0.1. Verify the release contains all plugins,
   templates, rules, static files and AI schema, and excludes old credential
   modules, password pages, data files, keys, plans and `.env`. Avoid reusing a
   build directory that may contain removed files.

   ```sh
   python3 -m venv .venv
   .venv/bin/python -m pip install . /private/build/wheels/usermgr_client-1.0.0-py3-none-any.whl gunicorn==27.0.1
   ```

3. Mount `OR_CF_DB_PATH` read-only. Keep the original import files, QA reports,
   provenance and source manifests. Compare file hashes and run
   `PRAGMA quick_check` on consistent snapshots. Verify transaction counts
   and dates across all three scopes, filers, money edges, statements and
   penalties against the source. Retain enough space for working copies,
   imports and independent backups. CFOR opens the campaign database in
   [immutable read-only mode](https://www.sqlite.org/uri.html). Build and index
   a separate copy and stop readers before replacing it. Never separate a
   database from a live journal.
4. Put reviews on private local storage outside the release and web root.
   Set the review directory and its `.users` directory to mode 0700 and files
   to 0600 with the application user as owner. The server needs to write
   review journals. It only reads the UUID map. Stop the app and any provisioning
   units for manual changes, migration and consistent backups. The optional
   [first-visit helper](workspace-migration.md#automatic-setup-on-first-visit)
   can add new bindings while serving requests. Follow the migration guide
   through dry run, apply and validation **before** allowing review writes.
5. Set up registration and the UserMgr service key following [the access
   guide](accounts.md#configure-usermgr). Configure the selected production
   environment explicitly. Do not copy a developer's local configuration.

## Service and authorized ingress

Adapt [the service unit](../deploy/cfor.service.example) privately. Use a
dedicated `cfor` account and a `cfor-proxy` socket group shared only with
the authorized Nginx worker. Ensure group membership takes effect on restart.
The service uses one Gunicorn worker with four threads. Ask answers, jobs,
cancellation and browser state are process-local. **Do not increase the worker
count or balance requests across replicas.** The launch target is now
`cfor.web:create_app()`. Leave `SCRIPT_NAME` unset. The proxy supplies the
prefix. Remove legacy account-directory and local sign-in settings from the
new unit. Check the environment and paths against the example before startup.

Example root-only `/etc/cfor/service.env` for the supplied systemd unit:

```ini
CFOR_ACCESS_MODE=usermgr
USERMGR_ORIGIN=https://manager.example.invalid
OR_CF_DB_PATH=/srv/cfor/readonly/campaign.db
CFOR_REVIEWS_DB_PATH=/var/lib/cfor/reviews.db
PYTHON_DOTENV_DISABLED=1
```

The unit loads both keys with systemd credentials. Some hosts use an ACL
that sets group permission bits on the credential files. Before starting
Gunicorn, the unit copies each key into its runtime directory with mode
`0600`. CFOR reads only those owner-only copies. Verify that the Nginx
worker can connect to the socket and cannot read either file. Systemd
removes the runtime directory on stop.

Provision the CFOR-specific UserMgr key as
`/etc/cfor/recheck.key`. Generate the separate ingress key once during private
setup. For example, in a root-only terminal with both parent directories
already secured, create two **new** files without printing secrets.

```sh
umask 077
python3 - <<'PY'
from pathlib import Path
import secrets
key = secrets.token_urlsafe(32)
with Path("/etc/cfor/proxy.key").open("x") as app:
    app.write(key)
with Path("/etc/nginx/cfor/proxy-key.conf").open("x") as nginx:
    nginx.write(f'proxy_set_header X-CFOR-Proxy "{key}";\n')
PY
```

The key prevents accepting a browser's own identity headers at a direct
listener. Also restrict socket traversal, remove old TCP listeners, and
disable alternate virtual hosts, port forwards and direct backend routes.
Keep the proxy configuration dump private. It contains the ingress key.
Never log request or response headers, raw query strings, bodies or keys.
Audit sibling services for SSO cookie leakage and same-origin script risks.

Use [UserMgr’s session-aware Nginx configuration](https://github.com/SaveOregonSchools/UserMgr/tree/main/proxy).
Review the existing server and merge these changes without replacing other
locations.

- Include [cfor-http.conf](../deploy/nginx/cfor-http.conf) once inside `http`.
  Include [cfor-location.conf](../deploy/nginx/cfor-location.conf) inside
  the trusted, host-checked HTTPS server. Keep stricter ingress rules there.
  Install UserMgr's current `app.conf` at the referenced path, including
  `X-UserMgr-Session`. Inspect the internal check and sign-in handler.
- Verify the fixed `cfor` target, stripped path, four overwritten identity
  headers, original URI on the internal check, private ingress header, exact
  host and same-origin POST policy. Only the manager receives the SSO cookie.
  Only `cfor_session` may pass to or from CFOR. Allow the backend to reach
  the manager's verified HTTPS revalidation endpoint. Never cache grants.
- Check the inherited proxy read timeout against the 90-second Ask deadline,
  optional model timeouts, large exports and long queries. If necessary
  adjust the timeout in a private CFOR-only copy of the include and retain
  all its security directives. Keep buffering off. Check optional Ollama
  endpoints and evidence disclosure policy separately before enabling them.
- Validate the unit and `nginx -t` before activation. Confirm the app starts
  with the private credentials and socket and that an unrelated local user
  cannot open that socket. After reload, retest every path to the service.

## Isolated release checks

Use test-only stores. The regular suite uses the installed session-aware
client for protected-mode tests. Confirm that these tests ran. To exercise
the real manager handlers, use an isolated Python 3.14 environment with
UserMgr’s server requirements, the matching checkout and CFOR's dev
dependencies. The Nginx test uses temporary TLS, ephemeral ports, an actual
Unix socket and stub services on Linux with Nginx and OpenSSL.
For GitHub Actions set the repository variable `CFOR_USERMGR_REVISION`
to a reviewed session-aware UserMgr commit SHA. Without it the basic CI
job skips tests that need the external client or server.

```sh
python -m pytest -ra
export CFOR_USERMGR_SOURCE=/path/to/reviewed/UserMgr
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$CFOR_USERMGR_SOURCE" CFOR_TEST_USERMGR=1 python -m pytest -ra tests/test_usermgr_integration.py
python tests/test_nginx.py
```

On the rehearsal stack, verify registration, MFA, anonymous denial,
unassigned users, mapped Users and Admins, prefix links and assets. Check
old sessions, direct URLs, forged headers, CSRF failures and method denials.
Confirm historical cases, notes, exclusions, AI summaries and evidence
against the original. Write a test review, restart and reopen it. Verify
reports, full CSV, Ask follow-ups and cancellation across users, logins and
workspaces. Test role changes, logout, revocation during an export and a
manager outage. No fallback is acceptable. Restore the rehearsal backup
in isolation and repeat the data and access checks.

## Cutover and rollback

Freeze writes and account changes. Repeat snapshots and reconciliation if
anything changed. Preserve legacy rollback material privately and coordinate
invalidation of **only** this app's old sessions with the account-store owner.
Expire the old root-path CFOR cookie during transition. Keep the new
`/cfor/` cookie intact. Restart with empty application state. Reconcile grants
by UUID and role before opening ingress, verify unaffected routes and repeat
the smoke tests. Maintain one active writable copy of the review set.

On any ownership discrepancy, data loss, authentication failure or unexpected
reachability, close ingress and stop CFOR. Preserve the latest map, shared
and personal files and all post-cutover writes. Follow the [rollback
procedure](workspace-migration.md#rollback). Restore the prior service,
proxy and routing together only after verifying ownership, current access
and fresh sign-in. Never roll a shared account database back over other
applications' writes or expose a standalone process on the network.
