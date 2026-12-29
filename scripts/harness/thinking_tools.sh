#!/usr/bin/env bash
# Put the compilers and interpreters for the language modes into one folder, without root rights.
# Needs curl, tar, uv, apt-get download and dpkg (Ubuntu or Debian), and about 8 GB.
# scripts/harness/thinking_tools.sh [FOLDER]     (default: ~/.local/share/thinking-tools)
set -Eeuo pipefail
umask 077
tools=${1:-${THINKING_TOOLS:-$HOME/.local/share/thinking-tools}}
[[ -e $tools ]] && { echo "already there: $tools" >&2; exit 1; }
work=$(mktemp -d)
trap 'rm -r "$work"' EXIT
cd "$work"
channel=https://conda.anaconda.org/conda-forge
curl -fsSL -o mamba.tar.bz2 "$channel/linux-64/micromamba-2.10.0-1.tar.bz2"
echo "ac4e93e4e20c41525042e7c789efc6a3a615a954dfed52afebe83ddafe4199ad  mamba.tar.bz2" | sha256sum -c -
tar xjf mamba.tar.bz2 bin/micromamba
MAMBA_ROOT_PREFIX="$work/root" ./bin/micromamba create -y -q -p "$tools" --override-channels \
  -c "$channel" swi-prolog=10.0.0 sbcl=2.6.11 lua=5.4 go=1.27.5 ghc=9.10.3 lean4=4.33.0 \
  llvm-tools=20.1.8 clingo=5.8.3
uv pip install -q --target "$tools/z3" z3-solver==4.15.4
# Gforth is not on conda-forge. The packages are only unpacked, not installed.
apt-get download gforth gforth-common gforth-lib libltdl7
for package in ./*.deb; do dpkg -x "$package" "$tools/gforth"; done
image=$(dirname "$(find "$tools/gforth" -name gforth.fi)")
ln -s "$image" "$tools/gforth/usr/image"
ln -s "$(dirname "$(find "$tools/gforth" -name 'kernl64l.fi')")" "$tools/gforth/usr/common"
find "$tools/gforth" -name 'libltdl.so*' -exec cp -P -t "$image" {} +
# The programs run with a read-only folder, so the standard library is compiled once here.
printf 'package main\n\nimport (\n%s\n)\n\nfunc main() {}\n' "$(printf '\t_ "%s"\n' \
  bufio bytes container/heap container/list errors fmt maps math math/big math/bits os regexp \
  slices sort strconv strings time unicode)" >main.go
GOROOT="$tools/go" GOCACHE="$tools/gocache" GOPATH="$work/go" GOTOOLCHAIN=local \
  "$tools/bin/go" run main.go
echo "ready: $tools"
