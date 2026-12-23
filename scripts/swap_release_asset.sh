#!/usr/bin/env bash
# Replace a release asset so that its download URL is never missing for more than a moment.
#
#   scripts/swap_release_asset.sh <release-tag> <file> [asset-name]
#
# `gh release upload --clobber` deletes the old asset before uploading the new one, so for the whole upload the URL
# returns 404 and any Docker build fetching it fails. Instead: upload under a temporary name while the old asset keeps
# serving, then delete the old one and rename the new one into place. Needs gh with GH_TOKEN and the repository's
# checkout (or GH_REPO) for context.
set -euo pipefail

tag=$1
file=$2
name=${3:-$(basename "$file")}
staged="$name.next"

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cp "$file" "$tmp/$staged"
gh release upload "$tag" "$tmp/$staged" --clobber

asset_id() {
  gh api "repos/{owner}/{repo}/releases/tags/$tag" --jq ".assets[] | select(.name == \"$1\") | .id"
}
new=$(asset_id "$staged")
old=$(asset_id "$name")
if [ -z "$new" ]; then
  echo "the staged upload $staged is missing from $tag" >&2
  exit 1
fi
if [ -n "$old" ]; then
  gh api -X DELETE "repos/{owner}/{repo}/releases/assets/$old" >/dev/null
fi
gh api -X PATCH "repos/{owner}/{repo}/releases/assets/$new" -f name="$name" >/dev/null
echo "replaced $name on $tag ($(wc -c <"$file") bytes)"
