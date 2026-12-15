#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
# shellcheck source=infra/prod/common.sh
source infra/prod/common.sh
compose "$@"
