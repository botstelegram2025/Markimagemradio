#!/usr/bin/env bash
set -Eeuo pipefail
DEPLOY_EXECUTOR_VERSION="m4a-fullstack-20261129a"
PAYLOAD_DIR="$1"
DEPLOY_SHA="$2"
APP="/opt/markimagemradio-novo"
FRONTEND="$APP/frontend"
RADIO_FILE="frontend/src/context/RadioContext.jsx"
HELPER_FILE="frontend/src/context/audioTransition.js"
ADMIN_FILE="backend/routes_admin.py"
BACKEND_RADIO_FILE="backend/routes_radio.py"
CONTINUOUS_AUDIO_FILE="backend/continuous_audio.py"
MUSIC_FILE="backend/routes_music.py"
AUDIO_CONVERSION_FILE="backend/audio_conversion.py"
EXPECTED_INITIAL_RADIO="af4cd1d43719d63d41870260f8c3691d8c5c8f40"
EXPECTED_INITIAL_ADMIN="cc0b4f554991a52501635d552a9c1cfc0eae3279"
EXPECTED_INITIAL_BACKEND_RADIO="37f52b0b3b83822b07759fae0e05481c6f1a239e"
EXPECTED_DEPLOY_USER="markimagem-deploy"
STATE_DIR="$APP/.github-deploy-state"
RADIO_BASELINE="$STATE_DIR/RadioContext.blob"
HELPER_BASELINE="$STATE_DIR/audioTransition.blob"
ADMIN_BASELINE="$STATE_DIR/routes_admin.blob"
BACKEND_RADIO_BASELINE="$STATE_DIR/routes_radio.blob"
CONTINUOUS_AUDIO_BASELINE="$STATE_DIR/continuous_audio.blob"
MUSIC_BASELINE="$STATE_DIR/routes_music.blob"
AUDIO_CONVERSION_BASELINE="$STATE_DIR/audio_conversion.blob"

test -n "$PAYLOAD_DIR" && test -n "$DEPLOY_SHA"
case "$PAYLOAD_DIR" in
  /tmp/markimagemradio-deploy-"$DEPLOY_SHA") ;;
  *) echo "Diretório de pacote não autorizado."; exit 1 ;;
esac
test ! -L "$PAYLOAD_DIR"
test "$(stat -c '%U' "$PAYLOAD_DIR")" = "$EXPECTED_DEPLOY_USER"
test -f "$PAYLOAD_DIR/RadioContext.jsx" && test ! -L "$PAYLOAD_DIR/RadioContext.jsx"
test -f "$PAYLOAD_DIR/audioTransition.js" && test ! -L "$PAYLOAD_DIR/audioTransition.js"
test -f "$PAYLOAD_DIR/build.tar.gz" && test ! -L "$PAYLOAD_DIR/build.tar.gz"
test -f "$PAYLOAD_DIR/routes_admin.py" && test ! -L "$PAYLOAD_DIR/routes_admin.py"
test -f "$PAYLOAD_DIR/routes_radio.py" && test ! -L "$PAYLOAD_DIR/routes_radio.py"
test -f "$PAYLOAD_DIR/continuous_audio.py" && test ! -L "$PAYLOAD_DIR/continuous_audio.py"
test -f "$PAYLOAD_DIR/routes_music.py" && test ! -L "$PAYLOAD_DIR/routes_music.py"
test -f "$PAYLOAD_DIR/audio_conversion.py" && test ! -L "$PAYLOAD_DIR/audio_conversion.py"
[[ "$DEPLOY_SHA" =~ ^[0-9a-f]{40}$ ]] || { echo "SHA de publicação inválido."; exit 1; }
test "$(id -u)" -eq 0 || { echo "O executor precisa ser executado como root."; exit 1; }
test -d "$APP/.git"
test -d "$FRONTEND"
test -s "$PAYLOAD_DIR/RadioContext.jsx"
test -s "$PAYLOAD_DIR/audioTransition.js"
test -s "$PAYLOAD_DIR/build.tar.gz"
test -s "$PAYLOAD_DIR/routes_admin.py"
test -s "$PAYLOAD_DIR/routes_radio.py"
test -s "$PAYLOAD_DIR/continuous_audio.py"
test -s "$PAYLOAD_DIR/routes_music.py"
test -s "$PAYLOAD_DIR/audio_conversion.py"

echo "=== Validando os arquivos da versão aprovada ==="
CURRENT_RADIO_BLOB=$(git -C "$APP" hash-object "$APP/$RADIO_FILE")
NEW_RADIO_BLOB=$(git -C "$APP" hash-object "$PAYLOAD_DIR/RadioContext.jsx")
NEW_HELPER_BLOB=$(git -C "$APP" hash-object "$PAYLOAD_DIR/audioTransition.js")
CURRENT_ADMIN_BLOB=$(git -C "$APP" hash-object "$APP/$ADMIN_FILE")
NEW_ADMIN_BLOB=$(git -C "$APP" hash-object "$PAYLOAD_DIR/routes_admin.py")
CURRENT_BACKEND_RADIO_BLOB=$(git -C "$APP" hash-object "$APP/$BACKEND_RADIO_FILE")
NEW_BACKEND_RADIO_BLOB=$(git -C "$APP" hash-object "$PAYLOAD_DIR/routes_radio.py")
NEW_CONTINUOUS_AUDIO_BLOB=$(git -C "$APP" hash-object "$PAYLOAD_DIR/continuous_audio.py")
CURRENT_MUSIC_BLOB=$(git -C "$APP" hash-object "$APP/$MUSIC_FILE")
NEW_MUSIC_BLOB=$(git -C "$APP" hash-object "$PAYLOAD_DIR/routes_music.py")
NEW_AUDIO_CONVERSION_BLOB=$(git -C "$APP" hash-object "$PAYLOAD_DIR/audio_conversion.py")
mkdir -p "$STATE_DIR"
chmod 700 "$STATE_DIR"
RADIO_BASELINE_WAS_PRESENT=0
HELPER_BASELINE_WAS_PRESENT=0
ADMIN_BASELINE_WAS_PRESENT=0
BACKEND_RADIO_BASELINE_WAS_PRESENT=0
CONTINUOUS_AUDIO_BASELINE_WAS_PRESENT=0
MUSIC_BASELINE_WAS_PRESENT=0
AUDIO_CONVERSION_BASELINE_WAS_PRESENT=0
if [ -s "$RADIO_BASELINE" ]; then RADIO_BASELINE_WAS_PRESENT=1; fi
if [ -s "$HELPER_BASELINE" ]; then HELPER_BASELINE_WAS_PRESENT=1; fi
if [ -s "$ADMIN_BASELINE" ]; then ADMIN_BASELINE_WAS_PRESENT=1; fi
if [ -s "$BACKEND_RADIO_BASELINE" ]; then BACKEND_RADIO_BASELINE_WAS_PRESENT=1; fi
if [ -s "$CONTINUOUS_AUDIO_BASELINE" ]; then CONTINUOUS_AUDIO_BASELINE_WAS_PRESENT=1; fi
if [ -s "$MUSIC_BASELINE" ]; then MUSIC_BASELINE_WAS_PRESENT=1; fi
if [ -s "$AUDIO_CONVERSION_BASELINE" ]; then AUDIO_CONVERSION_BASELINE_WAS_PRESENT=1; fi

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

if [ ! -s "$ADMIN_BASELINE" ]; then
  if [ "$CURRENT_ADMIN_BLOB" != "$EXPECTED_INITIAL_ADMIN" ]; then
    echo "ABORTADO: routes_admin.py diverge da base conhecida; nenhum arquivo será substituído."
    exit 1
  fi
  printf '%s\n' "$EXPECTED_INITIAL_ADMIN" > "$ADMIN_BASELINE"
fi
if [ ! -s "$BACKEND_RADIO_BASELINE" ]; then
  if [ "$CURRENT_BACKEND_RADIO_BLOB" != "$EXPECTED_INITIAL_BACKEND_RADIO" ]; then
    echo "ABORTADO: routes_radio.py diverge da base conhecida; nenhum arquivo será substituído."
    exit 1
  fi
  printf '%s\n' "$EXPECTED_INITIAL_BACKEND_RADIO" > "$BACKEND_RADIO_BASELINE"
fi

if [ ! -s "$MUSIC_BASELINE" ]; then
  if [ "$CURRENT_MUSIC_BLOB" != "$EXPECTED_INITIAL_MUSIC" ]; then
    echo "ABORTADO: routes_music.py diverge da base conhecida."
    exit 1
  fi
  printf '%s\\n' "$EXPECTED_INITIAL_MUSIC" > "$MUSIC_BASELINE"
fi
if [ ! -s "$AUDIO_CONVERSION_BASELINE" ]; then
  if [ -e "$APP/$AUDIO_CONVERSION_FILE" ]; then
    echo "ABORTADO: audio_conversion.py já existe, mas não há baseline registrado."
    exit 1
  fi
  printf '%s\\n' "ABSENT" > "$AUDIO_CONVERSION_BASELINE"
fi
if [ ! -s "$CONTINUOUS_AUDIO_BASELINE" ]; then
  if [ -e "$APP/$CONTINUOUS_AUDIO_FILE" ]; then
    echo "ABORTADO: continuous_audio.py já existe, mas não há baseline registrado."
    exit 1
  fi
  printf '%s\n' "ABSENT" > "$CONTINUOUS_AUDIO_BASELINE"
fi

BASELINE_RADIO=$(cat "$RADIO_BASELINE")
if [ "$CURRENT_RADIO_BLOB" != "$BASELINE_RADIO" ] && [ "$CURRENT_RADIO_BLOB" != "$NEW_RADIO_BLOB" ]; then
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
  if [ "$BASELINE_HELPER" = "ABSENT" ] && [ "$CURRENT_HELPER_BLOB" != "$NEW_HELPER_BLOB" ]; then
    echo "ABORTADO: helper local diverge do conteúdo aprovado."
    exit 1
  fi
elif [ "$(cat "$HELPER_BASELINE")" != "ABSENT" ]; then
  echo "ABORTADO: o helper foi removido localmente após deploy anterior."
  exit 1
fi

BASELINE_ADMIN=$(cat "$ADMIN_BASELINE")
if [ "$CURRENT_ADMIN_BLOB" != "$BASELINE_ADMIN" ] && [ "$CURRENT_ADMIN_BLOB" != "$NEW_ADMIN_BLOB" ]; then
  echo "ABORTADO: routes_admin.py foi alterado fora do deploy GitHub."
  echo "A alteração local foi preservada; nenhum arquivo será substituído."
  exit 1
fi
BASELINE_BACKEND_RADIO=$(cat "$BACKEND_RADIO_BASELINE")
if [ "$CURRENT_BACKEND_RADIO_BLOB" != "$BASELINE_BACKEND_RADIO" ] && [ "$CURRENT_BACKEND_RADIO_BLOB" != "$NEW_BACKEND_RADIO_BLOB" ]; then
  echo "ABORTADO: routes_radio.py foi alterado fora do deploy GitHub."
  echo "A alteração local foi preservada; nenhum arquivo será substituído."
  exit 1
fi
BASELINE_MUSIC=$(cat "$MUSIC_BASELINE")
if [ "$CURRENT_MUSIC_BLOB" != "$BASELINE_MUSIC" ] && [ "$CURRENT_MUSIC_BLOB" != "$NEW_MUSIC_BLOB" ]; then
  echo "ABORTADO: routes_music.py foi alterado fora do deploy GitHub."
  exit 1
fi
BASELINE_AUDIO_CONVERSION=$(cat "$AUDIO_CONVERSION_BASELINE")
if [ -e "$APP/$AUDIO_CONVERSION_FILE" ]; then
  CURRENT_AUDIO_CONVERSION_BLOB=$(git -C "$APP" hash-object "$APP/$AUDIO_CONVERSION_FILE")
  if [ "$BASELINE_AUDIO_CONVERSION" != "ABSENT" ] && [ "$CURRENT_AUDIO_CONVERSION_BLOB" != "$BASELINE_AUDIO_CONVERSION" ] && [ "$CURRENT_AUDIO_CONVERSION_BLOB" != "$NEW_AUDIO_CONVERSION_BLOB" ]; then
    echo "ABORTADO: audio_conversion.py foi alterado fora do deploy GitHub."
    exit 1
  fi
elif [ "$BASELINE_AUDIO_CONVERSION" != "ABSENT" ]; then
  echo "ABORTADO: audio_conversion.py foi removido localmente."
  exit 1
fi
BASELINE_CONTINUOUS_AUDIO=$(cat "$CONTINUOUS_AUDIO_BASELINE")
if [ -e "$APP/$CONTINUOUS_AUDIO_FILE" ]; then
  CURRENT_CONTINUOUS_AUDIO_BLOB=$(git -C "$APP" hash-object "$APP/$CONTINUOUS_AUDIO_FILE")
  if [ "$BASELINE_CONTINUOUS_AUDIO" != "ABSENT" ] &&
     [ "$CURRENT_CONTINUOUS_AUDIO_BLOB" != "$BASELINE_CONTINUOUS_AUDIO" ] &&
     [ "$CURRENT_CONTINUOUS_AUDIO_BLOB" != "$NEW_CONTINUOUS_AUDIO_BLOB" ]; then
    echo "ABORTADO: continuous_audio.py foi alterado fora do deploy GitHub."
    exit 1
  fi
  if [ "$BASELINE_CONTINUOUS_AUDIO" = "ABSENT" ] && [ "$CURRENT_CONTINUOUS_AUDIO_BLOB" != "$NEW_CONTINUOUS_AUDIO_BLOB" ]; then
    echo "ABORTADO: continuous_audio.py local diverge do conteúdo aprovado."
    exit 1
  fi
elif [ "$BASELINE_CONTINUOUS_AUDIO" != "ABSENT" ]; then
  echo "ABORTADO: continuous_audio.py foi removido localmente após deploy anterior."
  exit 1
fi

echo "=== Validando pacote de build gerado pelo GitHub Actions ==="
if ! tar -tzf "$PAYLOAD_DIR/build.tar.gz" | awk '
  /^\// { bad=1 }
  /(^|\/)\.\.(\/|$)/ { bad=1 }
  $0 !~ /^build(\/|$)/ { bad=1 }
  END { exit bad }
'; then
  echo "ABORTADO: pacote de build contém caminhos inválidos."
  exit 1
fi

STAMP=$(date +%Y%m%d-%H%M%S)
STAGE="$APP/.github-deploy-stage-$STAMP"
BACKUP="$APP/backups/github-deploy-$STAMP"
mkdir -p "$STAGE" "$BACKUP" "$BACKUP/state"
if [ "$RADIO_BASELINE_WAS_PRESENT" -eq 1 ]; then
  cp -a "$RADIO_BASELINE" "$BACKUP/state/RadioContext.blob"
fi
if [ "$HELPER_BASELINE_WAS_PRESENT" -eq 1 ]; then
  cp -a "$HELPER_BASELINE" "$BACKUP/state/audioTransition.blob"
fi
if [ "$ADMIN_BASELINE_WAS_PRESENT" -eq 1 ]; then
  cp -a "$ADMIN_BASELINE" "$BACKUP/state/routes_admin.blob"
fi
if [ "$BACKEND_RADIO_BASELINE_WAS_PRESENT" -eq 1 ]; then
  cp -a "$BACKEND_RADIO_BASELINE" "$BACKUP/state/routes_radio.blob"
fi
if [ "$MUSIC_BASELINE_WAS_PRESENT" -eq 1 ]; then cp -a "$MUSIC_BASELINE" "$BACKUP/state/routes_music.blob"; fi
if [ "$AUDIO_CONVERSION_BASELINE_WAS_PRESENT" -eq 1 ]; then cp -a "$AUDIO_CONVERSION_BASELINE" "$BACKUP/state/audio_conversion.blob"
fi
if [ "$CONTINUOUS_AUDIO_BASELINE_WAS_PRESENT" -eq 1 ]; then
  cp -a "$CONTINUOUS_AUDIO_BASELINE" "$BACKUP/state/continuous_audio.blob"
fi

echo "=== Extraindo build validado em área temporária ==="
tar --no-same-owner --no-same-permissions -xzf "$PAYLOAD_DIR/build.tar.gz" -C "$STAGE"
test -s "$STAGE/build/index.html"
JS_FILE=$(find "$STAGE/build/static/js" -maxdepth 1 -type f -name 'main.*.js' | head -n 1)
test -s "$JS_FILE"
grep -q '1500' "$JS_FILE"
echo "Build do GitHub Actions validado."

echo "=== Validando importação do backend novo antes de tocar na versão ativa ==="
BACKEND_PYTHON="$APP/.venv/bin/python"
test -x "$BACKEND_PYTHON" || {
  echo "ABORTADO: ambiente Python da aplicação não encontrado."
  exit 1
}
mkdir -p "$STAGE/backend"
install -m 0644 "$PAYLOAD_DIR/routes_admin.py" "$STAGE/backend/routes_admin.py"
install -m 0644 "$PAYLOAD_DIR/routes_radio.py" "$STAGE/backend/routes_radio.py"
install -m 0644 "$PAYLOAD_DIR/continuous_audio.py" "$STAGE/backend/continuous_audio.py"
(
  cd /
  env \
    MONGO_URL="mongodb://127.0.0.1:27017/markimagem_preflight_only" \
    DB_NAME="markimagem_preflight_only" \
    JWT_SECRET="preflight-only-not-a-production-secret-20261112" \
    PYTHONPATH="$STAGE/backend:$APP/backend" \
    "$BACKEND_PYTHON" -c \
    'import routes_radio; import routes_admin; import routes_music; import audio_conversion; print("Importação das rotas de rádio, música e conversão aprovada.")'
)
echo "Backend novo aprovado: sintaxe, imports e declarações de rotas carregaram sem erro."

echo "=== Criando backup da versão atualmente publicada ==="
cp -a "$FRONTEND/src/context/RadioContext.jsx" "$BACKUP/RadioContext.jsx"
RADIO_HAD_HELPER=0
if [ -e "$FRONTEND/src/context/audioTransition.js" ]; then
  RADIO_HAD_HELPER=1
  cp -a "$FRONTEND/src/context/audioTransition.js" "$BACKUP/audioTransition.js"
fi
cp -a "$FRONTEND/build" "$BACKUP/build"
cp -a "$APP/$ADMIN_FILE" "$BACKUP/routes_admin.py"
cp -a "$APP/$BACKEND_RADIO_FILE" "$BACKUP/routes_radio.py"
cp -a "$APP/$MUSIC_FILE" "$BACKUP/routes_music.py"
AUDIO_CONVERSION_HAD_FILE=0
if [ -e "$APP/$AUDIO_CONVERSION_FILE" ]; then AUDIO_CONVERSION_HAD_FILE=1; cp -a "$APP/$AUDIO_CONVERSION_FILE" "$BACKUP/audio_conversion.py"; fi

SOURCE_INSTALL_STARTED=0
BACKEND_INSTALL_STARTED=0
MUSIC_INSTALL_STARTED=0
AUDIO_CONVERSION_INSTALL_STARTED=0
CONTINUOUS_AUDIO_INSTALL_STARTED=0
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
  if [ "$BACKEND_INSTALL_STARTED" -eq 1 ]; then
    cp -a "$BACKUP/routes_admin.py" "$APP/$ADMIN_FILE"
    cp -a "$BACKUP/routes_radio.py" "$APP/$BACKEND_RADIO_FILE"
    cp -a "$BACKUP/routes_music.py" "$APP/$MUSIC_FILE"
    if [ "$AUDIO_CONVERSION_HAD_FILE" -eq 1 ]; then cp -a "$BACKUP/audio_conversion.py" "$APP/$AUDIO_CONVERSION_FILE"; else rm -f "$APP/$AUDIO_CONVERSION_FILE"; fi
    if [ "$CONTINUOUS_AUDIO_BASELINE" = "ABSENT" ]; then rm -f "$APP/$CONTINUOUS_AUDIO_FILE"; else cp -a "$BACKUP/continuous_audio.py" "$APP/$CONTINUOUS_AUDIO_FILE"; fi
    systemctl restart markimagemradio-backend.service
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
    if [ "$ADMIN_BASELINE_WAS_PRESENT" -eq 1 ]; then
      cp -a "$BACKUP/state/routes_admin.blob" "$ADMIN_BASELINE"
    else
      rm -f "$ADMIN_BASELINE"
    fi
    if [ "$BACKEND_RADIO_BASELINE_WAS_PRESENT" -eq 1 ]; then
      cp -a "$BACKUP/state/routes_radio.blob" "$BACKEND_RADIO_BASELINE"
    else
      rm -f "$BACKEND_RADIO_BASELINE"
    fi
    if [ "$MUSIC_BASELINE_WAS_PRESENT" -eq 1 ]; then cp -a "$BACKUP/state/routes_music.blob" "$MUSIC_BASELINE"; else rm -f "$MUSIC_BASELINE"; fi
    if [ "$AUDIO_CONVERSION_BASELINE_WAS_PRESENT" -eq 1 ]; then cp -a "$BACKUP/state/audio_conversion.blob" "$AUDIO_CONVERSION_BASELINE"; else rm -f "$AUDIO_CONVERSION_BASELINE"; fi
    if [ "$CONTINUOUS_AUDIO_BASELINE_WAS_PRESENT" -eq 1 ]; then
      cp -a "$BACKUP/state/continuous_audio.blob" "$CONTINUOUS_AUDIO_BASELINE"
    else
      rm -f "$CONTINUOUS_AUDIO_BASELINE"
    fi
  fi
  systemctl restart markimagemradio-frontend.service
  echo "Rollback executado. Backup: $BACKUP"
  exit "$RC"
}
trap rollback ERR

echo "=== Instalando os arquivos de backend, player e build aprovado ==="
BACKEND_INSTALL_STARTED=1
install -m 0644 "$PAYLOAD_DIR/routes_admin.py" "$APP/$ADMIN_FILE"
install -m 0644 "$PAYLOAD_DIR/routes_radio.py" "$APP/$BACKEND_RADIO_FILE"
CONTINUOUS_AUDIO_INSTALL_STARTED=1
install -m 0644 "$PAYLOAD_DIR/continuous_audio.py" "$APP/$CONTINUOUS_AUDIO_FILE"
MUSIC_INSTALL_STARTED=1
install -m 0644 "$PAYLOAD_DIR/routes_music.py" "$APP/$MUSIC_FILE"
AUDIO_CONVERSION_INSTALL_STARTED=1
install -m 0644 "$PAYLOAD_DIR/audio_conversion.py" "$APP/$AUDIO_CONVERSION_FILE"
SOURCE_INSTALL_STARTED=1
install -m 0644 "$PAYLOAD_DIR/RadioContext.jsx" "$FRONTEND/src/context/RadioContext.jsx"
install -m 0644 "$PAYLOAD_DIR/audioTransition.js" "$FRONTEND/src/context/audioTransition.js"
BUILD_INSTALL_STARTED=1
rm -rf "$FRONTEND/build"
mv "$STAGE/build" "$FRONTEND/build"

echo "=== Reiniciando backend e frontend da aplicação ==="
systemctl restart markimagemradio-backend.service
systemctl is-active --quiet markimagemradio-backend.service
echo "=== Aguardando API do backend responder HTTP ==="
BACKEND_READY=0
for attempt in $(seq 1 60); do
  if curl -fsS --max-time 3 http://127.0.0.1:8101/openapi.json -o "$STAGE/backend-openapi.json" 2>/dev/null; then
    BACKEND_READY=1
    break
  fi
  sleep 2
done
test "$BACKEND_READY" -eq 1
echo "Backend respondeu HTTP e está pronto."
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
curl -fsS --max-time 10 http://127.0.0.1:8101/openapi.json -o "$STAGE/openapi.json"
grep -q '"/api/public/radio/{token}/next"' "$STAGE/openapi.json"
grep -q '"/api/public/radio/{token}/media/{file_id}"' "$STAGE/openapi.json"
PUBLIC_STATUS=$(curl -sS --max-time 10 -o "$STAGE/public-info.json" -w '%{http_code}' \
  http://127.0.0.1:8101/api/public/radio/not-a-valid-public-token)
test "$PUBLIC_STATUS" = "404"

STATE_INSTALL_STARTED=1
printf '%s\n' "$(git -C "$APP" hash-object "$FRONTEND/src/context/RadioContext.jsx")" > "$RADIO_BASELINE.tmp"
mv "$RADIO_BASELINE.tmp" "$RADIO_BASELINE"
printf '%s\n' "$(git -C "$APP" hash-object "$FRONTEND/src/context/audioTransition.js")" > "$HELPER_BASELINE.tmp"
mv "$HELPER_BASELINE.tmp" "$HELPER_BASELINE"
printf '%s\n' "$(git -C "$APP" hash-object "$APP/$ADMIN_FILE")" > "$ADMIN_BASELINE.tmp"
mv "$ADMIN_BASELINE.tmp" "$ADMIN_BASELINE"
printf '%s\n' "$(git -C "$APP" hash-object "$APP/$BACKEND_RADIO_FILE")" > "$BACKEND_RADIO_BASELINE.tmp"
mv "$BACKEND_RADIO_BASELINE.tmp" "$BACKEND_RADIO_BASELINE"
printf '%s\n' "$(git -C "$APP" hash-object "$APP/$CONTINUOUS_AUDIO_FILE")" > "$CONTINUOUS_AUDIO_BASELINE.tmp"
mv "$CONTINUOUS_AUDIO_BASELINE.tmp" "$CONTINUOUS_AUDIO_BASELINE"
printf '%s\\n' "$(git -C "$APP" hash-object "$APP/$MUSIC_FILE")" > "$MUSIC_BASELINE.tmp"
mv "$MUSIC_BASELINE.tmp" "$MUSIC_BASELINE"
printf '%s\\n' "$(git -C "$APP" hash-object "$APP/$AUDIO_CONVERSION_FILE")" > "$AUDIO_CONVERSION_BASELINE.tmp"
mv "$AUDIO_CONVERSION_BASELINE.tmp" "$AUDIO_CONVERSION_BASELINE"
chmod 600 "$RADIO_BASELINE" "$HELPER_BASELINE" "$ADMIN_BASELINE" "$BACKEND_RADIO_BASELINE" "$CONTINUOUS_AUDIO_BASELINE" "$MUSIC_BASELINE" "$AUDIO_CONVERSION_BASELINE"
trap - ERR
rm -rf "$STAGE" "$PAYLOAD_DIR"
echo "PUBLICAÇÃO CONCLUÍDA."
echo "Commit: $DEPLOY_SHA"
echo "Backup preservado em: $BACKUP"
echo "Frontend e backend da aplicação ativos. Serviços antigos não foram alterados."
