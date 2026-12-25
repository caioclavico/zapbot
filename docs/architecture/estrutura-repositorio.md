# Organização do código-fonte do Odisseu

**Decisão:** raiz única `src/` para toda a aplicação, organizada por linguagem e módulo; testes separados em `test/`. Não manter `modules/` nem `shared/` como raízes de fonte. A arquitetura é hexagonal pragmática: domínio → regras puras, aplicação → casos de uso e portas, infraestrutura → adapters. O namespace é parte do contrato de compilação, não deve ser alterado para acompanhar um nome de pasta ornamental.

Este documento substitui o alvo de pastas externas descrito originalmente nos ADRs [001](adr-001-event-driven.md) e [002](adr-002-staging-fair-ingress.md). Esses ADRs continuam válidos quanto a filas, manutenção e eventos; seus caminhos históricos correspondem aos commits citados. Nenhuma ativação de feature ou publicação de infraestrutura é implícita neste refactor.

## 1. Árvore efetivamente reorganizada (fases JVM/CLJS, JS e serviço histórico)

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
    zapbot/                    # core/router, módulos e adapters CLJS
      pokemon/whatsapp/        # ingresso e apresentação/bridge
      pokemon/legacy/          # compatibilidade histórica, fora da rota A6
  js/
    events/dispatch/           # fila histórica, fair dispatcher, ingress
    adapters/http/             # cliente HTTP/JVM/platform
    adapters/ai/               # cliente IA e arquivos de histórico de conteúdo
    adapters/whatsapp/         # allowlist e administração de grupo
    application/pokemon/       # política e seleção de comandos/contexto
    presentation/pokemon/      # presenter, mídia, cartas e telas de Pokémon
    presentation/odisseu/      # formatos, info e retrospectiva
    catalog/pokemon/           # leitura, caches, catálogos JSON/pack e arte
    observability/             # métricas e telemetria
    dashboard/                 # read model/handler, web/ estático
  legacy/pokemon-service/       # pacote histórico, build independente
    src/ runtime/ test/ scripts/ assets/
    Dockerfile package.json package-lock.json .env.example

test/
  clj/                         # testes JVM em pokemon/tests e odisseu/platform/tests
  cljs/zapbot/                 # testes CLJS/CLJC e benchmark
  js/                         # testes JS de aplicação e dashboard/eventos
  fixtures/                    # fixtures compartilhadas (sem dados reais)
  *.test.cjs                   # testes operacionais A6/release/boot/health

scripts/                       # ferramentas, operação assinada e build
  lib/                         # 14 helpers de operação + 3 interfaces compatíveis
migrations/ deploy/ docker/    # schema, infraestrutura e operação; não são fontes de negócio
.github/ docs/ archive/        # CI, documentação, registros históricos
```

A organização atual de namespaces (`pokemon.*`, `odisseu.platform.*`, `odisseu.persistence.*`, `zapbot.*`) foi preservada. `odisseu/platform` fica abaixo de `odisseu`, pois esse é o namespace verdadeiro; não há raiz de classpath separada para cada camada. Não foram criados módulos vazios, cópias ou aliases no Git. Foram removidos somente `.gitkeep` de scaffolds vazios, com os READMEs históricos preservados em `docs/architecture/historico-scaffold-*`.

## 2. Contratos de build e proteção A6

- `deps.edn`: `src/clj`, `src/clj/resources`, `test/clj`; mantém aliases e dependências (inclusive staging Pro). Os quatro JSON mantêm chaves de resource antigas; EDNs de catálogo e fixtures têm os mesmos nomes de namespace/resource.
- `shadow-cljs.edn`: `src/cljs`, `test/cljs`; entrypoint `zapbot.core/main`, targets, `target/main.js` permanece. Requires de aplicação apontam a `../src/js/...`, os protegidos continuam em `../scripts/lib/...`. Build Node copia fonte CLJS e pequeno subconjunto JS de arte durante o build; imagem final copia `src/js` e `scripts/lib` operacional.
- A imagem JVM tem **ABI de paths antigos**, não cópias no repositório: `Dockerfile.jvm` materializa cada árvore canônica diretamente no destino `/app/modules/...`, `/app/apps/odisseu/src/...`, `/app/shared/...`; restaura exatamente o vetor de classpath anterior no `deps.edn` da imagem, falhando se o vetor de fonte esperado mudar. A imagem ainda inclui fixtures/testes como antes. Isso é compatibilidade do artefato, não uma segunda arquitetura de fontes. Nenhum arquivo é copiado duas vezes; nenhum symlink para código. O caminho lido por `sha256sum` no helper assinado A6 permanece `/app/modules/pokemon/infrastructure/pokemon/infrastructure/datomic/xp_reconciliation.clj`, com os mesmos bytes. O produtor do kit usa a nova fonte canônica. Os guards/inventário de writer instalados, código assinado e consumidores no container continuam nos mesmos caminhos e byte-idênticos. A alteração da ABI da imagem exigirá PR próprio, verificações de origem, rollback e autorização explícita; não rodar os scripts de manutenção diretamente sobre dados reais com os novos caminhos.
- CI: `src/clj/**`, `test/clj/**` e `src/js/**` preservam a seleção conservadora dos dois serviços (nunca Node-only por começarem com `src/`); classes de crescimento/MT/ovos/PE e verificações de whitespace A6 incluem caminhos antigos **e** novos. Focal Pokémon acompanha ambos durante a transição. Workflow `source-layout-jvm.yml` (dev) constrói imagem AMD64 local, prova hash/carga de namespaces e resources no layout real e smoke Datomic descartável offline, sem publicação. `scripts/test-source-layout.py` valida cobertura sem duplicidade, correspondência namespace/classpath e contrato do inventário/arquivo assinado; roda também na validação geral.
- Nenhuma imagem ou container ativo, volume, HOLD, comando de publicação, configuração de produção, rollback, assinatura, schema, regra ou dado foi alterado nesta entrega. Os Dockerfiles de build da candidata foram ajustados apenas para os novos paths. O staging Pro e os probes/replay de migração ativos têm PRs próprios; nenhum arquivo de `deploy/contabo-datomic-pro` foi movido ou alterado. Futuras mudanças de empacotamento desse staging devem ser coordenadas, nunca aplicadas a uma homologação em andamento.

## 3. O que ainda fica fora de src (por decisão e compatibilidade)

O código de aplicação principal JVM, CLJS e CJS está sob `src/`. A segunda fase mudou 47 módulos CJS, 9 arquivos JSON/pack, 5 assets web do dashboard e 92 arquivos de teste. Não ficou uma segunda implementação de qualquer módulo de aplicação. Mantêm-se **14 helpers operacionais** (sem alterações de bytes) em `scripts/lib`: gate A6 e shutdown; descoberta/bootstrap/startup; metadados de release; publicação, controle, intents e recibos do anunciador; transporte de anúncio. São o limite de operação/deploy, não domínio de jogo ou novo módulo de aplicação. A relocação desses helpers depende de revisão do kit assinado e da ABI dos scripts instalados; nenhuma ativação ou rearranjo de paths protegidos agora.

Três interfaces mínimas, sem comportamento próprio, preservam consumidores concretos:

- `scripts/lib/pokemon-jvm-client.cjs`: o supervisor A6 instalado usa `/app/scripts/lib/pokemon-jvm-client.cjs` em sua prova de saúde.
- `scripts/lib/pokemon-jvm-media.cjs` e `scripts/lib/egg-cards.cjs`: o serviço histórico independente `pokemon-service` mantém esses paths para os renderizadores compartilhados. As interfaces retornam o mesmo objeto de módulo de `src/js`, não cópia.

O build Node testa igualdade das três interfaces e carga real de presenter/dispatcher/dashboard na imagem. Os testes de layout proíbem outras fontes de aplicação em `scripts/lib`, verificam requires e presença do dashboard. `Dockerfile.jvm` ainda materializa os assets do dashboard no path histórico de sua imagem, sem duplicação do código no Git. Não houve alteração na lógica do serviço legado, manutenção, release ou staging Pro.

**Serviço legado:** `src/legacy/pokemon-service/` permanece um pacote independente (classpath/build, package.json, Dockerfile, testes e assets), mas sob a raiz única. As rotas históricas de recuperação, CI de armazenamento/contrato e exportador A6 ainda consomem esse pacote, logo não está morto. Os imports entre pacotes e contextos de build no Git foram atualizados; os paths de instalação históricos do serviço na VM e no container permanecem como estavam. Nenhuma nova publicação ou descontinuação é feita. Foram eliminadas somente duas funções privadas sem referência, `envelope-texto` e `aplicar-rank-wire!` (21 linhas); nenhuma outra namespace histórica foi removida.

**Proteção de configuração:** Git ignora `.env` e variantes `.env.*` em toda a árvore, permitindo exatamente os seis templates existentes. Os contextos Docker principal e legado excluem as variantes de ambiente em qualquer diretório. Testes usam exclusivamente nomes e arquivos sintéticos (18 casos Git, dois contextos Docker), nunca conteúdo de arquivos de configuração reais. Arquivos de infra assinada, Compose, scripts de deploy instalados e o contexto Pro seguem fora desta relocação.

Direção de dependência: adapters chamam aplicação/ports, domínio não importa transporte, persistência ou framework; Clojure/CLJS usam funções/protocols nas fronteiras, apenas abstrações que resolvam dependência real. Node não substitui regra de negócio de Pokémon da JVM. A entrega event-driven mantém transações Datomic e receipts como fonte de verdade; fila local e outbox pós-commit são mecanismos distintos; Kafka só se houver evidência futura. A próxima fase de arquitetura é aplicar esses limites aos módulos novos e aos casos de uso mutáveis, não mais mudar pastas por estética. A limpeza de Dockerfiles, Compose e exemplos de ambiente/arquivos operacionais é uma ação separada com inventário de paths e autorização, sem ler segredos ou mexer em ambiente ativo.

## 4. Evidências locais da fase JVM/CLJS (base dev d08538da)

- 455 arquivos JVM/recursos/testes realocados: 445 byte-idênticos, 10 mudanças estritamente de localização de fixture/fonte em testes e smokes. A árvore do mapeamento contém exatamente os 455 paths anteriores da imagem, sem perda nem duplicação. 96 CLJS/CLJC/testes realocados: 95 idênticos, 1 docstring atualizada. Total: 551 arquivos movidos (540 idênticos). Nenhuma mudança em regra de jogo.
- SHA256 do `xp_reconciliation.clj` original == nova fonte == payload do kit sintético: `211462602711b344de270632cfc0ace1ece8fb08cae08c263a470ab0ab2c7cde`. Manifesto do kit validado com 31 arquivos, nenhum acesso à VM. Guards de writer/deploy/post-v3/backup/supervised deploy sem alteração. 24 clientes/13 caminhos transact permanecem detectáveis no contrato.
- Python: 18 testes de seleção, 6 inventário/guards, 3 novo layout. 346 testes oficiais Node nas 9 suites, zero falhas. 110/111 testes estáticos/contratos adicionais passaram; única falha `formatters A2` espera `Iron Tail`, presenter retorna `Cauda de Ferro`. Reproduzida identicamente na raiz anterior por `git archive HEAD`, logo não corrigida nesta reorganização.
- `npm ci` concluiu. CLJS local não chegou à compilação por DNS de Maven (`repo1.maven.org`, `thheller:shadow-cljs:2.28.23`). Cloud não possui Docker/Clojure CLI; compilação CLJS/JVM, imagem AMD64 e smoke real dependem dos CIs do PR, não declarar aprovados antes do resultado. Nenhum teste real de WhatsApp, Datomic Pro, deploy ou produção neste trabalho. Os smoke tests de CI usam Datomic Local sintético.

A aprovação deste refactor é somente estrutural em dev; feature flags, publicação, dados e infra permanecem como estavam. Verificar CI verde, diff de paths, namespaces e imagem antes de aprovar integração.

### Evidências locais da fase JS (base exata 6b0f214, #330)

- 153 arquivos realocados (61 fontes/assets/recursos, 92 testes); 51 byte-idênticos, 102 alterações de paths/imports e fixture de compatibilidade. Os 9 JSON/pack e os 5 assets web foram preservados byte a byte. Total combinado: 704 arquivos reais realocados, 591 byte-idênticos. Nenhuma regra/feature alterada.
- 14 módulos operacionais e os consumidores assinados A6/serviço legado continuam byte-idênticos. As 3 interfaces de compatibilidade retornam o mesmo objeto do módulo canônico, inclusive o reexport do serviço legado. Todos os `js/require` literais da aplicação CLJS e requires relativos CJS apontam para arquivos existentes.
- 346 testes oficiais Node verdes, 2 novos testes de layout JS verdes. Suíte ampla das fontes de teste movidas: 703 testes, 697 passaram, 6 falhas de expectativas de texto/aliases antigas, reproduzidas exatamente na base #330 sem esta fase (raid ícone, `Iron Tail`, quatro fixtures de captura). Não foram mascaradas nem alteradas. Os quatro testes de benchmark inicialmente quebrados por concatenação de path foram corrigidos, confirmados verdes. Nenhum preview gerado pelos testes entra no PR.
- Python seletor 18/18 e layout JVM 3/3 continuam verdes. `npm test` local não concluiu shadow-cljs novamente devido a DNS Maven anterior; compilação e imagens dependem de CI. As verificações de compatibilidade da imagem antiga/novo path são parte da build Node. Nenhuma execução de produção ou contato WhatsApp real.

### Evidências locais do pacote legado (fase 3)

- Pacote histórico realocado integralmente (189 arquivos rastreados); namespace, lockfile, Dockerfile de serviço, pacote e contratos preservados. O CI dispara para caminhos antigo e novo; exportação histórica e benchmarks seguem apontando para a fonte canônica. O inventário de paths testa a ausência da raiz antiga e a presença dos consumidores novos e instalados.
- Suíte Node do pacote legado: 257/257 verdes. Seleção CI 18/18, layout 4/4, proteção de deploy 6/6, SSH 3/3, Compose 17/17 verdes; verificação de ambiente 2/2 (18 nomes simulados).
- CI deverá executar CLJS/JVM e imagem real de ambos os serviços e os contextos Docker sintéticos; a verificação local não dispõe de Docker. Nenhuma produção, WhatsApp real, dados reais, Cassandra de produção ou staging Pro foi acessada.
