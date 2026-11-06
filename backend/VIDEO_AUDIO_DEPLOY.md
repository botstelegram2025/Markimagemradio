# Extração de áudio de vídeo — implantação

A extração de áudio usa os executáveis do sistema **FFmpeg** e **FFprobe**. Não é necessário adicionar pacote Python.

## Dependência do servidor

Em Ubuntu 22.04/24.04, instalar antes de reiniciar o backend:

```bash
sudo apt-get update
sudo apt-get install -y ffmpeg
ffmpeg -version
ffprobe -version
```

Os dois últimos comandos precisam imprimir as versões instaladas. Se algum deles não existir no PATH do serviço, a API responderá com HTTP 503 e uma mensagem informando que o conversor não está instalado.

## Comportamento

- A interface fica em **Administração → Anúncios → Extrair áudio de vídeo**.
- É obrigatório selecionar o cliente que receberá o anúncio.
- O sistema aceita MP4, MOV, M4V, AVI, MKV, WEBM, MPEG, MPG, 3GP e WMV.
- Limites: 200 MB por arquivo e 10 minutos de duração.
- O primeiro fluxo de áudio é convertido para MP3 estéreo, 44,1 kHz, 192 kbps.
- O vídeo é mantido apenas em diretório temporário e removido ao final da conversão.
- Somente o MP3 é salvo no armazenamento da aplicação (kind=ad_audio) e recebe o business_id selecionado.
- É criado um anúncio com status rascunho; não é publicado automaticamente. O fluxo normal de aprovação, validade e publicação continua obrigatório.
- A exclusão do rascunho reaproveita a rotina existente de limpeza segura de áudio.

## Testes

Os testes unitários simulam FFmpeg/FFprobe e não exigem os executáveis no runner de CI. O teste real de conversão deve ser feito no servidor após instalar o pacote, usando um vídeo de teste com áudio.
