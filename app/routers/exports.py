from collections import OrderedDict
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response

from ..config import MEDIA_DIR, TZ
from ..db import get_db
from ..pdf_export import build_pdf
from ..templating import templates
from .sessions import require_tutor

router = APIRouter()


def _form_sessions(conn, tutor: dict):
    """Everything that belongs on this tutor's form.

    Two kinds: sessions they ran, and workshops they signed into as a peer
    tutor. The second is matched on email rather than a tutor id, so it works
    whether the co-tutor registered before or after the workshop — the
    signature is the record, and it shouldn't depend on account timing.
    """
    return conn.execute(
        """
        SELECT s.*, t.name AS lead_tutor_name,
               CASE WHEN s.tutor_id = ? THEN 0 ELSE 1 END AS co_tutored
        FROM session s
        JOIN tutor t ON t.id = s.tutor_id
        WHERE s.status != 'open'
          AND (s.tutor_id = ?
               OR EXISTS (SELECT 1 FROM attendee a
                          WHERE a.session_id = s.id
                            AND a.role = 'peer_tutor'
                            AND a.email = ?))
        ORDER BY s.started_at
        """,
        (tutor["id"], tutor["id"], (tutor["email"] or "").lower()),
    ).fetchall()


def _months(rows) -> "OrderedDict[str, dict]":
    buckets: "OrderedDict[str, dict]" = OrderedDict()
    for row in rows:
        local = datetime.fromisoformat(row["started_at"]).astimezone(TZ)
        key = local.strftime("%Y-%m")
        bucket = buckets.setdefault(
            key,
            {"key": key, "label": local.strftime("%B %Y"), "sessions": 0, "signatures": 0},
        )
        bucket["sessions"] += 1
        bucket["signatures"] += row["signatures"]
    return buckets


@router.get("/export")
def export_page(request: Request):
    tutor = require_tutor(request)
    with get_db() as conn:
        rows = [dict(r) for r in _form_sessions(conn, tutor)]
        for row in rows:
            row["signatures"] = conn.execute(
                "SELECT COUNT(*) AS n FROM attendee "
                "WHERE session_id = ? AND role != 'peer_tutor'",
                (row["id"],),
            ).fetchone()["n"]
    return templates.TemplateResponse(request, 
        "export.html",
        {"request": request, "tutor": tutor, "months": list(_months(rows).values())},
    )


@router.get("/export.pdf")
def export_pdf(request: Request, month: str = ""):
    tutor = require_tutor(request)

    with get_db() as conn:
        sessions = [dict(r) for r in _form_sessions(conn, tutor)]
        if month:
            sessions = [
                s
                for s in sessions
                if datetime.fromisoformat(s["started_at"]).astimezone(TZ).strftime("%Y-%m")
                == month
            ]
        if not sessions:
            raise HTTPException(status_code=404, detail="No sessions in that period yet.")

        for session in sessions:
            everyone = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM attendee WHERE session_id = ? ORDER BY signed_at",
                    (session["id"],),
                ).fetchall()
            ]
            # A peer tutor isn't a student assisted, so they get named in the
            # description rather than taking a row of their own.
            session["attendees"] = [a for a in everyone if a["role"] != "peer_tutor"]
            session["peer_tutors"] = [a for a in everyone if a["role"] == "peer_tutor"]
            session["media"] = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM media WHERE session_id = ? ORDER BY captured_at",
                    (session["id"],),
                ).fetchall()
            ]

    if month:
        label = datetime.strptime(month, "%Y-%m").strftime("%B %Y")
        stem = month
    else:
        label = "All sessions"
        stem = "all"

    pdf = build_pdf(tutor, sessions, label)
    safe_name = "".join(c for c in tutor["name"] if c.isalnum() or c in " -_").strip()
    filename = f"IDC proof of work - {safe_name} - {stem}.pdf"
    return Response(
        pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/media/{filename}")
def serve_media(request: Request, filename: str):
    """Photos of students shouldn't be world-readable by URL."""
    tutor = require_tutor(request)
    with get_db() as conn:
        row = conn.execute(
            "SELECT m.filename FROM media m JOIN session s ON s.id = m.session_id "
            "WHERE m.filename = ? AND s.tutor_id = ?",
            (filename, tutor["id"]),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Not found")
    path = MEDIA_DIR / filename
    if not path.exists():
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(path)
