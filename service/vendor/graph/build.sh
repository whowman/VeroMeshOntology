#!/usr/bin/env bash
# Rebuild static/common/vendor/graph.min.js and its licence file from the pinned versions in
# package.json (package-lock.json pins the rest). Run after changing a version; commit both
# outputs, and update THIRD_PARTY_LICENSES.md.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out="$here/../../src/veromesh/static/common/vendor"
cd "$here"
npm ci --no-audit --no-fund
npx esbuild entry.js --bundle --minify --format=iife --target=es2019 --legal-comments=eof --outfile="$out/graph.min.js"
node licenses.js >"$out/graph.LICENSES.txt"
echo "built $out/graph.min.js ($(wc -c <"$out/graph.min.js") bytes)"
