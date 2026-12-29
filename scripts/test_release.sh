#!/bin/bash
# The tests before a TestFlight build, for scripts/testflight.sh and for Shipyard (release.json's testCommand). They're
# skipped when these exact iOS sources already passed them: scripts/ios_green.py keeps that record on origin.
#   --retest  run them even so
set -euo pipefail
cd "$(dirname "$0")/.."

case "${1:-}" in
	"") RETEST=0 ;;
	--retest) RETEST=1 ;;
	*) echo "Usage: scripts/test_release.sh [--retest]" >&2; exit 2 ;;
esac

# Shipyard builds in a worktree of its own, which starts without .venv. In the main checkout this does nothing.
bash scripts/worktree_setup.sh

if [ "$RETEST" = 0 ]; then
	GREEN=0
	MATCH=$(.venv/bin/python scripts/ios_green.py check --remote "${IOS_GREEN_REMOTE:-origin}") || GREEN=$?
	case $GREEN in
		0) echo "Skipping tests: iOS input hash ${MATCH%% *} already passed on commit ${MATCH#* }."; exit 0 ;;
		1) ;;
		*) echo "Couldn't check whether these sources have passed. --retest runs the tests anyway." >&2; exit 2 ;;
	esac
fi

# test_ios.py borrows the simulators. exec, so a cancelled run's signal reaches it and it gives them back.
exec .venv/bin/python scripts/test_ios.py --no-reports
