# idc_proof

Proof-of-work capture for peer tutors. Instead of chasing signatures the week
a submission is due, the tutor taps once to open a session, students sign on
their own phones by scanning a code, and the four-column form exports itself
at the end of the month with every signature drawn in.

## The idea in one paragraph

A session record is split in two. The parts that can only be captured live —
signatures and photos — are made as close to zero-effort as possible. The part
that can wait — the written description — is deferred to a drafts list, so a
busy tutor is never blocked from logging a session by having to write about it
first. That split is why this works when a single "log a session" form doesn't.

## Run it

```bash
pip install -r requirements.txt
./run.sh
```

Then open `http://localhost:8000`. First visit → create an account.

To use it in a room, serve it on the wifi and tell it the address students
will reach, so the QR code points somewhere their phones can actually load:

```bash
IDC_BASE_URL=http://10.0.0.14:8000 ./run.sh
```

## Run it in Docker

Identical on Windows, macOS and Linux — Docker Desktop on the first two, Docker
Engine on the third. `python:3.13-slim` publishes amd64 and arm64, so Apple
Silicon builds natively with no `--platform` flag.

```bash
docker compose up --build
```

Same address, `http://localhost:8000`. Point it at the room's wifi the same way:

```bash
IDC_BASE_URL=http://10.0.0.14:8000 docker compose up
```

On Windows PowerShell that's `$env:IDC_BASE_URL="http://10.0.0.14:8000"` on its
own line first — PowerShell has no inline env-var prefix.

Without compose:

```bash
docker build -t idc-proof .
docker run -d -p 8000:8000 -v idc-data:/data idc-proof
```

### Where the data lives

Everything that matters — the database, uploaded photos, the generated signing
key — is in `/data`, kept in a named volume called `idc-data`. It survives
`docker compose down` and every rebuild. `docker compose down -v` deletes it,
and those signatures cannot be re-collected, so don't reach for `-v` casually.

To pull the database out:

```bash
docker compose cp idc:/data/idc.db ./idc.db
```

A named volume rather than a bind mount is deliberate: SQLite in WAL mode does
not lock reliably on Docker Desktop's file-sharing layer, which is exactly what
a `./data:/data` bind mount would put it on. If you want one anyway, note the
container runs as uid 10001, so on Linux you need
`sudo chown -R 10001:10001 ./data` first or it can't write.

### Notes

- One uvicorn worker, on purpose. SQLite is happy with it and the app is sized
  for one tutor with a phone and a room.
- The image runs as a non-root user and carries no shell tooling beyond what
  `python:3.13-slim` ships.
- The healthcheck polls `/login`, so `docker ps` reports `healthy` only once
  the app actually renders.

Run the end-to-end check with `python3 test_flow.py` — it registers a tutor,
runs two sessions, signs from three separate "devices", uploads a photo and
builds a PDF.

## How signing works

1. Tutor taps **Start session**. A six-character code is allocated from an
   alphabet with no `O/0` or `I/1/L`, because students type these off a
   projector.
2. The live page shows the code and a QR pointing at `/s/{code}`.
3. A student scans it. No account, no install — name, signature, confirm.
4. The tutor's attendee list updates on its own every three seconds.

The signing form carries an HMAC-signed token scoped to that session and valid
for 15 minutes (`IDC_SIGN_TTL`). A session stops accepting signatures when the
tutor ends it, or after six hours (`IDC_SESSION_MAX_AGE`), whichever comes
first. Signing twice under the same name returns a friendly "already signed"
page rather than a duplicate row.

**Fallback:** *Sign on my phone instead* renders the same pad on the tutor's
device for students with no data. Those rows are stored with
`on_tutor_device = 1` and the UI says so — the record shouldn't pretend the
stronger evidence path was used when it wasn't.

## Sessions held over a call

A QR code on a projector is no use when the student is somewhere else. Starting
a session offers **In the room** or **Remote call**; a remote session drops the
QR and gives you the signing link with a copy button, to paste into whatever
you're talking on. Everything else is identical — the student opens it, types a
name, signs.

Those signatures are recorded as **remote**, and the export marks the rows and
counts them under the table. A signature given over a call is weaker evidence
than one given in the room, and the form says which is which rather than
flattening the two. The mode is set by the tutor when the session starts, so
it isn't something a student can quietly strip off a link.

For this to work at all the link has to be reachable from wherever the student
is — a `localhost` or `192.168.x.x` address won't fail loudly for them, it'll
resolve to something on their own network. Set `IDC_BASE_URL` to a public
address; the live session page warns you when it looks unreachable.

## Workshops, peer tutors, and the minimum

A workshop's sign page asks whether you're a student or a peer tutor. A peer
tutor also gives their WeThinkCode_ email, and that workshop then appears on
**their** proof-of-work form as well as on the lead tutor's — the same session,
described from both sides, with the lead tutor named on the assistant's copy so
nobody reviewing the two forms thinks the work was claimed twice.

The match is on email rather than an account id, so it works whether the peer
tutor registered before the workshop or weeks after it. They can see the
session on their dashboard and export it; they can't edit it, because the
write-up belongs to whoever ran it.

Ending a session with fewer students signed than expected (three for a
workshop, one for a one-on-one) asks before it closes rather than refusing. A
tutor may only have one session open at a time, so a hard block would strand
someone whose students' phones died — and a session that genuinely had nobody
in it should still be closable, just not by accident. Whatever is typed in the
write-up is saved *before* that question is asked.

## Signatures are stored as strokes, not images

```json
[[[x, y, t], [x, y, t], ...], ...]
```

One inner array per pen-down, with `t` in milliseconds from the first touch.
A few KB instead of a few hundred, re-renderable at any resolution for the
PDF, and the timing data is evidence a hand drew it live. `app/signature.py`
crops to the drawn bounding box and supersamples 3× before downscaling, so
signatures land crisp in the export instead of looking like blurry crayon.

## Layout

```
app/
  config.py       env-driven settings, paths, timezone
  db.py           SQLite schema (tutor, session, attendee, media)
  security.py     pbkdf2 passwords, HMAC tokens, session codes
  signature.py    strokes -> PNG
  pdf_export.py   the deliverable form + evidence appendix
  routers/
    auth.py       register, login, logout
    sessions.py   dashboard, lifecycle, QR, polling, photo upload
    sign.py       the student-facing page
    exports.py    PDF and protected media serving
  templates/      Jinja2
  static/         app.css, sigpad.js
```

## Configuration

| Variable | Default | What it does |
| --- | --- | --- |
| `IDC_BASE_URL` | request host | Address encoded in the QR |
| `IDC_SECRET_KEY` | generated into `data/secret.key` | Signs cookies and tokens |
| `IDC_SIGN_TTL` | `900` | Signing form lifetime, seconds |
| `IDC_SESSION_MAX_AGE` | `21600` | How long a session stays open |
| `IDC_TZ` | `Africa/Johannesburg` | Timezone for dates on the form |
| `IDC_INSTITUTION` | `WeThinkCode_` | Footer text on the export |
| `IDC_DATA_DIR` | `./data` | Database and uploaded photos |
| `IDC_ALLOWED_EMAIL_DOMAINS` | `wethinkcode.co.za,student.wethinkcode.co.za` | Who may register, and who may claim peer-tutor credit. Empty turns the check off |
| `IDC_MIN_WORKSHOP` | `3` | Students expected at a workshop before it ends without a confirm |
| `IDC_MIN_ONE_ON_ONE` | `1` | Same, for a one-on-one |

## Deliberately not built yet

- **Video.** Photos first; video uploads over campus data will make people
  hate the app before it proves itself.
- **Offline mode.** The fallback pad covers the common failure without a
  service worker and a sync queue.
- **Chasing signatures after the fact.** Remote signing covers the live call.
  An invite a student can act on days later is a different thing — it needs its
  own expiry, a pending list, and an answer to what a signature means once
  nobody remembers the session.
- **Student rosters.** Typing a name is fast, and a roster needs data the app
  has no right to hold yet.
- **Admin dashboard.** Worth building only once a coordinator asks for one.
- **Accounts for anyone outside the allowed email domains.** Registration is
  WeThinkCode_-only. IDC staff who need an account are a separate route with a
  separate auth path, and half-building it alongside the domain check would
  have meant an admin role nobody had specified yet.

## Before rolling this out

Confirm with whoever reviews the forms that a QR-confirmed digital signature
is acceptable in place of a handwritten one. If they insist on wet ink, the
signing layer changes shape — better to know now.
