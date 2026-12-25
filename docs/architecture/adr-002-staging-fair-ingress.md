# ADR 002 — Admissão justa de consultas Pokémon em staging

**Estado:** implementação piloto, desligada por padrão; sem autorização de implantação. Complementa [ADR 001](adr-001-event-driven.md). Não é uma mudança de arquitetura completa nem comprovação de capacidade de produção.

## Decisão e fronteira

A queue `enfileirar!` do adaptador WhatsApp já é compartilhada entre comandos, notificações do outbox Datomic e eventos automáticos. O `core/on-message` já detém a lease A6 desde o ingresso até a conclusão. Uma segunda lease ou uma fila de comandos independente da fila de notificações teria risco de falso quiescente, inversão de mensagens e deadlock.

Portanto a primeira integração é somente de consultas públicas, sem mutação de jogador/save/batalha, em **staging explicitamente configurado**:

- `APP_ENV=staging`, `POKEMON_FAIR_INGRESS_STAGING=true`, allowlist estrita de remetentes não vazia e 1–8 grupos explícitos válidos. `ALLOW_ALL_GROUPS` deve estar falso. Flag ignorada em produção e development. Rota de gameplay JVM configurada, não Cassandra.
- Apenas mensagens de grupo `@g.us` autorizadas pelo core/router, remetente PN `@c.us` numérico, identidade estável da mensagem, sem `fromMe`: `!pk ajuda`/`help`/`?` sem outros args, e `!pokedex`/`!dex`/`!pdx` top-level (ficha pública, não coleção). LID não é inferido a partir de dígitos. Demais comandos seguem fila original, **sem afirmar limite global do bot inteiro**. PN é a chave de remetente do piloto; não prova identidade canônica multi-alias de jogador para escritas. Nenhuma abertura de raid, captura, batalha, inventário, recompensa, missão, troca ou save entra no pool. Nem o help de tópicos.
- `scripts/lib/events/dispatch/staging-ingress.cjs`: adaptador do dispatcher, sem gate próprio, timestamp monotônico em WeakMap da mensagem, 2 workers, 12 consultas outstanding, 4 por chat, 2 por PN; idade máxima 2 s antes da admissão. Seleção round-robin de chats e FIFO de PN entre consultas elegíveis. Uma consulta admitida aguarda o tail anterior da mesma FIFO, incluindo evento/consulta legada, e publica o seu próprio completion como tail imediatamente. Comandos/eventos posteriores da mesma fila aguardam esse completion, inclusive páginas. A reserva nunca expira depois de aceita, não há repetição automática e não há fallback de consulta recusada para a fila legada.
- Mensagem explícita de sobrecarga/expiração, coalescida em uma única notificação pendente por chat, na mesma FIFO: um burst não gera uma notificação por consulta recusada. Todas as consultas recusadas são descartadas **antes** de chamar `contexto-pedido`/handler; histórico e telemetria de recebimento/roteamento originais permanecem. Notificações de recusa não contam como trabalho aceito. A janela mantém a lease do core para cada mensagem recebida até a resposta compartilhada. Isso limita a fila elegível, não as mensagens recebidas pelo core/WhatsApp nem a fila histórica/legada. No piloto há no máximo oito notificações de sobrecarga simultâneas (grupos explícitos). O estágio de manutenção continua com comportamento existente de aviso direto para ingresso recusado, sem liberar trabalho aceito.
- Há um custo de segurança: worker pode aguardar tail legado anterior, reduzindo paralelismo; não se deve fazer bypass da FIFO ou separar entrega de gameplay nesta fase. A ordem de registro histórico por chat é a mesma do core; entrada de grupo com ID confirmado não introduz consulta assíncrona de metadados. Ainda não garantimos ordem global de eventos físicos recebidos por outros caminhos (LID ambíguo/autorização assíncrona).
- A implementação Promesa 12 distingue `p/resolved` (valor já resolvido mesmo quando o valor é outro thenable) de `p/promise` (coerce/aguarda). A regressão da rota real com uma Promise de `Message.reply` mantida pendente provou que `p/resolved` no texto podia antecipar o fim da operação/recibo. O piloto usa `p/promise` **somente com flag ativa**, no histórico do core e em toda entrega textual da FIFO compartilhada, inclusive eventos legados, para não ultrapassar trabalho anterior. Fora desta flag os dois caminhos continuam exatamente nas operações anteriores. A revisão/correção abrangente para produção merece PR separado, com autorização e regressões das escritas/outbox; não habilitar o piloto como paliativo.

## Validação

No Mac ARM64, Node v22.23.3, Java 21, sem iniciar o WhatsApp ou conectar Datomic/VM:

- 21 testes Node do dispatcher/adaptador (fairness, FIFO entre predecessor de evento e consulta, página 1 antes de página 2, chat independente, overflow, idade, erro, manutenção real, drain, limite/coalescência etc.).
- Compilação `shadow-cljs compile test` e 280 testes CLJS / 1771 assertions, zero falhas, incluindo a nova fixture `core/on-message → router → pokemon/whatsapp/adapter → presenter` com mensagens e reply sintéticos. Usa gate A6 real em memória, histórico, notificação anterior da FIFO e resposta deliberadamente pendentes, autorização real da rota com allowlist de fixture, nenhum recibo antes da entrega, recusa de PN acima do limite, outro grupo progride, nenhum recibo da recusa, manutenção nega entrada nova e apenas fica quiescente após todas operações aceitas. Não aciona Datomic: somente ajuda pública não toca jogo; cliente JVM stub é intencional e falharia se um handler escrevesse. Notificação anterior exercitada também pelo `entregar!` real e lease de fixture; páginas no modelo Node da FIFO, não no poller Datomic real; testes existentes CLJS passam sem flag.
- `npm run test:resources`: 118/118. Release build e imagem no CI complementam a verificação; não declarar resultado antes do CI.

### Ensaio de fila, não de throughput do bot

`node scripts/benchmark-pokemon-fair-ingress.cjs 3`: 3 segundos a 1/3/5/10 consultas/s, 8 grupos/32 PNs sintéticos, mesmo apresentador `formatHelp`, atraso artificial de entrega de 40 ms. Baseline é modelo de FIFO por chat **aguardando entrega** (não a falha de Promise legada), versus mesmo modelo + pool real. Ambos sem JVM ou transporte WhatsApp. p95 em ms apenas de aceitos (amostra pequena, p99 pouco significativo):

| Oferta | FIFO completados/rejeitados | FIFO p95 | Piloto completados/rejeitados | Piloto p95 |
| --- | ---: | ---: | ---: | ---: |
| 1/s (3) | 3/0 | 41,71 | 3/0 | 42,61 |
| 3/s (9) | 9/0 | 41,41 | 9/0 | 41,90 |
| 5/s (15) | 15/0 | 41,36 | 15/0 | 41,53 |
| 10/s (30) | 30/0 | 41,33 | 30/0 | 41,37 |
| rajada 160 | 160/0 | 782,66 | 12/148 | 247,77 |

Na rajada a FIFO chegou a 160 outstanding, 8 ativos; piloto 12 outstanding, 2 ativos, 8 avisos coalescidos; todos os 12 aceitos completos. O menor p95 após rejeitar 148 **não é aceleração do bot**. É backpressure e controle de memória/trabalho. Nos ritmos baixos nenhum concorrency gain foi demonstrado (40 ms < intervalo de chegada). O benchmark #319 cobre gameplay real Datomic, mas passa diretamente pela bridge/presenter, fora desta admissão de consultas públicas; repeti-lo como “antes/depois do dispatcher” seria inválido. Não inferir capacidade da VM, WhatsApp, CPU/JVM ou múltiplos jogadores desta amostra. A próxima comparação deve incluir caminho real elegível, bridge e transport simulado com carga mista após validar a classificação de domínio e a identidade PN/LID canônica. Um benchmark de 30–60 minutos e envelope de capacidade são etapas separadas.

## Próximas fases / condições para ativar

- Mover gradualmente todos os fluxos que competem por chat para um único coordenador com registro da ordem dos eventos; não introduzir concorrência de estado antes da prova canônica de PN/LID e chaves de todos agregados (batalha/raid/save/participantes). Provar que operações entre chats envolvendo mesmo jogador ou raid não invertem nem duplicam transações, inclusive recuperação e retry ambíguo. LID permanece no caminho original nesta versão.
- Expandir o outbox Datomic durável e os contratos de evento pós-commit; ordenar consumidores, preservar receipt/fence e confirmação de entrega. Separar workers de mídia e lookup somente após essa prova.
- Expor métricas agregadas do `snapshot` (aceitos, recusas, idade, profundidade, latência), sem IDs/PII nem duplicar a telemetria de transporte. Nesta versão snapshot é diagnóstico local do piloto/teste, não publicado como novo indicador de produção.
- Testar rollback da flag via drain/restart controlado com cliente de teste e conta/grupos explícitos, CI verde, provar que a manutenção bloqueia novas operações e espera aceitas. No presente PR não foi realizado esse teste operacional nem deploy. Flag não é alterada na VM. Kafka continua opcional futuro, sem novo broker/cache.

**Atualização de paths:** os namespaces JVM/CLJS foram transferidos para a raiz `src/` no refactor documentado em [estrutura-repositorio.md](estrutura-repositorio.md). Os paths anteriores neste ADR são históricos; a decisão sobre eventos e manutenção continua válida.
