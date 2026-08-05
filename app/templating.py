from datetime import datetime

from fastapi.templating import Jinja2Templates

from .config import BASE_DIR, INSTITUTION, TZ

templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


def _dt(value: str):
    if not value:
        return None
    return datetime.fromisoformat(value).astimezone(TZ)


def fmt_time(value: str) -> str:
    dt = _dt(value)
    return dt.strftime("%H:%M") if dt else ""


def fmt_date(value: str) -> str:
    dt = _dt(value)
    return dt.strftime("%d %b %Y") if dt else ""


def fmt_datetime(value: str) -> str:
    dt = _dt(value)
    return dt.strftime("%d %b, %H:%M") if dt else ""


templates.env.filters["time"] = fmt_time
templates.env.filters["date"] = fmt_date
templates.env.filters["datetime"] = fmt_datetime
templates.env.globals["institution"] = INSTITUTION
