#!/usr/bin/env bash
# Prepares an Ubuntu 24.04 client machine for run.sh: psql and pgbench 17 from
# the PGDG repository, plus git and python3. On Debian and Ubuntu, pgbench ships
# in the server package (postgresql-17), not in postgresql-client-17, so the
# server package is installed with automatic cluster creation turned off: no
# local server runs on the client. The CI job installs the same packages the
# same way.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q postgresql-common git python3
/usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y
mkdir -p /etc/postgresql-common/createcluster.d
echo 'create_main_cluster = false' > /etc/postgresql-common/createcluster.d/no-main-cluster.conf
apt-get install -y -q postgresql-17
pgbench --version
psql --version
