#!/usr/bin/env bash
# Launcher of the component admin_console.
#   run.sh test [pytest args]   install the dev requirements and run the tests
# The commands on the host are in run.sh of the component process.
set -euo pipefail
dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$dir"
py=python3.12
command -v "$py" >/dev/null 2>&1 || py=python3
if [[ ! -x .venv/bin/python ]]; then
    "$py" -m venv .venv
fi
# The bytecode caches of each Python of the runtime go into .local_assets/.
.venv/bin/python -c 'import pathlib, sys, sysconfig; pathlib.Path(sysconfig.get_paths()["purelib"], "local-assets-pycache.pth").write_text(f"import sys; sys.pycache_prefix = {sys.argv[1]!r}\n")' "$dir/.local_assets/pycache"
if ! cmp -s requirements.txt .venv/requirements.txt 2>/dev/null \
    || ! cmp -s ../voice_client/pyproject.toml .venv/voice_client-pyproject.toml 2>/dev/null; then
    .venv/bin/python -m pip install --quiet --upgrade pip
    .venv/bin/python -m pip install --quiet -r requirements.txt
    cp requirements.txt .venv/requirements.txt
    cp ../voice_client/pyproject.toml .venv/voice_client-pyproject.toml
fi
case "${1:-}" in
    test)
        shift
        .venv/bin/python -m pip install --quiet -r requirements-dev.txt
        # Line coverage of src/ with pytest-cov. The data file and the reports stay in .local_assets/coverage/:
        # html/index.html and coverage.json.
        cov="$dir/.local_assets/coverage"
        mkdir -p "$cov"
        export COVERAGE_FILE="$cov/.coverage"
        exec .venv/bin/python -m pytest tests --cov=src --cov-report=term \
            --cov-report="html:$cov/html" --cov-report="json:$cov/coverage.json" "$@"
        ;;
    *)
        echo "usage: run.sh test [pytest args]" >&2
        exit 2
        ;;
esac
