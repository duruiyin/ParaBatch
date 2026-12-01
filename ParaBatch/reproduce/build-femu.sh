#!/usr/bin/env bash
set -euo pipefail
upstream=$(realpath "$1")
output=$(realpath -m "$2")
repository=$(cd "$(dirname "$0")/.." && pwd)
base=2aabb37c64229287fb5f6744a8ed856b8e91bce4
patch="$repository/patches/FEMU/working-tree-vs-base.patch"
mkdir "$output"
mkdir "$output/source" "$output/build"
git -C "$upstream" archive "$base" | tar -xf - -C "$output/source"
git -C "$output/source" apply --check "$patch"
git -C "$output/source" apply "$patch"
{
  printf 'FEMU base %s\n' "$base"
  sha256sum "$patch"
  gcc --version
  ninja --version
  python3 --version
  uname -smr
  pkg-config --modversion glib-2.0 slirp pixman-1
} > "$output/build-inputs.txt"
for name in keycodemapdb berkeley-softfloat-3 berkeley-testfloat-3; do
  dependency="$upstream/subprojects/$name"
  git -C "$dependency" rev-parse HEAD >> "$output/build-inputs.txt"
  cp -a "$dependency" "$output/source/subprojects/"
done
cd "$output/build"
"$output/source/configure" --enable-kvm --target-list=x86_64-softmmu --enable-slirp --disable-download --python="${FEMU_PYTHON:-python3}" > "$output/configure.log" 2>&1
ninja -j "${JOBS:-4}" qemu-system-x86_64 > "$output/build.log" 2>&1
sha256sum qemu-system-x86_64 > "$output/binary.sha256"
ldd qemu-system-x86_64 > "$output/linked-libraries.txt"
./qemu-system-x86_64 --version > "$output/version.txt"
