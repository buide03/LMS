#!/usr/bin/env bash
set -euo pipefail
# Resolve operator-supplied paths before moving to the checkout root.
[[ $# == 4 ]] || { printf '%s\n' 'Cách dùng: accounts.sh student|teacher SHORTNAME DANH_SACH.csv TAI_KHOAN.csv' >&2; exit 1; }
input=$(realpath -e -- "$3")
output=$(realpath -m -- "$(dirname -- "$4")")/$(basename -- "$4")
cd "$(dirname "$0")/../.."
# shellcheck source=infra/prod/common.sh
source infra/prod/common.sh
lock_prod
python3 -m infra.prod.accounts "$1" "$2" "$input" "$output"
