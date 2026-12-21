#!/bin/bash
set -euo pipefail
umask 022
export LC_ALL=C TZ=UTC SOURCE_DATE_EPOCH=1787899519 PATH=/usr/bin:/bin
recipe=$(realpath "$(dirname "$0")")
src=$(realpath "$1")
hdr=$(realpath "$2")
mkdir "$3"; cd "$3"
echo "e5e2c589d9de668303f63b8616fec2ad4b3880e2f02aa5e51c95bc6698a64d3e  $src" | sha256sum -c -
echo "b2d8c9534c882635737371984a4beec5275c8431d9022c7b6ecbe6d0a4af73b2  $hdr" | sha256sum -c -
python3 -IBS - "$src" "$recipe/release.json" <<'PY'
import sys,tarfile,json
d=json.load(open(sys.argv[2]))
assert d['tag_name']=='b10666' and d['target_commitish']==tarfile.open(sys.argv[1]).pax_headers['comment']=='4e97ac86ebe2c4cb8212d98d2641ad6768810896'
print('b10666',d['target_commitish'])
PY
mkdir src home
export HOME="$PWD/home"
tar xf "$src" --strip-components=1 -C src
dpkg-deb -x "$hdr" headers
test ! -e src/tools/ui/dist && test ! -e build || exit 2
echo 'fresh tree, no dist'
export CPLUS_INCLUDE_PATH="$PWD/headers/usr/include/x86_64-linux-gnu"
export C_INCLUDE_PATH="$CPLUS_INCLUDE_PATH"
flags="-ffile-prefix-map=$PWD=/build/castlearq -fdebug-prefix-map=$PWD=/build/castlearq"
args=()
while read -r option; do args+=("-D$option"); done < "$recipe/options.txt"
cmake -S src -B build -G 'Unix Makefiles' "${args[@]}" -DCMAKE_EXPORT_COMPILE_COMMANDS=ON -DCMAKE_C_FLAGS="$flags" -DCMAKE_CXX_FLAGS="$flags" -DOPENSSL_INCLUDE_DIR="$PWD/headers/usr/include" -DOPENSSL_SSL_LIBRARY=/usr/lib/x86_64-linux-gnu/libssl.so.3 -DOPENSSL_CRYPTO_LIBRARY=/usr/lib/x86_64-linux-gnu/libcrypto.so.3 -DFETCHCONTENT_FULLY_DISCONNECTED=ON -DGGML_CCACHE=OFF
grep -q '^OPENSSL_VERSION_SUPPORTED:INTERNAL=1' build/CMakeCache.txt
if grep -Eq -- '-m(arch|cpu|tune)=native' build/compile_commands.json; then exit 3; fi
cmake --build build --config Release --parallel 17
test ! -e src/tools/ui/dist && test ! -e build/tools/ui/dist || exit 4
echo COMPLETE
