#!/bin/bash
# Kill-switch demo: start a slow sweep, trigger STOP mid-run, show the halt.
# Run from the repo root. The STOP file is removed afterwards.
set -e
cd "$(dirname "$0")/.."
PYTHONPATH=src python3 -m attendant arm || true
PYTHONPATH=src python3 -m attendant run --sweep --sweep-delay 0.5 \
  --run-dir traces/run-killswitch > video/killswitch-run.log 2>&1 &
AGENT_PID=$!
sleep 4
echo ">>> human triggers the kill switch (python -m attendant kill)"
PYTHONPATH=src python3 -m attendant kill
set +e
wait $AGENT_PID
CODE=$?
set -e
echo ">>> agent exit code: $CODE (130 = stopped by kill switch)"
echo ">>> live status after kill:"
PYTHONPATH=src python3 -m attendant status --run-dir traces/run-killswitch
PYTHONPATH=src python3 -m attendant arm || true
cat video/killswitch-run.log
