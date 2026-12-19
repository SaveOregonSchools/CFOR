# Preserve CFOR investigations during the UserMgr cutover

Use the operator commands below offline. **Rehearse on isolated copies first.**
Keep CFOR stopped, block public requests and freeze changes for the final
reconciliation. Use one operator process at a time. The commands never send
data to UserMgr. Only the operator can verify who owns an investigation or
approve a grant.

## Protect the original set

1. Resolve the legacy CFOR account directory on the actual host. Record which
   store supplied each identity. Coordinate a write freeze with any other app
   using it. Take a consistent backup of that store, the shared review file
   named by `CFOR_REVIEWS_DB_PATH` and **all** files in its sibling directory
   with `.users` appended to the full filename. Retain the prior release,
   configuration and access controls. Test recovery privately.
2. Use closed files or SQLite backups made under the freeze. The migration
   reads a **separate closed copy** of the version 1 account database. Never
   point the web process at it. Treat that copy as credential material even
   though the migration queries only identity names and IDs, temporary status,
   CFOR memberships and `cfor_review_keys`. Keep passwords, hashes, legacy
   sessions and other applications' grants out of the handoff.
3. Verify the shared file and every personal file against the source. Compare
   hashes, counts and representative cases, decisions, notes, exclusion
   reasons, AI briefs and evidence. Use private local storage outside releases,
   repositories and web roots. Restrict directories to mode `0700` and files to
   `0600` on Linux. On Windows restrict ACLs to the intended operators and
   service account. Use a separate private operator directory for the plan and
   account snapshot.

The commands reject attached journals, links, inconsistent SQLite snapshots,
incomplete review schemas, unexpected files in `.users`, orphaned files or
keys and ambiguous associations. Never discard a journal to pass a check.
Recover a coherent set using SQLite. If the schema predates the current
legacy release, test the legacy upgrade on copies and reconcile the records
before taking new snapshots. A key with no file is an error even if the
owner thinks the workspace was empty.

## Review a private inventory

Set `REVIEWS` to the absolute shared review filename, `SNAPSHOT` to the
closed legacy copy and `PLAN` to a new private filename ending in
`.migration.json`. The example uses a POSIX shell in the CFOR virtual
environment. Run the same module with the equivalent arguments on Windows.

```sh
umask 077
python -m cfor.migrate inventory --reviews "$REVIEWS" --accounts "$SNAPSHOT" --plan "$PLAN"
```

Inventory writes only the new plan. Review each row in a private editor.
It covers all CFOR memberships and every identity with a workspace key,
including those without a current grant. Keep its source path, review path,
row order, legacy fields, keys and SHA-256 digests intact. Recreate the plan
if any inputs change between rehearsal and cutover.

Identify each person by **source store plus legacy ID**. Corroborate ownership
independently with the person or trusted records and keep evidence of that
review privately. In UserMgr verify the intended account and read its UUID
from the manager's user edit URL (`/usermgr/users/<uuid>`). Never infer a
link from matching names or numbers. For new accounts use UserMgr's private
one-time enrollment, a new passphrase and authenticator. Withhold CFOR grants
while reconciling. A second operator should cross-check every link and role.

Only these four fields can change in each JSON row.

| Field | Operator decision |
| --- | --- |
| `uuid` | Supply the unique, canonical, lowercase UserMgr UUID of the verified owner. |
| `verified` | Set to `true` only after independent ownership verification. Every existing key requires both this flag and a UUID. An unresolved owner stops cutover. |
| `approve` | Set to `true` only for an approved, enabled, non-temporary CFOR member retaining their recorded role. Missing and disabled memberships and temporary accounts must stay unapproved. |
| `create` | Set to `true` only for an approved member with **no legacy key**, after confirming no prior personal work is missing. This explicitly requests a new empty workspace. |

Leave the defaults for unapproved identities without a workspace. A verified
but unapproved historical owner's key is retained in a sealed association.
That UUID cannot open CFOR, even with an accidental grant. If any ownership
is disputed, keep the complete source set intact and reconcile it before
applying the plan.

## Dry run, publish and verify

Run each command separately. Stop on any failure. Review the approved
count and compare the plan to your access decisions before applying it.

```sh
python -m cfor.migrate check --reviews "$REVIEWS" --accounts "$SNAPSHOT" --plan "$PLAN"
python -m cfor.migrate apply --reviews "$REVIEWS" --accounts "$SNAPSHOT" --plan "$PLAN"
python -m cfor.migrate validate --reviews "$REVIEWS" --accounts "$SNAPSHOT" --plan "$PLAN"
```

- `check` is the **read-only dry run**. It checks the complete plan and
  compares all original review files byte-for-byte by digest.
- `apply` repeats the checks, creates any explicitly requested new files
  and writes the bindings as one SQLite transaction to a **new**
  `<reviews>.workspaces.db`. It refuses to overwrite a map. The map holds
  UUIDs, original random 48-character keys, legacy IDs where applicable and
  the sealed flag. Existing `<reviews>.users/<key>.db` files and the shared
  database stay in place. No existing review or account file is written.
- `validate` compares the published associations to the plan and frozen
  source and checks the review digests again. Run this **before allowing
  any edits**. Back up the map, all personal files and shared file together.
  Archive the approved plan separately for future reconciliation.

After proxy and session checks pass, a UserMgr manager can apply only the
approved `cfor` grants in the plan. Compare each UUID and role against
UserMgr before opening traffic. An app Admin has no implied UserMgr privileges.
Test with two Users and an Admin against disposable copies. Check historical
cases and exports, new edits after restart, denied cross-user access and
Admin switching between shared and personal cases. Also test logout,
downgrades, revocation during a request and unavailability of UserMgr.

## Future provisioning and backups

### Automatic setup on first visit

This optional Linux systemd service applies only to UserMgr installations.
After setup, create or enroll the person in UserMgr and grant **CFOR User**
or **CFOR Admin**. On their first authorized visit to CFOR, the helper
creates one empty personal database for the verified UUID. A User opens it
directly. An Admin starts in the shared workspace and can switch to their
personal one. Existing network restrictions still apply.

Giving a person access to another app, signing in to UserMgr alone, or
requesting a static file creates nothing. Revoking access preserves the
workspace. Restoring access to that same UUID reuses it. A replacement
account has a different UUID and never inherits investigations by name.

1. Stop CFOR. Finish migration, reconcile every historical owner and file,
   run the offline audit and back up the entire set. Only proceed when all
   existing UserMgr UUIDs with prior work are accounted for. Start from an
   audited empty map only for a new installation.
2. Create a separate private directory on persistent local storage, outside
   the review directory. As the CFOR service account, seed the ownership
   history **once**, at its final absolute path. These examples assume the
   service uses the paths in the sample units.

   ```sh
   install -d -o cfor -g cfor -m 0700 /var/lib/cfor-provision
   sudo -u cfor /opt/cfor/.venv/bin/python -m cfor.provisioner seed \
     --reviews /var/lib/cfor/reviews.db --history /var/lib/cfor-provision/history.db
   ```

3. Install the [socket](../deploy/cfor-provision.socket.example) as
   `/etc/systemd/system/cfor-provision.socket` and its
   [service](../deploy/cfor-provision.service.example) as
   `/etc/systemd/system/cfor-provision.service`. Adapt the paths to your
   release. Set `CFOR_PROVISION_SOCKET=/run/cfor-provision.sock` in the
   shared CFOR service environment. Keep the web service's read-only
   map and inaccessible history directory from the [web unit](../deploy/cfor.service.example).
   Restrict the helper's network access to what it needs for UserMgr HTTPS
   and name resolution. Keep the socket and both credentials private.
4. Run `systemctl daemon-reload`, then `systemctl enable --now cfor-provision.socket`
   and `systemctl start cfor.service`. The socket starts the helper as
   needed. It exits when idle. Test with a newly enrolled account, repeat
   the visit and confirm there is exactly one new binding.

The helper checks the local peer, verifies the live CFOR grant and session
with UserMgr, and checks them again before committing. It compares the
map with the separately stored history and all personal files. It writes
both ownership records in one SQLite transaction. Keep both ownership
databases in rollback journal mode on local storage. If a file is missing,
sealed, unaccounted for or inconsistent, investigate before retrying.
The helper never repairs an ownership discrepancy. An interrupted operation
can leave an unbound file. Preserve it for reconciliation. An unavailable
helper blocks first-time setup. Users with valid existing bindings still
use their workspaces through the usual UserMgr checks.

For backups and restores stop the web service, socket and helper. Preserve
the shared file, complete personal directory, map and history together,
including any journals. Keep the original absolute paths. Run the offline
audit and verify the history before restarting.

```sh
sudo -u cfor /opt/cfor/.venv/bin/python -m cfor.provisioner verify \
  --reviews /var/lib/cfor/reviews.db --history /var/lib/cfor-provision/history.db
```

Do not reseed a missing history or edit the map alone. Restore a consistent
set and reconcile any newer writes. To suspend automatic setup, stop both
provisioning units, disable the socket, remove `CFOR_PROVISION_SOCKET`
and restart CFOR. Retain the history and all bindings.

### Manual provisioning

Use these commands on installations without a provisioning history.
These commands need no legacy database. Run offline after backing up the set.

```sh
python -m cfor.migrate audit --reviews "$REVIEWS"
python -m cfor.migrate provision --reviews "$REVIEWS" --uuid "$NEW_UUID"
python -m cfor.migrate confirm --reviews "$REVIEWS" --uuid "$VERIFIED_UUID" --legacy-id "$LEGACY_ID"
```

- Use `audit` after authorized writes or a restore. It checks the map, file
  coverage and SQLite consistency. Compare with your latest trusted backup
  and case records separately. The frozen migration digests cease to apply
  after edits.
- Use `provision` only for a verified new owner without earlier investigations.
  It refuses existing UUIDs, including sealed ones. It creates a fresh random
  key and database. Re-run `audit`, back up the updated set, then grant the
  intended access in UserMgr.
- Use `confirm` only after independently resolving a previously sealed case
  and recording new approval. Both IDs must match the existing sealed pair.
  This releases the same key to the same UUID. The UserMgr grant remains a
  separate decision. Never provision a replacement for a missing mapping.

For a **completely new** installation only, use
`python -m cfor.migrate init --reviews "$REVIEWS"` before provisioning.
For intentionally unrestricted personal use, `init-standalone` marks a
fresh database for that mode. A renamed or copied personal database lacks
this marker. Standalone also rejects files with adjacent maps or personal
directories. Keep the new database separate from every protected review set.
Neither initialization command imports any history.

## Rollback

1. Block ingress and stop CFOR. Preserve the complete current set, including
   the map, every file in `.users`, the plan and any journals. Suspend CFOR
   grants while reconciling. Verify all backups in isolation.
2. A failed operation can leave a new incomplete map or unbound newly created
   files. Compare the entire directory with the frozen inventory. Retain these
   artifacts privately and rehearse recovery in a fresh directory. Never
   delete an unidentified file, fabricate a missing key or retry with an
   existing map.
3. Before new writes, verify the original hashes, keys and grants against
   the preserved legacy set. After any writes, preserve the **latest**
   shared and personal files. Reconcile each by key and verified owner.
   New keys may have no corresponding legacy association. Keep those cases
   offline until they can be restored to the verified owner. Avoid reverting
   the shared accounts database or overwriting newer work with a snapshot.
4. Restore the prior private application and proxy only after checking for
   stale grants and invalidating old CFOR sessions through the authorized
   legacy operator process. Coordinate any shared-store work with its other
   users. Require fresh sign-in and repeat ownership and access tests before
   reopening. Keep traffic blocked if any check fails.
