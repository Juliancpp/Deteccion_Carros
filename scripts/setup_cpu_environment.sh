#!/usr/bin/env bash
set -euo pipefail

python_bin="${PYTHON_BIN:-python}"
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
"$python_bin" -c 'import sys; sys.exit(0 if sys.prefix != sys.base_prefix and sys.version_info[:2] == (3,12) else "Activar un venv Python 3.12")'
lock="$root/requirements-fedora-baseline.txt"
if [[ -n "${WHEELHOUSE:-}" ]]; then
    "$python_bin" -m pip install --no-index --find-links="$WHEELHOUSE" --no-deps -r "$lock"
else
    # El inventario contiene todas las dependencias transitivas y un solo proveedor de cv2.
    work=$(mktemp -d)
    trap 'rm -f "$work/torch.txt" "$work/pypi.txt"; rmdir "$work"' EXIT
    grep -E '^(torch|torchvision)==' "$lock" > "$work/torch.txt"
    grep -Ev '^(torch|torchvision)==' "$lock" > "$work/pypi.txt"
    "$python_bin" -m pip install --no-deps --index-url https://download.pytorch.org/whl/cpu -r "$work/torch.txt"
    "$python_bin" -m pip install --no-deps --index-url https://pypi.org/simple -r "$work/pypi.txt"
fi
"$python_bin" "$root/scripts/verify_cpu_environment.py"
