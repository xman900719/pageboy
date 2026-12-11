#!/usr/bin/env bash




set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "需要 root：sudo bash $0" >&2; exit 1; }
DEV_USER="${SUDO_USER:?请经 sudo 由开发用户执行（需要 SUDO_USER 以授予发布推送权限）}"
PROD_USER=shutong-prod
DEPLOY_GROUP=shutong-deploy
HOME_ROOT="${PAGEBOY_HOME:-/media/xc/backup_ext4/pageboy-home}"
ROOT="${SHUTONG_PROD_ROOT:-$HOME_ROOT/production}"
DEV_INFRA="$(cd "$(dirname "$0")" && pwd)"


if [[ "$ROOT" == /media/xc/* ]]; then
  setfacl -m "u:$PROD_USER:--x" /media/xc 2>/dev/null || true
fi
install -d -m 755 "$HOME_ROOT"


id "$PROD_USER" >/dev/null 2>&1 || useradd -m -s /bin/bash "$PROD_USER"
passwd -l "$PROD_USER" >/dev/null
usermod -aG docker "$PROD_USER"
getent group "$DEPLOY_GROUP" >/dev/null || groupadd "$DEPLOY_GROUP"
usermod -aG "$DEPLOY_GROUP" "$DEV_USER"


install -d -o "$PROD_USER" -g "$PROD_USER" -m 750 "$ROOT" "$ROOT/repo" "$ROOT/logs" "$ROOT/bin"
install -d -o "$PROD_USER" -g "$PROD_USER" -m 700 "$ROOT/env" "$ROOT/data" "$ROOT/data/attachments" "$ROOT/data/curriculum_standards"
if [[ ! -f "$ROOT/home.json" ]]; then
  cat > "$ROOT/home.json" <<'EOF'
{
  "format_version": 1,
  "workspace_id": "pageboy-production",
  "environment": "production"
}
EOF
  chown "$PROD_USER:$PROD_USER" "$ROOT/home.json"
  chmod 600 "$ROOT/home.json"
fi


if [[ ! -d "$ROOT/release.git" ]]; then
  (cd / && sudo -u "$PROD_USER" git init --bare --shared=group -b release "$ROOT/release.git" >/dev/null)
fi
chgrp -R "$DEPLOY_GROUP" "$ROOT/release.git"
chmod -R g+rwX "$ROOT/release.git"
find "$ROOT/release.git" -type d -exec chmod g+s {} +

chgrp "$DEPLOY_GROUP" "$ROOT"; chmod 710 "$ROOT"
(cd / && sudo -u "$DEV_USER" git config --global --get-all safe.directory 2>/dev/null | grep -xF "$ROOT/release.git" >/dev/null) \
  || (cd / && sudo -u "$DEV_USER" git config --global --add safe.directory "$ROOT/release.git")
(cd / && sudo -u "$PROD_USER" git config --global --get-all safe.directory 2>/dev/null | grep -xF "$ROOT/release.git" >/dev/null) \
  || (cd / && sudo -u "$PROD_USER" git config --global --add safe.directory "$ROOT/release.git")


if [[ ! -f "$ROOT/env/prod.env" ]]; then
  [[ -f "$DEV_INFRA/.env" ]] || { echo "缺少 $DEV_INFRA/.env" >&2; exit 1; }
  uid="$(id -u "$PROD_USER")"; gid="$(id -g "$PROD_USER")"
  grep -v -E '^(PAGEBOY_HOME|SHUTONG_ENV|RESTIC_PASSWORD_FILE|ATTACHMENTS_DIR|SHUTONG_ATTACHMENTS_DIR|SHUTONG_STANDARDS_DIR|SHUTONG_UID|SHUTONG_GID)=' "$DEV_INFRA/.env" > "$ROOT/env/prod.env"
  {
    echo "PAGEBOY_HOME=$HOME_ROOT"
    echo "SHUTONG_ENV=prod"
    echo "RESTIC_PASSWORD_FILE=$ROOT/env/restic-password"
    echo "ATTACHMENTS_DIR=$ROOT/data/attachments"
    echo "SHUTONG_ATTACHMENTS_DIR=$ROOT/data/attachments"
    echo "SHUTONG_STANDARDS_DIR=$ROOT/data/curriculum_standards"
    echo "SHUTONG_UID=$uid"
    echo "SHUTONG_GID=$gid"
  } >> "$ROOT/env/prod.env"
  [[ -f "$DEV_INFRA/.local/restic-password" ]] && install -o "$PROD_USER" -g "$PROD_USER" -m 600 "$DEV_INFRA/.local/restic-password" "$ROOT/env/restic-password"
  chown "$PROD_USER:$PROD_USER" "$ROOT/env/prod.env"; chmod 600 "$ROOT/env/prod.env"
fi


rsync -a --chown="$PROD_USER:$PROD_USER" "$DEV_INFRA/private-data/attachments/" "$ROOT/data/attachments/"
for b in caddy restic; do
  [[ -x "$DEV_INFRA/.local/$b" ]] && install -o "$PROD_USER" -g "$PROD_USER" -m 755 "$DEV_INFRA/.local/$b" "$ROOT/bin/$b"
done


install -m 644 "$DEV_INFRA/shutong-caddy.service" /etc/systemd/system/shutong-caddy.service
systemctl daemon-reload

echo "完成。注意：组成员变更需要重新登录（或 newgrp $DEPLOY_GROUP）才对 $DEV_USER 生效。"
echo "旧栈未被改动。下一步：docs/operations/prod-separation-runbook.md 第 3 步起。"
