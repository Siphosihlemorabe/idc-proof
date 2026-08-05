#!/usr/bin/env bash
# Serve on every interface so phones on the same wifi can reach it.
# Set IDC_BASE_URL to the address students will actually scan, e.g.
#   IDC_BASE_URL=http://10.0.0.14:8000 ./run.sh
set -e
python3 -m uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --reload
