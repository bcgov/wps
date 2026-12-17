# Local PostGIS for docker-compose. postgis/postgis publishes amd64 images only, so this builds
# PostGIS on the official multi-arch postgres image instead, for amd64 and arm64 (Apple Silicon).
# Prod runs Crunchy Postgres 16 + PostGIS 3.3 (openshift/templates/crunchy.yaml); the PostgreSQL
# apt repo only carries the newest PostGIS 3.x, so local runs a newer 3.x than prod.
FROM docker.io/library/postgres:16

# Install PostGIS, and create the extension on first start, as prod does (crunchy.yaml) and
# postgis/postgis did. The migrations expect it to exist already.
RUN apt-get update \
 && apt-get install -y --no-install-recommends postgresql-16-postgis-3 \
 && rm -rf /var/lib/apt/lists/* \
 && echo 'CREATE EXTENSION IF NOT EXISTS postgis;' > /docker-entrypoint-initdb.d/10_postgis.sql

# Run as the image's postgres user rather than root; the postgres entrypoint supports this.
USER postgres
