#!/usr/bin/env bash
# Build the capture service from source at the pinned commit, into capture/bin/capture-service.
# The source location, commit and binary name come from capture/upstream.env (git-ignored; see README).
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
[ -f "$here/upstream.env" ] || { echo "capture/upstream.env is missing (see capture/README.md)" >&2; exit 2; }
# shellcheck disable=SC1091
. "$here/upstream.env"
[ -f "$HOME/.cargo/env" ] && . "$HOME/.cargo/env"

if [ ! -d "$here/upstream/.git" ]; then
  git clone --filter=blob:none --no-checkout "$CAPTURE_REPO_URL" "$here/upstream"
fi
git -C "$here/upstream" fetch --quiet origin "$CAPTURE_COMMIT" 2>/dev/null || true
git -C "$here/upstream" checkout --quiet "$CAPTURE_COMMIT"

mkdir -p "$here/logs" "$here/bin"
echo "Building the capture service at ${CAPTURE_COMMIT} (release; the first build takes a while)…"
(cd "$here/upstream" && cargo build --release -p "$CAPTURE_PACKAGE" --features "$CAPTURE_FEATURES") 2>&1 | tee "$here/logs/build.log"
cp "$here/upstream/target/release/$CAPTURE_BIN" "$here/bin/capture-service"
echo "Built capture/bin/capture-service"
