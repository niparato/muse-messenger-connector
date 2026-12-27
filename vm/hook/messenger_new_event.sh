#!/usr/bin/env bash
set -euo pipefail
source "$HATCH_HOOK_RUNTIME"
# Local queue only. Fetching from the Cloudflare Worker relay is done by
# poller.py under a systemd timer, never from this hook: network calls from
# the hook context raise per-call sharing approvals and stall the wake.
STATE_DIR="$HOME/hooks/state"
STATE="$STATE_DIR/messenger_woken_ids.txt"
CHECK="$HOME/workspace/messenger/app/hook_check.py"
mkdir -p "$STATE_DIR"
exec 9>>"$STATE_DIR/messenger_hook.lock"
if ! flock -n 9; then
  silent "another hook poll is running" '{}'
  exit 0
fi
result="$(python3 "$CHECK" --state "$STATE")"
count="$(python3 -c 'import json,sys; print(len(json.load(sys.stdin)["new_ids"]))' <<< "$result")"
if [ "$count" = 0 ]; then
  silent "no new messages" "$result"
  exit 0
fi
payload="$(python3 -c 'import json,sys; x=json.load(sys.stdin); print(json.dumps({"new_ids":x["new_ids"],"sources":x["sources"],"count":len(x["new_ids"])}))' <<< "$result")"
ids="$(python3 -c 'import json,sys; print(",".join(str(i) for i in json.load(sys.stdin)["new_ids"]))' <<< "$result")"
# Record the rows before waking: the runtime's wake prints its result and exits the script
# at once, so nothing after it runs. Only the rows announced here are recorded, so a row that
# arrived meanwhile still wakes Muse on the next poll.
if [ "${HATCH_HOOK_DRY_RUN:-0}" != "1" ]; then
  python3 "$CHECK" --state "$STATE" --commit-ids "$ids" > /dev/null
fi
log "new messages" "$payload"
wake "new messages" "$payload"
