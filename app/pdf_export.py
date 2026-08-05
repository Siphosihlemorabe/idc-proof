"""Builds the deliverable: the same four-column form the IDC role already
uses, plus an evidence appendix of the photos captured during each session.

The app is a capture layer. This file is the part that has to satisfy
whoever reviews the paperwork, so the table layout deliberately mirrors the
printed form rather than inventing a nicer one.
"""
from datetime import datetime
from io import BytesIO
from typing import List
from xml.sax.saxutils import escape as _xml_escape

from PIL import Image as PILImage
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Image as RLImage,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from .config import INSTITUTION, MEDIA_DIR, TZ
from .signature import render_png

COL_WIDTHS = [70, 130, 213, 110]
SIG_W, SIG_H = 100, 30

_styles = getSampleStyleSheet()
CELL = ParagraphStyle(
    "cell", parent=_styles["Normal"], fontName="Helvetica", fontSize=8.5,
    leading=11, alignment=TA_LEFT,
)
HEAD = ParagraphStyle(
    "head", parent=CELL, fontName="Helvetica-Bold", fontSize=9, leading=11,
)
TITLE = ParagraphStyle(
    "title", parent=_styles["Normal"], fontName="Helvetica", fontSize=13, leading=16,
)
CAPTION = ParagraphStyle(
    "caption", parent=CELL, fontSize=7.5, leading=9.5, textColor=colors.HexColor("#5a5a55"),
)
NOTE = ParagraphStyle(
    "note", parent=CELL, fontSize=8, textColor=colors.HexColor("#5a5a55"),
)


def _esc(text: str) -> str:
    """Names and descriptions are typed by people and land in reportlab's
    mini-HTML, where a bare '&' or '<' raises rather than printing."""
    return _xml_escape(text or "")


def _local(iso: str) -> datetime:
    dt = datetime.fromisoformat(iso)
    return dt.astimezone(TZ)


def _signature_flowable(row):
    png = render_png(row["strokes"], row["pad_w"], row["pad_h"], out_w=200, out_h=60)
    if png is None:
        return Paragraph("&mdash;", CELL)
    return RLImage(BytesIO(png), width=SIG_W, height=SIG_H)


def _thumbnail(path, max_w=230, max_h=170):
    try:
        img = PILImage.open(path)
        img.load()
    except Exception:
        return None
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    img.thumbnail((max_w * 2, max_h * 2), PILImage.LANCZOS)
    buf = BytesIO()
    img.save(buf, format="JPEG", quality=82)
    buf.seek(0)
    w, h = img.size
    scale = min(max_w / w, max_h / h, 1.0)
    return RLImage(buf, width=w * scale, height=h * scale)


def build_pdf(tutor: dict, sessions: List[dict], period_label: str) -> bytes:
    """sessions: each dict has the session row plus 'attendees' and 'media'."""
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=36,
        rightMargin=36,
        topMargin=32,
        bottomMargin=32,
        title=f"IDC proof of work — {tutor['name']} — {period_label}",
        author=tutor["name"],
    )

    story = []
    header_cell = Paragraph(
        f"<b>Name and Surname:</b> {_esc(tutor['name'])}", TITLE
    )
    rows = [
        [header_cell, "", "", ""],
        [
            Paragraph("Date", HEAD),
            Paragraph("Student Assisted/ Workshop", HEAD),
            Paragraph("Description (Contents of workshop)", HEAD),
            Paragraph("Signature", HEAD),
        ],
    ]

    spans = []
    total_attendees = 0
    remote_attendees = 0
    co_tutored_sessions = 0
    for session in sessions:
        started = _local(session["started_at"])
        label = _esc(session["title"]) or (
            "Workshop" if session["kind"] == "workshop" else "One-on-one"
        )
        description = _esc(session["description"]) or "(no description recorded)"

        # Who else was standing at the front. On the lead tutor's copy that's
        # the peer tutors who signed in; on a peer tutor's own copy it's the
        # tutor who ran it. Either way the reviewer can see the session wasn't
        # claimed twice over in secret.
        if session.get("co_tutored"):
            co_tutored_sessions += 1
            description += (
                f"<br/><i>Co-tutored with {_esc(session.get('lead_tutor_name'))}</i>"
            )
        elif session.get("peer_tutors"):
            helpers = ", ".join(_esc(p["student_name"]) for p in session["peer_tutors"])
            description += f"<br/><i>Peer tutors assisting: {helpers}</i>"

        attendees = session["attendees"]
        total_attendees += len(attendees)
        # A signature given over a call is weaker evidence than one given in
        # the room. Whoever reviews the form should be able to see which is
        # which without having to ask.
        remote = session.get("mode") == "remote"
        remote_attendees += len(attendees) if remote else 0
        mark = " &middot; <i>remote</i>" if remote else ""

        if not attendees:
            rows.append([
                Paragraph(started.strftime("%Y-%m-%d"), CELL),
                Paragraph(label + mark, CELL),
                Paragraph(description, CELL),
                Paragraph("<i>no signature</i>", NOTE),
            ])
            continue

        for attendee in attendees:
            name = _esc(attendee["student_name"])
            if session["kind"] == "workshop":
                name = f"{label} &mdash; {name}"
            rows.append([
                Paragraph(started.strftime("%Y-%m-%d"), CELL),
                Paragraph(name + mark, CELL),
                Paragraph(description, CELL),
                _signature_flowable(attendee),
            ])

    table = Table(rows, colWidths=COL_WIDTHS, repeatRows=2)
    style = [
        ("SPAN", (0, 0), (-1, 0)),
        ("BACKGROUND", (0, 0), (-1, 1), colors.HexColor("#f2f2ee")),
        ("GRID", (0, 0), (-1, -1), 0.6, colors.HexColor("#b9b9b0")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 1), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 1), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, 0), 10),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 10),
    ]
    table.setStyle(TableStyle(style + spans))
    story.append(table)
    story.append(Spacer(1, 8))
    story.append(
        Paragraph(
            f"{period_label} &middot; {len(sessions)} sessions &middot; "
            f"{total_attendees} signatures &middot; {INSTITUTION}",
            NOTE,
        )
    )
    if remote_attendees:
        story.append(
            Paragraph(
                f"{remote_attendees} of these were signed remotely &mdash; the session "
                "was held over a call rather than in person, and those rows are "
                "marked <i>remote</i>.",
                NOTE,
            )
        )
    if co_tutored_sessions:
        plural = "" if co_tutored_sessions == 1 else "s"
        story.append(
            Paragraph(
                f"{co_tutored_sessions} of these session{plural} were run by another "
                f"tutor, with {tutor['name']} assisting as a peer tutor. The lead "
                "tutor is named in the description, and the signatures shown were "
                "collected by them.",
                NOTE,
            )
        )

    media_sessions = [s for s in sessions if s["media"]]
    if media_sessions:
        story.append(PageBreak())
        story.append(Paragraph("<b>Evidence</b>", TITLE))
        story.append(Spacer(1, 4))
        story.append(
            Paragraph(
                "Photographs captured during the sessions listed above.", NOTE
            )
        )
        story.append(Spacer(1, 10))

        for session in media_sessions:
            started = _local(session["started_at"])
            label = _esc(session["title"]) or (
                "Workshop" if session["kind"] == "workshop" else "One-on-one"
            )
            if session.get("mode") == "remote":
                label += " &middot; <i>remote</i>"
            story.append(
                Paragraph(f"<b>{started.strftime('%Y-%m-%d %H:%M')}</b> &middot; {label}", CELL)
            )
            story.append(Spacer(1, 4))

            cells, captions = [], []
            for item in session["media"]:
                thumb = _thumbnail(MEDIA_DIR / item["filename"])
                if thumb is None:
                    continue
                cells.append(thumb)
                captured = _local(item["captured_at"]).strftime("%H:%M")
                captions.append(
                    Paragraph(_esc(item["caption"]) or f"Captured {captured}", CAPTION)
                )

            for i in range(0, len(cells), 2):
                pair = cells[i:i + 2]
                cap = captions[i:i + 2]
                while len(pair) < 2:
                    pair.append("")
                    cap.append("")
                grid = Table([pair, cap], colWidths=[250, 250])
                grid.setStyle(TableStyle([
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("BOTTOMPADDING", (0, 0), (-1, 0), 3),
                    ("BOTTOMPADDING", (0, 1), (-1, 1), 12),
                ]))
                story.append(grid)
            story.append(Spacer(1, 6))

    def footer(canvas, doc_):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#8a8a82"))
        canvas.drawString(36, 18, f"{tutor['name']} — IDC proof of work — {period_label}")
        canvas.drawRightString(A4[0] - 36, 18, f"page {doc_.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
