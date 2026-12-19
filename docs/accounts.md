# CFOR access and investigations

CFOR has no local accounts, login, password reset, credential database or
browser enrollment. A missing or unknown `CFOR_ACCESS_MODE` stops startup.
Web requests require an existing, complete review database at the absolute
`CFOR_REVIEWS_DB_PATH`. [Migrate existing installations](workspace-migration.md)
before switching releases. An empty replacement can hide a lost investigation.

## Choose the boundary

| Mode | Who can open CFOR | Investigations |
| --- | --- | --- |
| `standalone` | Anyone on the trusted local machine. Full console and refresh access without sign-in. | A single local file. No workspace switching. |
| `usermgr` | A current UserMgr login with an active CFOR grant, through the authorized proxy, and a verified, unsealed workspace association. | Users see only their own cases. Admins start in the shared workspace and may switch to their own. |

Standalone accepts direct loopback requests using a loopback host. It rejects
forwarded identity and proxy headers, personal paths under `*.users`, linked
files and shared files with an adjacent map or personal directory. Keep the
file outside every protected set. Only `init-standalone` marks a file for
unrestricted use. A renamed personal database lacks this marker. Never publish the development server or use
standalone for outage recovery. See [first run](../README.md#standalone-for-personal-use).

In protected mode **User** can run approved research modules, use the configured
Ask model and guarded SQL, maintain personal investigations, request briefs and
export their own results. **Admin** can also refresh query plugins, run additional
plugins, select a model and switch workspaces. Neither role grants access to
another person's workspace. A CFOR Admin does not become a UserMgr manager.
UserMgr managers need an explicit CFOR grant.

## Configure UserMgr

Use a [UserMgr](https://github.com/SaveOregonSchools/UserMgr) release that includes
`docs/integration.md`, `trusted_session`, `Revalidator`, the four verified proxy
headers and the sign-out confirmation page. Upgrade the manager, client and
proxy together if necessary. A three-header installation cannot serve this
version of CFOR. A standalone Windows installation can remain independent
of a protected Linux server. Each installation keeps its own review files.

1. Install the reviewed client in CFOR’s environment. From a separate, clean
   checkout of UserMgr, build a wheel or run `python -m pip install /path/to/UserMgr`
   on a **build copy**. This installs the standard-library client. Keep the
   server environment and database key separate. Check the client before use.

   ```sh
   python -c "from usermgr_client import register_app, trusted_session, Revalidator"
   ```

2. Set `USERMGR_ORIGIN` to the manager’s canonical HTTPS origin without a
   path, for example `https://manager.example.invalid`. CFOR uses this
   origin by default. For a [separate HTTPS port](#separate-https-port),
   configure both applications before registration.
   Use a valid, backend-trusted certificate. Set `CFOR_ACCESS_MODE=usermgr`,
   `OR_CF_DB_PATH` and `CFOR_REVIEWS_DB_PATH`. Disable debug and request-body
   logging. Use the [Linux configuration](linux-readiness.md) for private keys,
   routing, storage and a one-worker service.
3. On the manager host, use UserMgr’s own server environment to run
   `python -m usermgr recheck-key cfor /private/cfor/recheck.key` with a
   **new** filename in a private directory. Merge the printed digest entry
   into the manager’s `USERMGR_RECHECK_HASHES` JSON object, preserving other
   entries. Restart the manager during a coordinated window. Supply the raw
   file only to CFOR as `CFOR_RECHECK_KEY_FILE`. A missing or mismatched
   recheck configuration prevents protected use.
4. Provision a **different** random ingress key, generated with
   `secrets.token_urlsafe(32)`, to Nginx and CFOR as described below. Both
   key-file settings require absolute paths and private permissions. Use
   mode 0600 or service credentials and never commit these files.
5. Configure the protected routes with ingress closed to users. In UserMgr,
   invite app ID `cfor` with path `/cfor/`. Run the following in a private
   terminal with CFOR’s environment active. Enter the one-time token only
   at the hidden prompt. An operator-controlled pipe to stdin also works.

   ```sh
   python -m cfor.access.register --origin https://manager.example.invalid
   ```

   The installed `cfor-register` command is equivalent. CFOR submits the
   display name **CFOR** for approval. Check the registry after a lost
   response. Never add a registration token to service settings or arguments.
   Review the ID, path and host before approval. Keep grants empty until
   routing, key configuration and data reconciliation are verified.
6. For existing accounts use [the reviewed migration plan](workspace-migration.md).
   For a completely new installation run `python -m cfor.migrate init --reviews "$CFOR_REVIEWS_DB_PATH"`
   once. By default, use `provision` for each independently verified new
   UserMgr UUID. Linux sites may opt into [automatic first-visit setup](workspace-migration.md#automatic-setup-on-first-visit)
   after all existing owners are reconciled. Grant only the approved CFOR
   role in UserMgr. The web process always reads the ownership map without
   write access. Missing historical files or conflicting ownership block access.

## Separate HTTPS port

For a dedicated CFOR listener on the same hostname, set
`CFOR_ORIGIN=https://manager.example.invalid:7444` in CFOR. Use the exact
browser origin with no trailing slash, path or default port. Add
`"/cfor/":7444` to UserMgr’s `USERMGR_APP_PORTS` JSON object, preserving
all other apps. Follow [UserMgr’s separate port setup](https://github.com/SaveOregonSchools/UserMgr/blob/main/docs/operations.md#optional-separate-https-ports)
for listener configuration and fresh sign-in.

The CFOR listener must accept only the configured host, port and `/cfor/`
path. Check POST origins against `CFOR_ORIGIN` and pass the browser’s
`Origin` unchanged. Send CFOR the exact app `Host` including its nondefault
port. For the private authorization subrequest, send the manager’s `Host`
instead. Direct anonymous browser navigations to `/usermgr/launch/cfor`
on the manager origin. Registration, grant rechecks, account settings and
sign-out all use `USERMGR_ORIGIN`. Cookies can cross ports on one host, so
the proxy must still filter them.

## Request and session checks

CFOR expects the proxy to overwrite the four UserMgr headers, host, HTTPS
scheme, prefix and `X-CFOR-Proxy`. The extra key protects the private hop.
It carries no user identity or permissions. Restrict access to the Unix socket
as well. Use [Nginx authorization subrequests](https://nginx.org/en/docs/http/ngx_http_auth_request_module.html)
for every route, including assets. CFOR trusts one scheme and prefix hop via
[ProxyFix](https://werkzeug.palletsprojects.com/en/stable/middleware/proxy_fix/).
The proxy strips `/cfor` from the upstream path. It must pass only the
`cfor_session` application cookie and discard browser Authorization headers.
Never forward the SSO cookie to CFOR.

CFOR validates the session and active grant on entry, rechecks before a
review commit and before returning results, and checks periodically during
long SQL and model calls and before every streamed batch. Denial, a role or
grant change, timeout or outage stops further delivery. Previously downloaded
bytes cannot be withdrawn. Discard interrupted CSV files and rerun the export.
A request already sent to a model may finish remotely. CFOR discards its result
on lost authorization.

The application cookie is signed with a random process key. It holds a random
state reference and CSRF token. Protected cookies are host-only, Secure,
HttpOnly and SameSite=Lax under `/cfor/`. POST requests need an exact origin
and one matching form token. State is tied to the app, UUID, login, role and
review selection. A change rotates the token and invalidates previous Ask
answers and jobs. Refresh old tabs before submitting. Restarting the worker
loses temporary state without ending UserMgr sessions or removing reviews.

**My account** opens UserMgr. **Sign out** opens UserMgr’s confirmation form
and signs out that browser across apps when confirmed. A stale CFOR cookie
cannot authorize another request. **My account** also supports ending all
logins. Manage grants, resets and deactivation in UserMgr alone.
