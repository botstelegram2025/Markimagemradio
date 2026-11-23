#!/usr/bin/env bash
set -euo pipefail
DEPLOY_USER="${1:-markimagem-deploy}"
command -v visudo >/dev/null
id "$DEPLOY_USER" >/dev/null 2>&1 || { echo "Usuário SSH não encontrado: $DEPLOY_USER" >&2; exit 2; }
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"\ninstall -o root -g root -m 0755 "$SCRIPT_DIR/markimagemradio-frontend-deploy" /usr/local/sbin/markimagemradio-frontend-deploy
printf '%s ALL=(root) NOPASSWD: /usr/local/sbin/markimagemradio-frontend-deploy *\n' "$DEPLOY_USER" > /etc/sudoers.d/markimagemradio-frontend-deploy
chmod 0440 /etc/sudoers.d/markimagemradio-frontend-deploy
visudo -cf /etc/sudoers.d/markimagemradio-frontend-deploy
sudo -u "$DEPLOY_USER" sudo -n -l /usr/local/sbin/markimagemradio-frontend-deploy /tmp/markimagemradio-frontend-preflight 0000000000000000000000000000000000000000
echo "Executor exclusivo do frontend instalado para $DEPLOY_USER."
