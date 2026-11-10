# Publicação da MarkImagem Rádio Web pelo GitHub

## Fluxo normal

1. Abrir um Pull Request para `main`.
2. Aguardar o workflow **MarkImagem Rádio - CI e publicação controlada** concluir os testes, executar o build e empacotar a versão.
3. Revisar e integrar o Pull Request na `main`.
4. Na primeira configuração (ou quando o executor de deploy for atualizado), instalar/atualizar o acesso SSH restrito na VPS uma única vez e cadastrar os cinco secrets.
5. Abrir **Actions → MarkImagem Rádio - CI e publicação controlada → Run workflow**, selecionar `main` e deixar a autorização de produção desmarcada. Essa execução valida a chave SSH, o executor restrito, as permissões e os serviços, sem publicar, reiniciar ou alterar a rádio.
6. Somente depois de o preflight concluir com sucesso, abrir novamente **Run workflow**, selecionar `main` e marcar **Autorizo publicar esta versão na rádio em produção**.
7. O workflow repete os testes, baixa o pacote produzido pelo CI e envia somente os dois arquivos de áudio e o build pré-compilado. A VPS não precisa instalar Node/Yarn nem manter `frontend/node_modules`. O executor faz backup, instala o build e os arquivos aprovados, verifica HTTP e serviços e executa rollback se algo falhar.

A publicação de produção é manual e explícita. Um push ou merge na `main` nunca publica a rádio automaticamente. Com a autorização desmarcada, o workflow apenas verifica a conexão e a instalação.

## Configuração inicial (uma única vez)

O workflow usa estes secrets do repositório:

- `MARKIMAGEM_RADIO_HOST`: IP ou hostname da VPS.
- `MARKIMAGEM_RADIO_USER`: usuário SSH restrito `markimagem-deploy`.
- `MARKIMAGEM_RADIO_SSH_PORT`: porta SSH (normalmente `22`).
- `MARKIMAGEM_RADIO_SSH_PRIVATE_KEY`: chave privada dedicada gerada pelo instalador.
- `MARKIMAGEM_RADIO_KNOWN_HOSTS`: linha da chave de host do servidor para fixar sua identidade SSH.

Configure em **Settings → Secrets and variables → Actions → New repository secret**. Nunca grave chaves privadas no Git, nos logs ou em issues.

### Instalação/atualização do acesso SSH restrito

Depois que as alterações de deploy estiverem integradas, execute como root na VPS:

```bash
cd /opt/markimagemradio-novo || exit 1
export GIT_SSH_COMMAND="ssh -i /root/.ssh/markimagemradio_deploy -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=accept-new"
git fetch github-private main
git show FETCH_HEAD:scripts/bootstrap-github-deploy.sh | bash -s -- 189.91.43.24 22
```

Se já houver sido instalado anteriormente, o script reutiliza a chave `/home/markimagem-deploy/.ssh/github_actions_ed25519`, mantém a mesma identidade SSH e atualiza apenas o executor fixo e a regra sudoers. Os secrets já cadastrados permanecem válidos; confirme que a chave privada exibida continua igual antes de alterar qualquer secret.

O instalador cria/atualiza o usuário restrito `markimagem-deploy`, fixa a chave de host SSH e libera somente o executor de publicação. O executor roda como root por meio de uma regra sudoers limitada ao script fixo `/usr/local/sbin/markimagemradio-deploy`. O usuário SSH não recebe login root.

O deploy só altera:
- `frontend/src/context/RadioContext.jsx`
- `frontend/src/context/audioTransition.js`
- `frontend/build`

O backend e o Liquidsoap não são reiniciados. O build é produzido e validado no GitHub Actions; a VPS não precisa de `node_modules`.

## Política de segurança

- Só o workflow manual disparado na branch `main` com a confirmação habilitada pode publicar.
- O workflow executa os testes novamente antes do deploy.
- O deploy recusa arquivos locais divergentes da base conhecida.
- Nenhum `git pull`, reset ou checkout é executado na instalação de produção.
- As demais modificações e arquivos locais são preservados.
- O build anterior e os arquivos de áudio anteriores são guardados em `backups/`.
