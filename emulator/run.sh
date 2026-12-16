#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
E="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$E/tools/run.py" "$@"
