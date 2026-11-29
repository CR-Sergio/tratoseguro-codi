#!/bin/sh
# Starts the VM's Postgres 16 and makes sure the tratoseguro role and databases exist.
# Idempotent: safe on every session start (processes do not survive the environment snapshot).
set -eu
if ! pg_isready -q -h localhost -p 5432; then
  service postgresql start >/dev/null
  for _ in 1 2 3 4 5 6 7 8 9 10; do pg_isready -q -h localhost -p 5432 && break; sleep 1; done
fi
psql_admin() { su postgres -c "psql -v ON_ERROR_STOP=1 -tAc \"$1\""; }
[ "$(psql_admin "SELECT 1 FROM pg_roles WHERE rolname='tratoseguro'")" = 1 ] ||
  psql_admin "CREATE ROLE tratoseguro LOGIN PASSWORD 'tratoseguro' CREATEDB"
for db in tratoseguro tratoseguro_test; do
  [ "$(psql_admin "SELECT 1 FROM pg_database WHERE datname='$db'")" = 1 ] ||
    psql_admin "CREATE DATABASE $db OWNER tratoseguro"
done
