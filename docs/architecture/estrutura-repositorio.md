# Organização do código-fonte do Odisseu

**Decisão:** raiz única `src/` para toda a aplicação, organizada por linguagem e módulo; testes separados em `test/`. Não manter `modules/` nem `shared/` como raízes de fonte. A arquitetura é hexagonal pragmática: domínio → regras puras, aplicação → casos de uso e portas, infraestrutura → adapters. O namespace é parte do contrato de compilação, não deve ser alterado para acompanhar um nome de pasta ornamental.

Este documento substitui o alvo de pastas externas descrito originalmente nos ADRs [001](adr-001-event-driven.md) e [002](adr-002-staging-fair-ingress.md). Esses ADRs continuam válidos quanto a filas, manutenção e eventos; seus caminhos históricos correspondem aos commits citados. Nenhuma ativação de feature ou publicação de infraestrutura é implícita neste refactor.

## 1. Árvore efetivamente reorganizada nesta entrega

```
src/
  clj/                         # única raiz de namespaces Clojure/JVM
    pokemon/
      domain/                  # regras, entidades, dados EDN de domínio
      application/             # casos de uso e ports
      infrastructure/
        datomic/               # store, transações, receipts/outbox
        http/                  # bridge HTTP e DTOs
      migration/ recovery.clj  # recuperação/importação, sem ativação
    odisseu/
      platform/
        domain/ application/ infrastructure/
      persistence/             # adapter/guard de persistência compartilhados
      bridge/                  # composição HTTP e wiring
      cutover/ smoke/          # namespaces de manutenção/homologação preservados
    resources/                 # quatro JSON JVM, nomes de resource preservados
  cljs/
    zapbot/                    # core, router, configurações, módulos e adapters
      pokemon/whatsapp/        # ingresso e apresentação/bridge
      pokemon/legacy/          # compatibilidade histórica, fora da rota A6

test/
  clj/                         # namespaces de teste JVM e fixtures EDN
    pokemon/tests/
    odisseu/platform/tests/
  cljs/
    zapbot/                    # testes CLJS/CLJC
    pokemon_benchmark.cljs
  fixtures/                    # fixtures compartilhadas (sem dados reais)
  *.test.cjs                   # testes Node, ainda no caminho legado
  events/dispatch/             # testes Node do dispatcher (a migrar para test/js)

scripts/                       # ferramentas, operação e CJS runtime ainda misturados
  lib/                         # CJS ativo, próxima fase explícita
apps/odisseu-dashboard/        # apresentação operacional Node, próxima fase
pokemon-service/               # serviço legado com build/contratos independentes
migrations/ deploy/ docker/    # schema, infraestrutura e operação; não são fontes de negócio
.github/ docs/ archive/        # CI, documentação, registros históricos
```

A organização atual de namespaces (`pokemon.*`, `odisseu.platform.*`, `odisseu.persistence.*`, `zapbot.*`) foi preservada. `odisseu/platform` fica abaixo de `odisseu`, pois esse é o namespace verdadeiro; não há raiz de classpath separada para cada camada. Não foram criados módulos vazios, cópias ou aliases no Git. Foram removidos somente `.gitkeep` de scaffolds vazios, com os READMEs históricos preservados em `docs/architecture/historico-scaffold-*`.

## 2. Contratos de build e proteção A6

- `deps.edn`: `src/clj`, `src/clj/resources`, `test/clj`; mantém aliases e dependências (inclusive staging Pro). Os quatro JSON mantêm chaves de resource antigas; EDNs de catálogo e fixtures têm os mesmos nomes de namespace/resource.
- `shadow-cljs.edn`: `src/cljs`, `test/cljs`; entrypoint `zapbot.core/main`, targets, require de `../scripts/lib` e `target/main.js` continuam. Build Node copia só fonte CLJS.
- A imagem JVM tem **ABI de paths antigos**, não cópias no repositório: `Dockerfile.jvm` materializa cada árvore canônica diretamente no destino `/app/modules/...`, `/app/apps/odisseu/src/...`, `/app/shared/...`; restaura exatamente o vetor de classpath anterior no `deps.edn` da imagem, falhando se o vetor de fonte esperado mudar. A imagem ainda inclui fixtures/testes como antes. Isso é compatibilidade do artefato, não uma segunda arquitetura de fontes. Nenhum arquivo é copiado duas vezes; nenhum symlink para código. O caminho lido por `sha256sum` no helper assinado A6 permanece `/app/modules/pokemon/infrastructure/pokemon/infrastructure/datomic/xp_reconciliation.clj`, com os mesmos bytes. O produtor do kit usa a nova fonte canônica. Os guards/inventário de writer instalados, código assinado e consumidores no container continuam nos mesmos caminhos e byte-idênticos. A alteração da ABI da imagem exigirá PR próprio, verificações de origem, rollback e autorização explícita; não rodar os scripts de manutenção diretamente sobre dados reais com os novos caminhos.
- CI: `src/clj/**` e `test/clj/**` preservam a seleção conservadora dos dois serviços (nunca Node-only por começarem com `src/`); classes de crescimento/MT/ovos/PE e verificações de whitespace A6 incluem caminhos antigos **e** novos. Focal Pokémon acompanha ambos durante a transição. Workflow `source-layout-jvm.yml` (dev) constrói imagem AMD64 local, prova hash/carga de namespaces e resources no layout real e smoke Datomic descartável offline, sem publicação. `scripts/test-source-layout.py` valida cobertura sem duplicidade, correspondência namespace/classpath e contrato do inventário/arquivo assinado; roda também na validação geral.
- Nenhuma imagem ou container ativo, volume, HOLD, comando de publicação, configuração de produção, rollback, assinatura, schema, regra ou dado foi alterado nesta entrega. Os Dockerfiles de build da candidata foram ajustados apenas para os novos paths. O staging Pro e os probes/replay de migração ativos têm PRs próprios; nenhum arquivo de `deploy/contabo-datomic-pro` foi movido ou alterado. Futuras mudanças de empacotamento desse staging devem ser coordenadas, nunca aplicadas a uma homologação em andamento.

## 3. Layout final pretendido (ainda não concluído)

```
src/
  clj/                         # como na seção 1
  cljs/
    zapbot/                    # core/router, adapters, módulos ainda CLJS
    pokemon_service/           # só se o legado continuar requerido após auditoria
  js/
    events/dispatch/            # fila histórica, fair dispatcher, ingress
    events/delivery/            # consumidor/outbox e confirmação, fase posterior
    adapters/whatsapp/ http/    # transporte, sessão/bridge, adapters externos
    application/               # coordenação de casos de uso que realmente vivem no Node
    presentation/pokemon/      # presenter, cards, renderizador
    dashboard/                 # painel/schemas/read model, sem writes de jogo
    catalog/ cache/             # referências estáticas/reutilização
    pokemon_service/            # runtime legado somente se continuar requerido

test/
  clj/ cljs/ js/ fixtures/

deploy/ docker/ migrations/ scripts/ .github/ docs/ archive/
```

Direção de dependência: adapters chamam aplicação/ports, domínio não importa transporte, persistência ou framework; Clojure/CLJS usam funções/protocols nas fronteiras, somente abstrações que resolvam dependência real. Node não substitui regra de negócio de Pokémon da JVM. A entrega event-driven mantém transações Datomic e receipts como fonte de verdade; fila local e outbox pós-commit são mecanismos diferentes, Kafka só se houver evidência futura de necessidade.

**Próxima fase obrigatória do pedido de raiz única:** inventariar todos CJS ativos de `scripts/lib` e `apps/odisseu-dashboard`, separar runtime de ferramentas; mover por família para `src/js`, atualizar requires e COPY/runtime path de forma controlada; levar testes CJS a `test/js`. Não confundir wrappers operacionais (A6, backup, deploy, migrações) com módulos de aplicação. Preservar bytes e prova de consumers a cada lote. O serviço `pokemon-service` tem Dockerfile, CI, contratos e recuperação históricos próprios; auditar consumidores e decidir migração para `src` ou descontinuação documentada, **não remover porque parece legado**. A revisão do layout da imagem e dos paths assinados vem depois da homologação dos módulos, em operação separadamente autorizada.

## 4. Evidências locais (base dev d08538da)

- 455 arquivos JVM/recursos/testes realocados: 445 byte-idênticos, 10 mudanças estritamente de localização de fixture/fonte em testes e smokes. A árvore do mapeamento contém exatamente os 455 paths anteriores da imagem, sem perda nem duplicação. 96 CLJS/CLJC/testes realocados: 95 idênticos, 1 docstring atualizada. Total: 551 arquivos movidos (540 idênticos). Nenhuma mudança em regra de jogo.
- SHA256 do `xp_reconciliation.clj` original == nova fonte == payload do kit sintético: `211462602711b344de270632cfc0ace1ece8fb08cae08c263a470ab0ab2c7cde`. Manifesto do kit validado com 31 arquivos, nenhum acesso à VM. Guards de writer/deploy/post-v3/backup/supervised deploy sem alteração. 24 clientes/13 caminhos transact permanecem detectáveis no contrato.
- Python: 18 testes de seleção, 6 inventário/guards, 3 novo layout. 346 testes oficiais Node nas 9 suites, zero falhas. 110/111 testes estáticos/contratos adicionais passaram; única falha `formatters A2` espera `Iron Tail`, presenter retorna `Cauda de Ferro`. Reproduzida identicamente na raiz anterior por `git archive HEAD`, logo não corrigida nesta reorganização.
- `npm ci` concluiu. CLJS local não chegou à compilação por DNS de Maven (`repo1.maven.org`, `thheller:shadow-cljs:2.28.23`). Cloud não possui Docker/Clojure CLI; compilação CLJS/JVM, imagem AMD64 e smoke real dependem dos CIs do PR, não declarar aprovados antes do resultado. Nenhum teste real de WhatsApp, Datomic Pro, deploy ou produção neste trabalho. Os smoke tests de CI usam Datomic Local sintético.

A aprovação deste refactor é somente estrutural em dev; feature flags, publicação, dados e infra permanecem como estavam. Verificar CI verde, diff de paths, namespaces e imagem antes de aprovar integração.
