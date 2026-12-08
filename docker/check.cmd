@echo off
rem Runs the gate (pnpm check:fast) inside the image built from this checkout.
cd /d "%~dp0"
docker compose run --rm --build app pnpm check:fast
pause
