
# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Proof-of-work capture for peer tutors. A tutor opens a session, students scan a QR
code and sign on their own phones, and a four-column PDF form (the deliverable the
institution already uses) exports at the end of the month with every signature drawn in.

The design split that explains most of the code: **what can only be captured live**
(signatures, photos) is made near-zero-effort, while **what can wait** (the written
description) is deferred to a drafts list, so a tutor is never blocked from logging a
session by having to write about it first.

## Commands

```bash
pip install -r requirements.txt          # runtime
pip install -r requirements-dev.txt      # + test deps

# run (bash / Linux / macOS)
./run.sh

# run (Windows PowerShell — run.sh is bash-only)
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# end-to-end check — always against a throwaway data dir, see below
IDC_DATA_DIR=/tmp/idc-test python test_flow.py

# containerised (same on Windows/macOS/Linux, amd64 and arm64)
docker compose up --build
```

Serve on `0.0.0.0` so phones on the same wifi can reach the sign page, and set
`IDC_BASE_URL` to the address students will actually scan, or the QR encodes a
`localhost` URL their phones can't load:

```bash
IDC_BASE_URL=http://10.0.0.14:8000 ./run.sh
```

### Tests

`test_flow.py` is a single hand-rolled script, not pytest — no test framework, no
runner, no way to run one case in isolation. It walks the whole flow (register → run
four sessions: a workshop, a one-on-one, a remote call and one nobody signs → sign
from separate "devices" including a peer tutor → upload a photo → export the PDF),
prints `PASS`/`FAIL` per assertion, and exits nonzero if any failed. It also drops a
real `sample-export.pdf` next to the script so the deliverable can be eyeballed.

It registers **two** tutors, because a peer tutor landing a workshop on their own
form can't be tested from one account. Assertions that count attendees are
positional — adding a signature mid-script shifts the counts a later assertion
expects, so add new signers after the block that counts them.

**Always point `IDC_DATA_DIR` at a throwaway directory.** It registers
`sim@wethinkcode.co.za` (and `bongani@student.wethinkcode.co.za`) and writes real
rows — against the default `./data` it pollutes the dev database, and the second run
then fails because the email already exists.

Test deps live in `requirements-dev.txt` (`httpx2`, which `starlette.testclient`
imports); the app itself doesn't need them.

## Architecture

FastAPI + Jinja2 + SQLite, server-rendered. No build step, no frontend framework, no
ORM, no migrations tool. `init_db()` is idempotent `CREATE TABLE IF NOT EXISTS`, which
**does nothing to a database that already exists** — so a new column has to be said
twice: once in `SCHEMA` for fresh installs, once in `ADDED_COLUMNS` in `db.py` for
everyone already carrying data. Adding a table is free; an index is free only if
it doesn't touch an `ADDED_COLUMNS` column — `SCHEMA` runs before the `ALTER`s, so
indexing a column that an old database lacks fails there. Those go in
`ADDED_INDEXES`, which runs last.

Four routers under `app/routers/`, mounted in `main.py`:

| Router | Audience | Auth |
| --- | --- | --- |
| `auth.py` | tutor | issues the cookie |
| `sessions.py` | tutor | `require_tutor` |
| `sign.py` | students | HMAC token, no account |
| `exports.py` | tutor | `require_tutor` |

### The session state machine

Spread across `sessions.py` and read by nearly everything else:

```
open ──end──▶ enough students signed?
                │ no  ──▶ stays open, end_warning rendered on the live page
                │         (submitting again with confirm=yes proceeds)
                └ yes ──▶ description empty?  ──▶ draft    (in the drafts list)
                          description written? ──▶ complete (saved earlier, or
                                                   typed into the End form)
draft ──description──▶ complete
```

Only `status = 'open'` sessions accept signatures, and only for `SESSION_MAX_AGE`
after `started_at` (`_open_session` in `sign.py` enforces both). A tutor can have
only one open session at a time — `POST /sessions/start` redirects to the existing
one rather than opening a second. `GET /sessions/{id}` renders `session_live.html`
or `session_edit.html` off this status.

`POST /sessions/{id}/end` also carries the write-up. The topic and description
live in the same form as the End button (via `formaction`), because when they
were two forms everything typed was silently discarded on the way out. Both
fields are `Form(None)`: **absent means leave what's stored alone**, only an
empty submitted field clears one. Don't change those defaults to `Form("")` —
callers that end a session without the fields would wipe the description.

Ending below `MIN_STUDENTS[kind]` (3 for a workshop, 1 for a one-on-one)
re-renders the live page with `end_warning` instead of closing; a second submit
carrying `confirm=yes` goes through. It's a question, not a wall — one open
session per tutor means refusing outright would strand someone. The write-up is
written to the database *before* that branch, so the confirm step can never
cost a tutor their description.

### Session mode: in the room vs. on a call

`session.mode` is `in_person` (default) or `remote`, declared by the tutor when they
start the session. In-person sessions lead with the QR code; remote sessions lead
with a copyable link to paste into a call, and the tutor-device fallback is withdrawn
(there's no phone to hand over, and recording one would misstate where the student was).

**Signature channel is derived, never stored** — `signature_channel()` in
`signature.py` maps `(session.mode, attendee.on_tutor_device)` onto one of
`in_person` / `remote` / `tutor_device`. Deriving it from the session is the point:
there's no per-signature flag a student could strip to pass a remote signature off as
one given in person. The tutor is the accountable party, and they declare the mode up
front. Anything showing how a signature was collected — the live list, the polling
API, `session_edit.html`, the PDF — must go through this function rather than reading
`on_tutor_device` directly.

`reaches_off_network()` in `sessions.py` warns the tutor when the signing link is a
`localhost`/LAN/`.local` address, because such a link won't fail loudly for a remote
student — it quietly resolves to something on *their* network. This is what
`IDC_BASE_URL` is for.

### Workshops carry peer tutors, and a session can land on two forms

`attendee.role` is `student` or `peer_tutor`. A workshop's sign page offers the
choice; a one-on-one forces `student` in `sign.py` (one tutor, and it's whoever
opened the session). A peer tutor also supplies an institution email, and that
is the *only* link between the row and their account:

```sql
WHERE s.tutor_id = ?            -- sessions they ran
   OR EXISTS (... a.role = 'peer_tutor' AND a.email = ?)   -- ones they assisted
```

`_form_sessions()` in `exports.py` is that query, and both the export page and
the PDF go through it. **Matching on email rather than a tutor id is
deliberate** — the signature is the record, so credit can't depend on whether
the co-tutor had registered yet when the workshop ran.

Consequences worth keeping straight:

- A peer tutor is **not** a student assisted. They never get a row in the
  four-column table; they're named in the Description cell instead, and every
  count of "signatures" filters `role != 'peer_tutor'` — including the one that
  decides whether a session met `MIN_STUDENTS`.
- The assistant's copy of the PDF says *Co-tutored with «lead»* and the summary
  line explains that those signatures were collected by someone else. The lead's
  copy names the assistants. A reviewer holding both forms has to be able to see
  it's one session seen twice, not two sessions.
- Assisting grants no ownership. `_owned_session()` still 404s, so the co-tutor
  can read the session on their dashboard and export it but cannot edit the
  write-up.
- Double-signing is caught on name **or** email, so a peer tutor who comes back
  under a slightly different spelling of their name still doesn't get a second
  row against the same address.
- On `sign.html` the email field is shown and made `required` by script, not by
  markup. A hidden `required` input blocks submission with no visible error —
  every student on a workshop would hit a dead form. If you touch that template,
  keep the two in step.

### Who may hold an account

`email_problem()` in `security.py` is the single gate, used by registration
*and* by peer-tutor sign-in — an address that can't hold an account can't claim
credit either. It checks `ALLOWED_EMAIL_DOMAINS` (env-overridable; empty
disables the check). Login deliberately doesn't call it, so a policy change
can't lock out accounts that already exist. Accounts for people outside those
domains are unbuilt on purpose — see the README.

### Two independent auth paths, both HMAC, neither hitting the database

`security.py` holds one signed-token envelope (`sign_token`/`read_token`) used for
both. Tutors get it as a cookie (`AUTH_TTL`, 30 days). Students get it embedded as a
hidden form field on the sign page, scoped to one session id and valid for
`SIGN_TOKEN_TTL` (15 min) — this is what lets the student side work with no account
and no database round trip, which matters on a bad connection.

**Auth redirects are raised, not returned.** `require_tutor` raises
`HTTPException(303, headers={"Location": "/login"})`, and a custom `@app.exception_handler(303)`
in `main.py` converts it to a `RedirectResponse`. Follow that pattern rather than
returning a redirect from a dependency.

### Signatures are stroke data, not images

The single most load-bearing contract in the codebase, and it spans four files:

```json
[[[x, y, t], [x, y, t], ...], ...]
```

One inner array per pen-down; `t` is milliseconds from the first touch. A few KB
instead of a few hundred, re-renderable at any resolution for the PDF, and the timing
data is evidence a hand drew it live rather than an image being pasted in.

- `static/sigpad.js` captures it (DPR-aware canvas, sub-pixel jitter dropped) and
  serializes it into the form along with `pad_w`/`pad_h`/`draw_ms`
- `sign.py` validates (≥4 points) and stores the raw JSON string
- `signature.py` parses and renders to PNG — crops to the drawn bounding box, then
  supersamples 3× before downscaling so signatures aren't blurry in the export
- `pdf_export.py` embeds the PNG in the table cell

`pad_w`/`pad_h` are the CSS pixel dimensions of the pad the student actually drew on;
rendering needs them to scale correctly. Don't drop them.

### The tutor-device fallback is recorded honestly

`GET /sessions/{id}/sign-here` renders the same pad on the tutor's phone for students
with no data, minting a token with `tutor_device: True`. Those rows store
`on_tutor_device = 1` and the UI says so. **Preserve this distinction**, and the
remote one above it — the whole point of the app is evidence, and the record shouldn't
imply a stronger collection path was used than actually was. The same reasoning is why
the PDF marks remote rows and counts them in the summary line: the person reviewing
the form is the one who needs to know.

### Exports

`pdf_export.py` deliberately mirrors the printed four-column form (Date / Student
Assisted / Description / Signature) rather than inventing a nicer layout — it has to
satisfy whoever reviews the paperwork. One row per *student* attendee (peer tutors
are named in the Description cell instead — see above), with the session's
description repeated. Photos become an "Evidence" appendix on a page break.

Which sessions appear is `_form_sessions()` in `exports.py`, not a plain
`tutor_id` filter. Both `/export` and `/export.pdf` go through it so the month
list and the PDF can't disagree about what's on the form.

**Everything interpolated into a `Paragraph` goes through `_esc()`.** Reportlab
parses a mini-HTML dialect, so an unescaped `&` or `<` in a name, title,
description or photo caption raises at build time — the export dies on a
student called "Tom & Jerry". The markup this file adds deliberately (`<br/>`,
`<i>`) is appended *after* escaping.

## Conventions

- **Timestamps are stored as UTC ISO strings** (`datetime.now(timezone.utc).isoformat()`)
  and converted to `TZ` only for display, via the `|date` / `|time` / `|datetime`
  Jinja filters in `templating.py`.
- **Every tutor-facing query is scoped to the tutor.** `_owned_session()` in
  `sessions.py` is the guard for anything reached by session id, and it means
  `tutor_id` — ownership, which carries the right to edit. Two read-only queries
  scope by *peer-tutor email* instead (`_form_sessions()` in `exports.py` and the
  co-tutored list in `dashboard()`), which is how an assisted workshop reaches
  someone who doesn't own it. Those two are deliberate and tested; don't
  "correct" them back to `tutor_id`. Anything that writes still uses
  `_owned_session()`.
- **`_session_view()` renders a session, and handlers share it.** `session_page`
  and the too-few-students branch of `end_session` both go through it, so a page
  the tutor is sent back to can't drift out of step with the page they left.
  It hands templates `attendees` (students only) and `peer_tutors` as separate
  lists — code reading `attendees` expecting everyone will silently miss the
  peer tutors, which is the point.
- **Photos are not statically served.** `/media/{filename}` in `exports.py` joins
  through `session` to check ownership — they're photos of students.
- **Session codes** come from an alphabet with no `O/0` or `I/1/L` (`security.py`),
  because students type them off a projector. Note that `new_session_code()` only
  checks for collisions among *open* sessions while the table has a global `UNIQUE`
  constraint on `code` — a collision with a closed session would raise rather than
  retry. Astronomically unlikely at 31⁶, but that's the inconsistency if you see it.
- The tutor's live attendee list polls `/api/sessions/{id}/attendees` every 3s. The
  JSON carries `role` and `channel`; the page filters peer tutors out of the student
  list client-side, so both have to keep coming back in the payload.

## Docker

`Dockerfile` + `docker-compose.yml`, single stage, `python:3.13-slim`, non-root
(uid 10001), one uvicorn worker. `test_flow.py` is **not** in the image — it's in
`.dockerignore`, along with `.venv/` and `data/`.

State lives in the `idc-data` named volume mounted at `/data` (`IDC_DATA_DIR` is set
in the image). A named volume rather than a bind mount is deliberate: SQLite's WAL
locking is unreliable on Docker Desktop's file-sharing layer. A bind mount also trips
the non-root uid on Linux. Don't switch it to `./data:/data` without reading the
README section on both.

## Configuration

All env-driven, see `config.py`. `IDC_BASE_URL` (QR target) and `IDC_TZ` matter most
in practice; the rest have working defaults. `IDC_ALLOWED_EMAIL_DOMAINS`,
`IDC_MIN_WORKSHOP` and `IDC_MIN_ONE_ON_ONE` are institution policy rather than
properties of the code, which is why they're settings and not constants — expect
them to be corrected without a code change. `IDC_SECRET_KEY` falls back to a
generated `data/secret.key` so cookies survive a dev restart.

`IDC_TZ` depends on the `tzdata` package, which is why `requirements.txt` lists it
unconditionally rather than behind a `sys_platform` marker: Windows has no system tz
database at all, and `python:3.13-slim` ships without one either. Miss it and
`config.py` raises `ZoneInfoNotFoundError` at import time, before the app starts.

## Deliberately not built

Video upload, offline mode/service worker, student rosters, admin dashboard, and
accounts for anyone outside `ALLOWED_EMAIL_DOMAINS` (the IDC-staff admin route).
Each was considered and deferred; see the README for the reasoning before adding
one.
