# PostgreSQL 18 and 19 together, which pg_upgrade needs. See docs/source/app/operations.md.
FROM postgres:19.0-trixie@sha256:a3b48114862b375a73475637947e96ac529f8833eb805f85e9b3c7257e5f03e8
RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-18 \
    && rm -rf /var/lib/apt/lists/*
COPY upgrade.sh /usr/local/bin/upgrade.sh
ENTRYPOINT ["bash", "/usr/local/bin/upgrade.sh"]
