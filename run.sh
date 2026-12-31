#!/usr/bin/env bash
# Launcher of the project gustav_voice_code.
#   run.sh test [pytest args]   run the tests of each component; write one coverage report of all runs
set -uo pipefail
dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$dir"
components=(voice_client web admin_console discord_bot livekit_bot process)
case "${1:-}" in
    test)
        shift
        failed=0
        data=()
        for component in "${components[@]}"; do
            # Each run measures the source of each component: the tests of one component run code of the others.
            sources=()
            for other in "${components[@]}"; do
                [[ "$other" == "$component" ]] || sources+=("--cov=$dir/components/$other/src")
            done
            echo "== $component"
            bash "components/$component/run.sh" test "${sources[@]}" "$@" || failed=1
            data+=("components/$component/.local_assets/coverage/.coverage")
        done
        # The union of the runs: each source line counts one time. The reports stay in .local_assets/coverage/:
        # html/index.html and coverage.json.
        cov="$dir/.local_assets/coverage"
        mkdir -p "$cov"
        export COVERAGE_FILE="$cov/.coverage"
        python="components/${components[0]}/.venv/bin/python"
        rm -f "$COVERAGE_FILE"
        echo "== all components"
        "$python" -m coverage combine --keep "${data[@]}" || failed=1
        "$python" -m coverage report || failed=1
        "$python" -m coverage html --quiet -d "$cov/html" || failed=1
        "$python" -m coverage json --quiet -o "$cov/coverage.json" || failed=1
        exit "$failed"
        ;;
    *)
        echo "usage: run.sh test [pytest args]" >&2
        exit 2
        ;;
esac
