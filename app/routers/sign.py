"""The student side. No account, no install: scan, type a name, sign, done.

This is the page that decides whether anyone adopts the app, so it stays
deliberately small — three fields and no dependencies.
"""
from datetime import datetime, timezone

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from ..config import SESSION_MAX_AGE, SIGN_TOKEN_TTL
from ..db import get_db
from ..security import client_ip, current_tutor, email_problem, read_token, sign_token
from ..signature import parse_strokes
from ..templating import templates

router = APIRouter()


def _open_session(conn, code: str):
    row = conn.execute(
        "SELECT s.*, t.name AS tutor_name, t.email AS tutor_email FROM session s "
        "JOIN tutor t ON t.id = s.tutor_id WHERE s.code = ? AND s.status = 'open'",
        (code.strip().upper(),),
    ).fetchone()
    if row is None:
        return None
    started = datetime.fromisoformat(row["started_at"])
    if (datetime.now(timezone.utc) - started).total_seconds() > SESSION_MAX_AGE:
        return None
    return row


def _closed(request: Request, message: str, status_code: int = 410):
    return templates.TemplateResponse(request, 
        "sign_closed.html",
        {"request": request, "message": message},
        status_code=status_code,
    )


@router.get("/s/{code}")
def sign_page(request: Request, code: str):
    with get_db() as conn:
        session = _open_session(conn, code)
    if session is None:
        return _closed(
            request,
            "This session isn't taking signatures any more. Ask your tutor to start a new one.",
        )
    token = sign_token(
        {"sid": session["id"], "code": session["code"], "tutor_device": False},
        SIGN_TOKEN_TTL,
    )
    return templates.TemplateResponse(request, 
        "sign.html",
        {
            "request": request,
            "session": dict(session),
            "token": token,
            "tutor_device": False,
            "error": None,
        },
    )


@router.get("/sessions/{session_id}/sign-here")
def sign_on_tutor_device(request: Request, session_id: int):
    """Fallback for a student with no data. Same pad, tutor's phone,
    recorded honestly as having been signed on the tutor's device."""
    tutor = current_tutor(request)
    if not tutor:
        raise HTTPException(status_code=303, headers={"Location": "/login"})
    with get_db() as conn:
        row = conn.execute(
            "SELECT s.*, t.name AS tutor_name, t.email AS tutor_email FROM session s "
            "JOIN tutor t ON t.id = s.tutor_id "
            "WHERE s.id = ? AND s.tutor_id = ? AND s.status = 'open'",
            (session_id, tutor["id"]),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="No open session")
    if row["mode"] == "remote":
        # There is no phone to hand over on a call. Recording one of these as
        # a tutor-device signature would misstate where the student was.
        return _closed(
            request,
            "This session is remote — share the signing link instead.",
            status_code=400,
        )
    token = sign_token(
        {"sid": row["id"], "code": row["code"], "tutor_device": True}, SIGN_TOKEN_TTL
    )
    return templates.TemplateResponse(request, 
        "sign.html",
        {
            "request": request,
            "session": dict(row),
            "token": token,
            "tutor_device": True,
            "error": None,
        },
    )


@router.post("/s/{code}")
def submit_signature(
    request: Request,
    code: str,
    token: str = Form(...),
    student_name: str = Form(...),
    role: str = Form("student"),
    email: str = Form(""),
    strokes: str = Form(""),
    pad_w: int = Form(0),
    pad_h: int = Form(0),
    draw_ms: int = Form(0),
):
    payload = read_token(token)
    with get_db() as conn:
        session = _open_session(conn, code)
        if session is None:
            return _closed(
                request, "This session has closed. Nothing was recorded."
            )
        if not payload or payload.get("sid") != session["id"]:
            return _closed(
                request,
                "This signing link expired. Scan the code again — it only takes a second.",
                status_code=400,
            )

        student_name = " ".join(student_name.split())[:80]
        # Peer-tutor credit only exists on a workshop: a one-on-one has exactly
        # one tutor, and it's whoever opened the session.
        if role != "peer_tutor" or session["kind"] != "workshop":
            role, email = "student", ""
        email = email.strip().lower()[:120]
        parsed = parse_strokes(strokes)
        points = sum(len(s) for s in parsed)

        def retry(message: str):
            fresh = sign_token(
                {
                    "sid": session["id"],
                    "code": session["code"],
                    "tutor_device": payload.get("tutor_device", False),
                },
                SIGN_TOKEN_TTL,
            )
            return templates.TemplateResponse(request, 
                "sign.html",
                {
                    "request": request,
                    "session": dict(session),
                    "token": fresh,
                    "tutor_device": bool(payload.get("tutor_device")),
                    "error": message,
                    "prefill_name": student_name,
                    "prefill_role": role,
                    "prefill_email": email,
                },
                status_code=400,
            )

        if len(student_name) < 2:
            return retry("Enter your full name so your tutor can log the session.")
        if role == "peer_tutor":
            # The email is how this workshop finds its way onto the co-tutor's
            # own form, so it has to be one the institution recognises.
            problem = email_problem(email)
            if problem:
                return retry(problem)
            if email == (session["tutor_email"] or "").lower():
                return retry(
                    "You're the tutor running this workshop — it's already on your form."
                )
        if points < 4:
            return retry("Draw your signature in the box above before confirming.")

        duplicate = conn.execute(
            "SELECT id FROM attendee WHERE session_id = ? "
            "AND (LOWER(student_name) = LOWER(?) OR (? != '' AND email = ?))",
            (session["id"], student_name, email, email),
        ).fetchone()
        if duplicate:
            return templates.TemplateResponse(request, 
                "signed.html",
                {
                    "request": request,
                    "session": dict(session),
                    "student_name": student_name,
                    "role": role,
                    "already": True,
                },
            )

        conn.execute(
            """INSERT INTO attendee
               (session_id, student_name, role, email, signed_at, strokes, pad_w,
                pad_h, draw_ms, user_agent, ip, on_tutor_device)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                session["id"],
                student_name,
                role,
                email,
                datetime.now(timezone.utc).isoformat(),
                strokes,
                pad_w,
                pad_h,
                max(draw_ms, 0),
                (request.headers.get("user-agent") or "")[:300],
                client_ip(request),
                1 if payload.get("tutor_device") else 0,
            ),
        )
        session_dict = dict(session)

    if payload.get("tutor_device"):
        return RedirectResponse(f"/sessions/{session_dict['id']}", status_code=303)

    return templates.TemplateResponse(request, 
        "signed.html",
        {
            "request": request,
            "session": session_dict,
            "student_name": student_name,
            "role": role,
            "already": False,
        },
    )
