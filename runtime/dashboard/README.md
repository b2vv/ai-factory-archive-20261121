# Local AI Factory dashboard

A read-only, local view for Factory, Courses, Cargo, Cassiopeia and DG. The
dashboard reads explicitly published status records, not agent activity,
working-tree code, archives, raw task logs, or chat transcripts. It displays
Unknown for missing, invalid, stale or mismatched records.

## Run

Go 1.27.4, Node.js and npm are needed. The lockfile pins React, react-markdown
and esbuild. Build the untracked browser bundle before compiling Go. If the
package cache is populated, dependencies can be installed offline:

```sh
npm ci --offline --ignore-scripts --no-audit --no-fund
npm run build
GOPROXY=off go run .
```

Open <http://127.0.0.1:8732/> on that Mac. To run in the existing local Kiri
context, build the statically linked Linux/amd64 scratch image with
`sh docker-local.sh build` after building the browser bundle. The launcher uses
`FACTORY_WORKSPACE` and `DASHBOARD_FEED` for host paths; the feed stays outside
the checkout. Run `sh docker-local.sh run` only after confirming that the engine
honors host-loopback publication. Verify actual listeners for IPv4 and IPv6;
a Host header check is not a network access restriction. Do not use Kiri Share
to publish internal reports. Never build or replace
the service for a record update. The container has a dedicated bridge,
loopback-only publishing, no Docker socket, non-root user, read-only root,
dropped capabilities, and restart policy `unless-stopped`. Its only evidence
content mount is `feed/` (read-only), plus each local project's read-only
`.git` metadata to verify HEAD. It mounts no project working tree.
The reader supports ordinary SHA-1 Git checkouts with loose/packed refs; Git
worktree indirection and reftable are unsupported and fail closed.

## Optional Kiri Share view

This is a separate authenticated Dashboard. The owner sees the same information
as on port 8732. Colleagues see only the fixed project names, their status
labels, and the read time. Their account cannot retrieve reports, task titles,
revisions, evidence sources, or the full dashboard assets. The normal Dashboard
remains on port 8732 without a login. **Never point Kiri Share at port 8732.**

The share listener is closed by default. With `DASHBOARD_SHARE_AUTH=off`
(or omitted), all requests on it return 403, including requests that carry
credentials. It does not then open or mount a credentials file. To allow
logins, use `DASHBOARD_SHARE_AUTH=on` and a regular mode-0600 file outside
the checkout.

Copy [share.env.example](share.env.example) and
[share.accounts.example](share.accounts.example) into a private directory
outside the checkout. From `runtime/dashboard/`, run:

```sh
config="$HOME/project-data/ai-factory-workspace/dashboard"
mkdir -p -m 700 "$config"
(umask 077
  cp -n share.env.example "$config/share.env"
  cp -n share.accounts.example "$config/share.accounts"
)
chmod 600 "$config/share.env" "$config/share.accounts"
```

Edit `share.env`: set the
exact Kiri hostname and, when ready, change `off` to `on`. In
`share.accounts`, replace the example logins and all hash placeholders.
Each line is `login role sha256-digest`, with a single space between fields
and no comments or blank lines. `full` grants the same view as port 8732;
`status` grants only project names, status labels, and read time. Unlisted
logins have no access. Role names are lowercase and logins are case-sensitive.
Delete any unused example row.

Generate a different random 32-byte password (64 lowercase hex digits) for
each login. Hash the password's 64-character text without a trailing newline
and put just the lowercase digest in the file. Keep passwords in an approved
password manager, never in a URL, shell argument, repository, or logs. The
example placeholders are deliberately invalid.

Source only your own reviewed local config and pass the full image ID to the
launcher:

```sh
. "$HOME/project-data/ai-factory-workspace/dashboard/share.env"
sh docker-local.sh share IMAGE_ID
```

Use the exact issued name, not a wildcard. The share container uses a
separate bridge and publishes only `127.0.0.1:8734`. The launcher does not
create a tunnel. Before connecting one, verify the host-loopback listener and
that a request to port 8734 with the exact Host but without credentials gives
401. Requests for local or other hosts are forbidden even with credentials.
Check that a status login returns only the projected status and all
private routes return 404 for that login. Verify full Dashboard behavior with
the separate full login.

Only then may an explicitly approved Kiri Share HTTPS link target
`127.0.0.1:8734`. The URL is public: the application's login restricts access,
not the link. Kiri handles browser HTTPS, so trust its service with the Basic
Auth headers and all responses, including the reports sent to the owner. Verify on the actual HTTPS link that an
unauthenticated viewer gets a login challenge, a valid login works, and a
detail URL remains unavailable to the status account. If the host is unknown, identify it before
pointing the tunnel at a data-serving process. If Kiri does not preserve the
required host or authentication header, disconnect the share rather than
relaxing the checks. Use a separate channel to distribute the credential.
Distribute only the appropriate individual login and password. Use separate browser profiles or private
windows to test each role; browsers may reuse Basic Auth for the same hostname.
To revoke one login, remove it from the file and recreate only the share
container. If removing the last login, turn authorization off to return 403,
or disconnect the share entirely.

## Publish without rebuilding

The publisher does not generate or infer evidence. Create or revise a private
JSON status using the current task record, its verified evidence, and the full
local `git rev-parse HEAD` of that project. Follow the record format below; do not carry another task's timestamp or
approval forward. Do not include secrets, private raw material, absolute paths or URLs.

```sh
GOPROXY=off go run . -publish < next-status.json        # dry run; no writes
GOPROXY=off go run . -publish -apply < next-status.json # atomic local replacement
```

See `go run . -help` for explicit local project path and `-feed` overrides.
Pass `-feed` to native runs when using an existing private feed. For a new
standalone feed, create a directory outside the checkout with mode 0700. The five fixed filenames are
`factory.json`, `courses.json`, `cargo.json`, `cassiopeia.json`, and `dg.json`.
The writer checks the record's project/revision, timestamps, source references
and state compatibility, then uses a lock and atomic rename with file mode
0600. A publish must have a strictly later observation timestamp than any
existing record for that project. A syntactically damaged existing record
requires inspection instead of blind replacement. No product agents or hooks
publish automatically yet. The browser picks up the replacement on its next
poll (~10s) without any image build, container restart, or repo edit.

## Status contract: `factory-dashboard/status/1`

- `schema`, `project`, full `revision`, `taskId` (lowercase slug), `title`,
  `state`, `updatedAt` (RFC 3339), and `next` are required.
- `sources` contains 1–12 references with `id`, `kind`, `role`, `label`, and
  `recordedAt` (RFC 3339). Reference labels describe evidence for operators;
  the dashboard does not open them. Roles: `operator-curated`, `author-recorded`,
  `review-recorded`. Use the actual time of the evidence; do not reset it to the
  publish time. Accepted-plan evidence must be a recorded review.
- `stages` contains exactly Plan, Implementation, Tests, Review, Push, Update
  in that order. Each entry has `name`, `state`, `detail`; any non-Unknown
  state must refer to an explicit `sourceId`. See `validStage` for the accepted stage/source pairs. Evidence families are
  `plan-review`, `work-record`, `test-record`, `push-receipt`, `update-receipt`.
  Push is not merge, Review does not stand in for human QA; this version cannot
  publish a final independent code-review pass.
- Optional `markdown` is a curated summary, not the original source.
  Reports are at most 4 KiB; status files are at most 16 KiB. The renderer
  suppresses raw HTML, images and clickable links. Approved project routes
  `/api/details/{project}` serve only fresh, matching summaries; old aliases
  apply only when the original task ID matches. JSON omits Markdown.
- Records expire after 48 hours from the publisher's **observation** timestamp;
  clock skew over 30 seconds into the future is rejected. The service compares
  the record's full revision to current local HEAD while reading it. That is a
  freshness guard, not proof of uncommitted bytes or independent sign-off.
  Updating `updatedAt` without rechecking the evidence is not a new observation.

## Checks

```sh
npm run build
node --test ui/markdown.test.js
GOPROXY=off go test ./...
GOPROXY=off go vet ./...
```

## Workflow transition feed

The optional shared Factory projection invokes the local executable's
`-publish-transition` mode. Like the curated writer it defaults to dry-run;
`-apply` replaces only `<project>.transition.json`. The strict
`factory-dashboard/transition/1` schema accepts project ID, full HEAD,
task ID, typed event (start, stage, handoff, closeout), stage only for stage
events, record and observation timestamps, and an optional exact scope pair.
It accepts no gates, raw file paths, source payload or Markdown. Publisher
and transition stream both stay local and use the existing private feed
directory and lock. The existing per-project gate records are not overwritten.

- A valid transition supplies a neutral event, not approval or delivery.
  An invalid, expired, or currently unrelated transition suppresses old
  evidence as applicable; it never falls back to presenting old active gates.
- A curated `factory-dashboard/status/1` record remains visible as a labeled legacy snapshot when
  there is no transition, but it has no scope proof. A status/2 record needs a
  matching current transition before any gates are presented as applicable. To make evidence
  applicable to a transition, a separately curated `factory-dashboard/status/2`
  record must supply both `scopeId` (canonical slice slug) and
  `scopeSnapshot` (the exact scoped checkpoint SHA-256). The task,
  project, full HEAD, slice and snapshot must all match, and both records
  must pass the same freshness bounds. This is exact declared evidence
  association, not an additional live read of uncommitted source or a
  guarantee of reviewer independence.
- Only the typed transition observation changes across same-scope moves.
  Curated evidence bytes, report detail, and their original timestamps
  are unchanged. A different task or slice at the same HEAD shows
  current gates Unknown and disables active details, including legacy aliases.
