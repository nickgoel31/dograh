#!/usr/bin/env bash
# Update the server without taking it offline.
#
#   bash ~/dograh/scripts/deploy.sh api        # backend
#   bash ~/dograh/scripts/deploy.sh vocalis    # web app
#
# For the API: build the new image while the old one serves, start a temporary second copy on the new code (web only),
# point nginx at it, wait for calls on the old copy to finish, recreate the main copy, point nginx back, remove the
# temporary one. If anything fails, the copy that works stays in service.
#
# Database migrations run while the old code is still serving, so they must only ADD things.
set -euo pipefail

SERVICE=${1:-api}
DRAIN_TIMEOUT=${DRAIN_TIMEOUT:-300}   # longest to wait for calls in progress, seconds
STANDBY=dograh-api-standby
cd "$(dirname "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")")"

DOCKER="sudo docker"
DC="$DOCKER compose --profile remote"
say() { echo "[$(date +%H:%M:%S)] $*"; }

# the script updates itself with the pull, so restart it once with the new version
if [[ -z "${DEPLOY_PULLED:-}" ]]; then
  git pull origin main
  git submodule update --init --recursive
  DEPLOY_PULLED=1 exec bash scripts/deploy.sh "$SERVICE"
fi

say "Building $SERVICE (the site stays up)..."
$DC build "$SERVICE"

if [[ "$SERVICE" != "api" ]]; then
  $DC up -d --no-deps "$SERVICE"
  say "Done."; exit 0
fi

WORKERS=$($DOCKER exec nginx_https grep -cE '^\s*server api:' /etc/nginx/conf.d/default.conf || true)
[[ "$WORKERS" -ge 1 ]] || { say "nginx config has no 'server api:' line. If an earlier deploy stopped half way, run: $DC up -d dograh-init && $DOCKER exec nginx_https nginx -s reload"; exit 1; }
VOLUME=$($DOCKER inspect nginx_https --format '{{range .Mounts}}{{if eq .Destination "/etc/nginx/conf.d"}}{{.Name}}{{end}}{{end}}')
[[ -n "$VOLUME" ]] || { say "Could not find the nginx config volume."; exit 1; }

healthy() { # container
  local i
  for i in $(seq 1 90); do
    if $DOCKER exec "$1" python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/v1/health', timeout=3)" >/dev/null 2>&1; then return 0; fi
    sleep 2
  done
  return 1
}

point_nginx_at() { # host
  $DOCKER run --rm -v "$VOLUME":/c alpine sed -i -E "s/^([[:space:]]*server )(api|$STANDBY):([0-9]+)/\1$1:\3/" /c/default.conf
  $DOCKER exec nginx_https nginx -t >/dev/null 2>&1 || { say "nginx rejected the config"; $DOCKER exec nginx_https nginx -t; return 1; }
  $DOCKER exec nginx_https nginx -s reload
  sleep 2
}

drain() { # container: wait until nobody outside the container is connected to it
  local waited=0 n
  while (( waited < DRAIN_TIMEOUT )); do
    n=$($DOCKER exec "$1" python -c "
n = 0
for f in ('/proc/net/tcp', '/proc/net/tcp6'):
    for row in open(f).read().splitlines()[1:]:
        c = row.split()
        local, remote, state = c[1], c[2], c[3]
        loop = remote.split(':')[0] in ('0100007F', '0000000000000000FFFF00000100007F', '00000000000000000000000001000000')
        if state == '01' and 8000 <= int(local.split(':')[1], 16) < 8000 + $WORKERS and not loop:
            n += 1
print(n)
" 2>/dev/null || echo 0)
    [[ "$n" == "0" ]] && return 0
    say "  $n connection(s) still open on $1, waiting..."
    sleep 10; waited=$((waited + 10))
  done
  say "  still busy after ${DRAIN_TIMEOUT}s, carrying on"
}

$DOCKER rm -f "$STANDBY" >/dev/null 2>&1 || true

say "Starting a temporary second copy on the new code..."
$DC run -d --no-deps --name "$STANDBY" -e DOGRAH_ROLE=web api >/dev/null
if ! healthy "$STANDBY"; then
  say "The new version did not start. Nothing was changed; the old one is still serving. Its log:"
  $DOCKER logs --tail 60 "$STANDBY"
  $DOCKER rm -f "$STANDBY" >/dev/null
  exit 1
fi

say "Moving traffic to the temporary copy..."
point_nginx_at "$STANDBY" || { point_nginx_at api; $DOCKER rm -f "$STANDBY" >/dev/null; exit 1; }
drain dograh-api-1

say "Updating the main copy..."
$DC up -d --no-deps api
if ! healthy dograh-api-1; then
  say "The main copy did not come up. The temporary copy is STILL SERVING, do not remove it. Check: $DOCKER logs dograh-api-1"
  exit 1
fi

say "Moving traffic back..."
point_nginx_at api
drain "$STANDBY"
$DOCKER stop -t 30 "$STANDBY" >/dev/null
$DOCKER rm "$STANDBY" >/dev/null
say "Done, with no downtime."
$DC ps
