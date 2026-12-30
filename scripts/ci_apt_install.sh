#!/usr/bin/env bash
# Installs Ubuntu packages on a GitHub runner, without waiting for a slow mirror.
#
#   bash scripts/ci_apt_install.sh PACKAGE...
#   bash scripts/ci_apt_install.sh --browser chromium    (what the locked Playwright needs for it)
#
# The runner's first mirror once sent 63 MB at 41 kB/s: 26 minutes for a second's work, and the job hit its limit.
# It never stopped, so apt's own timeout and retries saw nothing wrong. Here each try has a time limit and the next
# one asks the runner's next mirror. What a try downloaded is kept, and later apt calls in the job stay on the
# mirror that worked. Only downloads are ever cut short, never an installation.
set -euo pipefail

mirrors="${ROW_BOT_APT_MIRRORS:-/etc/apt/apt-mirrors.txt}"
read -r -a limits <<< "${ROW_BOT_APT_TRY_SECONDS:-60 120 240}"

if [ "${1:-}" = --browser ]; then
  # Prints the missing packages, two spaces before each, and fails when there are any.
  mapfile -t packages < <(cd frontend && node node_modules/@playwright/test/cli.js install-deps --dry-run "$2" | sed -n 's/^  //p')
else
  packages=("$@")
fi
if [ "${#packages[@]}" -eq 0 ]; then
  echo "No packages to install."
  exit 0
fi

download() {
  # shellcheck disable=SC2016  # "$@" is for the inner shell.
  sudo timeout --kill-after=10 "$1" sh -c \
    'apt-get update && apt-get install -y --no-install-recommends --download-only "$@"' sh "${packages[@]}"
}

use_next_mirror() {
  [ -f "$mirrors" ] || return 0
  local order
  order="$(awk 'NF { url[++n] = $1 }
    END { for (i = 1; i <= n; i++) printf "%s\tpriority:%d\n", url[i % n + 1], i }' "$mirrors")"
  echo "$order" | sudo tee "$mirrors"
}

for try in "${!limits[@]}"; do
  if download "${limits[$try]}"; then
    sudo apt-get install -y --no-install-recommends --no-download "${packages[@]}"
    exit 0
  fi
  echo "::warning::Ubuntu packages: try $((try + 1)) of ${#limits[@]} failed or took over ${limits[$try]} seconds."
  use_next_mirror
  sleep 3
done
echo "::error::Ubuntu packages: no mirror sent them in time."
exit 1
