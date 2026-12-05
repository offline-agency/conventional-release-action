#!/usr/bin/env bash
# Decide whether this run may publish. Writes proceed/result/message to $GITHUB_OUTPUT.
# Publication is allowed only for a push (not a deletion) to the default branch.
set -euo pipefail

emit() {
  {
    echo "proceed=$1"
    echo "result=$2"
    echo "message=$3"
  } >> "${GITHUB_OUTPUT:-/dev/null}"
  echo "$3"
}

script="${GITHUB_ACTION_PATH:?GITHUB_ACTION_PATH is not set}/scripts/release.py"
if [[ ! -f "$script" ]]; then
  echo "::error::The action bundle is missing scripts/release.py at $GITHUB_ACTION_PATH."
  exit 1
fi

if [[ "${EVENT_NAME:-}" != "push" ]]; then
  emit false skipped "Skipped: publication runs only on push events, not ${EVENT_NAME:-unknown}."
  exit 0
fi
if [[ -z "${DEFAULT_BRANCH:-}" || "${GIT_REF:-}" != "refs/heads/$DEFAULT_BRANCH" ]]; then
  emit false skipped "Skipped: ${GIT_REF:-unknown ref} is not the default branch."
  exit 0
fi
if [[ "${EVENT_DELETED:-false}" == "true" ]]; then
  emit false skipped "Skipped: the push deleted the branch."
  exit 0
fi

if [[ "${RUNNER_OS_NAME:-}" == "Windows" ]]; then
  echo "::error::Run the release job on a Linux or macOS runner, for example runs-on: ubuntu-latest."
  exit 1
fi
for tool in git python3; do
  if ! command -v "$tool" > /dev/null; then
    echo "::error::The runner needs $tool on PATH."
    exit 1
  fi
done
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))'; then
  echo "::error::The runner needs Python 3.9 or newer."
  exit 1
fi

emit true pending "Publishing from ${GITHUB_SHA:-the tested commit}."
