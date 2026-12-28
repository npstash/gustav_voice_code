#!/usr/bin/env bash
# Commands of gustav_voice_code.
#   run.sh test [pytest args]   in a venv: install the dev requirements and run the tests (CI)
#   run.sh qas [pytest args]    on the host, in the container: the tests on the target machine of voice_client,
#                               then the client flow tests of voice_client and the bot flow tests of discord_bot.
#                               The pytest args go to each run.
#   run.sh download             on the host: only the model download, in the container
# The deployment: deploy.sh of the deployment project of the host, with the release image.
set -uo pipefail
dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$dir"

venv() {
    local py=python3.12
    command -v "$py" >/dev/null 2>&1 || py=python3
    [[ -x .venv/bin/python ]] || "$py" -m venv .venv || return 1
    # The bytecode caches of each Python of the runtime go into .local_assets/.
    .venv/bin/python -c 'import pathlib, sys, sysconfig; pathlib.Path(sysconfig.get_paths()["purelib"], "local-assets-pycache.pth").write_text(f"import sys; sys.pycache_prefix = {sys.argv[1]!r}\n")' "$dir/.local_assets/pycache" || return 1
    if ! cmp -s requirements.txt .venv/requirements.txt 2>/dev/null \
        || ! cmp -s ../voice_client/pyproject.toml .venv/voice_client-pyproject.toml 2>/dev/null \
        || ! cmp -s ../admin_console/pyproject.toml .venv/admin_console-pyproject.toml 2>/dev/null; then
        .venv/bin/python -m pip install --quiet --upgrade pip || return 1
        .venv/bin/python -m pip install --quiet -r requirements.txt || return 1
        cp requirements.txt .venv/requirements.txt
        cp ../voice_client/pyproject.toml .venv/voice_client-pyproject.toml
        cp ../admin_console/pyproject.toml .venv/admin_console-pyproject.toml
    fi
}

if [[ "${1:-}" == "test" ]]; then
    shift
    set -e
    venv
    .venv/bin/python -m pip install --quiet -r requirements-dev.txt
    # Line coverage of src/ with pytest-cov. The data file and the reports stay in .local_assets/coverage/:
    # html/index.html and coverage.json.
    cov="$dir/.local_assets/coverage"
    mkdir -p "$cov"
    export COVERAGE_FILE="$cov/.coverage"
    exec .venv/bin/python -m pytest tests --cov=src --cov-report=term \
        --cov-report="html:$cov/html" --cov-report="json:$cov/coverage.json" "$@"
fi
# The host commands run the image of the deploy folder, with its mounts and its user.
deploy_dir="${HOME:?HOME is not set}/containers/gustav_voice_code"
[[ -f "$deploy_dir/compose.yaml" ]] || { echo "run.sh: no deploy folder $deploy_dir: deploy first" >&2; exit 1; }
case "${1:-}" in
    download) exec docker compose --project-directory "$deploy_dir" run --rm voice_code download ;;
    qas)
        shift
        # The rootfs is read-only: the tests write their report into the state folder and their files into /tmp.
        docker compose --project-directory "$deploy_dir" run --rm \
            --workdir /opt/gustav_voice_code/components/voice_client --entrypoint python \
            voice_code -m pytest -m target -p no:cacheprovider --basetemp=/tmp/pytest tests "$@"
        target=$?
        # The flow tests need the audio libraries, and Pycord for the bot: only the image has them.
        flow=0
        for component in voice_client discord_bot; do
            docker compose --project-directory "$deploy_dir" run --rm \
                --workdir "/opt/gustav_voice_code/components/$component" --entrypoint python \
                voice_code -m pytest -m voice -p no:cacheprovider --basetemp=/tmp/pytest tests "$@" || flow=1
        done
        (( target == 0 && flow == 0 )) || exit 1
        exit 0 ;;
    *) echo "usage: run.sh test|qas|download" >&2; exit 2 ;;
esac
