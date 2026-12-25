# ADR 001 — Hexagonal pragmática e processamento orientado a eventos sem Kafka

**Estado:** proposta e primeiro slice experimental implementado; não integrado ao bot.
**Referência auditada:** dev `9eda014f5852b6033537dc3d542d28ba9753ce90`.
**Escopo:** Odisseu, especialmente Pokémon. Nenhuma alteração na produção, HOLD, VM, deploy ou dados reais.

## Contexto e observações reais

A aplicação já é distribuída em dois processos complementares, não em microsserviços independentes: Node/CLJS mantém o WhatsApp e suas respostas; JVM/Clojure concentra as regras e o escritor Datomic. A fronteira HTTP privada preserva o motor fora do Chromium. A primeira bateria documentada no [PR #319](https://github.com/caioclavico/zapbot/pull/319) encontrou folga de processamento local a 10 comandos/s, com custo relevante de mídia e fila em ondas; não mediu transporte real nem capacidade máxima. Esse PR é independente, não se incorpora ao presente trabalho.

Auditoria do código:

- `src/zapbot/core.cljs`: `on-message` recebe o evento e observa telemetria; faz `a6-maintenance.begin` antes da autorização/dispatch e encerra a lease após a promessa inteira. `tipo-grupo-do-chat` pode consultar metadados assíncronos; `permitido-pelo-ambiente?`, `router/processar` e os controles internos continuam obrigatórios. Ações administrativas também passam pelo gate. `processar-mensagem` prepara reply, registra histórico antes do router; respostas paginadas são sequenciais; falhas de mídia têm fallback textual.
- `historico.cljs` + `scripts/lib/odisseu-history-queue.cjs`: fila de histórico FIFO no momento de registro por conversa, orçamento global 4; cache e persistência de participantes no Datomic/legado. `!pk bug` usa a mensagem anterior, portanto registrar uma mensagem só quando um worker de gameplay estiver livre pode mudar seu significado. FIFO de registro não prova a ordem de chegada física quando consulta de autorização anterior ao registro resolve fora de ordem. Essa fronteira precisa de testes próprios, sem inventar uma garantia já existente.
- `pokemon/whatsapp/adapter.cljs`: `enfileirar!` é uma cadeia de promises por chat, sem teto de backlog, sem limite global explícito. `executar` mantém a mesma fila desde montagem de contexto confiável até chamadas JVM, renderização e entrega integral de envelope. Notificações duráveis JVM e legado também usam a mesma fila. Não mover entrega de páginas nem outbox para uma fila independente sem contrato de ordem. Há timers, como remoção de golpe, que demandam inventário e revisão próprios. JVM configurada falha fechada, sem escolher legado silenciosamente após falha.
- `pokemon-jvm-client.cjs`: HTTP local autenticado, agente com 4 sockets e timeout padrão 8 s. `mutateOnce` usa `operationId` estável e consulta o recibo de operação antes de uma retomada; quando aplicável, reenvia somente o mesmo payload/ID. O dispatcher não substitui este protocolo. `bridge.clj` usa executor fixo de 8 workers, com executor/semaphore de auditoria separado. Em voo não significa oito transações Datomic simultâneas; o armazenamento continua autoritativo.
- `pokemon-jvm-media.cjs` e `render-seguro!`: mídia é pós-transação; falha cai para texto em vez de reexecutar gameplay. Há limites de bytes/pixels, timeout e cache de sprites, e `Promise.all` para conjuntos de sprites. Não há limite geral explícito por comando de render. `pokemon-pokeapi.cjs` resolve candidatos pelo catálogo local; `escolherGolpes` usa `Promise.all` de nomes distintos e cache de leitura. `pokemon-read-cache.cjs` limita o mapa de pendências/coalescing mas, ao ultrapassar, executa loaders sem rastreá-los; não se deve confundir teto de cache com semaphore de I/O. Revisar orçamento próprio de render, lookups externos, mídia e bytes na etapa futura.
- `consultar-eventos-jvm!`: flag impede polling sobreposto, busca até 50 pendências e percorre a lista serialmente; entrega usa a fila por chat. ACK após envio; erros ficam sem ACK e voltam em ciclos posteriores. Eventos de sistema bloqueados são suprimidos/ACK conforme regra existente; ovos de gameplay bloqueados são preservados; erro de sistema impede os demais daquele chat naquele ciclo. Endpoint `/v1/events/pending` combina fontes (raids e inatividade); `pokemon-outbox` em Datomic tem ID, chat, kind, texto, criação e ACK; há outros campos/contratos nas migrações posteriores. Não há um broker genérico, lease de múltiplos consumidores ou exatamente uma entrega ao WhatsApp.
- `recursos.cljs`/`odisseu-resource-monitor.cjs` medem latência completa, CPU/RSS e amostras passivas com coleta limitada. `telemetria.cljs`/`odisseu-telemetry.cjs` já acompanham received/accepted/valid/error e estágios (historyQueue, queue, dispatch, bridge, render, whatsapp). Não criar segundo contador da mesma ação nem registrar IDs brutos como tag de alta cardinalidade. O estágio legado `pokemon_fila_http` já é aproveitado na métrica queue.

## Decisão

Adotar **hexagonal pragmática + eventos** mantendo um monólito modular no JVM e adaptadores Node. As funções de domínio Clojure continuam puras; protocolos existentes representam ports de aplicação/infraestrutura, não uma interface por classe ou abstrações artificiais em Java. Funções injetadas bastam quando uma fronteira é simples. O WhatsApp não define regras da batalha; ele identifica, autoriza, despacha e apresenta. O motor não conhece objetos WhatsApp, Chromium, Sharp, formato de legenda nem variáveis de deploy.

Fluxo alvo:

```
WhatsApp -> normalizar/autorizar + registrar histórico
         -> admissão limitada (não é transação do jogo)
         -> caso de uso via port HTTP privado
         -> aplicação -> domínio puro
                     -> port de persistência -> Datomic (tx + recibo + outbox)
         <- resultado confirmado do comando
         -> presenter/render -> port de entrega -> WhatsApp

Outbox confirmado -> poll / claim controlado -> consumidor -> entrega
                    -> ACK do evento (não de uma nova mutação)
```

O comando continua pedido de ação com precondições; o evento é fato ocorrido e já confirmado. Não publicar evento de sucesso antes do commit. Síncrono continua correto quando necessário para confirmação imediata; event-driven não equivale a colocar toda função numa fila ou iniciar novos serviços. A política A6 de manutenção, fencing e gate de escrita permanece independente e autoritativa.

## Primeira entrega (presente PR)

`scripts/lib/events/dispatch/fair-dispatcher.cjs` é primitiva reutilizável e isolada, sem imports no runtime. Default efetivo **não ativado**: nenhum env/config ou alteração em `core.cljs` e no adaptador. Um teste exercita a composição com a gate A6 real, a fila histórica e resposta sintética completa; não é teste E2E no WhatsApp nem no Datomic do dispatcher integrado. A fila histórica atual foi movida byte a byte para o diretório de dispatch, preservando export/require pelo wrapper legado. Tests integrados ao comando `test:resources`.

Contrato `trySubmit({ eligible, chatId, playerId, run, submittedAt?, deadlineAt?, signal? })`:

- Apenas contexto autenticado do adaptador pode declarar elegibilidade e fornecer chaves; DTO de usuário não é fonte confiável. `playerId` deve ser identidade canônica do motor, não LID/telefone escolhido pelo usuário nem hash de telemetria; sem prova, não admitir na nova fila. O módulo não autentica sozinho.
- Orçamentos iniciais **de experimento**: 4 workers, 32 simultaneamente aceitos (aguardando + executando), 8 por chat e 4 por jogador; idade máxima pré-admissão 2 s, relógio monotônico. Esses valores não são limite de produção, não são taxa por segundo. Não medir timeout de fila como garantia de escrita.
- FIFO por chat **e** por jogador canônico global. Cabeças de fila aguardam ambas as chaves; outros chats elegíveis avançam round-robin; um worker por chave. Não há bypass na mesma fila nem inversão entre chats de um jogador. A ordenação vale desde a admissão na instância, não entre processos ou antes de auth/histórico. Para transações multi-jogador/multi-chat e scheduler/outbox, manter caminhos originais até definir chaves completas/ordem; nunca paralelizar atualização da mesma batalha fora dos fences. A instância é process-local, não lock distribuído.
- Rejeita **antes da mutação** com razão fixa (limites, idade, cancelamento, fechamento, gate, inelegibilidade/invalidez). O chamador deve dar feedback explícito ao jogador antes de prometer execução e sem expor IDs. Não há fila invisível esperando vaga. Depois de aceitar, `completion` resolve/rejeita normalmente, inclusive erros ambíguos; não cancela, não descarta, não reexecuta, não gera operationId. Sem garantia de sobreviver a crash: a fila é volátil. Aceite em memória não é recibo durável do negócio.
- Opcionalmente adquire uma lease da gate A6 real **no aceite**, abrangendo fila, execução e toda entrega, e a libera exatamente uma vez ao terminar; manutenção não aceita trabalho novo e aguarda todos os aceitos. O callback `run` deve completar só depois das páginas/entrega ou falha definitiva. `close` impede novo, `drain` não cancela; timeout do operador permanece não-quiescente. Gate falha fechada. Em futura integração não adquirir segunda lease quando o core já detém a primeira: escolher um único dono e provar transferências/lifetime.
- Exceção síncrona, rejeição, métrica quebrada e trabalho que falha depois do commit não geram retry. Limite de idade/AbortSignal só antes de admitir. Trabalho travado ocupa slot até terminar; monitorar e bloquear admissão/manutenção se necessário, sem fingir interrupção segura.
- Contadores/snapshot sem ID de chat/jogador, taps limitados: ativos, aguardando, máximo, aceites, concluídos, falhas, motivos de rejeição fixos, tempo de espera médio/máximo, chaves retidas. Inativos são removidos; não acumula promises de caudas sem limite.

## Por que não substituir `enfileirar!` agora

Uma troca direta seria perigosa: fila atual mistura comandos e outbox por conversa, contexto autenticado é obtido dentro dela, resolução canônica do jogador deve ser provada antes da admissão, e o core já detém o gate de manutenção. Separar envelopes ou liberar a lease antes do último reply muda ordenação e quiescência; deixar um ramo legado fora da nova fila permitiria ultrapassagens. O slice não finge estar ativo. Integração futura necessita prova de classificação e ordenação conjunta, sem afrouxar controles A6.

## Contrato futuro de evento durável (proposta, sem migração neste PR)

Envelope versionado, mínimo e tipado por domínio:

```
eventId (estável e único), eventType (ex. pokemon.capture.resolved),
schemaVersion, aggregateType, aggregateId (interno),
aggregateVersion/sequence, occurredAt (commit confirmado),
operationId/correlationId, causationId, payload mínimo,
deliveryPolicy (destino lógico / finalidade; autorização revalidada na entrega)
```

- A mesma transação Datomic que muda estado registra recibo + fato outbox; se falhar ou for revertida, nenhum sucesso publicável. IDs correlacionados ao operationId e tipo/posição, sem timestamp aleatório de retry; não incluir telefone, mensagem original, token, credenciais ou dados desnecessários. Usuário/slot/fence e versão de agregado vêm do contrato do domínio; sequência de agregado é explícita e não substitui fencing.
- Um consumidor inicial single-owner, paginação/lease com CAS se vier concorrência, retry bounded com backoff/jitter e classificação de erro/transiente ou permanente. ACK idempotente somente após efeito efetivamente confirmado; guardar tentativas/nextAt/falha sem descartar eventos duráveis. Falha de um chat não trava outros; mesmo agregado preserva ordem. DLQ quarentena administrativa não equivale a ACK nem permite reprocessar cegamente.
- Inbox/receipt por (consumer,eventId) para deduplicação de efeitos internos; para envio WhatsApp há janela ambígua entre sucesso externo e ACK, não é exatamente uma vez. Persistir IDs de entrega onde possível, reconciliar antes de reenviar; residual duplicação explícita e procedimento humano. Nenhum replay dispara anúncio novo por engano. Eventuais anúncios continuam consentimento/controle específicos.
- Consumer não altera negócio diretamente sem caso de uso idempotente; mídia/presenter decoupled da transação: retry render/entrega nunca repete comando. Ordem de páginas e entrega por conversa são contrato próprio; evento e resposta de comando podem compartilhar chave/canal de sequenciamento.
- Outbox não é a fila de admissão em RAM; eventos do tipo notificação na base atual são migrados gradualmente, com leitura de legados e versão explícita. Não usar o HTTP/proxy como broker genérico. Testar rollback das migrações, reinício entre commit/claim/entrega/ACK, duplicatas, manutenção e conflito de fence.

## Etapas e critérios de aceite

1. **Fundação (este PR):** dispatcher isolado, estrutura organizada, wrapper de histórico idêntico e testes sem ativar.
2. **Inventário e classificador:** tabela de comandos que leem/mutam e chaves reais (chat, jogador global, save, batalha, raid, gym/território, trade/PvP multi-jogador, plataforma); mapear timers/eventos. Resolver identidade com prova de gameplay, não de telemetria. Somente consultas/ações single-aggregate elegíveis inicialmente; desconhecido continua no caminho original.
3. **Integração opt-in em staging:** coordenador único por chat para tráfego elegível, eventos e trabalho fora do pool, de modo a não ultrapassar ordem anterior; separar ingresso/history antes do limite sem transformar `pk bug` ou autorização. Preservar leases A6 do core (inclusive queued), respostas de overflow antes de mutar, registro/telemetria exatamente uma vez. Flag default OFF; desligar sem perder aceitos (drain). Testes reais do router/CLJS com mensagens sintéticas, bridge Datomic descartável, timeout, concorrência da mesma batalha, mesmo jogador em chats diferentes, auth, páginas, A6 shutdown/maintenance.
4. **Budget pós-commit:** workers de mídia e lookup externo limitados, prioridade a resposta textual e backpressure; medição p95/p99 por fase e tamanho/fila, cache consciente de memória. Nunca sacrificar confirmação de captura/batalha para acelerar render; manter ordem de entrega. Testar falha/timeout sem segundo TX.
5. **Outbox sequenciada e consumidor**: expandir gradualmente o contrato acima, sem substituir a fonte antiga até invariantes comprovadas. Migrações aditivas, provas pós-restart e replay sem efeito duplicado. Planejar autorização separada de implantação.
6. **Homologação/performance controlada:** usar o método #319, comparar mesma base/build/hardware/carga antes/depois; incluir mensagens reais simuladas no adaptador, entrega lenta, 30–60 min, congestionamento de um chat, produtores/consumidores, p95/p99, RSS/GC, idade máxima e backlog, isolamento de autorizações e ausência de perda. Depois validar transporte em grupo de teste autorizado. Meta inicial conservadora 3–5 cmds/s global, só ampliar com evidência; não extrapolar benchmark local.
7. **Opcional Kafka no futuro:** se backlog/replay, múltiplos processos/consumidores ou distribuição justificarem custo operacional, criar adapter de publicação/consumo para o mesmo contrato. Partição pela chave de agregado, consumer offset/receipts/idempotência, outbox Datomic continua fonte de verdade; monitorar lag. Sem Kafka, Redis ou serviço adicional agora.

Critérios mínimos antes de habilitar runtime: CI verde, nenhum comando/evento órfão em testes, preservação de operação/fence/receipts e ordem, nenhum falso quiescente, telemetria sem PII nem contagem dupla, ensaio/rollback da flag e autorização explícita do operador. Não prometer melhoria de latência sem benchmark da integração.

## Validação desta implementação

Executado em clone cloud descartável, Node v24, sem inicializar WhatsApp, VM ou base real:

- `node --test test/events/dispatch/fair-dispatcher.test.cjs test/odisseu-history-queue.test.cjs test/a6-maintenance.test.cjs test/a6-shutdown.test.cjs`: 33/33, incluindo 17 novos. Rajadas de 640 tarefas, 150 comandos com chaves mistas (sem sobreposição/inversão) e gate de manutenção real em memória com fila e timeout.
- `npm run test:resources`: 114/114. `npm run test:dashboard`: 54/54 (inclui fila histórica e telemetria).
- Comparação direta `cmp` confirmou a implementação de história byte a byte; wrapper exporta o mesmo módulo. O Dockerfile copia todo `scripts/lib` no estágio final, e o require CLJS não mudou.
- `npm ci` concluído. `npm run build` local bloqueado pela resolução DNS de Maven (`repo1.maven.org`, artefato `thheller:shadow-cljs:2.28.23`), não por erro compilador identificado. A compilação CLJS e validação da imagem ainda dependem do CI; não afirmar build verde até seu resultado. Não contornar a proteção de produção.
- Não executamos benchmark #319 antes/depois porque o dispatcher novo não está ligado ao entrypoint de mensagens; medir módulo isolado como throughput do bot seria enganoso.

## Seguimento

O [ADR 002 — piloto de ingresso justo em staging](adr-002-staging-fair-ingress.md) detalha a primeira integração limitada, provas de entrega e bloqueios para comandos mutáveis. Não autoriza ativação em produção.

**Atualização de paths:** os namespaces JVM/CLJS foram transferidos para a raiz `src/` no refactor documentado em [estrutura-repositorio.md](estrutura-repositorio.md). Os paths anteriores neste ADR são históricos; a decisão sobre eventos e manutenção continua válida.
