#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

cargo build --release --manifest-path piano_audio_rs/Cargo.toml
cp piano_audio_rs/target/release/libpiano_audio_rs.so ./libpiano_audio_rs.so
echo "✅ Motor Rust compilado en: $(pwd)/libpiano_audio_rs.so"
