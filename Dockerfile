# syntax=docker/dockerfile:1
# Debian 12 (bookworm). The image was on Debian 11 (bullseye) until 2026-12-11: once
# bullseye's support ended, its security pool dropped packages its index still lists
# (404 on libc-devtools, gnupg, libpng...), apt-get install failed, and with the old
# image pruned every run ended in status 125. Do not go back to a bullseye tag.
# Bookworm ships SQLite 3.40.1, the version ChromaDB needs (>= 3.35), so SQLite is no
# longer compiled from source here.
FROM python:3.10-slim-bookworm
WORKDIR /app

# build-essential stays as a safety net for a dependency without a wheel.
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/
RUN pip install --upgrade pip && pip install -r requirements.txt \
    && python -c "import sqlite3; v = tuple(map(int, sqlite3.sqlite_version.split('.'))); assert v >= (3, 35, 0), sqlite3.sqlite_version"
COPY . /app/
CMD ["python", "./embedding-update.py"]
