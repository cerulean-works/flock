#!/usr/bin/env bash
# Copies the data of a stopped PostgreSQL 18 into a new PostgreSQL 19 on the same volume.
set -euo pipefail

root=/var/lib/postgresql
bin=/usr/lib/postgresql
old=$root/18/docker
new=$root/19/docker
kept=$root/before-19

fail() {
    echo "$1. Nothing was changed." >&2
    exit 1
}
[ -s "$old/PG_VERSION" ] || fail "There is no PostgreSQL 18 data in $old"
[ ! -e "$old/postmaster.pid" ] || fail "PostgreSQL 18 is running, or wasn't stopped cleanly"
# The image makes this directory before it refuses to start on another version's data.
rmdir "$new" "$root/19" 2>/dev/null || true
[ ! -e "$root/19" ] || fail "$root/19 exists already"
[ ! -e "$kept" ] || fail "$kept exists already"
need=$(du -sk "$old" | cut -f1)
free=$(df -Pk "$root" | awk 'NR == 2 { print $4 }')
[ "$free" -gt $((need + need / 5)) ] || fail "The volume needs $need kB free, and some to spare"

# Up to the rename at the end, a failure leaves PostgreSQL 18 as it was.
trap 'rm -rf "$root/19"; echo "The upgrade failed. PostgreSQL 18 can start again." >&2' ERR

install -d -o postgres -g postgres -m 700 "$root/19" "$new" /tmp/upgrade
cd /tmp/upgrade
gosu postgres "$bin/19/bin/initdb" --username="${POSTGRES_USER:-flock}" --pgdata="$new" >/dev/null
gosu postgres "$bin/19/bin/pg_upgrade" --username="${POSTGRES_USER:-flock}" \
    --old-bindir="$bin/18/bin" --new-bindir="$bin/19/bin" \
    --old-datadir="$old" --new-datadir="$new" --copy --jobs=8
# pg_upgrade carries over the data and the roles, but not who may connect from where.
cp -p "$old/pg_hba.conf" "$new/pg_hba.conf"

# A stack that still runs PostgreSQL 18 then refuses to start, instead of serving old data.
mv "$root/18" "$kept"
trap - ERR
echo "Upgraded to PostgreSQL 19. The PostgreSQL 18 data is kept in $kept."
