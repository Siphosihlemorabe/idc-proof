import uuid
from datetime import datetime, timezone
from io import BytesIO
from ipaddress import ip_address
from urllib.parse import urlparse

import qrcode
from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse, Response

from ..config import (
    ALLOWED_IMAGE_TYPES,
    BASE_URL,
    MAX_UPLOAD_BYTES,
    MEDIA_DIR,
    MIN_STUDENTS,
)
from ..db import get_db
from ..security import current_tutor, new_session_code
from ..signature import signature_channel, stroke_stats
from ..templating import templates

router = APIRouter()


def require_tutor(request: Request) -> dict:
    tutor = current_tutor(request)
    if not tutor:
        raise HTTPException(status_code=303, headers={"Location": "/login"})
    return tutor


def _owned_session(conn, session_id: int, tutor_id: int):
    row = conn.execute(
        "SELECT * FROM session WHERE id = ? AND tutor_id = ?", (session_id, tutor_id)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return row


def sign_url(request: Request, code: str) -> str:
    base = BASE_URL or str(request.base_url).rstrip("/")
    return f"{base}/s/{code}"


def reaches_off_network(url: str) -> bool:
    """Whether this link is worth pasting into a call.

    A student in the room walks onto the tutor's wifi, so a LAN address is
    fine. A remote student doesn't — and `localhost` or `192.168.x.x` won't
    fail loudly for them, it'll quietly resolve to something on *their*
    network. Worth warning about before the tutor sends it.
    """
    host = (urlparse(url).hostname or "").lower()
    if not host or host == "localhost" or host.endswith(".local"):
        return False
    try:
        return ip_address(host).is_global
    except ValueError:
        return True  # a real hostname — assume it resolves publicly


# --------------------------------------------------------------------------
# dashboard
# --------------------------------------------------------------------------
@router.get("/")
def dashboard(request: Request):
    tutor = require_tutor(request)
    with get_db() as conn:
        open_session = conn.execute(
            "SELECT * FROM session WHERE tutor_id = ? AND status = 'open' "
            "ORDER BY started_at DESC LIMIT 1",
            (tutor["id"],),
        ).fetchone()
        rows = conn.execute(
            """
            SELECT s.*,
                   (SELECT COUNT(*) FROM attendee a WHERE a.session_id = s.id) AS signatures,
                   (SELECT COUNT(*) FROM media m WHERE m.session_id = s.id)    AS photos
            FROM session s
            WHERE s.tutor_id = ? AND s.status != 'open'
            ORDER BY s.started_at DESC
            LIMIT 60
            """,
            (tutor["id"],),
        ).fetchall()

        # Workshops someone else ran that this tutor signed into as a peer
        # tutor. They're on the export, so they belong on the dashboard too —
        # a row appearing on the PDF that was never visible in the app is the
        # kind of surprise that makes people distrust the form.
        co_tutored = [
            dict(r)
            for r in conn.execute(
                """
                SELECT s.id, s.title, s.kind, s.started_at, t.name AS lead_tutor_name,
                       (SELECT COUNT(*) FROM attendee a2
                        WHERE a2.session_id = s.id AND a2.role != 'peer_tutor') AS signatures
                FROM session s
                JOIN tutor t    ON t.id = s.tutor_id
                JOIN attendee a ON a.session_id = s.id
                WHERE a.role = 'peer_tutor' AND a.email = ?
                  AND s.tutor_id != ? AND s.status != 'open'
                ORDER BY s.started_at DESC
                LIMIT 20
                """,
                ((tutor["email"] or "").lower(), tutor["id"]),
            ).fetchall()
        ]

    sessions = [dict(r) for r in rows]
    drafts = [s for s in sessions if s["status"] == "draft"]
    complete = [s for s in sessions if s["status"] == "complete"]
    return templates.TemplateResponse(request, 
        "dashboard.html",
        {
            "request": request,
            "tutor": tutor,
            "open_session": dict(open_session) if open_session else None,
            "drafts": drafts,
            "complete": complete,
            "co_tutored": co_tutored,
            "signature_total": sum(s["signatures"] for s in sessions),
        },
    )


# --------------------------------------------------------------------------
# session lifecycle
# --------------------------------------------------------------------------
@router.post("/sessions/start")
def start_session(
    request: Request,
    kind: str = Form("one_on_one"),
    title: str = Form(""),
    mode: str = Form("in_person"),
):
    tutor = require_tutor(request)
    kind = kind if kind in ("one_on_one", "workshop") else "one_on_one"
    mode = mode if mode in ("in_person", "remote") else "in_person"
    with get_db() as conn:
        existing = conn.execute(
            "SELECT id FROM session WHERE tutor_id = ? AND status = 'open'", (tutor["id"],)
        ).fetchone()
        if existing:
            return RedirectResponse(f"/sessions/{existing['id']}", status_code=303)
        code = new_session_code(conn)
        cur = conn.execute(
            "INSERT INTO session (tutor_id, code, kind, mode, title, started_at, status) "
            "VALUES (?, ?, ?, ?, ?, ?, 'open')",
            (
                tutor["id"],
                code,
                kind,
                mode,
                title.strip(),
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        session_id = cur.lastrowid
    return RedirectResponse(f"/sessions/{session_id}", status_code=303)


def _session_view(request: Request, tutor: dict, session_id: int, **extra):
    """Render one session. Shared so that a handler which has to send the tutor
    back to the page it came from (ending below the minimum) can't drift out of
    step with the page itself."""
    with get_db() as conn:
        session = dict(_owned_session(conn, session_id, tutor["id"]))
        attendees = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM attendee WHERE session_id = ? ORDER BY signed_at", (session_id,)
            ).fetchall()
        ]
        media = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM media WHERE session_id = ? ORDER BY captured_at", (session_id,)
            ).fetchall()
        ]

    for attendee in attendees:
        attendee["channel"] = signature_channel(session["mode"], attendee["on_tutor_device"])

    link = sign_url(request, session["code"])
    template = "session_live.html" if session["status"] == "open" else "session_edit.html"
    context = {
        "request": request,
        "tutor": tutor,
        "session": session,
        "attendees": [a for a in attendees if a["role"] != "peer_tutor"],
        "peer_tutors": [a for a in attendees if a["role"] == "peer_tutor"],
        "media": media,
        "sign_url": link,
        "link_travels": reaches_off_network(link),
    }
    context.update(extra)
    return templates.TemplateResponse(request, template, context)


@router.get("/sessions/{session_id}")
def session_page(request: Request, session_id: int):
    tutor = require_tutor(request)
    return _session_view(request, tutor, session_id)


@router.get("/sessions/{session_id}/qr.png")
def session_qr(request: Request, session_id: int):
    tutor = require_tutor(request)
    with get_db() as conn:
        session = _owned_session(conn, session_id, tutor["id"])
    img = qrcode.make(sign_url(request, session["code"]), box_size=10, border=2)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return Response(
        buf.getvalue(),
        media_type="image/png",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/api/sessions/{session_id}/attendees")
def poll_attendees(request: Request, session_id: int):
    tutor = require_tutor(request)
    with get_db() as conn:
        session = _owned_session(conn, session_id, tutor["id"])
        rows = conn.execute(
            "SELECT id, student_name, role, signed_at, strokes, on_tutor_device "
            "FROM attendee WHERE session_id = ? ORDER BY signed_at",
            (session_id,),
        ).fetchall()
    return JSONResponse(
        {
            "attendees": [
                {
                    "id": r["id"],
                    "name": r["student_name"],
                    "role": r["role"],
                    "signed_at": r["signed_at"],
                    "on_tutor_device": bool(r["on_tutor_device"]),
                    "channel": signature_channel(session["mode"], r["on_tutor_device"]),
                    **stroke_stats(r["strokes"]),
                }
                for r in rows
            ]
        }
    )


@router.post("/sessions/{session_id}/media")
async def upload_media(request: Request, session_id: int, photo: UploadFile = File(...)):
    tutor = require_tutor(request)
    with get_db() as conn:
        _owned_session(conn, session_id, tutor["id"])

    if photo.content_type not in ALLOWED_IMAGE_TYPES:
        raise HTTPException(status_code=400, detail="That file type isn't supported.")
    payload = await photo.read()
    if len(payload) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="That photo is too large.")

    suffix = {"image/png": ".png", "image/webp": ".webp", "image/heic": ".heic"}.get(
        photo.content_type, ".jpg"
    )
    filename = f"{uuid.uuid4().hex}{suffix}"
    (MEDIA_DIR / filename).write_bytes(payload)

    with get_db() as conn:
        cur = conn.execute(
            "INSERT INTO media (session_id, filename, kind, captured_at) VALUES (?, ?, 'photo', ?)",
            (session_id, filename, datetime.now(timezone.utc).isoformat()),
        )
        media_id = cur.lastrowid
    return JSONResponse({"id": media_id, "url": f"/media/{filename}"})


@router.post("/sessions/{session_id}/media/{media_id}/delete")
def delete_media(request: Request, session_id: int, media_id: int):
    tutor = require_tutor(request)
    with get_db() as conn:
        _owned_session(conn, session_id, tutor["id"])
        row = conn.execute(
            "SELECT filename FROM media WHERE id = ? AND session_id = ?", (media_id, session_id)
        ).fetchone()
        if row:
            (MEDIA_DIR / row["filename"]).unlink(missing_ok=True)
            conn.execute("DELETE FROM media WHERE id = ?", (media_id,))
    return RedirectResponse(f"/sessions/{session_id}", status_code=303)


def _too_few_message(kind: str, students: int, minimum: int) -> str:
    if students == 0:
        return (
            "Nobody has signed yet — ending now puts a session with no "
            "signatures on your form."
        )
    counted = "1 student has" if students == 1 else f"{students} students have"
    noun = "A workshop" if kind == "workshop" else "A session"
    return f"Only {counted} signed. {noun} is expected to have at least {minimum}."


@router.post("/sessions/{session_id}/end")
def end_session(
    request: Request,
    session_id: int,
    title: str | None = Form(None),
    description: str | None = Form(None),
    confirm: str = Form(""),
):
    """Ending a session also saves whatever is in the write-up fields.

    Those fields used to live in a separate form, so a tutor who typed the
    topic and description and then reached straight for "End session" lost
    both — this handler only ever read the database. They're optional because
    a caller that doesn't submit them at all (absent, not empty) means "leave
    what's stored alone"; only an empty submitted field clears one.
    """
    tutor = require_tutor(request)
    with get_db() as conn:
        session = _owned_session(conn, session_id, tutor["id"])
        new_title = session["title"] if title is None else title.strip()
        new_description = (
            session["description"] if description is None else description.strip()
        )
        # Written down before anything else can turn this request back — a
        # tutor who gets the confirm step shouldn't retype their description.
        conn.execute(
            "UPDATE session SET title = ?, description = ? WHERE id = ?",
            (new_title, new_description, session_id),
        )
        students = conn.execute(
            "SELECT COUNT(*) AS n FROM attendee WHERE session_id = ? AND role != 'peer_tutor'",
            (session_id,),
        ).fetchone()["n"]

    minimum = MIN_STUDENTS.get(session["kind"], 1)
    if students < minimum and confirm != "yes":
        return _session_view(
            request,
            tutor,
            session_id,
            end_warning=_too_few_message(session["kind"], students, minimum),
        )

    with get_db() as conn:
        conn.execute(
            "UPDATE session SET status = ?, ended_at = ? WHERE id = ?",
            (
                "complete" if new_description else "draft",
                datetime.now(timezone.utc).isoformat(),
                session_id,
            ),
        )
    return RedirectResponse(f"/sessions/{session_id}", status_code=303)


@router.post("/sessions/{session_id}/description")
def save_description(
    request: Request, session_id: int, description: str = Form(""), title: str = Form("")
):
    tutor = require_tutor(request)
    description = description.strip()
    with get_db() as conn:
        session = _owned_session(conn, session_id, tutor["id"])
        status = session["status"]
        if status != "open":
            status = "complete" if description else "draft"
        conn.execute(
            "UPDATE session SET description = ?, title = ?, status = ? WHERE id = ?",
            (description, title.strip(), status, session_id),
        )
    # Mid-session, saving is a checkpoint, not a departure — bouncing the tutor
    # to the dashboard while students are still signing loses them the code.
    if status == "open":
        return RedirectResponse(f"/sessions/{session_id}", status_code=303)
    return RedirectResponse("/", status_code=303)


@router.post("/sessions/{session_id}/attendees/{attendee_id}/delete")
def delete_attendee(request: Request, session_id: int, attendee_id: int):
    """For the honest mistake case — wrong name typed, signed twice."""
    tutor = require_tutor(request)
    with get_db() as conn:
        _owned_session(conn, session_id, tutor["id"])
        conn.execute(
            "DELETE FROM attendee WHERE id = ? AND session_id = ?", (attendee_id, session_id)
        )
    return RedirectResponse(f"/sessions/{session_id}", status_code=303)
