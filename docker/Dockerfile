# syntax=docker/dockerfile:1
# The whole dev stack in one image: Python 3.13 with requirements-dev.txt, Node 22, pnpm, Chromium.
# Run it with docker/levantar.sh (or .cmd); see the README.
FROM node:22-bookworm-slim AS node

FROM python:3.13-slim-bookworm
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0 \
    PYTHONUTF8=1 \
    PYTHONPATH=/app/backend \
    PATH=/app/.venv/bin:$PATH
RUN ln -s /usr/local/lib/node_modules/corepack/dist/corepack.js /usr/local/bin/corepack \
 && ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && corepack enable pnpm \
 && apt-get update && apt-get install -y --no-install-recommends git socat \
 && rm -rf /var/lib/apt/lists/* \
 && git config --system --add safe.directory '*'

WORKDIR /app
COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

# The same .venv that `pnpm py:setup` makes, stamped so py:setup sees it as current.
COPY requirements-dev.txt ./
RUN python -m venv .venv \
 && .venv/bin/pip install -q --no-cache-dir --disable-pip-version-check -r requirements-dev.txt \
 && cp requirements-dev.txt .venv/.installed \
 && .venv/bin/python -m playwright install --with-deps chromium \
 && rm -rf /var/lib/apt/lists/*

COPY . .
# The judge's hooks and tests read git (rev-parse, origin/main): give the copy a one-commit repo.
RUN git init -q && git add -A \
 && git -c user.name=docker -c user.email=docker@localhost commit -qm "snapshot" \
 && git update-ref refs/remotes/origin/main HEAD

# The dev server serves /dev/photos only to 127.0.0.1, so it listens there and socat forwards the
# container's own address to it. The browser still opens http://localhost:8787 (passkeys need localhost).
COPY --chmod=755 <<'SH' /usr/local/bin/start-dev
#!/bin/bash
ip=$(hostname -i | awk '{print $1}')
HOST=127.0.0.1 PORT=8787 MAX_AMOUNT_MXN="$APP_MAX_AMOUNT_MXN" DEMO="$APP_DEMO" python backend/tests/dev_server.py &
socat TCP-LISTEN:8787,bind="$ip",fork,reuseaddr TCP:127.0.0.1:8787 &
wait -n
SH

EXPOSE 8787
CMD ["start-dev"]
