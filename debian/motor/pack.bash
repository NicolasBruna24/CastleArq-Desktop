#!/bin/bash
set -euo pipefail
umask 022
export LC_ALL=C TZ=UTC
g=$(realpath "$1")
o=$(realpath "$2")
path=$(realpath "$3")
mkdir "$path/llama-b10666-no-ui"
out="$path/llama-b10666-no-ui"
mkdir "$out/llama.cpp" "$out/doc"
cp "$o"/llama-b10666.NOTICES "$out/doc/"
cp "$o"/nativos.tsv "$out/doc/"
cp "$g/src/LICENSE" "$out/llama.cpp/"
cp /usr/share/common-licenses/Apache-2.0 "$out/doc/"
printf '%s\n' 'CastleArq · internal evaluation only · NOT an official upstream binary' 'llama.cpp b10666 4e97ac86ebe2c4cb8212d98d2641ad6768810896 · Ubuntu 26.10 amd64 · Vulkan and CPU · no embedded UI' > "$out/doc/ORIGIN"
while IFS=$'\t' read -r name hash;do
  [[ "$name" != nombre && "$name" != LICENSE ]] || continue
  [[ "$name" != */* && "$name" != .. && -n "$name" ]]
  cp -P "$g/build/bin/$name" "$out/llama.cpp/"
done < "$o/motor.tsv"
test "$(find "$out/llama.cpp" -mindepth 1 |wc -l)" = 42
find "$out" -type d -exec chmod 755 {} +
find "$out" -type f -exec chmod 644 {} +
chmod 755 "$out"/llama.cpp/{llama,llama-cli,llama-server}
cd "$path"
tar --format=gnu --sort=name --owner=0 --group=0 --numeric-owner --mtime=@1787899519 -cf - llama-b10666-no-ui |gzip -n -9 > motor-b10666-no-ui-amd64.tar.gz
