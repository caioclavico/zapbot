# Replay em escala: integração sintética, sem autoridade de operação

O CI usa somente PostgreSQL/TLS e Datomic Pro descartáveis num runner GitHub
hospedado. O produtor Local cria 1.003 transações artificiais (schema novo,
entidades/referências, substituições, schema dinâmico), produz os frames
nativos v2, cifrados e autenticados pelo handoff destinatário já testado.
Não existe caminho de conexão a fonte real nem URI arbitrária. Não há
WhatsApp, VPS, dados reais, publicação ou chave de produção.

## Mapa incremental e compromisso

`disk_map.py`: mapa bijetivo indexado SQLite (`DELETE` + `synchronous=EXTRA`),
intenção durável antes de `GO`, aceite mesmo processo após relatório e log
nativo normalizados, SHA exato de frame, alocações e cadeia. A busca é por
chave, nunca relê toda a história por transação. Reinício com pending, falha
incerta, conflito de ID ou divergência de basis recusa: não há replay cego,
compensação ou recuperação automatizada. Verificação final/reabertura RO
faz uma passagem da cadeia e mapa com índices por sequência; não confere
por si só a verdade de transações externas. Benchmark sintético de 20 mil
transações / 40.002 alocações+mapeamentos em armazenamento temporário cloud
(pendente+aceite ~10,4s, scan final ~0,57s, reopen ~0,58s; ~16MB SQLite),
não é tempo de importação Pro ou VPS.

`streaming_peer.clj` valida cada frame, evolução de schema, identidade,
instante, duplicidade conhecida, datoms canônicos e compromisso do stream.
Primeira passagem tipada integral antes de qualquer criação/escrita no destino.
Gateway Peer nativo em processo separado: lookup de EIDs existentes por mapa
SQLite, `PENDING` → fsync → `GO` → uma transação → relatório + tx-range e basis
nativos verificados → `ACCEPT` → fsync → ACK. O pipe é binário, protocolo
numérico privado, sem persistência de frames ou logs plaintext. Um segundo
processo Peer read-only confere cada t do log e mapa. O CI deve provar a
integração real SQL antes de afirmar sucesso; não é executor operacional.

## Verificação de índices independente

`index_commitment.clj`: domínio `odisseu-index-source-order-v1` UTF-8 seguido
por NUL; para cada source EID numérico ascendente, datoms native EAVT do
escopo ordenados lexicalmente por `pr-str` de `[long e long a v long tx bool]`,
framing BE64 do comprimento UTF8, SHA-256 e count. Limites 100k rows e 64MiB
por entidade. Fonte mede current/history separadamente da exportação de log.
Destino itera EIDs mapeados do SQLite, consulta entidade alvo, mapeia inverso
ref/attr/tx/e, e compara os dois compromissos. Contagem independente do índice
native completo na faixa exata replayada garante cobertura (nenhuma entidade
omitida). Não se reordena por EID físico alvo. Não é prova de todos os as-of
na escala; #345/#347 testaram todos os as-of do fixture pequeno. O log exato
preserva o conteúdo histórico; validação ampla de as-of/semântica permanece
necessária antes de liberação real.

## Política de valores opacos (auditoria de código, sem dados)

A fixture admite somente attrs de teste conhecidos e strings sintéticas.
Não é seguro tratar todos os EDN/JSON/gzip como IDs físicos, nem reescrever
números por coincidência. Exemplos confirmados no código atual:

- `:battle/state-edn`, `:gym-occupation/team-edn`, `:enfermaria-bed/pokemon-edn`:
  `pokemon.domain.battle/encode-value-edn` usa EDN plain ou prefixo
  `odisseu.gz;` gzip/Base64. Snapshots são construídos por `->pokemon` e
  `slim-pokemon-for-battle`, com `:pokemon-key`, `:id-pokemon`, slots e stats;
  esses identificadores de negócio não são EIDs Datomic. Entretanto reservas
  e demais estado/contexto podem conter formatos históricos, logo não autoriza
  genericamente todo blob desta família. Decodificar com limites e verificar
  formato/consumidor efetivo e período da versão antes de promover.
- `:save/time-ginasio-edn` / `:save/time-liga-edn` contêm slots/índices de coleção
  (`profile_store/adjust-slots-many`), não números EID. Professor pending/cards
  usa chaves de negócio e `:id-pokemon` (`entry-from-pokemon`).
- `:pokemon/golpes-edn` é vetor de moves; `trade_store` usa `edn/read-string` e
  persiste `:golpes`, não referência física. `:trade/context-edn`,
  `:raid/ordem-edn`, `:raid/chefe-edn`, `:mission-event/data-edn` precisam de
  validação de shape histórico por escritor/consumidor.
- `:operation-receipt/summary` e `:platform.op/snapshot` são polimórficos; não
  aplicar allowlist global. Por exemplo `xp_reconciliation` registra
  `:pokemon-id` de negócio + níveis/residual/hash; platform `bugs/->persistivel`
  e `enquetes/->persistivel` registram campos de usuário/chat, votos, texto e
  timestamp (não EIDs). Outros recibos podem ter formato diferente.

Política futura: apenas refs **tipados no schema do t** são mapeados; strings e
escalares comuns são reproduzidos byte a byte, referências embutidas exigem
regra específica provada em código e no histórico. Se houver EID físico
embutido consumido pelo app, preservar original histórico e definir leitura
traduzida/prova semântica explícita, ou recusar. Nunca substituir por regex.
Nenhuma classificação acima substitui auditoria real autorizada do material
cifrado; valor opaco não resolvido impede promoção/release.
