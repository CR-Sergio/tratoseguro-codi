#!/bin/sh
# Builds the image from this checkout and serves the app on http://localhost:8787 (Ctrl+C stops it).
cd "$(dirname "$0")" || exit 1
docker version >/dev/null 2>&1 || { echo "Docker no está corriendo: abre Docker Desktop y vuelve a intentar."; exit 1; }
echo "Abre http://localhost:8787 (no 127.0.0.1). Ctrl+C para detener."
exec docker compose up --build
