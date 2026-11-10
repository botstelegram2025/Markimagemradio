#!/usr/bin/env bash
set -Eeuo pipefail

# Execute uma única vez como root na VPS.
HOST="${1:-189.91.43.24}"
PORT="${2:-22}"
APP="/opt/markimagemradio-novo"
DEPLOY_USER="markimagem-deploy"
KEY_DIR="/home/$DEPLOY_USER/.ssh"
KEY_FILE="$KEY_DIR/github_actions_ed25519"
EXPECTED_DEPLOY_SCRIPT_BLOB="339fd1e62d6eb5658666ef6b94ec0b1aa4623554"
GIT_DEPLOY_KEY="/root/.ssh/markimagemradio_deploy"

test "$(id -u)" -eq 0 || {
  echo "Execute este instalador como root."
  exit 1
}

test -d "$APP/frontend"
test -d "$APP/.git"
test -s "$APP/frontend/build/index.html"

echo "=== Criando usuário restrito de publicação ==="
if ! id "$DEPLOY_USER" >/dev/null 2>&1; then
  useradd --create-home --shell /bin/bash "$DEPLOY_USER"
fi

# A senha aleatória impede uma conta Linux marcada como bloqueada pelo PAM;
# a senha não é mostrada nem usada pelo workflow. O acesso remoto usa somente chave.
RANDOM_PASSWORD=$(openssl rand -base64 48)
PASSWORD_HASH=$(openssl passwd -6 "$RANDOM_PASSWORD")
usermod --password "$PASSWORD_HASH" "$DEPLOY_USER"
unset RANDOM_PASSWORD PASSWORD_HASH

install -d -o "$DEPLOY_USER" -g "$DEPLOY_USER" -m 700 "$KEY_DIR"
install -d -o "$DEPLOY_USER" -g "$DEPLOY_USER" -m 700 "/home/$DEPLOY_USER/.ssh"

if [ ! -s "$KEY_FILE" ]; then
  ssh-keygen -q -t ed25519 -N "" -C "github-actions-markimagemradio" -f "$KEY_FILE"
fi

touch "$KEY_DIR/authorized_keys"
chmod 600 "$KEY_DIR/authorized_keys"
chown "$DEPLOY_USER:$DEPLOY_USER" "$KEY_DIR/authorized_keys"
chown "$DEPLOY_USER:$DEPLOY_USER" "$KEY_FILE" "$KEY_FILE.pub"
chmod 600 "$KEY_FILE"
chmod 644 "$KEY_FILE.pub"
PUBLIC_KEY=$(cat "$KEY_FILE.pub")
grep -qxF "$PUBLIC_KEY" "$KEY_DIR/authorized_keys" || printf '%s\n' "$PUBLIC_KEY" >> "$KEY_DIR/authorized_keys"

echo "=== Instalando executor fixo e protegido ==="
test -r "$GIT_DEPLOY_KEY"
TMP_SCRIPT=$(mktemp)
trap 'rm -f "$TMP_SCRIPT"' EXIT
GIT_SSH_COMMAND="ssh -i $GIT_DEPLOY_KEY -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=accept-new" \
  git -C "$APP" fetch github-private main
git -C "$APP" show FETCH_HEAD:scripts/deploy-production-audio.sh > "$TMP_SCRIPT"
SCRIPT_BLOB=$(git -C "$APP" hash-object "$TMP_SCRIPT")
test "$SCRIPT_BLOB" = "$EXPECTED_DEPLOY_SCRIPT_BLOB"
install -o root -g root -m 755 "$TMP_SCRIPT" /usr/local/sbin/markimagemradio-deploy

cat > /etc/sudoers.d/markimagemradio-deploy <<'SUDOERS'
markimagem-deploy ALL=(root) NOPASSWD: /usr/local/sbin/markimagemradio-deploy *
SUDOERS
chmod 440 /etc/sudoers.d/markimagemradio-deploy
visudo -cf /etc/sudoers.d/markimagemradio-deploy

echo "=== Conferindo fingerprint do host SSH ==="
HOST_PUB="/etc/ssh/ssh_host_ed25519_key.pub"
test -s "$HOST_PUB"
ssh-keygen -lf "$HOST_PUB"

HOST_KEY=$(awk '{print $1 " " $2}' "$HOST_PUB")
if [ "$PORT" = "22" ]; then
  printf '%s %s\n' "$HOST" "$HOST_KEY" > "/home/$DEPLOY_USER/known_hosts"
else
  printf '[%s]:%s %s\n' "$HOST" "$PORT" "$HOST_KEY" > "/home/$DEPLOY_USER/known_hosts"
fi
chown "$DEPLOY_USER:$DEPLOY_USER" "/home/$DEPLOY_USER/known_hosts"
chmod 600 "/home/$DEPLOY_USER/known_hosts"

echo
echo "======================================================"
echo "CONFIGURAÇÃO INICIAL CONCLUÍDA"
echo "======================================================"
echo "No GitHub, abra Settings > Secrets and variables > Actions"
echo "e crie os seguintes secrets:"
echo
echo "MARKIMAGEM_RADIO_HOST = $HOST"
echo "MARKIMAGEM_RADIO_USER = $DEPLOY_USER"
echo "MARKIMAGEM_RADIO_SSH_PORT = $PORT"
echo
echo "MARKIMAGEM_RADIO_SSH_PRIVATE_KEY:"
cat "$KEY_FILE"
echo
echo "MARKIMAGEM_RADIO_KNOWN_HOSTS:"
cat "/home/$DEPLOY_USER/known_hosts"
echo
echo "Não envie a chave privada para ninguém nem a coloque no repositório."
