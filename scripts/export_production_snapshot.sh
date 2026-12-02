#!/usr/bin/env bash
# Owner only: stream a read-only export; never alter production files or services.
set -euo pipefail
umask 077
transfer_dir=''
on_error() {
  local rc=$?
  trap - ERR
  printf '导出失败：步骤=%s，退出码=%s。生产数据未执行写入或恢复。\n' "$step" "$rc" >&2
  if [[ -n "$transfer_dir" ]]; then
    printf '诊断目录：%s（失败文件不得导入）。\n' "$transfer_dir" >&2
    if [[ -s "$transfer_dir/export.stderr" ]]; then
      cat "$transfer_dir/export.stderr" >&2
    fi
  fi
  exit "$rc"
}
trap on_error ERR
step='检查执行账户'
if [[ "$(id -un)" != shutong-prod ]]; then
  printf '请由 Owner 在 shutong-prod 账户执行；脚本不会自行提权。\n' >&2
  exit 2
fi
step='定位工具'
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
test -r "$script_dir/refresh_dev_data.py"
step='创建私有交付目录'
transfer_dir=$(mktemp -d /var/tmp/pageboy-transfer.XXXXXXXX)
step='查询正在运行的生产 API 容器'
api_ids=$(docker ps --filter label=com.docker.compose.project=shutong-prod --filter label=com.docker.compose.service=api --format '{{.ID}}' 2> "$transfer_dir/export.stderr")
if [[ -z "$api_ids" || "$(printf '%s\n' "$api_ids" | wc -l)" -ne 1 ]]; then
  printf '需要恰好一个运行中的 shutong-prod API 容器；没有执行导出。\n' >&2
  false
fi
step='生产只读导出'
docker exec -i "$api_ids" python - export \
  < "$script_dir/refresh_dev_data.py" \
  > "$transfer_dir/production.tar.partial" 2> "$transfer_dir/export.stderr"
step='校验交付包'
test -s "$transfer_dir/production.tar.partial"
mv "$transfer_dir/production.tar.partial" "$transfer_dir/production.tar"
sha256sum "$transfer_dir/production.tar" > "$transfer_dir/SHA256SUMS"
step='设置交付副本只读权限'
chgrp shutong-deploy "$transfer_dir" "$transfer_dir/production.tar" "$transfer_dir/SHA256SUMS"
chmod 0750 "$transfer_dir"
chmod 0640 "$transfer_dir/production.tar" "$transfer_dir/SHA256SUMS"
printf '导出成功，交付目录：%s\n' "$transfer_dir"
cat "$transfer_dir/SHA256SUMS"
