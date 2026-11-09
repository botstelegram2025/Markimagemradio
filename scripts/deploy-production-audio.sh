#!/usr/bin/env bash
set -Eeuo pipefail

PAYLOAD_DIR="${1:?Diretório do pacote não informado}"
DEPLOY_SHA="${2:?SHA do commit não informado}"
APP="/opt/markimagemradio-novo"
FRONTEND="$APP/frontend"
RADIO_FILE="frontend/src/context/RadioContext.jsx"
HELPER_FILE="frontend/src/context/audioTransition.js"
EXPECTED_INITIAL_RADIO="af4cd1d43719d63d41870260f8c3691d8c5c8f40"
EXPECTED_DEPLOY_USER="markimagem-deploy"
STATE_DIR="$APP/.github-deploy-state"
RADIO_BASELINE="$STATE_DIR/RadioContext.blob"
HELPER_BASELINE="$STATE_DIR/audioTransition.blob"

case "$PAYLOAD_DIR" in
  /tmp/markimagemradio-deploy-"$DEPLOY_SHA") ;;
  *) echo "Diretório de pacote não autorizado."; exit 1 ;;
esac

test ! -L "$PAYLOAD_DIR"
test "$(stat -c '%U' "$PAYLOAD_DIR")" = "$EXPECTED_DEPLOY_USER"
test -f "$PAYLOAD_DIR/RadioContext.jsx" && test ! -L "$PAYLOAD_DIR/RadioContext.jsx"
test -f "$PAYLOAD_DIR/audioTransition.js" && test ! -L "$PAYLOAD_DIR/audioTransition.js"

[[ "$DEPLOY_SHA" =~ ^[0-9a-f]{40}$ ]] || {
  echo "SHA de publicação inválido."; exit 1;
}

test "$(id -u)" -eq 0 || {
  echo "O usuário de publicação precisa ter permissão para atualizar build e reiniciar o frontend."
  exit 1
}

test -d "$APP/.git"
test -d "$FRONTEND/node_modules"
test -s "$PAYLOAD_DIR/RadioContext.jsx"
test -s "$PAYLOAD_DIR/audioTransition.js"
echo "=== Validando os arquivos da versão aprovada ==="
CURRENT_RADIO_BLOB=$(git -C "$APP" hash-object "$APP/$RADIO_FILE")
NEW_RADIO_BLOB=$(git -C "$APP" hash-object "$PAYLOAD_DIR/RadioContext.jsx")
NEW_HELPER_BLOB=$(git -C "$APP" hash-object "$PAYLOAD_DIR/audioTransition.js")

mkdir -p "$STATE_DIR"
chmod 700 "$STATE_DIR"
RADIO_BASELINE_WAS_PRESENT=0
HELPER_BASELINE_WAS_PRESENT=0
if [ -s "$RADIO_BASELINE" ]; then RADIO_BASELINE_WAS_PRESENT=1; fi
if [ -s "$HELPER_BASELINE" ]; then HELPER_BASELINE_WAS_PRESENT=1; fi

if [ ! -s "$RADIO_BASELINE" ]; then
  if [ "$CURRENT_RADIO_BLOB" != "$EXPECTED_INITIAL_RADIO" ]; then
    echo "ABORTADO: a instalação inicial divergiu da base conhecida."
    exit 1
  fi
  printf '%s\n' "$EXPECTED_INITIAL_RADIO" > "$RADIO_BASELINE"
fi

if [ ! -s "$HELPER_BASELINE" ]; then
  if [ -e "$APP/$HELPER_FILE" ]; then
    echo "ABORTADO: helper local existe, mas ainda não há baseline registrado."
    exit 1
  fi
  printf '%s\n' "ABSENT" > "$HELPER_BASELINE"
fi

BASELINE_RADIO=$(cat "$RADIO_BASELINE")
if [ "$CURRENT_RADIO_BLOB" != "$BASELINE_RADIO" ] &&
   [ "$CURRENT_RADIO_BLOB" != "$NEW_RADIO_BLOB" ]; then
  echo "ABORTADO: RadioContext.jsx foi alterado fora do deploy GitHub."
  echo "A alteração local foi preservada; nenhum arquivo será substituído."
  exit 1
fi

if [ -e "$APP/$HELPER_FILE" ]; then
  CURRENT_HELPER_BLOB=$(git -C "$APP" hash-object "$APP/$HELPER_FILE")
  BASELINE_HELPER=$(cat "$HELPER_BASELINE")
  if [ "$BASELINE_HELPER" != "ABSENT" ] &&
     [ "$CURRENT_HELPER_BLOB" != "$BASELINE_HELPER" ] &&
     [ "$CURRENT_HELPER_BLOB" != "$NEW_HELPER_BLOB" ]; then
    echo "ABORTADO: audioTransition.js foi alterado fora do deploy GitHub."
    exit 1
  fi
  if [ "$BASELINE_HELPER" = "ABSENT" ] &&
     [ "$CURRENT_HELPER_BLOB" != "$NEW_HELPER_BLOB" ]; then
    echo "ABORTADO: helper local diverge do conteúdo aprovado."
    exit 1
  fi
elif [ "$(cat "$HELPER_BASELINE")" != "ABSENT" ]; then
  echo "ABORTADO: o helper foi removido localmente após deploy anterior."
  exit 1
fi

STAMP=$(date +%Y%m%d-%H%M%S)
STAGE="$APP/.github-deploy-stage-$STAMP"
BACKUP="$APP/backups/github-deploy-$STAMP"
mkdir -p "$STAGE/frontend" "$BACKUP" "$BACKUP/state"
if [ "$RADIO_BASELINE_WAS_PRESENT" -eq 1 ]; then
  cp -a "$RADIO_BASELINE" "$BACKUP/state/RadioContext.blob"
fi
if [ "$HELPER_BASELINE_WAS_PRESENT" -eq 1 ]; then
  cp -a "$HELPER_BASELINE" "$BACKUP/state/audioTransition.blob"
fi

RADIO_HAD_HELPER=0
if [ -e "$APP/$HELPER_FILE" ]; then RADIO_HAD_HELPER=1; fi

echo "=== Preparando build sem modificar a instalação ativa ==="

tar \
  --exclude='./node_modules' \
  --exclude='./build' \
  --exclude='./build.*' \
  --exclude='*.bak*' \
  -C "$FRONTEND" -cf - . | tar -C "$STAGE/frontend" -xf -

ln -s "$FRONTEND/node_modules" "$STAGE/frontend/node_modules"

install -m 0644 "$PAYLOAD_DIR/RadioContext.jsx" \
  "$STAGE/frontend/src/context/RadioContext.jsx"
install -m 0644 "$PAYLOAD_DIR/audioTransition.js" \
  "$STAGE/frontend/src/context/audioTransition.js"

(
  cd "$STAGE/frontend"
  CI=false yarn build
)

test -s "$STAGE/frontend/build/index.html"
JS_FILE=$(find "$STAGE/frontend/build/static/js" -maxdepth 1 -type f -name 'main.*.js' | head -n 1)
test -s "$JS_FILE"
grep -q '1500' "$JS_FILE"

echo "Build separado compilado e validado."

echo "=== Criando backup da versão atualmente publicada ==="
cp -a "$FRONTEND/src/context/RadioContext.jsx" "$BACKUP/RadioContext.jsx"
if [ "$RADIO_HAD_HELPER" -eq 1 ]; then
  cp -a "$FRONTEND/src/context/audioTransition.js" "$BACKUP/audioTransition.js"
fi
cp -a "$FRONTEND/build" "$BACKUP/build"

SOURCE_INSTALL_STARTED=0
BUILD_INSTALL_STARTED=0
STATE_INSTALL_STARTED=0

rollback() {
  RC=$?
  trap - ERR
  set +e
  echo "Falha na publicação. Executando rollback..."

  if [ "$BUILD_INSTALL_STARTED" -eq 1 ]; then
    rm -rf "$FRONTEND/build"
    cp -a "$BACKUP/build" "$FRONTEND/build"
  fi

  if [ "$SOURCE_INSTALL_STARTED" -eq 1 ]; then
    cp -a "$BACKUP/RadioContext.jsx" "$FRONTEND/src/context/RadioContext.jsx"
    if [ "$RADIO_HAD_HELPER" -eq 1 ]; then
      cp -a "$BACKUP/audioTransition.js" "$FRONTEND/src/context/audioTransition.js"
    else
      rm -f "$FRONTEND/src/context/audioTransition.js"
    fi
  fi

  if [ "$STATE_INSTALL_STARTED" -eq 1 ]; then
    if [ "$RADIO_BASELINE_WAS_PRESENT" -eq 1 ]; then
      cp -a "$BACKUP/state/RadioContext.blob" "$RADIO_BASELINE"
    else
      rm -f "$RADIO_BASELINE"
    fi
    if [ "$HELPER_BASELINE_WAS_PRESENT" -eq 1 ]; then
      cp -a "$BACKUP/state/audioTransition.blob" "$HELPER_BASELINE"
    else
      rm -f "$HELPER_BASELINE"
    fi
  fi

  systemctl restart markimagemradio-frontend.service
  echo "Rollback executado. Backup: $BACKUP"
  exit "$RC"
}
trap rollback ERR

echo "=== Instalando os dois arquivos de áudio e o build ==="
SOURCE_INSTALL_STARTED=1
install -m 0644 "$PAYLOAD_DIR/RadioContext.jsx" "$FRONTEND/src/context/RadioContext.jsx"
install -m 0644 "$PAYLOAD_DIR/audioTransition.js" "$FRONTEND/src/context/audioTransition.js"

BUILD_INSTALL_STARTED=1
rm -rf "$FRONTEND/build"
mv "$STAGE/frontend/build" "$FRONTEND/build"

echo "=== Reiniciando somente o frontend ==="
systemctl restart markimagemradio-frontend.service

echo "=== Aguardando HTTP e verificando o JavaScript publicado ==="
READY=0
for attempt in $(seq 1 30); do
  if curl -fsS --max-time 3 http://127.0.0.1:3000/ -o "$STAGE/index.html"; then
    READY=1
    break
  fi
  sleep 2
done
test "$READY" -eq 1

JS_PATH=$(grep -oE '/static/js/main\.[A-Za-z0-9._-]+\.js' "$STAGE/index.html" | head -n 1)
test -n "$JS_PATH"
curl -fsS --max-time 15 "http://127.0.0.1:3000$JS_PATH" -o "$STAGE/published.js"
grep -q '1500' "$STAGE/published.js"

systemctl is-active --quiet markimagemradio-frontend.service
systemctl is-active --quiet markimagemradio-backend.service
systemctl is-active --quiet markimagem-radio-liquidsoap.service

STATE_INSTALL_STARTED=1
printf '%s\n' "$(git -C "$APP" hash-object "$FRONTEND/src/context/RadioContext.jsx")" > "$RADIO_BASELINE.tmp"
mv "$RADIO_BASELINE.tmp" "$RADIO_BASELINE"
printf '%s\n' "$(git -C "$APP" hash-object "$FRONTEND/src/context/audioTransition.js")" > "$HELPER_BASELINE.tmp"
mv "$HELPER_BASELINE.tmp" "$HELPER_BASELINE"
chmod 600 "$RADIO_BASELINE" "$HELPER_BASELINE"

trap - ERR
rm -rf "$STAGE" "$PAYLOAD_DIR"

echo "PUBLICAÇÃO CONCLUÍDA."
echo "Commit: $DEPLOY_SHA"
echo "Backup preservado em: $BACKUP"
echo "Frontend, backend e Liquidsoap ativos."
