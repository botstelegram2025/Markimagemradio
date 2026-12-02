#!/usr/bin/env bash
set -Eeuo pipefail

# Publicação isolada do backend. Executado somente via sudoers pelo usuário restrito.
PAYLOAD_DIR="${1:-}"
DEPLOY_SHA="${2:-}"
APP="/opt/markimagemradio-novo"
BACKEND="$APP/backend"
DEPLOY_USER="markimagem-deploy"
SERVICE="markimagemradio-backend.service"
VENV_PY="$APP/.venv/bin/python"

[[ "$DEPLOY_SHA" =~ ^[0-9a-f]{40}$ ]] || { echo "SHA inválido"; exit 2; }
[[ "$PAYLOAD_DIR" == "/tmp/markimagemradio-backend-deploy-$DEPLOY_SHA" ]] || { echo "Diretório de pacote não autorizado"; exit 2; }
[[ "$(id -u)" -eq 0 ]] || { echo "Executor precisa rodar como root"; exit 2; }
[[ -d "$BACKEND" && -d "$APP/.git" && -x "$VENV_PY" ]] || { echo "Instalação backend não reconhecida"; exit 3; }
[[ -d "$PAYLOAD_DIR" && ! -L "$PAYLOAD_DIR" ]] || { echo "Pacote ausente ou inválido"; exit 3; }
[[ "$(stat -c '%U' "$PAYLOAD_DIR")" == "$DEPLOY_USER" ]] || { echo "Proprietário do pacote inválido"; exit 3; }

FILES=(server.py routes_audio_library.py continuous_audio.py routes_ads.py tts.py routes_radio.py routes_drive.py routes_radio_clock.py radio_clock_policy.py)
for f in "${FILES[@]}"; do
  [[ -f "$PAYLOAD_DIR/$f" && ! -L "$PAYLOAD_DIR/$f" && -s "$PAYLOAD_DIR/$f" ]] || { echo "Arquivo ausente/inválido: $f"; exit 4; }
done

echo "Validando sintaxe dos arquivos do backend..."
"$VENV_PY" -m py_compile "$PAYLOAD_DIR/server.py" "$PAYLOAD_DIR/routes_audio_library.py" "$PAYLOAD_DIR/continuous_audio.py" "$PAYLOAD_DIR/routes_ads.py" "$PAYLOAD_DIR/tts.py" "$PAYLOAD_DIR/routes_radio.py" "$PAYLOAD_DIR/routes_drive.py" "$PAYLOAD_DIR/routes_radio_clock.py" "$PAYLOAD_DIR/radio_clock_policy.py"

STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP="$APP/backups/backend-deploy-$STAMP"
STAGE="$APP/.backend-deploy-stage-$STAMP"
mkdir -m 700 -p "$BACKUP" "$STAGE"
for f in "${FILES[@]}"; do
  [[ -f "$BACKEND/$f" ]] && cp -a "$BACKEND/$f" "$BACKUP/$f" || : > "$BACKUP/$f.ABSENT"
done

INSTALLED=0
rollback() {
  rc=$?
  trap - ERR
  set +e
  if [[ "$INSTALLED" -eq 1 ]]; then
    for f in "${FILES[@]}"; do
      if [[ -f "$BACKUP/$f.ABSENT" ]]; then rm -f "$BACKEND/$f"
      elif [[ -f "$BACKUP/$f" ]]; then cp -a "$BACKUP/$f" "$BACKEND/$f"; fi
    done
    systemctl restart "$SERVICE"
    sleep 3
    systemctl is-active --quiet "$SERVICE"
    curl -fsS --max-time 8 http://127.0.0.1:8101/openapi.json -o /dev/null
  fi
  rm -rf "$STAGE"
  echo "Rollback executado. Backup: $BACKUP"
  exit "$rc"
}
trap rollback ERR

echo "Criando cópia temporária e preservando os arquivos atuais..."
for f in "${FILES[@]}"; do install -m 0644 "$PAYLOAD_DIR/$f" "$STAGE/$f"; done
"$VENV_PY" -m py_compile "$STAGE/server.py" "$STAGE/routes_audio_library.py" "$STAGE/continuous_audio.py" "$STAGE/routes_ads.py" "$STAGE/tts.py" "$STAGE/routes_radio.py" "$STAGE/routes_drive.py" "$STAGE/routes_radio_clock.py" "$STAGE/radio_clock_policy.py"

echo "Instalando os arquivos de backend autorizados..."
INSTALLED=1
for f in "${FILES[@]}"; do install -o root -g root -m 0644 "$STAGE/$f" "$BACKEND/$f"; done

echo "Reiniciando exclusivamente $SERVICE..."
systemctl restart "$SERVICE"
for attempt in $(seq 1 30); do
  if systemctl is-active --quiet "$SERVICE" && curl -fsS --max-time 3 http://127.0.0.1:8101/openapi.json -o "$STAGE/openapi.json"; then
    break
  fi
  sleep 2
done
systemctl is-active --quiet "$SERVICE"
curl -fsS --max-time 8 http://127.0.0.1:8101/openapi.json -o "$STAGE/openapi.json"

echo "Conferindo se as rotas do Banco de gravações e do TTS foram registradas..."
"$VENV_PY" - "$STAGE/openapi.json" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as f:
    spec = json.load(f)
paths = spec.get("paths", {})
required = {
    "/api/admin/audio-library",
    "/api/admin/audio-library/import-existing-ads",
    "/api/admin/tts/auto-tags",
    "/api/admin/music/drive/config",
    "/api/admin/music/drive/tree",
    "/api/admin/music/drive/sync",
    "/api/admin/radio-clock/settings",
    "/api/admin/radio-clock/status",
    "/api/admin/radio-clock/test",
}
missing = sorted(required - set(paths))
if missing:
    raise SystemExit("Rotas ausentes no OpenAPI: " + ", ".join(missing))
print("Rotas do Banco de gravações registradas.")
PY

echo "Verificando resposta do endpoint do Banco de gravações (sem credenciais)..."
STATUS="$(curl -sS --max-time 8 -o "$STAGE/audio-library-response.json" -w '%{http_code}' http://127.0.0.1:8101/api/admin/audio-library)"
case "$STATUS" in
  401|403|422|405) echo "Endpoint respondeu HTTP $STATUS (rota encontrada; autenticação/validação esperada)." ;;
  200) echo "Endpoint respondeu HTTP 200." ;;
  *) echo "Resposta inesperada do endpoint: HTTP $STATUS"; exit 1 ;;
esac

rm -rf "$STAGE" "$PAYLOAD_DIR"
trap - ERR
echo "BACKEND PUBLICADO COM SUCESSO"
echo "Commit: $DEPLOY_SHA"
echo "Backup preservado em: $BACKUP"
echo "Somente o serviço backend da MarkImagem Rádio Web foi reiniciado."
