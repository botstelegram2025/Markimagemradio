#!/usr/bin/env bash
set -Eeuo pipefail
APP="/opt/markimagemradio-novo"
KEY="/root/.ssh/markimagemradio_deploy"
test "$(id -u)" -eq 0 || { echo "Execute como root."; exit 1; }
test -d "$APP/.git" || { echo "Repositório não encontrado em $APP"; exit 1; }
test -s "$KEY" || { echo "Chave Git privada não encontrada em $KEY"; exit 1; }
GIT_SSH_COMMAND="ssh -i $KEY -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=accept-new" git -C "$APP" fetch github-private main
TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT
git -C "$APP" show FETCH_HEAD:scripts/deploy-production-backend.sh > "$TMP"
bash -n "$TMP"
install -o root -g root -m 0755 "$TMP" /usr/local/sbin/markimagemradio-backend-deploy
cat > /etc/sudoers.d/markimagemradio-backend-deploy <<'SUDOERS'
markimagem-deploy ALL=(root) NOPASSWD: /usr/local/sbin/markimagemradio-backend-deploy *
SUDOERS
chmod 0440 /etc/sudoers.d/markimagemradio-backend-deploy
visudo -cf /etc/sudoers.d/markimagemradio-backend-deploy
echo "Executor backend instalado. Nenhum serviço foi reiniciado."
