# Deploy automático do Odisseu A6

O workflow `Deploy automático do Odisseu A6` reage a push na `master`.
Ele espera o workflow `CI/CD` do mesmo SHA, constrói as imagens Node e JVM
amd64 desse SHA e só então pode abrir a janela. O PR desta automação não
dispara o workflow. O PR #145 permanece a primeira entrega prevista, depois
da revisão, com o hold ainda fechado.

## Hold

`ODISSEU_PRODUCTION_DEPLOY_HOLD` é o controle operacional.

- `false`: a produção está liberada para uma janela.
- `true`, vazio, ausente ou ilegível: o job registra o motivo e termina
  antes de construir imagem, autenticar no Google ou abrir SSH.

O valor é lido de novo no job de cutover, depois da fila da janela, e outra
vez na VM, pela GitHub App `odisseu-deploy`, imediatamente antes de
`execute_window`. Se nessa leitura não for `false`, o runner oficial não
começa.

Para pausar deploys novos, um administrador define a variável como `true`
ou a remove. Isso não cancela o cutover que já está em andamento. A
concorrência `odisseu-a6-production-window` usa `cancel-in-progress: false`.
Na VM, `a6-window.lock` recusa a segunda janela com `window_in_progress`.

Antes de uma janela seguinte, o SHA candidato precisa continuar sendo o
HEAD da `master`. Um candidato antigo registra `stale_candidate` e não
entra na VM.

## Janela

O comando remoto usa `env -i` e `gcloud compute ssh` sem tty. Não há token
na linha de comando nem sessão tmux. A VM lê e devolve o hold com a GitHub
App já provisionada, em token de instalação curto, restrito ao repositório
e a `actions_variables: write`.

O processo instalado em `/usr/local/lib/odisseu-a6/current/a6_auto_deploy.py`
chama o runner oficial (`execute_window` / protocolo `POST_V3_UPGRADE`):
manutenção do Node, drain da JVM, backup frio, restore isolado, troca
conjunta e validação. A sessão do WhatsApp, os mounts, as flags e o writer
único do Datomic continuam sob esse runner. Falha retomável chama o mesmo
runner uma segunda vez, com o mesmo `A6_WINDOW_ID`. Rollback de saúde sai
do próprio runner. O resumo do Actions guarda SHA, digests, janela, gates,
motivo e o estado final do live. O hold volta a `true` ao fim.

## Retomada

Se o processo morrer com o hold solto e sem concluir a troca:

```bash
A6_HOLD_STORE=github A6_STATE_DIR=~/.odisseu-a6-window \
  bash /usr/local/lib/odisseu-a6/current/a6-hold-recovery.sh
```

Isso só devolve o hold para `true`. Não mexe em container nem no Datomic.

Para continuar a mesma janela, repetir o id `gha-<run id>` pelo módulo
instalado, com `A6_AUTO_DEPLOY=official` e os mesmos SHA e digests. O
diário oficial observa o que já aconteceu e não repete a operação às cegas.
Não restaurar o volume live à mão.

## O que ainda depende do proprietário

O código não cria identidade no Google e não instala o bundle na VM.

1. Manter `ODISSEU_PRODUCTION_DEPLOY_HOLD=true` até o momento de entregar o
   PR #145. O merge desta automação não deve encontrar o hold solto.
2. Recriar o bundle administrativo a partir do commit revisado e instalá-lo
   com o provisionador existente, para que `a6_auto_deploy.py` exista em
   `/usr/local/lib/odisseu-a6/current`. A instalação não abre a janela.
3. Criar um Workload Identity Pool com provider OIDC
   `https://token.actions.githubusercontent.com`, condicionado a
   `repository=caioclavico/zapbot` e `ref=refs/heads/master`.
4. Criar uma service account exclusiva, diferente de
   `320125207473-compute@developer.gserviceaccount.com`, sem
   `secretmanager.secretAccessor`. Conceder
   `roles/iam.workloadIdentityUser` nessa conta ao principal do repositório.
   Conceder `roles/compute.osLogin` e `compute.instances.get` somente na
   instância `odisseu-core`. Habilitar OS Login para essa conta no usuário
   que já executa a janela. Não criar chave JSON nem secret de SSH.
5. Publicar os nomes, sem valores secretos, nas variáveis
   `ODISSEU_GCP_WIF_PROVIDER`, `ODISSEU_GCP_DEPLOY_SERVICE_ACCOUNT`,
   `ODISSEU_GCP_PROJECT`, `ODISSEU_GCP_ZONE` e `ODISSEU_GCP_INSTANCE`.
   Projeto, zona e instância precisam ser os já observados de
   `odisseu-core`.

Sem essas variáveis, o job de cutover registra a pendência e não abre SSH.
