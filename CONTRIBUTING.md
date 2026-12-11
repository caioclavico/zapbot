# Desenvolvimento do Odisseu

- `master`: branch de produção. Recebe somente versões prontas para publicar e hotfixes revisados. Não recebe trabalho em andamento.
- `dev`: branch de integração. É a base para novas features e correções que não são urgentes. O CI valida pushes e PRs para `dev`; isso não publica uma versão nem abre uma janela de produção.
- `feature/<nome>` ou `fix/<nome>`: saem da `dev` e voltam por PR para `dev`.

## Promoção para produção

Quando uma versão estiver pronta, abra um PR de promoção de `dev` para `master`. Se `dev` já contiver trabalho que não pode sair, use uma branch de release com apenas a revisão aprovada e valide o PR final. O fluxo alvo separa o merge do deploy: o CI valida o código e **Fazer deploy** inicia a publicação. Até o novo gatilho estar ativo, a `master` ainda tem o gatilho legado por push; preserve a pausa de produção e não faça merge supondo que o fluxo novo já está no ar.

`master` representa o código aprovado para produção. Enquanto o deploy aguarda ou falha, a versão efetivamente em execução continua sendo o último SHA publicado com sucesso.

## Hotfix

Para uma correção urgente, crie `hotfix/<nome>` a partir da `master`, envie um PR para `master` e depois sincronize a correção para `dev`. Isso evita que a próxima versão desfaça o hotfix.
