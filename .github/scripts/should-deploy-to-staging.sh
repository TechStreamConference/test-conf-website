#!/usr/bin/env bash
#
# Decides whether a branch is deployed to staging. Prints `true` or `false`.
#
# The integration branch with the highest number is deployed. `main` is only deployed if there is no integration
# branch.
#
# Usage: should-deploy-to-staging.sh <branch>
# Reads the names of all integration branches from the standard input, one per line, such as
# `integration/02-front-page-backend`.

set -euo pipefail

branch="$1"
newest_integration_branch="$({ grep -E '^integration/[0-9]+-' || true; } | sort --version-sort | tail -n 1)"

if [[ "$branch" == "${newest_integration_branch:-main}" ]]; then
    echo true
else
    echo false
fi
