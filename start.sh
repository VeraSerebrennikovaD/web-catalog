#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
# Select the base Python even when a virtual environment is active in the shell.
catalog_python="$(python3 -c 'import sys; print(sys._base_executable)')"
"$catalog_python" install_dependencies.py
exec "$catalog_python" launch.py
