#!/bin/bash
# Retomada restrita de uma janela POST_V3 já aplicada.
# Não troca /usr/local/lib/odisseu-a6/current e não edita o checkpoint.
# O Python deste diretório precisa ser a revisão revisada; o restante
# vem do bundle já instalado, via PYTHONPATH.
set -euo pipefail

if [[ "${GITHUB_ACTIONS:-}" == "true" || "${GITHUB_EVENT_NAME:-}" == "push" ]]; then
  echo "push_not_authorized" >&2
  exit 2
fi

if [[ "${1:-}" != "--window" || "${A6_POST_V3_RESTRICTED_RESUME:-}" == "" ]]; then
  echo "restricted_resume_not_authorized" >&2
  exit 2
fi

if [[ "${A6_V3_PROTOCOL:-}" != "POST_V3_UPGRADE" || -n "${A6_V3_SINGLE_CUTOVER:-}" ]]; then
  echo "restricted_resume_protocol" >&2
  exit 2
fi

if [[ "${A6_WINDOW_ID:-}" != "${A6_POST_V3_RESTRICTED_RESUME}" ]]; then
  echo "restricted_resume_window_mismatch" >&2
  exit 2
fi

current=/usr/local/lib/odisseu-a6/current
if [[ ! -e "$current" ]]; then
  echo "installed_bundle_missing" >&2
  exit 2
fi

before=$(readlink -f "$current")
script_dir=$(cd "$(dirname "$0")" && pwd)
for module in a6_post_v3_upgrade.py a6_operational_window.py; do
  if [[ ! -f "$script_dir/$module" ]]; then
    echo "restricted_runner_missing" >&2
    exit 2
  fi
done

export PYTHONPATH="$script_dir:$current${PYTHONPATH:+:$PYTHONPATH}"
echo "current=$before"
echo "runner=$script_dir"
echo "window=${A6_POST_V3_RESTRICTED_RESUME}"

python3 "$script_dir/a6_operational_window.py"
status=$?

after=$(readlink -f "$current")
if [[ "$before" != "$after" ]]; then
  echo "current_changed" >&2
  exit 2
fi
echo "current_unchanged=$after"
exit "$status"
