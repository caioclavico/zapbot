# Admissão da v0.23.0 em produção

## Conferência sem alteração (11/12/2026)

- PR #216 aberto, candidata `ec0c73ed3d3ca0045322d37bc89b7b05160ea2da`; CI/CD, validação A6 e build isolado das imagens A6 concluídos com sucesso para esse SHA.
- `master` ainda não contém essa release e ainda dispara o workflow legado via push. Hold oficial lido como `true`.
- A VM tinha 49 planos oficiais e zero para a candidata. Node de preparação (`18f55620…`) e JVM (`13dc135…`) estavam saudáveis.
- `odisseu-a6-jvm-previous` está parado, mas ainda monta `odisseu-a6-cutover-datomic`; `odisseu-a6-node-previous` também está parado. A JVM ativa também monta o volume. Não confundir os contêineres `-previous` da release anterior com o hotfix Node retido do plano de preparação.

## Por que não despachar

O Actions deriva uma janela `gha-<run_id>`. O runner só admite a janela se o helper consultar um plano oficial para esse id, SHA e digests. Renomear o plano atual ou usar o registro de laboratório não atende esse contrato. O caminho legado de registro ainda confunde a imagem do Node ativo com a imagem de rollback; o caminho separado de registro ensaiado não foi usado para registrar esta candidata em produção.

Mesmo com um plano válido, o runner verifica o ocupante dos nomes `-previous` e exige o holder exclusivo do Datomic na fase de proteção. Renomear a JVM antiga não remove seu vínculo com o volume. Não forçar o preflight nem remover o antigo rollback para tentar destravar a janela.

## Critérios para executar

1. Homologar uma transição suportada que mantenha a recuperação dos dois serviços e preserve o rollback anterior, sem assumir que o Node em execução é a imagem retida. Validar backup e restore isolado, não apenas a conectividade.
2. Obter e confirmar plano oficial da janela exata, com SHA e imagens da revisão promovida, capacidade, identificação do backup e rollback; repetir o preflight somente em leitura. Não abrir a janela enquanto a JVM anterior conflitar com o Datomic.
3. Promover a revisão aprovada à `master`; aguardar CI da revisão exata a publicar. Só iniciar o fluxo oficial após confirmar o conjunto acima; verificar as duas revisões/imagens ao vivo, saúde dos serviços, resultado do backup e rollback e hold fechado ao final.
4. Para releases futuras, o botão privado **Fazer deploy** deve fixar uma release aprovada da `master`, sem merge implícito, com um disparo por vez. O GitHub Actions deve fazer os mesmos checks operacionais. O merge deve rodar CI, não publicar por si só. Ver `docs/a6-deploy-one-button.md`.

Nenhum merge, alteração de hold, edição de plano, troca de contêiner ou deploy foi feito durante essa conferência.
