# Candidata ec0c73e: bloqueio no registro oficial de produção

Conferência em 2026-12-11 UTC, a partir de `e72b800e11f8c675c8ead398c2a952ea438cfda7`. Esta verificação é somente de leitura; não foi criado registro na VM.

- O provisionador oficial `a6_post_v3_plan.install` chama `_source_containers` antes de qualquer gravação. Para cada serviço, a imagem do contêiner ativo precisa ser a imagem de rollback registrada, com estado `running=true` e saúde `healthy`. A divergência produz `post_v3_source_image_mismatch`.
- Conferi os predicados com o inventário real. A JVM coincide. O Node ativo e saudável é `18f55620…`; o hotfix `2a840595…`, que é o rollback Node correto, está retido e parado. O provisionador legado recusaria esse par. Não executei o gravador nem passei o Node de preparação como rollback.
- O consumidor instalado só lê; o provisionador que aceita o hotfix retido é [restrito ao laboratório](a6-ec0-retained-rollback-provision-lab.md). A inscrição do ensaio e a [leitura autenticada já validada](a6-ec0-fresh-scope-host-validation.md) não habilitam a via oficial na VM.
- Antes e depois: 49 planos, zero para `ec0c73e`, mesmo hash do registro. Inventário protegido, diário, plano, trava, Node/JVM, Datomic, rollbacks, HOLD e socket invariáveis. O consumidor ficou desligado. Não houve acesso à fila ou ao painel, payload, assinatura, troca ou deploy.

**Próximo requisito:** uma via oficial separada para registrar essa topologia, sem mudar a guarda legada. Ela deve reconciliar a cadeia inscrita, verificar separadamente o Node de preparação ativo e o hotfix retido como rollback, validar os controles da operação e fazer o registro novo de forma imutável e idempotente. O teste com perda de resposta e os negativos permanecem evidência de laboratório; não foram apresentados como aceite na VM. O consumidor não deve ser ligado antes da inscrição oficial.
