#!/bin/bash
# Demo run: one complete unattended run against the fixture inbox/calendar.
# No credentials, no real people touched. Run from the repo root.
set -e
cd "$(dirname "$0")/.."
PYTHONPATH=src python3 -m attendant run --run-dir traces/run-demo 2>&1 | tee video/demo-run.log
echo "---"
echo "Trace: traces/run-demo/trace.jsonl"
echo "Briefing: traces/run-demo/briefing.md"
