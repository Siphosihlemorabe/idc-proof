
from datetime import datetime, timezone

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from ..db import get_db
from ..security import (
    clear_auth_cookie,
    current_tutor,
    email_problem,
    hash_password,
    issue_auth_cookie,
    verify_password,
)
from ..templating import templates

router = APIRouter()


@router.get("/register")
def register_form(request: Request):
    if current_tutor(request):
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(request, "register.html", {"request": request, "error": None})


@router.post("/register")
def register(
    request: Request,
    name: str = Form(...),
    email: str = Form(...),
    cohort: str = Form(""),
    password: str = Form(...),
):
    name, email, cohort = name.strip(), email.strip().lower(), cohort.strip()

    def retry(message: str):
        # Hand the typed values back — a rejected domain shouldn't cost them
        # the whole form.
        return templates.TemplateResponse(request,
            "register.html",
            {
                "request": request,
                "error": message,
                "name": name,
                "email": email,
                "cohort": cohort,
            },
            status_code=400,
        )

    problem = email_problem(email)
    if problem:
        return retry(problem)
    if len(password) < 8:
        return retry("Use at least 8 characters for your password.")
    with get_db() as conn:
        exists = conn.execute("SELECT 1 FROM tutor WHERE email = ?", (email,)).fetchone()
        if exists:
            return retry("That email already has an account. Sign in instead.")
        cur = conn.execute(
            "INSERT INTO tutor (name, email, password_hash, cohort, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                name,
                email,
                hash_password(password),
                cohort,
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        tutor_id = cur.lastrowid

    response = RedirectResponse("/", status_code=303)
    issue_auth_cookie(response, tutor_id)
    return response


@router.get("/login")
def login_form(request: Request):
    if current_tutor(request):
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(request, "login.html", {"request": request, "error": None})


@router.post("/login")
def login(request: Request, email: str = Form(...), password: str = Form(...)):
    with get_db() as conn:
        row = conn.execute(
            "SELECT id, password_hash FROM tutor WHERE email = ?", (email.strip().lower(),)
        ).fetchone()
    if not row or not verify_password(password, row["password_hash"]):
        return templates.TemplateResponse(request, 
            "login.html",
            {"request": request, "error": "That email and password don't match."},
            status_code=401,
        )
    response = RedirectResponse("/", status_code=303)
    issue_auth_cookie(response, row["id"])
    return response


@router.post("/logout")
def logout():
    response = RedirectResponse("/login", status_code=303)
    clear_auth_cookie(response)
    return response
