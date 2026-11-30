# PowerTwin — Deployment and Cybersecurity Specification

## 1. Container Infrastructure & Docker Compose

PowerTwin is packaged and deployed as a multi-container microservice application managed via `docker-compose.yml`.

```
+-------------------------------------------------------------------------------+
|                           DOCKER COMPOSE TOPOLOGY                             |
|                                                                               |
|  +-------------------+  +-------------------+  +---------------------------+  |
|  |   frontend        |  |    backend        |  |       timescaledb         |  |
|  | Nginx + React HMI |  | FastAPI + Engine  |  | PostgreSQL + TimescaleDB  |  |
|  | Port: 8080        |  | Port: 8000        |  | Port: 5432 (Internal)     |  |
|  +-------------------+  +-------------------+  +---------------------------+  |
+-------------------------------------------------------------------------------+
```

### 1.1 Service Decomposition
- **`backend`**: Python 3.12+ FastAPI app hosting the simulation engine and the REST API. Runs as non-root user `powertwin`. **There is no WebSocket gateway** — the API registers 16 HTTP operations and no WebSocket route at all. **The backend does not host the Modbus TCP protocol server either**: the CIL gateway is a standalone component that the application never constructs and never starts, so a running backend opens no command-accepting socket (see `docs/08_COMMUNICATION_SPECIFICATION.md` §3.5).
- **`frontend`**: Nginx web server serving the compiled React/TypeScript static build and proxying `/api/` and `/health` to `backend`. There is no WebSocket location and no `Upgrade` handling in the shipped nginx configuration.
- **`timescaledb`**: TimescaleDB container for time-series metrics and audit persistence.
- There is **no `redis` service**: `docker-compose.yml` defines `timescaledb`, `migrate`, `backend` and `frontend` and nothing else, and no Redis client appears anywhere in the source. The HMI reaches the platform over HTTP polling (2 s on `/api/v1/overview`, 5 s on `/health`), so there is no broadcast layer to decouple.

### 1.2 Image Provenance

A deployment runs only the images it built, and the migration runs the same
image as the application it prepares the database for.

- **One backend image per Compose project.** Both compose files declare the
  image once, in an extension field that the `backend` and the `migrate`
  service merge in:

  ```yaml
  x-backend-image: &backend-image
    image: powertwin-backend:${COMPOSE_PROJECT_NAME:-powertwin}
    pull_policy: never
    build:
      context: .
      dockerfile: deployment/Dockerfile.backend
  ```

  The `migrate` service therefore runs the **exact** image the `backend`
  service of the same project runs, built from the same source. The previous
  arrangement — a migration service naming the fixed tag
  `powertwin-backend:latest` — could apply the schema of one build against
  the application of another, and the mismatch stayed invisible until the
  application read a column the schema did not carry. The image name carries
  the Compose project name, so two projects never overwrite each other's
  build.
- **The image is never fetched from a registry.** `pull_policy: never`
  together with the `build:` section means Compose builds the image from
  this repository and never pulls it. A name like `powertwin-backend` could
  be registered by somebody else; a deployment must never start an image it
  did not build.
- **The database image is pinned by digest.** The `timescaledb` service names
  `timescale/timescaledb@sha256:5d7a…`, the image of
  `timescale/timescaledb:2.32.1-pg16`, instead of the floating
  `latest-pg16` tag. The same digest is the one the release pipeline's
  migration drift gate runs against and the one the disposable test database
  uses, so the repository reviews one database server. The procedure for
  updating the pin deliberately is in `docs/CI_CD_GUIDE.md` §7.3.2.

---

## 2. Network Isolation & Binding Policies

To enforce Safety Rule **SR-003** and **SR-012**:
1. **Internal Container Network**: the `timescaledb` service binds exclusively to an isolated internal Docker bridge network with zero exposed host ports.
2. **Local Interface Binding**: In development and simulation-only modes, the backend binds its HTTP listener strictly to `127.0.0.1` or the container internal gateway. Production deployments bind to `127.0.0.1` or an explicit documented trusted host; `0.0.0.0` (all interfaces) is rejected at startup by the safety invariants. A **host** run binds `127.0.0.1`: a host process that binds every interface exposes the writable control API to the whole network. The container is a different case and is left as it is — the backend image binds every interface *inside* the container and Compose publishes the port to `127.0.0.1` on the host, so that bind never reaches a host network.
3. **Hardware Network Separation**: Physical network interfaces connected to field networks (if ever authorized in future phases) must reside on isolated physical NICs completely segregated from the application management network.

---

## 3. Cybersecurity & Access Control

### 3.1 Authentication & Role-Based Access Control (RBAC)
- All REST requests require JWT Bearer tokens or API Keys. (There are no WebSocket requests: the platform exposes no WebSocket endpoint.)
- Three user roles are defined:
  - `Viewer`: Read-only telemetry, SLD, and dashboard view. Cannot submit control setpoints or alter simulation state.
  - `Operator`: Can submit active/reactive setpoints, execute play/pause/step simulation commands, and acknowledge alarms.
  - `Admin`: Full configuration access, scenario loading, plugin management, and audit log inspection.
- Role permissions are enforced server-side by `backend.app.core.authentication`. The frontend role keys match the backend role enum values; UI visibility is a convenience only and never grants authority.
- User accounts and credential hashes are stored in the database via `backend/app/core/users.py`.
- Production accounts are provisioned with `scripts/seed_users.py` (run once after database migration). The script takes the administrator's password on the command line (`--admin-password`) or through `POWERTWIN_ADMIN_PASSWORD`, and never embeds credentials in the source or the frontend build.
- In development mode, the shared password of the three local-only accounts is either supplied by the operator through the ignored `.env` file (`POWERTWIN_DEV_PASSWORD`, handed to the backend service alone) or generated as a process-scoped random secret when none is supplied. The value is never written to a tracked configuration file, never reaches the database, the migration service or the frontend build output, and is never logged. A production process ignores the variable entirely and resolves its identities from the database alone.
- Authentication is rate-limited and rejects empty, malformed, or expired tokens. Every successful and failed login attempt is appended to the audit trail.

The throttle measures one identity per login attempt: the client identity of
the request (the request peer address by default, or the address the peer
declares in `X-Forwarded-For`/`X-Real-IP` when the peer is declared in the
`TRUSTED_PROXIES` setting) combined with the username the request tries. Every
tracked topic is one username coming from one client identity, so a single user
that repeatedly fails credentials can never exhaust the throttle of every other
user, and a single client can never exhaust the throttle of every account. The
documented capacity of the table is one hundred thousand topics: the least
recently used identities are evicted and every window that carries no active
attempt expires, so the table never grows without limit.

The identity is normalized, so two spellings of one address are one identity
and cannot be used to spread a throttle over several buckets.

A failed login against a username that exists in no row of the production
database is recorded and throttled the same way as a failed login against a
wrong password, so the rejection message "Incorrect username or password."
never names whether the account exists. The development accounts are only ever
allowed while the platform runs in development or testing mode; the limiter
never tracks them while production is running. The limiter fails with a
`ValueError` at startup instead of silently disabling the throttle when the
`LOGIN_RATE_LIMIT` and `LOGIN_LOCKOUT_SECONDS` configuration is unusable.

### 3.1.1 The Account Lockout

The throttle above lives in the memory of one process and a cluster shares
none of it. It is also one budget per *client identity*, so an attacker who
rotates client identities receives a fresh budget with every rotation. The
**account lockout** is the shared backstop against that: the counter of the
account lives in the `users` table, and every instance of the deployment sees
the same number.

The counter is written by **one atomic statement** (`UPDATE … RETURNING`), so
two concurrent failures cannot lose an increment. The account is locked only
once the counter reaches `LOGIN_ACCOUNT_LOCKOUT_THRESHOLD`, so a single wrong
password never locks an account, and the lock expires after
`LOGIN_ACCOUNT_LOCKOUT_SECONDS`. The duration is in **seconds** everywhere —
the limiter window, the lockout and the repository argument alike — and the
database builds the interval itself, so no value crosses a minute boundary by
hand.

| Setting | Default | Meaning |
| --- | --- | --- |
| `LOGIN_ACCOUNT_LOCKOUT_THRESHOLD` | 5 | consecutive failures that lock the account; **must be at least 2** |
| `LOGIN_ACCOUNT_LOCKOUT_SECONDS` | 900 | how long the account stays locked |

A threshold below 2 is rejected as a security violation at startup, in the
same spirit as the rejection of an unusable `LOGIN_RATE_LIMIT`: a threshold of
1 would lock an account on its first wrong password, which is a
denial-of-service weapon against every known username.

The counters are cleared again by the next **successful** login of that
account.

**The lock is never announced.** A locked account answers the same `401` and
the same body as a wrong password and as an unknown username, because only an
account that exists can be locked: a distinct answer would tell an attacker
which usernames exist. The audit trail names the lock (`LOGIN_ACCOUNT_LOCKED`),
which is where the operator reads it.

### 3.1.2 What the Login Endpoint Answers

| Situation | HTTP | Body |
| --- | --- | --- |
| the credential is wrong, the name is unknown, the account is locked or the account is deactivated | `401` | `Incorrect username or password.` |
| the throttle of this identity is spent | `429` | `Too many login attempts. Please try again later.` (with `Retry-After`) |
| the identity store cannot be reached | `503` | `The identity service is temporarily unavailable. Please try again.` |

A database outage is **never** reported as a wrong password. The operator can
only fix one of the two faults, and a monitor that watches the status code
would otherwise see a run of "wrong passwords" for every client of the
deployment during an outage. The attempt that the platform never evaluated
against the store is also never counted against the throttle, so an outage
cannot leave the clients of the deployment locked out after the database
recovers.

The same distinction holds inside the platform: a row the platform cannot
interpret — a role it does not know, a hash it cannot evaluate — is reported
in the log and answered as a rejected credential, never as an availability
error, because an availability error is only possible for an account that
exists. A counter write that fails does not change the verdict either: the
credentials really are wrong (or really are right), and the failure of the
bookkeeping is named in the log and in the audit trail
(`LOGIN_COUNTER_WRITE_FAILED`) rather than swallowed.

### 3.1.3 Session Lifecycle and Logout

A caller makes a session by POSTing to `/api/v1/auth/login`; the response
carries the JWT the frontend stores in memory. Every page thereafter sends that
token as `Authorization: Bearer <token>`, and `get_current_user()` checks its
signature and expiry before any view body runs.

**The access token carries a unique identity.** Every token the platform
issues carries a `jti` claim (a UUIDv4), and that claim is what the platform
names when it has to refuse the token. The identity is created at issue time
and cannot be chosen by the caller.

**Logout revokes the token on the server.** `POST /api/v1/auth/logout` records
the `jti` of the caller's token in the revocation store and answers
`Session terminated and the access token revoked.` From that moment on the
token — and every copy of it, whether it was made before or after the logout —
is refused at every protected route with `401` and `Session token has been
revoked.` The other sessions of the same account are unaffected: they keep
working until they expire or are ended in turn.

The revocation store is chosen by the environment, never by the caller:

| Environment | Store | Lifetime |
| --- | --- | --- |
| `production` | the `revoked_tokens` table (migration `003_revoked_tokens`, ORM `RevokedTokenModel`) | until the token expires |
| `development`, `testing` | the process itself (`InMemoryRevocationStore`) | until the process restarts |

Neither store ever falls back to the other. A store that cannot answer says
so, and the platform **fails closed**: in production a protected route answers
`503 Service Unavailable` — a token it could not check is a token it does not
accept — and a logout that could not record the revocation answers `503` as
well, because the session was not terminated and the platform says so instead
of answering as if it had been. In development the same failure refuses the
request with `401`.

The rows of the table are bounded: a revocation carries the expiry of the token
it names, and the revocations whose token has expired are purged after a
logout.

**The limits the platform states rather than hides:**

- A token issued **before** the platform issued token identities carries no
  `jti`. The platform cannot name it, so it accepts it until it expires and
  says so in the log; a logout of such a token answers `Session terminated;
  the access token cannot be revoked.` Such tokens are gone at the next
  deployment, because every token issued from now on carries an identity.
- **Deactivation of an account does not retroactively revoke its tokens.**
  Deactivation blocks any *new* login for that account; a session that was
  already started runs until it is ended, and its token is then revoked like
  any other. The platform has no user-deactivation operation of its own yet,
  so no revocation is recorded on its behalf.
- Every protected route performs **one indexed lookup** of the `jti` in the
  revocation store. The cost of refusing a revoked token is therefore one
  primary-key read per request in production.
- The frontend ends the browser session first and asks the platform to revoke
  the token afterwards. When the platform cannot be reached, the browser
  session still ends and the HMI says that the token could not be revoked and
  stays valid until it expires.

### 3.1.4 What a Trusted Proxy Has to Do

`TRUSTED_PROXIES` is **empty by default**: the request peer address is the
identity, and the headers of the request carry no authority at all. A
deployment that runs the platform behind a reverse proxy declares that proxy
here, and the declaration is a plain address or a CIDR block:

| Declaration | Covers |
| --- | --- |
| `10.0.0.7` | that one IPv4 address (a `/32`) |
| `2001:db8::7` | that one IPv6 address (a `/128`) |
| `10.0.0.0/8` | every IPv4 address of the block |
| `2001:db8::/32` | every IPv6 address of the block |

A plain IPv6 address is **not** read as an IPv4-sized block: `2001:db8::7`
declares one host, not a whole IPv6 prefix. A declaration that names no
network at all — a malformed address, a block with an impossible prefix
length — trusts nothing rather than something guessed.

**The chain is walked from the peer, never from the left.** `X-Forwarded-For`
is a chain, not an address: every proxy appends the address it observed to the
end of it, so the rightmost entry is the hop closest to the application and the
leftmost entry is the oldest claim in the chain — a claim the client itself
may have written. The platform walks the chain from the immediate peer towards
the client and traverses a hop only while that hop is declared in
`TRUSTED_PROXIES`. The first hop that is not declared is the client; what lies
to its left is not attributed to anybody. A client that writes a
`X-Forwarded-For` of its own therefore cannot name itself: the value it wrote
sits to the left of the address the trusted proxy appended, and the walk stops
at that address.

A request that arrives from a peer that is **not** declared is never awarded a
forwarded address, whatever its headers claim. A hop the platform cannot read
— a malformed address — ends the chain, and the peer address is used. A chain
of declared proxies and nothing else names no client, and the peer address is
used there as well.

Every `X-Forwarded-For` line of a request is read as one chain, in the order
the lines arrived. `X-Real-IP` carries a single address rather than a chain,
so it is read only while no `X-Forwarded-For` is present.

A declared proxy therefore has to satisfy three requirements, and a deployment
that does not meet them is trusting the wrong address:

1. **The immediate peer is the declared proxy.** The platform awards a
   forwarded address to a request only when the peer it arrived from is
   declared here.
2. **The proxy appends the address it observed to the end of the chain.** The
   platform reads the chain from the right, so the observation of the closest
   proxy is the entry that ends the walk.
3. **The proxy does not forward a client-supplied chain unchanged.** A proxy
   that passes the header of the client through has no observation of its own
   to append, and the platform would read the client's claim. A proxy that
   combines the received header lines into one chain and appends its own
   observation to that chain satisfies this.

The consequence for the deployment is worth stating plainly: behind a proxy
that appends its observation correctly, a client cannot choose the identity it
is throttled on. Behind a proxy that forwards a client-written chain
unchanged, it can — and the throttle of that identity can be spread over
several buckets by writing a new chain per attempt.

### 3.2 Audit Trail Cryptographic Integrity

Every command, setpoint change, configuration change, fault and operator
action is recorded in one dedicated, append-only, tamper-evident journal
(`backend/app/core/operator_journal.py`). The journal is a JSON Lines file
that is only ever opened in append mode, and every entry carries the SHA-256
hash of its predecessor and of its own canonical content. Changing, removing,
reordering or truncating an entry breaks the chain from that point on, and
`OperatorActionJournal.verify()` reports the first break — so record deletion
or manipulation cannot go undetected.

The chain continues across a restart, the journal is process-scoped so that
two applications in one process cannot write two trails that both claim to be
complete, and it is always on: `AGENTS.md` §2.10 requires the record, so
there is deliberately no setting that turns it off. `OPERATOR_JOURNAL_PATH`
and `OPERATOR_JOURNAL_FSYNC` are the only knobs, and `fsync` defaults to on.

In the Compose deployments the journal lives on the named `operator_journal`
volume at `/app/var/operator_actions.jsonl`, so the trail survives a container
replacement: a trail that disappears with the container that wrote it cannot
answer a warranty or dispute question. Copy the file off the host if the
trail has to survive the loss of the disk.

The boundary worth knowing about is that a journal write that **fails** is
handled differently depending on who was writing. The **simulation-control
path** fails closed for the intent and degrades for the outcome: it writes the
intent to act *before* the engine is touched, so a journal that cannot take
the intent **refuses the command** and the plant does not move
(`503`, `status="AUDIT_UNAVAILABLE"`); if only the outcome cannot be written,
the action has already happened and cannot be undone, so the answer is `200`
with `status="AUDIT_DEGRADED"` and an `X-Audit-Status: FAILED` header rather
than a `5xx` that would make a client repeat the command and advance the plant
twice. A monitor must therefore read the body `status`, the `audit.status`
block or the `X-Audit-Status` header — the HTTP status code alone does not
show the degraded case. The **other** writers — authentication events,
configuration changes, setpoint commands and fault injection — stay
fail-open: the error is logged as an error, the journal marks itself
`degraded` and exposes the message, but the action is not rolled back and the
entry is not written later, so the trail has a gap. A simulation action cannot
be undone, and failing closed would make the plant uncontrollable the moment
the disk fills. This is recorded in `docs/POWER_TWIN_KNOWN_LIMITATIONS.md`
§4.9.

### 3.3 Container Security Hardening
- Container images built from minimal base images (`python:3.12-slim`, `nginx:alpine`).
- Zero default passwords allowed; all database credentials and secret keys must be passed via secure environment files (`.env`) excluded from version control.
- `deployment/docker-compose.yml` and the root `docker-compose.yml` publish every port bound to a loopback address (`127.0.0.1`) unless explicit published networking is required. No service is exposed to arbitrary networks by default.
- Web application firewall, secret scanning, and dependency vulnerability checks run on every CI push and on a scheduled nightly cycle.

### 3.4 Secrets & Credential Hygiene

The following rules are enforced by the code and covered by
`tests/test_config_secrets_hygiene.py` and `tests/test_deployment_binding.py`.

**No credential is ever written to an audit trail.**
`backend/app/core/secrets.py` provides the single redaction implementation used by
every audit path. A value is redacted when its *parameter name* matches a known
sensitive fragment (password, secret, token, credential, api key, private key,
passphrase, authorization, salt, signature) or when a free-form string embeds
credentials in a URL userinfo section (`scheme://user:password@host`). The
placeholder `***REDACTED***` carries no information about the original value.

| Audit path | Redaction applied |
| --- | --- |
| `AuditLog.record` / `AuditLog.record_failure` | `details` payload walked recursively; sensitive keys replaced, URL credentials rewritten |
| `ConfigChangeAuditLog.log_change` | `old_value` / `new_value` replaced when `parameter_name` is sensitive; otherwise URL credentials in the value are rewritten |

**A blank secret is never treated as a configured secret.**
`Settings` applies field validators to `POSTGRES_PASSWORD` and `JWT_SECRET_KEY`.
A variable that is exported but empty (or whitespace only) is replaced by a
cryptographically random per-process value, so a Compose file that expands an
undefined variable to an empty string can never authenticate with no password.
In production the blank `JWT_SECRET_KEY` is preserved deliberately so that
`validate_safety_invariants()` fails the start-up closed.

**Connection strings are logged redacted.**
`Settings.REDACTED_DATABASE_URL` returns the database URL with its password
replaced by the placeholder. Any log line, error message or API response that
mentions the database URL must use this property; `Settings.DATABASE_URL` must
never leave the process.

**Deployment fails fast on a missing secret.**
Both Compose files reference the database password with the Compose fail-fast
form `${POSTGRES_PASSWORD:?POSTGRES_PASSWORD must be set - ...}`. An unset or
empty variable aborts `docker compose config` and `docker compose up` with a
non-zero exit status instead of starting the historian with an empty password.

**Templates carry placeholders only.**
`.env.example` and `configs/.env.example` list every supported setting and leave
every credential *empty* — a placeholder such as `<your-secure-password>` would
become a publicly known credential the moment the template is copied verbatim.
Both templates bind the API server and the protocol gateway to `127.0.0.1`, and
`ALLOW_EXTERNAL_MODBUS_WRITES=False` is present in both, so the external
controller write path is never enabled by copying a template.

The YAML templates `configs/dev.yaml` and `configs/prod.yaml` follow the same
rule: both bind the API server to `127.0.0.1`, neither binds anything to every
interface, and both keep `allow_external_modbus_writes: false`. The
`configs/dev.yaml` template also states that the CIL gateway is a standalone
component that the application never starts, and carries the gateway's own
defaults — disabled, loopback, writes off — so that an operator who copies the
template sees the whole contract in one file. A test asserts each of these, so
the setting cannot drift back to a non-loopback bind without the suite failing.

**Known limitations.**

- The redaction rules are name-based and pattern-based. A secret stored under a
  name that carries no sensitive fragment (for example `POSTGRES_USER` used as
  a password) is not redacted. The rule set is deliberately conservative and
  errs towards redacting.
- The JWT signing key is generated per process in development. Tokens therefore
  do not survive a backend restart; this is intentional and must not be changed
  for production deployments, which must set an explicit `JWT_SECRET_KEY`.
