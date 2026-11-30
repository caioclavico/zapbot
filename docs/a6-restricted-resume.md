# Retomada restrita da janela POST_V3

Este modo conclui uma janela `POST_V3_UPGRADE` cujo Node e cuja JVM já estão na imagem do plano. Ele passa pelo runner oficial `execute_window`. Não substitui o deploy normal: sem `A6_POST_V3_RESTRICTED_RESUME`, `a6_post_v3_upgrade.run` segue o fluxo existente, inclusive rollback e troca de container.

A janela `janela-20261129-pr144-final` está aberta. O instalador recusa outro bundle enquanto `deployComplete` não for verdadeiro, então este modo não entra por troca de `/usr/local/lib/odisseu-a6/current`. Também não se edita `a6-window-checkpoint.json` à mão.

## O que o modo faz

1. `execute_window` adquire `a6-window.lock` antes de chamar o runner. O modo não pega um segundo `flock` enquanto esse lock já é do processo (`A6_WINDOW_LOCK_HELD=1`), porque no macOS o segundo `LOCK_EX|LOCK_NB` bloqueia até para o dono.
2. Antes de `hold.release()` e antes de entrar em manutenção, confirma que a janela do diário é a pedida, que Node e JVM estão `healthy`, que os digests são os do plano, que o WhatsApp está `READY` e que o único writer do Datomic é `odisseu-a6-jvm`.
3. Entra em manutenção e repete essa conferência. Saúde, digest, WhatsApp ou writer divergente interrompe antes de `docker stop`, `rename`, `run`, `rm`, `update`, `volume` ou reconciliação de XP.
4. Marca `v3_release_gate` como `not-applicable` (`verified: false`, `v3ReleaseRequired: false`). Não chama backup, restore do volume live nem o gate de XP.
5. Devolve o hold para `true`, reabre JVM e Node e só então chama `_confirm_and_validate`. `deployComplete` fica verdadeiro somente quando `validate_game` passa.
6. Se a execução falha depois de ter colocado um serviço em manutenção, restaura o hold para `true` e tenta reabrir só esses serviços. Falha na reabertura grava `restrictedResumePhases` com a fase lida de cada um (`unreadable` se o status não puder ser lido).

## Como disponibilizar sem trocar `current`

Na VM, como `caioclavico`, a partir do checkout revisado deste PR:

```bash
SIDE=$HOME/.odisseu-a6-restricted-resume
mkdir -p "$SIDE"
chmod 700 "$SIDE"
install -m 600 scripts/a6_post_v3_upgrade.py "$SIDE/a6_post_v3_upgrade.py"
install -m 600 scripts/a6_operational_window.py "$SIDE/a6_operational_window.py"
install -m 700 scripts/a6-restricted-resume.sh "$SIDE/a6-restricted-resume.sh"
readlink -f /usr/local/lib/odisseu-a6/current
```

O `PYTHONPATH` do script coloca `$SIDE` antes de `current`. O processo é `python3 $SIDE/a6_operational_window.py`, então `sys.path[0]` também é `$SIDE`. Os outros módulos continuam saindo de `current`. O symlink não é alterado e o script confere `readlink -f` antes e depois.

Não copiar estes arquivos para dentro de `releases/` nem para `current`. Não rodar `python3 /usr/local/lib/odisseu-a6/current/a6_operational_window.py`: nesse caso o módulo antigo ganha de `$SIDE`.

## Execução

Ainda não executar na VM. O comando abaixo fica para um GO explícito. O hold no GitHub permanece `true` até o próprio runner, já com o lock e as conferências feitas, chamar `release()`.

Terminal interativo, mesmas autorizações da janela oficial, com a revisão e os digests do diário `440026b9bcbcafaff1d310f9e07d2de290ff51cf`:

```bash
A6_POST_V3_RESTRICTED_RESUME=janela-20261129-pr144-final \
A6_WINDOW_ID=janela-20261129-pr144-final \
A6_V3_PROTOCOL=POST_V3_UPGRADE \
A6_EXECUTE=1 \
A6_SUPERVISED_WINDOW=janela-supervisionada-a6 \
A6_SUPERVISED_CONFIRM=executar-janela-a6 \
PRODUCTION_AUTHORIZATION=autorizar-producao-a6 \
ODISSEU_A6_DELIVERY_VALIDATED=true \
A6_LIVE_BACKUP=autorizar-backup-producao-a6 \
A6_RESUME_EXPLICIT=confirmar-resume-a6 \
A6_HOLD_STORE=github \
A6_IMAGE_SHA=440026b9bcbcafaff1d310f9e07d2de290ff51cf \
A6_JVM_DIGEST=sha256:a46a8c44e48683cd670447ebc3182306e99a5cee88f459dedb7b5db56bdf8588 \
A6_NODE_DIGEST=sha256:330b64358e07e846c05e43f2931075cca1e8db2037e7ac6d201365507b8867d3 \
A6_BACKUP_DESTINATION=/var/backups/odisseu-a6/janela-20261129-pr144-final/data \
A6_NODE_SECCOMP_PATH=/etc/odisseu-a6/chromium-seccomp.json \
A6_NODE_SECCOMP_SHA256=4e4980dbebe8f2853a3e1df17489a00cf027237bfc044516e4b7e84fc610fa10 \
A6_STATE_DIR=$HOME/.odisseu-a6-window \
bash "$HOME/.odisseu-a6-restricted-resume/a6-restricted-resume.sh" --window
```

O terminal pede `confirmo-alterar-vm-a6`. Se a conferência inicial falhar, o hold não é liberado e a manutenção não começa. Se falhar no meio, o hold volta a `true` e a reabertura fica no diário.

Conferir ao terminar, ainda sem outro deploy:

- `deployComplete` verdadeiro e `validate_game` no relatório
- `v3ReleaseGate.reason` igual a `not-applicable`
- Node e JVM `healthy`, fases `open`, WhatsApp `READY`
- um único writer em `odisseu-a6-cutover-datomic`
- `ODISSEU_PRODUCTION_DEPLOY_HOLD=true`
- `readlink -f /usr/local/lib/odisseu-a6/current` igual ao valor de antes
