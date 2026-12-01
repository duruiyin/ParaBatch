#!/usr/bin/env bash
set -euo pipefail
algorithm=$1
checkout=$(cd "$2" && pwd)
output=$3
case "$algorithm" in
  DiskANN) commit=78256bbab4685e1774e78d331e081a153be26823 ;;
  Starling) commit=17dc3e8a011533a62374445f53963e951b72883a ;;
  MARGO) commit=7e24023b950c1a31d993476a40f444dd69617ba7 ;;
  *) printf 'Unknown algorithm: %s\n' "$algorithm" >&2; exit 2 ;;
esac
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
git -C "$checkout" archive --prefix=source/ "$commit" | tar -xf - -C "$stage"
if [[ "$algorithm" != DiskANN ]]; then
  graph=ee8c04d2dbca4306636578f37992ee5c4c8f429f
  tbb=c8504c4ec866eb474d323e9df326778f30f9850d
  [[ $(git -C "$checkout" rev-parse "$commit:graph_partition") == "$graph" ]]
  [[ $(git -C "$checkout/graph_partition" rev-parse "$graph:oneTBB") == "$tbb" ]]
  git -C "$checkout/graph_partition" archive --prefix=source/graph_partition/ "$graph" | tar -xf - -C "$stage"
  git -C "$checkout/graph_partition/oneTBB" archive --prefix=source/graph_partition/oneTBB/ "$tbb" | tar -xf - -C "$stage"
fi
COPYFILE_DISABLE=1 tar -czf "$output" -C "$stage" source
