#!/usr/bin/env bash
#
# Show the logs of one job across the deployed AI Connect function and the
# deployed mock server, merged in time order.
#
# The function logs every line with its job id. The provider job id it gets
# back (e.g. dub_6345aa49c997) is what the mock logs, so the function logs are
# searched first and the provider ids found there are searched in the mock logs.
#
# Usage:
#   scripts/job_logs.sh <job_id> [lookback]      # lookback: KQL timespan, default 1d
#   scripts/job_logs.sh --tail-mock              # live mock console logs
#   scripts/job_logs.sh --tail-function          # live function logs
#   scripts/job_logs.sh --function <job_id> [lookback]   # AI Connect logs only
#   scripts/job_logs.sh --history <job_id>       # AI Connect orchestration steps (live, no lag)
#
# Logs reach Log Analytics a few minutes after they are written.
#
set -euo pipefail

FUNC_APP="${FUNC_APP:-byofunc-azure-function-test}"
FUNC_RG="${FUNC_RG:-adil-mouhssine-francecentral}"
# Workspace behind the function's Application Insights resource.
FUNC_WS="${FUNC_WS:-a138ee80-ec85-4370-a319-75dedb9844d8}"
MOCK_APP="${MOCK_APP:-mock-provider-server}"
MOCK_RG="${MOCK_RG:-rg-mock-providers}"
# Workspace of the Container Apps environment (env-mock).
MOCK_WS="${MOCK_WS:-93485c67-876a-4cab-9043-8d0b3f645d00}"

fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

query() {  # query <workspace> <kql> -> TSV rows "time<TAB>source<TAB>message"
  az monitor log-analytics query -w "$1" --analytics-query "$2" -o json 2>/dev/null \
    | python3 -c '
import json, re, sys
ansi = re.compile(r"\x1b\[[0-9;]*m")
for row in json.load(sys.stdin):
    msg = ansi.sub("", row.get("msg") or "").replace("\n", " ")
    print(row["t"], row["src"], msg, sep="\t")
'
}

case "${1:-}" in
  ""|-h|--help)
    sed -n '3,18p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
  --tail-mock)
    exec az containerapp logs show -n "$MOCK_APP" -g "$MOCK_RG" --follow --tail 50 --format text ;;
  --tail-function)
    exec az webapp log tail -n "$FUNC_APP" -g "$FUNC_RG" ;;
  --history)
    [[ "${2:-}" =~ ^[A-Za-z0-9_-]+$ ]] || fail "Usage: $0 --history <job_id>"
    key="$(az functionapp keys list -n "$FUNC_APP" -g "$FUNC_RG" \
      --query systemKeys.durabletask_extension -o tsv)"
    body="$(curl -sf "https://$FUNC_APP.azurewebsites.net/runtime/webhooks/durabletask/instances/$2?showHistory=true&showHistoryOutput=true&code=$key")" \
      || fail "No orchestration $2 (or the function is unreachable)."
    printf '%s' "$body" | python3 -c '
import json, sys
d = json.load(sys.stdin)
print(d["runtimeStatus"], "created", d["createdTime"], "updated", d["lastUpdatedTime"])
print("custom status:", json.dumps(d.get("customStatus")))
for e in d.get("historyEvents", []):
    kind = e["EventType"]
    parts = ["  " + e.get("Timestamp", "")[:23], kind.ljust(20), e.get("FunctionName", "")]
    if kind in ("TaskFailed", "ExecutionFailed"):
        parts += [e.get("Reason", ""), e.get("Details", "")]
    print("  ".join(parts))
out = d.get("output")
if isinstance(out, dict) and (out.get("error") or not out.get("success", True)):
    print("error:", out.get("error"))
'
    exit 0 ;;
esac

FUNCTION_ONLY=false
if [ "$1" = "--function" ]; then FUNCTION_ONLY=true; shift; fi
JOB_ID="${1:-}"
SINCE="${2:-1d}"
[[ "$JOB_ID" =~ ^[A-Za-z0-9_-]+$ ]] || fail "Invalid job id: $JOB_ID"
[[ "$SINCE" =~ ^[0-9]+[smhd]$ ]] || fail "Invalid lookback: $SINCE (e.g. 30m, 6h, 2d)"
command -v az >/dev/null || fail "Azure CLI (az) is not installed."
az account show >/dev/null 2>&1 || fail "Not logged in. Run: az login"

func_rows="$(query "$FUNC_WS" "
union AppTraces, AppExceptions
| where TimeGenerated > ago($SINCE)
| where AppRoleName =~ '$FUNC_APP'
| extend m = coalesce(Message, OuterMessage, tostring(ProblemId))
| where m has '$JOB_ID'
| project t = TimeGenerated, src = 'function', msg = strcat(iff(Type == 'AppExceptions', 'EXCEPTION ', ''), m)")"

[ -n "$func_rows" ] || fail "No function logs for $JOB_ID in the last $SINCE (ingestion can lag a few minutes)."

# Provider job/run ids as the mock issues them (Camb.AI dub_/tr_/run ids, Lingopal uuids).
provider_ids="$(printf '%s\n' "$func_rows" \
  | grep -oE "(provider_job_id['\": =]+|task_id['\": =]+|run_id['\": =]+)[A-Za-z0-9_-]{6,}" \
  | grep -oE "[A-Za-z0-9_-]{6,}$" | grep -v -x "$JOB_ID" | sort -u || true)"

mock_rows=""
if [ -n "$provider_ids" ] && ! $FUNCTION_ONLY; then
  kql_list="$(printf "'%s'," $provider_ids)"; kql_list="${kql_list%,}"
  mock_rows="$(query "$MOCK_WS" "
ContainerAppConsoleLogs_CL
| where TimeGenerated > ago($SINCE)
| where ContainerAppName_s == '$MOCK_APP'
| where Log_s has_any ($kql_list)
| project t = TimeGenerated, src = 'mock', msg = Log_s")"
fi

echo "job: $JOB_ID   provider ids: ${provider_ids:-none found}" | tr '\n' ' '; echo
printf '%s\n%s\n' "$func_rows" "$mock_rows" | grep -v '^$' | sort | awk -F'\t' '{printf "%s  %-8s  %s\n", substr($1,1,23), $2, $3}'
