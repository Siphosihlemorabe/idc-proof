# syntax=docker/dockerfile:1
#
# One image, three hosts. python:3.13-slim publishes both amd64 and arm64, so
# this builds natively on an Intel/AMD laptop, on Apple Silicon, and on a Linux
# server without anything platform-specific here.

FROM python:3.13-slim

# No .pyc litter in the layers, and unbuffered logs so `docker logs -f` shows
# requests as they happen instead of in silent bursts.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    IDC_DATA_DIR=/data

WORKDIR /app

# Dependencies first: editing a template shouldn't reinstall reportlab.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/

# Run as a normal user. The uid is pinned because a Linux bind mount needs the
# host directory to match it — see the README.
RUN useradd --create-home --uid 10001 idc \
 && mkdir -p /data \
 && chown -R idc:idc /data /app
USER idc

# The database, uploaded photos and the generated secret key all live here.
# Declared so that a plain `docker run` still keeps them across a rebuild —
# losing this directory means losing signatures nobody can re-collect.
VOLUME ["/data"]

EXPOSE 8000

# No curl in slim, so ask Python. /login is the cheapest route that renders.
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD python -c "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/login', timeout=2).status == 200 else 1)"

# One worker on purpose: SQLite in WAL mode is happy with this, and the app is
# sized for one tutor's phone-and-a-room, not a fleet.
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
