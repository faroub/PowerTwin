#!/bin/bash
# Bootstraps a running OpenEMS Edge with the local-testing simulation pipeline
# (see doc/LOCAL_TESTING.md) via the Felix Web Console REST API.
#
# Usage:   tools/bootstrap-edge-simulator.sh
# Requires: curl, python3, Edge running on localhost:8080 (admin:admin).
#
# Note: component configurations created this way are held in memory by the
# OSGi Configuration Admin; they do not survive an Edge restart. This script is
# NOT idempotent — it always creates components, so run it only against a FRESH
# Edge (stop/start the Edge first); re-running it on a live Edge that already has
# these components creates duplicates (e.g. two meter0/ess0), which break lookup
# by id. On the minipc setup, run it on the minipc (localhost:8080 there); from
# your laptop use the minipc IP for the console.

set -u

CONSOLE=http://localhost:8080/system/console/configMgr
URLPID=$(python3 -c "import urllib.parse; print(urllib.parse.quote('__Temporary PID replaced by real PID upon save__'))")
FAILS=0

create() {
  local factory=$1
  shift
  local plist="" args=()
  for kv in "$@"; do
    local k=${kv%%=*} v=${kv#*=}
    plist="$plist,$k"
    args+=(--data-urlencode "$k=$v")
  done
  plist="${plist#,}"
  local code
  code=$(curl -s -u admin:admin -X POST "$CONSOLE/$URLPID" \
    --data-urlencode "apply=true" \
    --data-urlencode "factoryPid=$factory" \
    --data-urlencode "propertylist=$plist" \
    "${args[@]}" -o /dev/null -w "%{http_code}")
  if [ "$code" = "302" ]; then
    echo "  OK   $factory"
  else
    echo "  FAIL $factory (HTTP $code)"
    FAILS=$((FAILS + 1))
  fi
  # Give the component time to activate before the next one binds to it.
  sleep 2
}

echo "Creating simulator components on Edge (localhost:8080):"
create Scheduler.AllAlphabetically id=scheduler0 enabled=true
create Controller.Api.Websocket id=ctrlApiWebsocket0 enabled=true port=8085
create Simulator.Datasource.CSV.Predefined id=datasource0 enabled=true source=H0_HOUSEHOLD_SUMMER_WEEKDAY_STANDARD_LOAD_PROFILE
create Simulator.GridMeter.Acting id=meter0 enabled=true datasource.id=datasource0
create Simulator.EssSymmetric.Reacting id=ess0 enabled=true capacity=10000 maxApparentPower=10000
create Controller.Ess.FixActivePower id=ctrlFixActivePower0 enabled=true ess.id=ess0 mode=MANUAL_ON power=-2500
create Controller.Symmetric.FixReactivePower id=ctrlFixReactivePower0 enabled=true ess.id=ess0 mode=MANUAL_ON power=1000

if [ "$FAILS" -gt 0 ]; then
  echo "$FAILS component(s) failed. Check the Felix console at http://localhost:8080/system/console/components"
  exit 1
fi
echo "Done. Verify at http://localhost:8080/system/console/components.json (all components should be ACTIVE)."
