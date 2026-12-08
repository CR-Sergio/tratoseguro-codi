@echo off
rem Builds the image from this checkout and serves the app on http://localhost:8787 (Ctrl+C stops it).
cd /d "%~dp0"
docker version >nul 2>&1 || (echo Docker no esta corriendo: abre Docker Desktop y vuelve a intentar. & pause & exit /b 1)
echo Abre http://localhost:8787  (no 127.0.0.1). Ctrl+C para detener.
docker compose up --build
