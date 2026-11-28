# Nightly encrypted backups (deploy/docker-compose.yml `backup`, docs/backups.md).
#
# Same Postgres image as the db service (pinned by digest), so pg_dump matches the server
# and the monthly restore check can load the dump, pgvector included, into a throwaway
# Postgres inside this container. restic is a pinned release, verified by checksum.
FROM pgvector/pgvector:pg16@sha256:484e838076e04939d27d3e176e91c86eea96236126023be8d3059761122e579f

# curl for the heartbeat ping, CA roots for restic's TLS to the storage endpoint (Debian
# packages, signed by the archive).
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl bzip2 \
    && rm -rf /var/lib/apt/lists/*

ARG RESTIC_VERSION=0.18.1
ARG RESTIC_SHA256=680838f19d67151adba227e1570cdd8af12c19cf1735783ed1ba928bc41f363d
ADD --checksum=sha256:${RESTIC_SHA256} \
    https://github.com/restic/restic/releases/download/v${RESTIC_VERSION}/restic_${RESTIC_VERSION}_linux_amd64.bz2 \
    /tmp/restic.bz2
RUN bunzip2 -c /tmp/restic.bz2 > /usr/local/bin/restic \
    && chmod 0755 /usr/local/bin/restic \
    && rm /tmp/restic.bz2 \
    && restic version

COPY deploy/backup/backup.sh /usr/local/bin/backup.sh
RUN chmod 0755 /usr/local/bin/backup.sh

# Runs unprivileged as uid 10001, the API image's `app` user, so it can read the apidata
# volume (owner-only Garmin tokens) mounted read-only; it reaches Postgres over the network,
# and the restore check's throwaway server runs as this user too.
RUN groupadd --system --gid 10001 alpeak \
    && useradd --system --uid 10001 --gid alpeak --home-dir /home/alpeak --create-home alpeak \
    && mkdir -p /state && chown alpeak:alpeak /state
USER alpeak
WORKDIR /home/alpeak
ENTRYPOINT ["/usr/local/bin/backup.sh"]
CMD ["schedule"]
