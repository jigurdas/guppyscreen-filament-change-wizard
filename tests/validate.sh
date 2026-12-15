#!/bin/sh
set -eu

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
PATCH="$ROOT/ui/patches/0001-filament-change-wizard.patch"
UPSTREAM_DIR="${1:-}"

sh -n "$ROOT/install.sh" "$ROOT/install-klipper.sh" "$ROOT/uninstall-klipper.sh"
git -C "$ROOT" diff --check -- . ':!ui/patches/0001-filament-change-wizard.patch'

if LC_ALL=C grep -n "$(printf '\033')" "$PATCH" >/dev/null 2>&1; then
    echo "ERROR: patch contains ANSI escape codes" >&2
    exit 1
fi

if [ -n "$UPSTREAM_DIR" ]; then
    git -C "$UPSTREAM_DIR" apply --check "$PATCH"
fi

CFG="$ROOT/klipper/filament-change.cfg"
MODULE="$ROOT/klipper/fc_spoolman.py"
python3 -c 'import ast, sys; ast.parse(open(sys.argv[1]).read(), sys.argv[1])' "$MODULE"
grep -q '^\[fc_spoolman\]' "$CFG"
grep -q 'register_command("FC_SPOOL_PROMPT"' "$MODULE"
grep -q 'SAVE_GCODE_STATE NAME=filament_change' "$CFG"
[ "$(grep -c 'RESTORE_GCODE_STATE NAME=filament_change' "$CFG")" -ge 2 ]
grep -q 'TMP_TARGET="\$TARGET_CFG.\$\$"' "$ROOT/install.sh"
grep -q 'mv -f "\$TMP_TARGET" "\$TARGET_CFG"' "$ROOT/install.sh"

grep -q "_FC_SET_COLOR" "$CFG"
# Klipper's config parser cuts a value at any '#' or ';' (even without a space
# before it), so macro bodies must not contain them
if grep -v '^[[:space:]]*\(description:\|[#;]\)' "$CFG" | grep -n '[#;]' >/dev/null; then
    echo "ERROR: '#' or ';' inside a config value" >&2
    grep -v '^[[:space:]]*\(description:\|[#;]\)' "$CFG" | grep -n '[#;]' >&2
    exit 1
fi
python3 "$ROOT/tests/test_fc_spoolman.py" >/dev/null
python3 "$ROOT/tests/check_templates.py" >/dev/null

echo "Validation passed"
