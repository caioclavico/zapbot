# Deploy automático do Odisseu A6

O workflow `Deploy automático do Odisseu A6` reage a push na `master`.
Ele lê o hold antes de esperar o workflow `CI/CD` do mesmo SHA. Só com o
hold exatamente `false` espera esses checks, confirma que o SHA ainda é o
HEAD e, no job de cutover, relê o hold antes de construir as imagens Node
e JVM. O `CI/CD` reativado só executa testes: publicação, SSH e deploy
legado ficam com `if` falso. O PR #145 permanece a primeira entrega
prevista, com o hold ainda fechado.

## Hold

`ODISSEU_PRODUCTION_DEPLOY_HOLD` é o controle operacional.

- `true`: a admissão encerra com `hold_active` e não espera os checks.
- vazio, ausente ou ilegível: a admissão bloqueia com `hold_absent` ou
  `hold_unavailable`, também antes dos checks.
- `false`: o workflow espera o `CI/CD` do mesmo SHA, exige que esse SHA
  continue sendo o HEAD da `master` e relê o hold imediatamente antes do
  cutover. A autenticação do Google está só no job `cutover`, que não
  começa quando `proceed` não é `true`.

O valor é lido de novo no job de cutover, depois da fila da janela, e outra
vez na VM, pela GitHub App `odisseu-deploy`. Essa leitura de admissão
precisa ser exatamente `false`. Em seguida o módulo devolve a variável
para `true` e só então chama `execute_window`. O runner oficial recusa a
janela se o hold não estiver `true` (`hold_not_protected`). Durante a
janela o ambiente do protocolo leva `ODISSEU_PRODUCTION_DEPLOY_HOLD=false`
e `release()` grava `false`. No fim, ou em falha, o mesmo módulo chama
`restore()`. `recover_hold` é o caminho oficial de volta para `true` e não
mexe em container, Datomic nem rollback.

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

## Identidade federada

A conta `odisseu-a6-deploy@project-e8cd7809-1145-4be9-b8d.iam.gserviceaccount.com`
não tem chave JSON e não é a conta da VM. O provider
`projects/320125207473/locations/global/workloadIdentityPools/odisseu-github/providers/github-actions`
aceita só `https://token.actions.githubusercontent.com` quando
`repository=caioclavico/zapbot` e `ref=refs/heads/master`.
`roles/iam.workloadIdentityUser` está nessa conta para o principal do
repositório. `roles/compute.osLogin` está só na instância `odisseu-core`
e já inclui `compute.instances.get`. A conta não tem papel no projeto.

O workflow entra com `gcloud compute ssh odisseu-core`, sem tty, sem IAP e
sem chave SSH no repositório. A porta 22 da VM aceita a internet pela regra
`default-allow-ssh`. A chamada remota usa a delegação limitada. O usuário `caioclavico`
alcança o socket do Docker; a conta federada não entra nesse grupo:

```text
sudo -n -u caioclavico /usr/bin/python3 /usr/local/lib/odisseu-a6/current/a6_auto_deploy.py --on-vm
```

`env -i` continua levando o plano da janela (`A6_IMAGE_SHA`, os digests,
`A6_WINDOW_ID`, `A6_STATE_DIR` e `A6_IMAGE_DIR`). O `sudo` da VM usa
`env_reset`, então o mesmo arquivo de sudoers precisa manter exatamente
essas variáveis. A autorização é conferida com `sudo -n -l` nessa linha,
sem executar `--on-vm`. Se o SSH falha, o sudo recusa a linha ou o runner
retorna `docker_unavailable` antes de assumir a janela, o checkout restaura
o hold e confirma `true`. Antes disso a sonda lê o diário e o lock oficiais;
lock preso ou runner ativo responde `window_in_progress` e não grava o hold.
Uma falha com produção já alterada não entra nessa recuperação.

O runner precisa de root só para o helper
`/usr/local/libexec/odisseu-a6/a6-root-backup`. O sudoers publicado pelo
bundle limita `caioclavico` a esses verbos. Na VM, a mesma conta também
tem `NOPASSWD: ALL` fora desse arquivo. A conta federada não deve herdar sudo
amplo. Quando o OS Login criar o usuário POSIX dela, a autorização cabe em
uma linha, sem `NOPASSWD: ALL`:

```sudoers
USUARIO_OSLOGIN ALL=(caioclavico) NOPASSWD: /usr/bin/python3 /usr/local/lib/odisseu-a6/current/a6_auto_deploy.py --on-vm
```

## O que ainda depende do proprietário

1. Manter `ODISSEU_PRODUCTION_DEPLOY_HOLD=true` até a entrega do PR #145.
   O merge desta automação não deve encontrar o hold solto.
2. Não trocar `/usr/local/lib/odisseu-a6/current` enquanto a janela
   `janela-20261129-pr144-final` estiver incompleta. O diário em
   `/home/caioclavico/.odisseu-a6-window` está em `PREPARATION`,
   `deployComplete=false`, bloqueio `maintenance_unreachable`. O arquivo
   de lock existe e não estava preso a um processo. Fechar ou retomar essa
   janela pelo runner oficial antes de instalar outro bundle.
3. Depois disso, ligar OS Login só na instância:
   `gcloud compute instances add-metadata odisseu-core --zone=us-central1-a --metadata enable-oslogin=TRUE`.
   O proprietário já é `roles/owner` do projeto. A conta Gmail não pôde
   entrar na IAM da instância (`permitted customer`). Não criar chave JSON.
4. Gravar o sudoers limitado acima para o usuário POSIX da conta de deploy.
   Não copiar o `NOPASSWD: ALL` que `caioclavico` já tem hoje.
5. A sondagem OIDC não entra neste branch. Um workflow só com
   `workflow_dispatch` fora da `master` faz o GitHub registrar falha de
   partida, sem job e sem autenticação. Depois do OS Login, o disparo
   manual na `master` é que consegue token: o provider recusa qualquer
   outro ref. O teste de SSH da conta federada fica para esse momento e
   continua restrito a `hostname`, `id` e `readlink` da geração.
6. Instalar o bundle do SHA revisado com o provisionador existente. O
   diário guarda `previous`. A volta é recolocar `current` nesse release,
   com a geração nova ainda em `releases/`. A geração no ar agora é a
   revisão `440026b9bcbcafaff1d310f9e07d2de290ff51cf`, em
   `releases/7c2d5ba9fa1d1e0f20d4cb9f9dabe842a98b902952304d4e641350d718423f10`,
   sem `a6_auto_deploy.py`.
