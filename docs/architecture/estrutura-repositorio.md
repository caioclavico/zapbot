# Organização estrutural incremental

**Estado:** mapa e primeira migração pequena, não reorganização completa.
**Referência auditada:** dev `9eda014f5852b6033537dc3d542d28ba9753ce90`.
**Decisão complementar:** [ADR 001](adr-001-event-driven.md).

## 1. Árvore e responsabilidade atuais

```
src/zapbot/                    # Node/CLJS: entrypoint core, router, config,
  pokemon/whatsapp/adapter.cljs# contexto, dispatch HTTP, entrega, timers
  pokemon/legacy/              # gameplay local histórico (não mover no escuro)
  historico.cljs ...           # módulos no runtime Node, não apenas transporte
scripts/lib/                   # CJS de runtime e helpers (mistura histórica):
                               # clientes bridge, presenter, mídia, filas,
                               # catálogo/cache, telemetria, manutenção/shutdown
apps/odisseu/src/odisseu/      # JVM: bridge HTTP, composição, smoke/cutover
  bridge/
  smoke/
  cutover/
modules/
  pokemon/                     # domínio, aplicação, infraestrutura, testes JVM
  platform/                    # ports e casos de uso de plataforma
  batalha-naval/ forca/ ia/ lembretes/ quiz/ velha/
                               # estrutura modular existente; inventariar ocupação
shared/
  config/src/ observability/src/ persistence/src/
  whatsapp/                    # placeholder; não presumir migração concluída
pokemon-service/               # Node/CLJS + Cassandra legado; manter isolado
apps/odisseu-dashboard/        # dashboard Node
assets/ artwork/              # imagens e material visual
test/ tests/                   # Node, CLJS, Python/contratos de operação
fixtures/                      # dados fictícios/fixtures
migrations/pokemon/ ...        # schemas Datomic versionados
scripts/ deploy/ docker/       # scripts build, CI, deploy, backup, recuperação
.github/workflows/             # CI/deploy (não modificar nesta entrega)
docs/                          # runbooks, arquitetura e relatórios
archive/                       # materiais históricos
```

Pontos de ancoragem que impedem mover tudo de uma vez:

- `shadow-cljs.edn` usa `["src" "test"]`, entrypoint `zapbot.core/main`, gera `target/main.js`. Vários requires CJS são relativos ao arquivo gerado (ex. `../scripts/lib/...`). Separar diretórios sem revisar caminhos pode compilar e falhar só no boot.
- `deps.edn` aponta explicitamente para raízes JVM em `apps/odisseu/src`, `modules/*/{domain,application,infrastructure,tests}` e raízes shared. Mover namespace Clojure requer atualizar path/classpath e dependências; não renomear pacote por aparência.
- Dockerfile Node copia `scripts/lib` integral no estágio final; o build lê arquivos explícitos, src e release info. Dockerfile JVM copia caminhos de apps/modules/shared/migrations. Verificar manifestos, imagens AMD64, CI path classifiers e scripts de restore antes de qualquer mudança de contexto.
- `scripts/lib/a6-maintenance.cjs`, `a6-shutdown.cjs`, migrations, hashes, pin de imagem, caminhos/identidades nos scripts operacionais são controles sensíveis. Manter em local estável até revisão específica.
- `pokemon-service`, legados e branches/artefatos de rollback não são removidos por limpeza cosmética. Descontinuar somente com evidência de que não são chamados e que backup/rollback não dependem.

## 2. Alvo: hexagonal pragmático e modular

A divisão abaixo é uma direção, não obrigação de criar diretório vazio; migração por módulo e capability, não duplicação de código:

```
apps/
  odisseu-node/                       # composição do runtime Node/CLJS
    src/zapbot/
      core.cljs router.cljs          # entrypoint e routing, sem regra de domínio
      adapters/
        whatsapp/                    # ingress/auth/context/reply, sessão, saúde
        http/                        # clientes JVM e APIs externas
      application/
        dispatch/                    # comando e política de admissão/ordem
      presentation/
        pokemon/                     # presenter, renderer, formatos
      observability/
    runtime/
      events/
        dispatch/                    # primitiva fair + histórico
        delivery/                    # futuro consumidor/entrega/retry
      catalog/                       # referência, cache, arte
      transport/                     # adapters CJS necessários à composição
    test/                            # integração Node/CLJS/transport fake
  odisseu/                           # composição JVM atual (manter nome por ora)
    src/odisseu/
      bridge/                        # servidor HTTP e wiring de ports
      lifecycle/                     # boot, scheduler/gates, sem regras do jogo
      smoke/ cutover/                # preservar até migrar ferramentas
  odisseu-dashboard/                # apresentação operacional; não escreve jogo
modules/
  pokemon/
    domain/                          # regras puras, valores e invariantes
    application/                     # casos de uso, protocols (ports), comandos
      events/                        # criação de fatos de negócio versionados
    infrastructure/
      datomic/                       # adapter transacional/receipt/outbox
      http/                          # tradução DTO e autenticador privado
      events/                        # adapter outbox/inbox/scheduler
    tests/                           # unit/integration, invariantes, contratos
  platform/                          # mesma organização quando necessária
  ...                               # módulos existentes, sem criar boilerplate
shared/
  config/ observability/ persistence/ # contratos e helpers comuns
  events/                             # apenas envelope versionado/ports comuns
  whatsapp/                           # código realmente reutilizável de transporte
contracts/
  bridge/ events/                     # schemas, versões e fixtures sintéticos
tools/
  ci/ build/                          # tooling de desenvolvimento
  benchmark/                          # referências reprodutíveis (não runtime)
  maintenance/                        # tooling operacional em migração separada
  deploy/ backup/ recovery/           # preservação de paths e evidências
migrations/                          # schemas versionados e imutáveis
fixtures/                            # somente sintéticos/sem segredos
test/ tests/ docs/                   # suites raiz/runbooks/ADR/relatórios
assets/ artwork/
pokemon-service/                     # legado, arquivar após decisão formal
```

Manter namespaces/paths atuais enquanto o processo de composição depender deles. O bloco Node alvo não é o caminho ativo nesta entrega; `scripts/lib/events/dispatch` é o diretório de transição seguro já copiado na imagem. `tools/` é proposta futura, não duplicar nem mover scripts operacionais agora. A estrutura real do módulo JVM mantém a raiz de namespace dentro de cada source root (por ex. `modules/pokemon/infrastructure/pokemon/infrastructure/datomic`).

### Direção permitida de dependências

- **Domínio**: funções puras → dados/valores do próprio domínio, nada de bridge HTTP, Datomic client, Node/WhatsApp, filesystem, IO ou deployment.
- **Aplicação**: caso de uso → domínio + ports, resultados/event facts. Clojure protocols nos limites já comprovados; injeção de funções/records quando mais simples. Não replicar regras entre CLJS, JVM e legado.
- **Infra/adapters**: implementam ports, convertem DTO, recebem o domínio/aplicação por composição; dependem das tecnologias (Datomic, HTTP, Chromium só Node). Não decidem regra de captura, permissões do motor ou XP por formato de mensagem.
- **Apresentação**: lê DTO confirmado e prepara texto/imagem sem efetuar segundo comando de jogo. Interface WhatsApp substituível por web/app sem reescrever mecânica. Contexto confiável é resolvido pelo adaptador e autorizado pelo caso de uso, nunca inferido por texto do usuário.
- **Composição**: wiring das instâncias, gates, schedulers. **Ferramentas operacionais**: comandos explícitos e protegidos; nunca dependência de domínio/aplicação.
- **Eventos**: produtor declara fato de domínio, persistência garante atomicidade, consumidor depende do contrato port/adapters, não de tabela privada de outro módulo. Sem Kafka neste marco.

Pastas não impõem arquitetura. Em etapa própria, adicionar checks de dependência (namespace/require estático e testes de contratos) para impedir import de Datomic/HTTP no domínio, presenter em caso de uso e ligações circulares. Não introduzir checks com falsos positivos que bloqueiem código legado antes de um inventário/auditoria.

## 3. Mudanças físicas realizadas agora

```
scripts/lib/events/dispatch/
  fair-dispatcher.cjs                # novo, não importado pelo runtime
  history-queue.cjs                  # implementação antiga, byte a byte
scripts/lib/odisseu-history-queue.cjs # wrapper antigo compatível (require intacto)
test/events/dispatch/
  fair-dispatcher.test.cjs            # testes de contrato, gate, ordenação
docs/architecture/
  README.md
  adr-001-event-driven.md
  estrutura-repositorio.md
```

A fila histórica não mudou algoritmo. Seu wrapper preserva identidade do export; nenhum require CLJS foi alterado. A raiz de testes existente `test:resources` inclui os testes novos. Não foi feita nova integração de gameplay, refactor de domínio, mudança de path de deploy ou flag de runtime.

## 4. Sequência da reorganização (PRs pequenos)

1. **Fundação (este PR):** organizar primitivas novas, mover fila histórica byte a byte com compatibilidade; documentar limites. Validar wrapper, testes e imagem/build CI.
2. **Mapear contratos de entrada/entrega e ports**: separar adaptadores/presenter/casos de uso, classe de comandos/aggregate keys, preservar `router` e caminhos. Não mover módulos legados até entender os consumidores. Primeiro extrações puras e aliases temporários.
3. **Piloto do dispatcher**: flag default OFF, um coordenador para ordem de chat e orçamento; validação completa do gate e auth conforme ADR. Testar com adaptador real compilado, bridge Datomic descartável e WhatsApp simulado.
4. **Organizar presentation/catalog/cache**: módulos CJS por responsabilidade, compat wrappers por release, snapshots de cards e fallback. Remover wrappers só após todos os consumidores e imagens migrarem.
5. **Ports/eventos/outbox por módulo JVM**: fatos versionados, migração aditiva, validação de migração e rollback; não mover schema legado nem refatorar toda Datomic de uma vez.
6. **Raízes de app Node/JVM e shared**: atualizar shadow/deps/Docker/CI explicitamente, conferir imagem final e require de runtime; checks de arquitetura. Mover um conjunto coerente por PR, não toda a árvore.
7. **Ferramentas de CI/backup/deploy**: backlog e aprovação operacional separados; compatibilidade com evidências/rollback baseada em hashes, sem tocar HOLD ou produção em mudança estrutural de código.
8. **Arquivo legado**: somente após prova de não uso e plano de retenção/rollback.

Cada etapa exige: inventário de consumidores e paths; testes existentes + regressão da nova fronteira; validação build/artefato e smoke no entrypoint adequado; registro no PR de comportamento que mudou ou permaneceu; migração reversível e sem deploy automático.

## 5. Convenções

- Nome de namespace/path indica responsabilidade; nomes de domínio em português quando já estabelecidos. Protocols/DTOs explicitam contratos e versão, não frameworks ocultos.
- Testes junto à responsabilidade no módulo e contratos cross-runtime em suíte dedicada; fixtures sintéticos isolados. Benchmark não é teste determinístico de performance CI; resultados brutos e condições em docs, invariantes verificáveis em testes.
- ADRs numerados em `docs/architecture`; runbooks operacionais e relatórios históricos não misturados com arquitetura proposta. Sem segredos, PII ou estados reais nas fixtures/logs.
- Publicação atual: PR draft para dev; nenhuma aprovação de merge ou produção é implícita na aprovação de arquitetura.

### Fase 2: arquivos efetivamente acrescentados

- `scripts/lib/events/dispatch/staging-ingress.cjs`: adaptador staging entre o dispatcher de aplicação já isolado e a FIFO única do WhatsApp.
- `test/events/dispatch/staging-ingress.test.cjs` e `test/zapbot/staging_fair_ingress_test.cljs`: testes de fronteira e entrada real do router.
- `scripts/benchmark-pokemon-fair-ingress.cjs`: ensaio sintético da admissão, separado de `benchmark-pokemon-load.cjs` (#319).
- `docs/architecture/adr-002-staging-fair-ingress.md`: decisão, resultados e limites. `src/zapbot/core.cljs` e `src/zapbot/pokemon/whatsapp/adapter.cljs` ganham conexões mínimas opt-in, sem migrar namespaces/paths existentes. Não há mudança de módulos Datomic, Docker, CI/CD ou deploy.
