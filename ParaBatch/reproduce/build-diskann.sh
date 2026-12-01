#!/usr/bin/env bash
set -euo pipefail
archive=$(realpath "$1")
output=$(realpath -m "$2")
patches=$(realpath "$3")
algorithm=${4:-DiskANN}
case "$algorithm" in
  DiskANN)
    flags=(-DDISKANN_RELEASE_UNUSED_TCMALLOC_MEMORY_AT_CHECKPOINTS=OFF)
    entry=apps/search_disk_index ;;
  Starling|MARGO)
    flags=(-DCMAKE_CXX_FLAGS=-DDISKANN_SECTOR_LEN=4096)
    entry=tests/search_disk_index ;;
  *) printf 'Unknown algorithm: %s\n' "$algorithm" >&2; exit 2 ;;
esac
mkdir -p "$output"
for mode in channel die grouped; do
  folder="$output/$mode"
  mkdir -p "$folder"
  tar -xzf "$archive" -C "$folder"
  patch="$patches/$mode.patch"
  if [[ "$mode" == grouped ]]; then patch="$patches/multilevel.patch"; fi
  git -C "$folder/source" apply --check "$patch"
  git -C "$folder/source" apply "$patch"
  build_patches=("$patch")
  if [[ "$algorithm" != DiskANN ]]; then
    graph_patch="$patches/graph-partition.patch"
    git -C "$folder/source" apply --check "$graph_patch"
    git -C "$folder/source" apply "$graph_patch"
    build_patches+=("$graph_patch")
  fi
  sha256sum "$archive" "${build_patches[@]}" > "$folder/source-inputs.sha256"
  cmake -S "$folder/source" -B "$folder/build" -DCMAKE_BUILD_TYPE=Release \
    "${flags[@]}" > "$folder/configure.log" 2>&1
  cmake --build "$folder/build" --target search_disk_index -j "${JOBS:-4}" > "$folder/build.log" 2>&1
  sha256sum "$folder/build/$entry" > "$folder/binary.sha256"
  ldd "$folder/build/$entry" > "$folder/linked-libraries.txt"
done
