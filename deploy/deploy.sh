#!/usr/bin/env bash
set -Eeuo pipefail

readonly APP_DIR="/opt/chechen-power-notify"
readonly APP_USER="chechen-power"
readonly BRANCH="main"
readonly SERVICE="chechen-power-notify.service"
readonly LOCK_FILE="/run/lock/chechen-power-notify-deploy.lock"
readonly DEPLOY_STATE_KEY="deploy.last-success"

exec 9>"${LOCK_FILE}"
if ! flock -n 9; then
    echo "Another deployment is already running." >&2
    exit 1
fi

run_as_app() {
    runuser -u "${APP_USER}" -- "$@"
}

cd "${APP_DIR}"

requested_revision="${1:-}"
if [[ ! "${requested_revision}" =~ ^[0-9a-f]{40}$ ]]; then
    echo "Deployment aborted: a full Git commit SHA is required." >&2
    exit 1
fi

if [[ -n "$(run_as_app git status --porcelain --untracked-files=no)" ]]; then
    echo "Deployment aborted: the production checkout has tracked changes." >&2
    exit 1
fi

run_as_app git fetch --prune origin "${BRANCH}"

previous_revision="$(run_as_app git rev-parse HEAD)"
target_revision="$(run_as_app git rev-parse "${requested_revision}^{commit}")"
branch_revision="$(run_as_app git rev-parse "origin/${BRANCH}")"

if ! run_as_app git merge-base --is-ancestor "${target_revision}" "${branch_revision}"; then
    echo "Deployment aborted: ${target_revision} is not on origin/${BRANCH}." >&2
    exit 1
fi

if ! run_as_app git merge-base --is-ancestor "${previous_revision}" "${target_revision}"; then
    echo "Deployment aborted: ${target_revision} is not a fast-forward update." >&2
    exit 1
fi

miniapp_mode="$(run_as_app .venv/bin/python -c '
from dotenv import dotenv_values
url = dotenv_values(".env", interpolate=False).get("MINIAPP_URL")
print("enabled" if url and url.strip() else "disabled")
')"
last_deployment="$(run_as_app git config --local --get "${DEPLOY_STATE_KEY}" || true)"
deployment="${target_revision} ${miniapp_mode}"
if [[ "${previous_revision}" == "${target_revision}" && "${last_deployment}" == "${deployment}" ]] &&
   [[ "${miniapp_mode}" == "disabled" || -s miniapp/dist/index.html ]] &&
   systemctl is-active --quiet "${SERVICE}"; then
    echo "Production is already at ${target_revision}."
    exit 0
fi

run_as_app git merge --ff-only "${target_revision}"

last_revision="${last_deployment%% *}"
if [[ -z "${last_revision}" ]] || ! run_as_app git diff --quiet "${last_revision}" "${target_revision}" -- pyproject.toml; then
    run_as_app .venv/bin/pip install --disable-pip-version-check -e .
fi

run_as_app .venv/bin/python -m compileall -q app
if [[ "${miniapp_mode}" == "enabled" ]]; then
    run_as_app npm --prefix miniapp ci --include=dev --no-audit --no-fund
    run_as_app npm --prefix miniapp run build -- --outDir dist.next
fi
run_as_app .venv/bin/alembic upgrade head

if [[ "${miniapp_mode}" == "enabled" ]]; then
    run_as_app rm -rf -- miniapp/dist.previous
    if [[ -d miniapp/dist ]]; then
        run_as_app mv -T -- miniapp/dist miniapp/dist.previous
    fi
    run_as_app mv -T -- miniapp/dist.next miniapp/dist
fi

systemctl restart "${SERVICE}"
sleep 10
systemctl is-active --quiet "${SERVICE}"
run_as_app git config --local "${DEPLOY_STATE_KEY}" "${deployment}"

echo "Deployed ${target_revision}; ${SERVICE} is active."
