# Prova nativa de backup/restore Datomic Pro (somente sintética)

Complementa #326 (infraestrutura), #328 (ports reais e migrações) e a prova
de replay histórico. Não é uma rotina de produção, não ativa perfil novo,
não executa automaticamente, não altera Compose ativo e não transfere
dados reais. A composição canônica de staging continua única.

## Evidência observada — 25/12/2026

Na VPS de homologação dedicada (PostgreSQL 17, Datomic Pro 1.0.7745,
Client-Pro 1.0.91 e Java 21, rede interna), a base **odisseu-synthetic-app**
tinha apenas a fixture real de TrainerStore do #328. O backup nativo
e a restauração foram feitos com o utilitário da distribuição Pro,
em outro armazenamento PostgreSQL, volume distinto e TLS/credenciais
novos. Nenhuma sessão WhatsApp, DB de produção ou porta publicada.

- Fonte verificada no basis t 1104; comando nativo de backup exit 0;
  list-backups retornou exatamente esse t. Verificação de todos os
  segmentos (read-all=true) exit 0, sem segmentos faltantes/ilegíveis.
- Consulta direta à cópia nativa em modo somente leitura comprovou
  paridade da fixture: um treinador fictício, saves A/B, saldo 17/0,
  save B ativo, receipt hash/canal/tipo e histórico assert/retract/novo
  assert. Manifesto SHA-256 e arquivo criptografado local com HMAC;
  hash do tar descriptografado idêntico ao tar original.
- Restore nativo exit 0 em armazenamento PostgreSQL vazio e distinto;
  leitura direta do destino somente leitura e conexão Peer normal
  confirmaram t e paridade completa. A etapa de inicialização do gateway
  Peer Server recusou inicialmente; não houve nova restauração. A
  continuação com o mesmo volume e novo processo independente do gateway,
  seguida de health e Client-Pro verify, passou.
- Marcadores finais observados: `RESTORE_NATIVE_normal=0`,
  `RESTORED_NATIVE_NORMAL_PARITY_PASS`,
  `RESTORED_DIAGNOSTIC_PEER_HEALTH_PASS`,
  `RESTORE_CLIENT_VERIFY_EXIT=0`,
  `NATIVE_SYNTHETIC_BACKUP_RESTORE_PASS`,
  `SOURCE_SYNTHETIC_STACK_RESTORED_HEALTHY`. A stack fonte voltou com
  os mesmos containers/volume; destino preservado parado. Não atribuir
  causa raiz ao primeiro gateway: o diagnóstico não confirmou o motivo
  da recusa; a prova posterior demonstrou funcionamento.
- Evidência desta execução sintética, não medição de capacidade de jogo,
  não restauração off-site, não migração Datomic Local→Pro nem release.

## Runner e procedimento reproduzível sob autorização

`native.clj` é o runner exato usado na prova do backup/restore nativo,
restrito ao nome e à fixture acima. Não está no classpath normal. Utiliza
a API oficial `datomic/-main` em processo; não montar URI com senha em
argv, não ecoar stdout/stderr bruto do comando. O CLI nativo chama
System.exit; combinar exit code *e* comprovação semântica. O runner
`peer_gateway.clj` é a entrada usada no processo fresco do gateway
restaurado (sem conexão Peer prévia no mesmo JVM). Não é um launcher de
produção; usa apenas nome fixo e secrets internos.

1. Pré-checagem: SSH/host novo verificado, Compose canônico e labels
   exatos, somente stack sintética conhecida ativa, Pro/PG imagens
   imutáveis verificadas, fonte saudável, fixture #328 exit 0,
   nenhum outro teste/backup concorrente. Reservar disco e memória,
   criar claim root privada de uso único, recusar qualquer alvo existente.
   Não copiar DB, sessão ou configuração real.
2. Montar runner e diretório de prova separados, root privado no host,
   apenas UID do container autorizado a escrever. Segredos PostgreSQL
   e CA em mounts RO de escopo específico; rede storage interna.
   Processos Pro sem root/capabilities, filesystem RO/tmpfs, memória 3 GiB,
   heap 2 GiB, pids/CPU limitados. Pausar apenas Peer sintético fonte,
   mantendo PG/transactor durante backup. Verificar MemAvailable
   ≥5 GiB antes do job. Não executar outros QA em paralelo.
3. Rodar jobs desacoplados e limitados, retendo container/exit status,
   com imagem Pro pinada e classe `clojure.main -i bin/bridge.clj
   /native.clj MODE`. Ordem: `source`, `backup`, `list`,
   `verify`, `inspect`. Source captura t e paridade, list exige
   exatamente o mesmo t, verify usa read-all=true, inspect conecta
   exclusivamente ao snapshot do backup. Para backup/restore, exigir
   exit 0 e resultado nativo `:succeeded`; para verify, exit 0
   e mapa do t exato com total>0, missing-segments #{} e
   unreadable-segments (). Filtrar apenas essas saídas fixas em processo;
   não guardar log bruto, URL, senha ou environment.
4. Manifestar todos os arquivos nativos com SHA-256, preservar backup
   nativo RO e gerar cópia tar criptografada (AES-256, PBKDF2 e
   HMAC-SHA256 independente; segredos root 0600 em arquivos separados,
   nunca argv). Comparar o hash do tar após descriptografia com o
   original. Guardar manifest/code/image/t/exit/status da prova, sem
   dados reais ou valores secretos no Git. Mesmo host e chave no mesmo
   host não constituem disaster recovery; não apagar cópias.
5. Só depois de backup verificado, parar sequencialmente Peer, transactor
   e PostgreSQL da stack **sintética fonte** (preservar IDs e volume).
   Criar volume PostgreSQL de destino distinto, redes storage/clients
   internas distintas, mesma versão/digest PostgreSQL e esquema KVS
   com role mínima, TLS e segredos novos. Confirmar tabela KVS vazia
   e destino sem transactor/Peer ativo. Não usar storage fonte como
   destino de restore. Guardar destino e fonte mesmo em falha.
6. Rodar `restore` com backup montado RO, t fixado, conectando somente
   à rede storage destino e segredos destino. Exigir exit 0 e
   `:succeeded`. Conectar diretamente ao banco restaurado em leitura,
   comprovar paridade t/dados/receipt/histórico. Iniciar transactor
   destino, confirmar TLS e conexão lógica normal (TLS sozinho não basta);
   em JVM independente iniciar gateway fresco com `peer_gateway.clj`,
   alias privado app-peer, outro conjunto de credenciais dedicado.
   Health 2xx, depois executar fixture #328 `verify` (sem bootstrap,
   sem migrações, sem nova recompensa), exit 0. A prova não permite
   repetir restore ou reset se gateway falha: preservar storage e
   diagnosticar separadamente.
7. Sempre parar somente tarefas etiquetadas de destino em ordem
   QA→Peer→transactor→PG, preservar volume/backup. Em finally (inclusive
   timeout/falha), restaurar fonte PG→transactor→Peer pelos mesmos
   IDs, confirmar PG healthy, sessões TLS e health Peer. Nenhuma
   porta pública, nenhum WA. Se falhar saúde ou identidade, interromper
   e diagnosticar; não rerodar operação. Gerar os dois marcadores de
   sucesso apenas quando os critérios forem verificados.

Recursos: backup/restore ≥ heap do transactor, execução sequencial das
stacks para respeitar 12 GB; reserva antes de cada JVM/QA e timeout por
etapa. O script interativo original foi específico ao host e à prova,
não faz parte do Compose padrão nem deve ser acionado por CI. Nenhuma
integração de produção, mudança de flag ou custo novo.

Fontes oficiais: [Backup and Restore](https://docs.datomic.com/operation/backup.html),
[Read Only Connections](https://docs.datomic.com/operation/read-only.html),
[Peer Server](https://docs.datomic.com/operation/peer-server.html).

## Gate seguinte: composição real da aplicação e migração

O #328 comprova o TrainerStore real com Client-Pro e migrações, não o
runtime HTTP/WhatsApp. O entrypoint `odisseu.bridge.http-server/-main`
em `src/clj/odisseu/bridge/http_server.clj` ainda chama
`persistence/runtime-client` e `ensure-db!` Local, exige marker de
manutenção acoplado ao diretório Local e tem guardas A6. Não trocar o
server-type globalmente nem simular a prova de exclusividade Local.
Propor composition root **separado e explícito** de Pro, selecionado
apenas em perfil de staging: conexão fixa/verificada, pré-provisionamento
DB Pokémon e plataforma por mecanismo oficial, migrations versionadas
controladas, ports/stores reais e `bridge/start!` com token e gate de
admissão/drain próprios, estado operacional durável e validação de
exclusividade equivalentes. Usar a Compose canônica, rede storage→Peer
interna, rede bridge/Node privada, nenhuma porta pública, montagem
mínima de segredos, nenhum volume Local/live. Compatibilidade de
plataforma e sweeper/outbox deve ser demonstrada, flags mutantes OFF.

Primeira aprovação: JVM HTTP real isolada com transporte sintético,
testes autenticação/negação, consultas, transações, fence/idempotência,
outbox/ack, manutenção drain/restart e falha/repetição. Depois Node
event dispatcher com adaptador de transporte falso (sem sessão WA),
rotas reais, ordenação e throttling, recibos, crash/replay e métricas
de latência/memória; não confundir modelo de fila com capacidade real.

Migração Datomic Local→Pro usa prova lógica/replay, **não** esta cópia
nativa Pro→Pro. Exige aprovação específica do usuário para ler/copiar
dados reais: identificar versão e storage fonte; backup/restore
verificados e extração de snapshot isolada, sem segredo ou sessão WA;
mapear e validar histórico/schema/identidade/refs/recibos, quarentena
de ambiguidade e comparação de contagens/compromissos, ensaio com
dados sintéticos prévio, capacidade e plano rollback. Somente após
homologação aprovada, janela protegida de freeze/drain e cópia final
consistente, impedir dois writers/duas sessões WA; provar saúde e
reabilitar tráfego em ação separada. Não prometer rollback sem
estratégia de reconciliação de escritas após cutover. A fonte atual
permanece independente até decisão explícita; nenhum DNS/WA/deploy
está autorizado por esta prova.
