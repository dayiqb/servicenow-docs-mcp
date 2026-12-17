#!/usr/bin/env bash
# Build dist/servicenow-docs-plugin.zip: the Claude Code plugin as one file, for Claude Desktop's
# Plugins → Add → Upload plugin. Attached to each release beside the .mcpb, for computers whose
# Plugins page offers no way to add a marketplace (seen on Windows, 2026-12-17).
#
# The zip holds what installing from the marketplace gives (its source is the repository root,
# as committed), minus the marketplace file and the tests: .claude-plugin/plugin.json sits at
# the top, where the upload looks for it. Built from HEAD, so commit first.
#
# Usage: scripts/build_plugin_zip.sh [output path]
set -euo pipefail
cd "$(dirname "$0")/.."

OUT="${1:-dist/servicenow-docs-plugin.zip}"
mkdir -p "$(dirname "$OUT")"
rm -f "$OUT"

git archive --format=zip -o "$OUT" HEAD -- . \
  ':(exclude).claude-plugin/marketplace.json' \
  ':(exclude)tests'

# Read the listing first: `unzip | grep -q` fails under pipefail when grep stops early.
entries=$(unzip -Z1 "$OUT")
if ! grep -q -x '.claude-plugin/plugin.json' <<<"$entries"; then
  echo "error: .claude-plugin/plugin.json is not at the top of $OUT" >&2
  exit 1
fi
if [ -n "$(git status --porcelain -- . ':(exclude)dist')" ]; then
  echo "warning: uncommitted changes are not in $OUT (it is built from HEAD)" >&2
fi
echo "built $OUT ($(du -h "$OUT" | cut -f1), $(wc -l <<<"$entries" | tr -d ' ') entries)"
