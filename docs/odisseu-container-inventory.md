# Odisseu: inventário Docker e caminhos legados

O caminho de produção é a janela oficial **A6**: Node/Chromium e JVM/Datomic.
O build isolado [gera os dois artefatos por revisão][image-build]; a janela
[restaura em isolamento, valida e preserva rollback][a6-deploy]. Não substitua
a janela por `docker compose up` em produção. Arquivos chamados
`production` ou `release` podem pertencer a um caminho antigo.

| Arquivo | Uso | Consumidor ou motivo para preservar |
| --- | --- | --- |
| `.dockerignore` | Build A6 | Contexto raiz usado pelos Dockerfiles Node/JVM. |
| `Dockerfile` | Build A6 | Imagem Node/Chromium no build isolado. |
| `Dockerfile.jvm` | Build A6 | Imagem JVM/Datomic e ensaio de build da imagem de rollback. |
| `Dockerfile.a6-ops-tests` | Teste | Executado por `scripts/test-a6-ops-docker.sh`. |
| `Dockerfile.contract-tests` | Teste/recuperação | Receita da imagem `odisseu-contract-tests`, exigida pelo ensaio histórico A6.3. |
| `deploy/dashboard/compose.staging.example.yml` | Homologação | Exemplo separado para o dashboard, documentado em [issue 165][dashboard]. |
| `docker-compose.a6-ai-drain-sandbox.overlay.yml` | Homologação/recuperação | Consumido por `a6-gameplay-rc-disposable-rehearsal.sh` e `homolog-compose-overlay-check.sh`; também citado em histórico de runtime. |
| `docker-compose.a6-staging.yml` | Homologação | Validado por `a6-staging-static-audit.sh`. |
| `docker-compose.odisseu-core.yml` | Bootstrap/recuperação | Usado por scripts `odisseu-core-*`, pela preparação de corte e pelo ensaio de restauração. Não é o comando de atualização live. |
| `docker-compose.production.yml` | Legado ainda referenciado | Compose Node/Cassandra antigo, consumido por `scripts/deploy_compose.py` e testado; não aplicar na VM A6. |
| `docker-compose.release-a6-cutover.example.yml` | Histórico/referência | Modelo de corte A6 documentado, com placeholders e gates; não aplicar em live. |
| `docker-compose.release-battle-idle.yml` | Histórico/recuperação | Overlay histórico ainda exigido por `a6-cutover-t0-prep.sh` e `a6-fase7-cold-restore.sh`. |
| `docker-compose.staging.yml` | Homologação antiga | Consumido pelos scripts `staging-*`; não confundir com o staging A6. |
| `docker-compose.yml` | Desenvolvimento legado | Sobe Cassandra local usado pelo fluxo antigo descrito abaixo da seção de requisitos do README. |
| `pokemon-service/.dockerignore` | Serviço legado conservado | Contexto separado da extração Pokémon; manter junto das receitas desse diretório. |
| `pokemon-service/Dockerfile` | Serviço legado conservado | Receita do serviço independente; suas mudanças selecionam a trilha Pokémon na CI. Não é a imagem JVM A6. |
| `pokemon-service/Dockerfile.historical-recovery-tests` | Recuperação | Usado por `pokemon-service/scripts/test-a63-recovery-e2e.sh`. |
| `archive/docker/Dockerfile.hasynced-catchup` | Arquivado | Receita pontual para uma imagem-base de novembro. Sem consumidor versionado no checkout auditado; preservada só para investigação histórica. |

O perfil [seccomp](../docker/chromium-seccomp.json) e o
[entrypoint da JVM](../docker/jvm-storage-entrypoint.sh) continuam nos
caminhos atuais. O arquivo arquivado não é uma alternativa oficial ao
rollback por digest.

## Regras para a próxima etapa

- Preserve as referências de build, imagens de rollback e rotas de
  restauração antes de remover qualquer código legado. Verifique
  consumidores indiretos por imagem, scripts instalados e referências em
  hosts de operação: ausência de referência no Git, sozinha, não autoriza
  remover um caminho com histórico de operação.
- Separe legado em lotes: homologação antiga, deploy Node/Cassandra,
  serviço Pokémon extraído e ferramentas de recuperação. Só retire um
  lote depois de verificar seus consumidores, documentar substituto e
  ensaiar build, recuperação e rollback de forma isolada.
- Atualize este inventário ao criar, mover ou retirar um arquivo Docker ou
  Compose. Checagem local sem Docker nem acesso à VM:
  `python3 scripts/check-container-inventory.py`.
- Esta organização do Git não altera nem remove imagens, volumes,
  configurações instaladas ou dados em produção.

[image-build]: ../.github/workflows/a6-image-build.yml
[a6-deploy]: a6-auto-deploy.md
[dashboard]: odisseu-165-dashboard.md
