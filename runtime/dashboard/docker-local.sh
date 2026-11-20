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
  run|candidate) ;;
  *) printf >&2 'Usage: sh docker-local.sh build | run [image-id] | candidate image-id\n'; exit 2 ;;
esac
image="${2:-$tag}"
if ! docker --context kiri network inspect factory-dashboard >/dev/null 2>&1; then
  docker --context kiri network create --driver bridge --label app=ai-factory-dashboard factory-dashboard
fi
set -- --detach --platform linux/amd64 --label app=ai-factory-dashboard --network factory-dashboard \
 --read-only --cap-drop ALL --security-opt no-new-privileges:true --user "$(id -u):$(id -g)" --pids-limit 32 --memory 128m \
 --mount "type=bind,src=$workspace/repo/.git,dst=/inputs/workspace/repo/.git,readonly" \
 --mount "type=bind,src=$courses/.git,dst=/inputs/courses/.git,readonly" \
 --mount "type=bind,src=$cargo/.git,dst=/inputs/cargo/.git,readonly" \
 --mount "type=bind,src=$cassiopeia/.git,dst=/inputs/cassiopeia/.git,readonly" \
 --mount "type=bind,src=$dg/.git,dst=/inputs/dg/.git,readonly"
set -- "$@" --mount "type=bind,src=$feed,dst=/inputs/feed,readonly"
if [ "$action" = candidate ]; then
  exec docker --context kiri run "$@" --name factory-dashboard-expansion-candidate --no-healthcheck \
    --publish 127.0.0.1:8733:8733 "$image" -container -port 8733 -workspace /inputs/workspace \
    -courses /inputs/courses -cargo /inputs/cargo -cassiopeia /inputs/cassiopeia -dg /inputs/dg -feed /inputs/feed
fi
exec docker --context kiri run "$@" --name factory-dashboard --restart unless-stopped \
  --publish 127.0.0.1:8732:8732 "$image"
