# Publicação da MarkImagem Rádio Web pelo GitHub

## Fluxo normal

1. Abrir um Pull Request para `main`.
2. Aguardar o workflow **MarkImagem Rádio - CI e publicação controlada** concluir todos os testes.
3. Revisar e integrar o Pull Request na `main`.
4. Para colocar a versão no ar, abrir **Actions → MarkImagem Rádio - CI e publicação controlada → Run workflow**, selecionar `main` e marcar `Autorizo publicar esta versão na rádio em produção`.
5. O workflow repete os testes e só então publica. O deploy envia apenas os dois arquivos da transição, compila usando a cópia de trabalho atual da VPS, preserva as demais alterações locais, faz backup e verifica HTTP/serviços. Se algo falhar, restaura o build anterior.

A publicação de produção é manual e explícita. Um push ou merge na `main` nunca publica a rádio automaticamente.

## Configuração inicial (uma única vez)

O workflow usa estes secrets do repositório:

- `MARKIMAGEM_RADIO_HOST`: IP ou hostname da VPS.
- `MARKIMAGEM_RADIO_USER`: usuário SSH com permissão para atualizar o frontend e reiniciar somente o serviço dele.
- `MARKIMAGEM_RADIO_SSH_PORT`: porta SSH (normalmente `22`).
- `MARKIMAGEM_RADIO_SSH_PRIVATE_KEY`: chave privada dedicada ao usuário `markimagem-deploy` gerada pelo instalador.
- `MARKIMAGEM_RADIO_KNOWN_HOSTS`: linha da chave de host do servidor para fixar sua identidade SSH.

Configure em **Settings → Secrets and variables → Actions → New repository secret**. Nunca grave chaves privadas no Git, nos logs ou em issues.

### Instalação única do acesso SSH

Depois que o PR desta automação estiver integrado, execute uma única vez, no terminal da VPS como root:

```bash
cd /opt/markimagemradio-novo || exit 1
export GIT_SSH_COMMAND="ssh -i /root/.ssh/markimagemradio_deploy -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=accept-new"
git fetch github-private main
git show FETCH_HEAD:scripts/bootstrap-github-deploy.sh | bash -s -- 189.91.43.24 22
```

O instalador cria o usuário restrito `markimagem-deploy`, gera uma chave exclusiva, fixa a chave de host SSH e libera somente o executor de publicação. Ele mostra a chave privada apenas no seu terminal para que você a cadastre como secret; não a envie neste chat nem a grave no Git.

O executor roda como root por meio de uma única regra sudoers restrita ao script fixo `/usr/local/sbin/markimagemradio-deploy`. O usuário SSH não recebe shell root. O executor só aceita os hashes dos dois arquivos aprovados e só altera os arquivos de áudio e o build do frontend.

O usuário de publicação não reinicia o backend nem o Liquidsoap.

## Política de segurança

- Só o workflow manual disparado na branch `main` com a confirmação habilitada pode publicar.
- O workflow executa os testes novamente antes do deploy.
- O deploy recusa arquivos locais divergentes da base conhecida.
- Nenhum `git pull`, reset ou checkout é executado na instalação de produção.
- As demais modificações e arquivos locais são preservados.
- O build anterior e os arquivos de áudio anteriores são guardados em `backups/`.
