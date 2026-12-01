#!/usr/bin/env bash
# Builds and runs s3repro.cpp against Homebrew's apache-arrow; writes $1/repro.txt and $1/result.txt
# (exit code, and "abort"/"ok"). Never fails itself, so that the job records the result.
set -u
out="$1"; mkdir -p "$out"
prefix="$(brew --prefix)"
{
  echo "apache-arrow: $(brew list --versions apache-arrow)"
  echo "aws-sdk-cpp: $(brew list --versions aws-sdk-cpp)"
  echo "aws-crt-cpp: $(brew list --versions aws-crt-cpp)"
} > "$out/versions.txt"
clang++ -std=c++20 "$(dirname "$0")/s3repro.cpp" -I"$prefix/include" -L"$prefix/lib" -larrow -larrow_s3 \
  -o "$out/s3repro" > "$out/compile.txt" 2>&1 || { echo "compile failed" > "$out/result.txt"; cat "$out/compile.txt"; exit 0; }
"$out/s3repro" > "$out/repro.txt" 2>&1
code=$?
if [ "$code" -eq 0 ]; then verdict=ok; else verdict="abort (exit code $code)"; fi
echo "$verdict" > "$out/result.txt"
cat "$out/versions.txt" "$out/repro.txt"
echo "RESULT: $verdict"
exit 0
