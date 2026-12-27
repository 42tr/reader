#!/bin/zsh
set -eu
cd -- "${0:A:h}"
reader=./target/release/jingyue
if [[ ! -x "$reader" ]]; then
  print -u2 '未找到静阅发布版，请先按 README 说明构建。'
  exit 1
fi
data_dir="${READER_DATA-data}"
config="$data_dir/password.argon2"
if [[ -z "${READER_HASH+x}" && ! -e "$config" && ! -L "$config" && ! -e "$data_dir/app.db" && ! -L "$data_dir/app.db" ]]; then
  "$reader" init
fi
print '请保持本窗口打开。结束阅读后按 Control+C 停止服务。'
export JINGYUE_OPEN="${JINGYUE_OPEN-1}"
exec "$reader"
