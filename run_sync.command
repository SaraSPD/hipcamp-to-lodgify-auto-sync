#!/bin/bash
# Double-click this file in Finder to run a sync and watch it happen.
#
# The Terminal window stays open afterwards so the result is readable. For
# unattended runs use the scheduled launchd job instead (see the README).

cd "$(dirname "$0")" || exit 1

# Prefer the project's virtual environment if one exists.
if [ -x ".venv/bin/python" ]; then
    PYTHON=".venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
    PYTHON="python3"
else
    echo "Python 3 was not found. Install it from https://www.python.org/downloads/"
    echo
    read -r -p "Press Return to close this window."
    exit 1
fi

echo "Running Hipcamp -> Lodgify sync..."
echo

"$PYTHON" run_pipeline.py "$@"
STATUS=$?

echo
if [ $STATUS -eq 0 ]; then
    echo "Finished successfully."
else
    echo "Finished with errors (exit code $STATUS). See logs/sync.log for detail."
fi

echo
read -r -p "Press Return to close this window."
