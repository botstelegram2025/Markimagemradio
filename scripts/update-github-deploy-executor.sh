#!/usr/bin/env bash
set -Eeuo pipefail

# Atualiza apenas o executor privilegiado do deploy; preserva chaves e secrets.
APP="/opt/markimagemradio-novo"
GIT_DEPLOY_KEY="/root/.ssh/markimagemradio_deploy"
EXPECTED_DEPLOY_SCRIPT_BLOB="810ff2ae7c22f2dc2dd852e10451ab555ef5b957"
EXPECTED_EXECUTOR_VERSION='DEPLOY_EXECUTOR_VERSION="public-radio-backend-20261112c"'
TARGET="/usr/local/sbin/markimagemradio-deploy"

test "$(id -u)" -eq 0 || {
  echo "Execute este atualizador como root."
  exit 1
}
test -d "$APP/.git"
test -s "$GIT_DEPLOY_KEY"

echo "=== Buscando o executor aprovado no repositório privado ==="
GIT_SSH_COMMAND="ssh -i $GIT_DEPLOY_KEY -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=accept-new" \
  git -C "$APP" fetch github-private main

TMP_SCRIPT=$(mktemp)
trap 'rm -f "$TMP_SCRIPT"' EXIT
git -C "$APP" show FETCH_HEAD:scripts/deploy-production-audio.sh > "$TMP_SCRIPT"

ACTUAL_BLOB=$(git -C "$APP" hash-object "$TMP_SCRIPT")
test "$ACTUAL_BLOB" = "$EXPECTED_DEPLOY_SCRIPT_BLOB" || {
  echo "ABORTADO: o executor baixado não corresponde ao hash aprovado."
  exit 2
}
grep -Fqx "$EXPECTED_EXECUTOR_VERSION" "$TMP_SCRIPT" || {
  echo "ABORTADO: versão inesperada do executor."
  exit 3
}

echo "=== Instalando executor validado ==="
install -o root -g root -m 0755 "$TMP_SCRIPT" "$TARGET"
visudo -cf /etc/sudoers.d/markimagemradio-deploy

grep -Fq "$EXPECTED_EXECUTOR_VERSION" "$TARGET"
test -x "$TARGET"
echo "Executor atualizado. Nenhuma chave SSH, senha ou serviço foi alterado."
