#!/usr/bin/env bash
# Run the capture service locked down for Memory Layer:
#   - loopback only (127.0.0.1:3030), API key required on every request, key kept in ~/.memorylayer/capture.key (0600)
#   - telemetry off, no agent set-up prompts (agents reach memory only through memoryd)
#   - typing and clipboard are not recorded (the service's defaults, stated explicitly here)
#   - incognito/private windows, plus every app, window and site in policy.yaml's ingest.exclude, are never captured
#   - raw screenshots and audio older than CAPTURE_RETENTION_DAYS (default 14) are deleted
# memoryd reads the same key file, so no environment variables are needed for a local set-up.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
# shellcheck disable=SC1091
. "$here/upstream.env"
bin="$here/bin/capture-service"
[ -x "$bin" ] || { echo "Build it first: capture/build.sh" >&2; exit 2; }

ml_home="${MEMORYLAYER_HOME:-$HOME/.memorylayer}"
key_file="$ml_home/capture.key"
data_dir="$ml_home/capture"
mkdir -p "$ml_home" "$data_dir"
if [ ! -s "$key_file" ]; then
  (umask 077; printf 'cap_%s\n' "$(openssl rand -hex 24)" > "$key_file")
fi
chmod 600 "$key_file"

export "$CAPTURE_KEY_ENV=$(tr -d '\n' < "$key_file")"
for v in $CAPTURE_QUIET_ENV; do export "$v=1"; done

# Microphone: the Mac's built-in mic, all the time, plus system audio. Following the system default would pick a
# Bluetooth headset (AirPods), which the service only records during meetings. CAPTURE_MIC="default" restores that;
# CAPTURE_MIC="<name> (input)" picks another device (see `capture/bin/capture-service audio list`).
audio_args=()
mic="${CAPTURE_MIC:-}"
if [ -z "$mic" ]; then
  mic="$("$bin" audio list 2>/dev/null | sed -n 's/^ *\(.*Microphone (input)\)$/\1/p' | grep -E '^(MacBook|iMac|Mac |Mac Studio|Mac mini|Built-in)' | head -1 || true)"
fi
if [ -n "$mic" ] && [ "$mic" != "default" ]; then
  audio_args=(--use-system-default-audio false --audio-device "$mic" --audio-device "System Audio (output)")
  echo "Microphone: $mic (plus system audio)"
fi

# Exclusions come from policy.yaml (one list for capture and ingest). Fail closed: never record without them.
exclude_args=()
while IFS= read -r line; do exclude_args+=("$line"); done < <(cd "$here/.." && MEMORYLAYER_HOME="$ml_home" uv run --quiet memoryd capture-args)
if [ "${#exclude_args[@]}" -eq 0 ]; then
  echo "Could not read the exclusions from policy.yaml (uv run memoryd capture-args); not starting." >&2
  exit 3
fi
echo "Never recorded: $(( ${#exclude_args[@]} / 2 )) rules from policy.yaml (password managers, private windows, webmail, banks)"

exec "$bin" record \
  ${audio_args[@]+"${audio_args[@]}"} \
  --port "${CAPTURE_PORT:-3030}" \
  --data-dir "$data_dir" \
  --api-auth true \
  --disable-telemetry \
  --disable-keyboard-capture true \
  --disable-clipboard-capture true \
  --ignore-incognito-windows true \
  "${exclude_args[@]}" \
  --retention-days "${CAPTURE_RETENTION_DAYS:-14}" \
  "$@"
