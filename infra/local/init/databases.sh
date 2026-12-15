#!/bin/sh
# Create the databases LiteLLM, OpenFGA and Temporal keep their state in, and bring Temporal's schemas up to date.
# Runs in the db-setup service (Temporal's admin-tools image) on every `docker compose up`. Safe to rerun.
set -eu
SQL="temporal-sql-tool --plugin postgres12 --port 5432"   # host, user and password come from SQL_HOST, SQL_USER, SQL_PASSWORD

# temporal-sql-tool's create makes a database and succeeds quietly if it already exists.
for db in litellm openfga temporal temporal_visibility; do
  $SQL --db "$db" create
  echo "database $db ready"
done

for db in temporal temporal_visibility; do
  schema=$([ "$db" = temporal ] && echo temporal || echo visibility)
  $SQL --db "$db" setup-schema -v 0.0 >/dev/null 2>&1 || true   # first run only; fails harmlessly once done
  out=$($SQL --db "$db" update-schema -d "/etc/temporal/schema/postgresql/v12/$schema/versioned" 2>&1) || { echo "$out"; exit 1; }
done
echo "Temporal schemas up to date"
