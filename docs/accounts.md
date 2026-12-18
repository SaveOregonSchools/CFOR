# Accounts and investigations

Choose the account directory **before the first sign-in**. A standalone
installation needs only CFOR. If you already run IRS990 on the same trusted
host, you can give selected people one login name and password for both
apps. Each app still requires a separate sign-in. This is shared password
storage, without browser single sign-on or an external identity provider.

Run operator commands in a private terminal as the operating-system user
that runs CFOR. The examples use the Windows virtual environment from the
[installation guide](../README.md#install). On Linux use the equivalent
`.venv/bin/python`. Replace `YOUR_LOGIN` and `COLLEAGUE` with real login
names. Keep passwords out of commands, environment files and logs.

## Standalone setup

Leave `CFOR_AUTH_DIR` unset for a private account database at
`~/.local/share/cfor/access/accounts.sqlite3`. The home directory belongs
to the user running the process. CFOR ignores `IRS_AUTH_DIR`.

```powershell
.venv\Scripts\python -m cfor.access status
.venv\Scripts\python -m cfor.access init YOUR_LOGIN
```

`status` reports whether the directory has other app memberships and
whether CFOR has an active administrator. It never lists login names.
Use `init` once to create the first CFOR Admin. Enter a private passphrase
twice when prompted. Login names are case-insensitive, 2–80 ASCII characters
long, start with a letter or digit and may also contain `. _ @ + -`.
Passphrases must be 15–256 characters long. CFOR stores a scrypt hash.

Start CFOR and sign in. Until setup completes, the sign-in page displays
operator instructions and returns HTTP 503. There are no default credentials
and the web app cannot create its first administrator.

## Share an existing IRS990 account directory

Only share between mutually trusted applications using the compatible
account store on one host. They need the same private, writable local
directory, normally under one operating-system user. A process with write
access to the account database can change credentials for every linked app.
Use standalone stores if those processes require isolation.

1. Identify the directory used by the running IRS990 service. Its default is
   `~/.local/share/irs990/access` under its service account. If IRS990 sets
   `IRS_AUTH_DIR`, use that path. Back up the store before adding memberships.
2. Set `CFOR_AUTH_DIR` for both the CFOR terminal and web service to that
   **directory**. Leave IRS990 pointed at its existing directory. The example
   below assumes both apps run under the same Windows user with the IRS990
   default. A PowerShell environment assignment lasts only for this session
   and its child processes. Persist the same absolute path for future starts.
3. Check `status`. If the account database is missing, verify the path and
   service user before proceeding. For a first CFOR Admin who already has a
   permanent IRS990 password, use `grant`. Skip `init` in this case.

```powershell
$env:CFOR_AUTH_DIR = Join-Path $HOME '.local\share\irs990\access'
.venv\Scripts\python -m cfor.access status
.venv\Scripts\python -m cfor.access grant YOUR_LOGIN Admin
.venv\Scripts\python -m cfor.access status
```

Restart CFOR with that setting. Verify the existing password works and the
CFOR account menu shows **Admin**. For each additional existing identity,
grant the intended CFOR role explicitly.

```powershell
.venv\Scripts\python -m cfor.access grant COLLEAGUE User
```

An identity must have changed any temporary password in its original app.
Enroll an Admin first. Each membership can be granted once. The CFOR
command always targets `cfor`. Creating a new login in CFOR grants only CFOR
access. To give that person IRS990 access later, the host operator can run
`python -m access --app irs990 grant COLLEAGUE User` from the IRS990 checkout
using its environment and the same directory, once IRS990 has an Admin.

**Switching directories does not merge users or cases.** Identical names in
independent stores identify different accounts. If either installation
already has personal investigations, preserve the original store and case
files together and plan the transition on copies. Never overwrite another
app's account database.

## Roles and investigation access

| Role | What the person can do |
| --- | --- |
| User | Run built-in queries and investigations, export results, use Ask Database including validated read-only Manual SQL, manage personal cases and change their own password. |
| Admin | All User functions, plus manage CFOR accounts, access the shared Admin investigations, select models, refresh plugins and run additional plugins outside the curated list. |
| Host operator | Use the private terminal for first setup, linking identities, shared password recovery, backups and restores. This is operating-system access, separate from the web roles. |

Only give accounts to people allowed to query and export campaign records.
All members use the same read-only research database. Treat installed
plugins as trusted Python code and use only trusted Ollama endpoints.

Existing investigations stay in the shared Admin workspace, the default at
Admin sign-in. On **Investigations**, choose **Open my personal cases** or
**Open shared admin cases**. Check the workspace before saving a finding or
editing notes. Reload forms open in other tabs after switching. A promotion
grants access to all shared cases. Demotion removes shared access and
preserves the person's own cases. Admins have no menu to browse another
person's cases. Treat Admins and host operators as trusted because they can
reset passwords or access files.

## Manage access and recover a password

Open the account menu and select **Accounts** as an Admin. Choose **Add an
account** for a new identity, set its role and send its temporary password
privately. On first sign-in the recipient must choose a permanent password
and sign in again. Use **Manage** to change roles, disable or re-enable
access, or issue a temporary password for another CFOR-only member.

Changing a role or enabled status ends that person's CFOR sessions. Keep at
least one enabled Admin with a permanent password. Disabling someone in one
app leaves other memberships intact. For complete removal of access, disable
each membership separately.

Use **Change password** for your own account. A password change affects
every linked app and ends all sessions for that identity. Only a host
operator can reset a forgotten shared password or recover the sole Admin.
After verifying the person's identity, run this for a CFOR member.

```powershell
.venv\Scripts\python -m cfor.access recover YOUR_LOGIN
```

Recovery sets a new permanent password and leaves roles and disabled
memberships unchanged. **Sign out** ends the current CFOR session.
Sessions expire after 12 hours. Repeated failed sign-ins can trigger a
15-minute delay across apps sharing the directory. Behind a proxy, several
people may appear to use the same source address.

## Service settings

For an editable installation, use the ignored project `.env` or set process
environment variables. Existing process values take precedence. For a packaged
service, supply variables explicitly to the service and operator commands.
Restart CFOR after configuration changes.

- `CFOR_AUTH_DIR` takes an absolute directory path outside Git checkouts,
  releases, web roots, campaign data and review directories. Keep it private.
  On Linux use mode `0700` for the directory and `0600` for the database.
  On Windows restrict access with filesystem permissions.
- `CFOR_AUTH_SECURE=1` requires HTTPS and sets the Secure cookie flag. This
  is the default outside Windows. Set it explicitly for every hosted install.
  `0` is for direct loopback HTTP only and defaults on Windows. Both the
  client address and the requested host must be local for HTTP. Use
  `http://127.0.0.1:5180`. Keep debug off.
- `CFOR_SECRET_KEY` is optional. Without it each process generates a new key
  and a restart requires fresh sign-in. For stable sessions supply a private
  random value of at least 32 characters, identical across CFOR workers and
  distinct from keys in other apps. Keep one worker for now because Ask
  Database keeps follow-up state in process memory.

Use a dedicated HTTPS hostname, even when sharing accounts. Cookies have
host scope and use the root path. Different ports and URL prefixes do not
isolate them. Keep the production server on loopback and have the trusted
proxy validate the host and set the HTTPS scheme. See
[Flask's security guidance](https://flask.palletsprojects.com/en/stable/web-security/)
and the [Linux staging checklist](linux-readiness.md).

## Backup and restore

Keep a coordinated, private backup of the following files. Pause changes in
all linked apps while capturing a recovery set.

- The account snapshot includes **all apps** in the directory, password
  hashes, memberships and the mapping to CFOR personal case files. The CLI
  clears sessions and sign-in attempts in the copy and checks its integrity.
- The shared Admin database is `data/cfor_reviews.db` by default or the file
  named by `CFOR_REVIEWS_DB_PATH`. Append `.users` to that full filename
  to find the personal databases, such as `data/cfor_reviews.db.users/<random>.db`.
  Save the entire directory. Use SQLite backups or copy closed databases with
  their journals. Preserve the names and layout.
- Back up the campaign database separately. The account command only copies
  `accounts.sqlite3`.

The following example uses fresh private directories. Run the backup with
the active account settings. For a restore test, use a separate terminal and
set `CFOR_AUTH_DIR` to a **new destination**. The argument to `restore` is
the **source** backup directory. Neither operation overwrites a database.

```powershell
# Backup
.venv\Scripts\python -m cfor.access backup C:\PrivateBackups\snapshot-01\accounts

# Restore test in a separate terminal
$env:CFOR_AUTH_DIR = 'C:\PrivateRestore\accounts'
.venv\Scripts\python -m cfor.access restore C:\PrivateBackups\snapshot-01\accounts
.venv\Scripts\python -m cfor.access status
```

Restore the matching review set to a private test path and point
`CFOR_REVIEWS_DB_PATH` there before testing. Verify sign-in, roles and the
expected personal and shared cases. An old snapshot can restore old passwords
and access. Reconcile later changes before reopening access. For a real
restore, stop all linked services, preserve the current files and coordinate
the directory change across every app.
