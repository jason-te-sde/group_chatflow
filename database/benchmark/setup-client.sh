#!/usr/bin/env bash
# Prepares an Ubuntu 24.04 client machine for run.sh: the PostgreSQL 17 client
# (psql, pgbench) from the PGDG repository, plus git and python3. The CI job
# installs the same packages the same way.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q postgresql-common git python3
/usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y
apt-get install -y -q postgresql-client-17
pgbench --version
psql --version
