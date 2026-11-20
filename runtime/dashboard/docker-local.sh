#!/bin/sh
# Build or run the local dashboard with the explicit Kiri engine and builder.
set -eu
cd "$(dirname "$0")"
workspace="${FACTORY_WORKSPACE:-$HOME/project-data/ai-factory-workspace}"
courses="${COURSES_CHECKOUT:-$HOME/projects/courses}"
cargo="${CARGO_CHECKOUT:-$HOME/projects/cargo/cargotrans-ui}"
cassiopeia="${CASSIOPEIA_CHECKOUT:-$HOME/projects/cassiopeia/cassiopeia-admin-ui}"
dg="${DG_CHECKOUT:-$HOME/projects/dg}"
feed="${DASHBOARD_FEED:-$workspace/dashboard/feed}"
tag=factory-dashboard:local
action="${1:-}"
if [ "$action" = build ]; then
  context="$(mktemp -d "${TMPDIR:-/tmp}/dashboard-image.XXXXXXXX")"
  trap 'rm -f "$context/factory-dashboard" "$context/Dockerfile"; rmdir "$context"' EXIT HUP INT TERM
  CGO_ENABLED=0 GOOS=linux GOARCH=amd64 GOPROXY=off go build -trimpath -o "$context/factory-dashboard" .
  file "$context/factory-dashboard"
  cp Dockerfile "$context/Dockerfile"
  docker --context kiri buildx build --builder kiri-build --platform linux/amd64 --load --network none --tag "$tag" "$context"
  docker --context kiri image inspect "$tag" --format '{{.Id}} {{.Os}}/{{.Architecture}}'
  exit
fi
case "$action" in
  run|candidate|share) ;;
  *) printf >&2 'Usage: sh docker-local.sh build | run [image-id] | candidate image-id | share image-id\n'; exit 2 ;;
esac
image="${2:-$tag}"
network=factory-dashboard
if [ "$action" = share ]; then
  printf '%s\n' "${2:-}" | grep -Eq '^sha256:[0-9a-f]{64}$' &&
    test "${#image}" -eq 71 || { echo >&2 'share requires a full image ID'; exit 2; }
  : "${DASHBOARD_SHARE_HOST:?set the exact assigned Kiri Share hostname}"
  share_auth="${DASHBOARD_SHARE_AUTH:-off}"
  case "$share_auth" in
    on)
      : "${DASHBOARD_SHARE_DIGEST:?set the path to the share accounts file}"
      case "$DASHBOARD_SHARE_DIGEST" in
    *,*|*'
'*) echo >&2 'invalid digest mount path'; exit 2 ;;
        /*) test -f "$DASHBOARD_SHARE_DIGEST" ;;
        *) echo >&2 'share requires an absolute digest file path'; exit 2 ;;
      esac ;;
    off) ;;
    *) echo >&2 'DASHBOARD_SHARE_AUTH must be on or off'; exit 2 ;;
  esac
  network=factory-dashboard-share
fi
if ! docker --context kiri network inspect "$network" >/dev/null 2>&1; then
  docker --context kiri network create --driver bridge --label app=ai-factory-dashboard "$network"
fi
set -- --detach --platform linux/amd64 --label app=ai-factory-dashboard --network "$network" \
 --read-only --cap-drop ALL --security-opt no-new-privileges:true --user "$(id -u):$(id -g)" --pids-limit 32 --memory 128m \
 --mount "type=bind,src=$workspace/repo/.git,dst=/inputs/workspace/repo/.git,readonly" \
 --mount "type=bind,src=$courses/.git,dst=/inputs/courses/.git,readonly" \
 --mount "type=bind,src=$cargo/.git,dst=/inputs/cargo/.git,readonly" \
 --mount "type=bind,src=$cassiopeia/.git,dst=/inputs/cassiopeia/.git,readonly" \
 --mount "type=bind,src=$dg/.git,dst=/inputs/dg/.git,readonly"
set -- "$@" --mount "type=bind,src=$feed,dst=/inputs/feed,readonly"
if [ "$action" = share ]; then
  if [ "$share_auth" = on ]; then
    set -- "$@" --mount "type=bind,src=$DASHBOARD_SHARE_DIGEST,dst=/inputs/share-digest,readonly"
  fi
  set -- "$@" --name factory-dashboard-share --no-healthcheck \
    --publish 127.0.0.1:8734:8734 "$image" -container -port 8734 -workspace /inputs/workspace \
    -courses /inputs/courses -cargo /inputs/cargo -cassiopeia /inputs/cassiopeia -dg /inputs/dg -feed /inputs/feed \
    -share-host "$DASHBOARD_SHARE_HOST"
  if [ "$share_auth" = on ]; then
    set -- "$@" -share-auth -share-digest /inputs/share-digest
  fi
  exec docker --context kiri run "$@"
fi
if [ "$action" = candidate ]; then
  exec docker --context kiri run "$@" --name factory-dashboard-expansion-candidate --no-healthcheck \
    --publish 127.0.0.1:8733:8733 "$image" -container -port 8733 -workspace /inputs/workspace \
    -courses /inputs/courses -cargo /inputs/cargo -cassiopeia /inputs/cassiopeia -dg /inputs/dg -feed /inputs/feed
fi
exec docker --context kiri run "$@" --name factory-dashboard --restart unless-stopped \
  --publish 127.0.0.1:8732:8732 "$image"
