# Fundação de plano sintético de replay (não operacional)

Modela somente dados artificiais em memória por funções puras Clojure. Não
importa Datomic, não abre storage/conexões, não executa transações nem produz
formas `:db/add` executáveis, não aceita URI, credenciais, arquivos ou CLI de
produção. Não modifica as provas #329/#333. Não é ferramenta de migração.

- `verify-pages`: páginas abstratas `{:start t :rows [{:t t :datoms [...]}]}`,
  cursor seguinte = 1 + último t, página terminal vazia no limite exclusivo.
  t pode ter gaps legítimos; compromisso e contagem independentes da amostra
  inteira impedem omissão/reordenação. T e tx entidade são distintos.
- `begin`: schema bootstrap observado na fixture (`:idents`,
  `:value-types`, `:cardinalities`) e mapa injetivo de EIDs de sistema.
- `next-plan`: consulta somente a próxima tx comprometida, deriva schema
  pós-t, novos EIDs/tx, representações simbólicas `[:new-entity ...]`,
  `[:new-transaction ...]`, `[:mapped ...]`, valores tipados. Ref tipada
  suporta ciclo/forward ref entre entidades com adição na mesma tx e ref
  à própria tx. Ident, tipo/cardinalidade de atributo existente não podem
  mudar. Recusa uso de atributo ainda não instalado, ref desconhecida,
  retraction anterior à criação, tuple/function/noHistory e tipo não
  permitido. Strings potencialmente serializadas/compactadas, chaves de
  EID ou tokens numéricos que coincidam com EID artificial são recusadas
  (conservador; não reescreve ou tenta interpretar payload).
- `accept-observation`: consome estritamente uma próxima tx, alocações
  abstratas exatas e observação alvo `{:t ... :datoms ...}` de origem
  sintética. Valida injeção/cobertura; inversão de E/A/typed-ref-V/tx;
  multiset por t igual, incluindo retractions, valores escalares e bits
  de double, datas e tx t crescente. Não deduplica saída. Único repetido
  aceito: formato nativo migração019 do #329, exatamente retract2/add1
  :operation-receipt/id / :db/unique identity→value com marcador
  `pokemon/019-operation-receipt-unique-value` na mesma tx e uma única
  ocorrência. Outros duplicados recusados.
- `complete?`: somente fila vazia, contagem esperada consumida.

A abstração é uma **verificação de observações sintéticas**, não prova
autoridade do caller, alocação real, relação física t↔tx, esquema real
completo ou reconstrução das formas de transação. Datas/IDs são
comparados logicamente; alteração de estado externo não é monitorada.
O compromisso SHA256 de EDN tipado é local de teste, não formato
assinado/autêntico de exportação. Bounds: 1024 tx, 128/page, 4096
datoms/tx, 65536 datoms no total, 65536 caracteres/string. Ainda
mantém páginas e o mapa completos em memória; produção requer
protocolo autenticado de fonte/paginação, streaming e mapa persistente,
prova de índices atuais/históricos/as-of e replay nativo separado.
Não há acesso a banco real, SQL, GCP, Contabo ou mecanismo operacional.

Teste local Clojure **1.12.1**, Java, apenas classpath Clojure/spec:

    java -Xmx256m -cp "$CLOJURE_ONLY_CP" clojure.main \
      deploy/contabo-datomic-pro/rehearsal-foundation/replay_plan_test.clj

Fixture: schema em t10, ciclo de ref e ref à tx em t15, atualização,
retraction e entidade extinta em t18; mapa permanece injetivo e
preserva EID extinto. Negativos incluem páginas, hash, alocação,
multiset, double -0.0/+0.0, t, tipo, ref, opaque e duplicado desconhecido.
Um fixture separado cobre multiplicidade nativa migração019.

## Planejamento agregado e envelope autenticado

Este PR de fundação tem **três componentes de teste, não um importador
operacional integrado**. Não existe entrada de arquivo de banco real, URI,
chave de produção, tarefa Compose, exportação ou mecanismo de cutover. Nenhum
segredo/host/dado real é necessário para CI.

1. `export_plan.clj` recebe observações abstratas de uma fonte paginada. O
   único adaptador Datomic fica em `test_export_plan.clj` e cria bancos
   Local :mem aleatórios novos; não aceita DB/path/URI externo. O caller
   fornece início explícito **após bootstrap que ainda deverá ser comprovado
   em fonte real**, basis final, schema por t e páginas com limite. Faz duas
   observações `tx-range` com tamanhos diferentes, valida cronologia, tipos,
   schema, txInstant, multiplicidade do caso conhecido 019, basis estável,
   início/fim completos, e compromisso SHA256 de registros EDN com
   comprimento delimitado. Não guarda histórico completo; mantém página,
   schema e transação limitada. O tamanho máximo observado por transação e
   páginas protege a rotina mas não garante RSS do driver ou tempo em
   produção. As duas paginações detectam omissão **diferencial**, não uma
   omissão consistente em ambas. A indexação nativa `current` e `history`
   é paginada separadamente em duas passagens e compromete a ordem, conta os
   registros pertencentes à janela e exige contagem histórica compatível
   com o log após tratar 019. Isso não prova igualdade integral log/índice
   nem verifica a identidade física. Paginação por offset pode custar
   bastante em base maior; medir em ensaio protegido. A saída é somente
   agregada, sem linhas/IDs/payloads; toda string continua semanticamente
   não classificada para importação: conta candidatos estruturados,
   compactados, numéricos e strings restantes; não reescreve nenhum valor.
   Não há exportação: `export-authority=false`, `release-authority=false`,
   `source-identity-verified=false`, `index-equivalence-verified=false`,
   `opaque-semantics-verified=false`.
2. `replay_plan.clj` é o modelo de observação descrito acima, com digest e
   representação simbólica próprios. O mapa permanece em memória em
   fixture limitada e não é um mapa persistente para produção. Ainda não
   produz uma tx Datomic nem usa o compromisso da rotina agregada como
   substituto de uma fonte autenticada.
3. `manifest.py` usa AES-256-GCM real (`cryptography==50.0.0`), nonces
   independentes por fragmento e manifesto e escopo/ordem autenticados.
   Exige chave aleatória nova por exportação, scope armazenado
   independentemente, cursor contínuo, comprimento e SHA256 individuais e
   da sequência inteira. Só retorna bytes se todo o envelope for válido.
   É uma abstração **em memória** de tamanho limitado (1 MiB/fragmento,
   16 MiB total); não gera/transporta chave de destinatário nem autentica
   identidade física ou autorização de ler um banco. A produção precisará
   de um formato interoperável e versionado com fragmentos incrementais,
   fsync/write-once e verificação antes da escrita em SQL. Não trate seu
   cursor como prova de cobertura do `tx-range`.

### Resultados em memória

Além dos 5 testes/34 asserções do plano simbólico e 7 testes (com subcasos
negativos) do envelope, o teste do agregado usa transações reais em
Datomic Local 1.0.301: schema dinâmico, ref, atualização, retract e payloads
estruturado/compactado; recusa drift da base, duplicidade, omissão de
paginação e diferença de contagem do índice. Reutiliza também apenas as
definições `need`, `f` e `app-seed!` do kernel #329, carregadas por SHA
exato (sem executar seu CLI), numa segunda base :mem com o fixture real de
domínio e 5 vitórias artificiais. No ensaio local: 73 transações, 2.046
datoms nativos, 2.045 registros históricos projetados, 1 duplicado 019,
1.675.237 bytes do **registro canônico interno de planejamento**. Duas
passagens de log e índices no agregado ~1,3 s em JVM aquecida; não mede
exportação/cópia/SQL/rede nem latência da base real. 3 testes/56 asserções
verdes. Nenhuma promessa de conclusão em 10 minutos.

    clojure -J-Xmx1536m -M deploy/contabo-datomic-pro/rehearsal-foundation/test_export_plan.clj
    clojure -J-Xmx256m -M deploy/contabo-datomic-pro/rehearsal-foundation/replay_plan_test.clj
    python3 -B -m unittest discover -s deploy/contabo-datomic-pro/rehearsal-foundation -p test_manifest.py

### Próximo passo separado (não execute a partir daqui)

1. Revisar uma ferramenta de fonte física que exige **somente cópia
   imutável previamente autorizada**, identidade e manifesto físicos,
   bootstrap/basis observado e agregado real limitado, nunca volume vivo.
   Medir tx/datom/bytes, memória, disco, opaque, tempo. Preservar originais.
2. Unificar wire format de tx tipadas, log e índice normalizados e prova da
   sequência completa com mapa persistente injetivo de EID/tx. Consumir
   streaming em fragmentos autenticados, chave do destinatário
   independente e transferir exclusivamente ciphertext por canal aprovado
   para storage privado separado. Não usar bancos sintéticos existentes.
   Qualquer tipo/schema/opaque EID não demonstrado permanece bloqueado;
   nunca inferir ou reescrever string pelo número.
3. Implementar replay nativo Pro isolado no banco novo e verificação
   independente RO da ordem/multiplicidade do log, schema, história,
   estado atual, compromissos de prefixo/as-of e refs. Numeric EIDs mudam;
   não renomear as provas de origem. Preservar a divergência XP conhecida
   no replay inicial; só eventual reparo **separadamente autorizado** no
   destino com histórico/identidade mapeados e auditoria estrita. O bug
   preventivo de writer também precisa revisão/promoção própria.
4. O ensaio real da cópia histórica requer autorização explícita para
   acessar/transferir dados privados, capacidade, retenção e alvo. Não
   representa o estado vivo: jogos continuam no GCP. Futura migração
   final exige autorização separada, origem congelada/basis definitivo,
   tail ou exportação completa verificados, um único escritor, rollback
   que não sobrescreve gameplay e sessão WhatsApp transferida uma vez.
   Nenhum desses passos é autorizado por esta PR.

## Fundação de leitor e checkpoint de destino (somente sintética, sem replay)

Auditoria da prova persistida #333 e da fundação #337: #333 demonstrou no
PostgreSQL/Pro isolado a fixture de 100 transações/541 mapeamentos, estado
corrente, história e as-of, mas o formato, mapa e log são específicos da
fixture e mantidos em memória. #337 valida o agregado de fonte e modela
replay simbólico e envelope autenticado em memória; não é importador real.
Este incremento liga as duas camadas de **leitura** e modela checkpoint
durável, sem disponibilizar um executor de `transact`.

- `import_stream.py`: contrato sintético independente e estrito vincula
  espécie de DB core/platform, digest identidade/prova de fonte/kernel,
  bootstrap e compromissos log/current/history, first-t/end-exclusive,
  contagens e bytes, e o nome/escopo de storage sintético separado e digest da identidade exata do alvo. A
  representação canônica inteira entra no AAD por `Scope.source_id`
  (SHA256 contrato), com cursor de **bytes**, 0 até o tamanho dos registros
  enquadrados. O cursor de fragmento não é continuidade de tx. Chave
  AES-256-GCM independente e aleatória por exportação continua necessária;
  não é distribuída nem recuperada aqui. Primeiro verifica todo manifesto
  autenticado, cada fragmento, nonce/ordem/hash e stream completo antes de
  disponibilizar um único registro. Segunda leitura reautentica cada
  fragmento por hash/nonce/tag do manifesto esperado, mantendo um único
  registro enquadrado em buffer. Qualquer drift, inclusive entre leituras,
  recusa. Nenhum plaintext persistido, nenhum leitor de arquivo/CLI ou
  callback de escrita. Um consumidor que não termina a segunda leitura
  não tem comprovante de replay; esse iterador não pode operar transações.
  Mantém limites sintéticos v1 (1 MiB/fragmento, 16 MiB total).
- `import_frames.clj`: decodifica comprimento positivo 8-byte big endian
  e EDN UTF-8 seguro `[t canonical-schema sorted-native-rows]` exatamente
  como o kernel de agregação desta revisão; só tags padrão Date/UUID,
  recusa trailing forms, tamanho/ordem/contagens divergentes, schema e
  tipo não admitidos. Recalcula bytes canônicos, digest enquadrado, t/tx,
  ordem txInstant e multiplicidade conhecida 019. Nenhuma linha/ID
  retornado por seu resultado, nenhuma transação, arquivo ou conexão.
  A prova não resolve semântica opaque nem verifica identidade/índices.
- `import_checkpoint.py`: modelo SQLite local privado para uma única
  observação hipotética por vez; contrato e target identity digest,
  system-map injetivo, genesis basis e mapa EID/tx persistidos. CAS por
  transação SQLite, journal_mode DELETE + synchronous EXTRA (3) verificados, incluindo sync do diretório ao remover journal, intenção pending antes de qualquer
  hipotético commit externo, alocações exatamente previstas e digest
  normalizado observado, mapa bidirecional injetivo. Readback por
  checkpoint verifica alocações, contagem, digest, ordem e basis
  estrutural. Após reinício com pending, não aceita a transação incerta,
  não retenta, não libera/limpa; falta reconciliação nativa independente
  futura. Mesmo resultado "complete" não é prova de Datomic ou autorização.
  O arquivo é somente uma fundação sintética privada, não evidência
  autenticada contra um adversário que consegue modificar toda sua
  estrutura. O adaptador não chama transator, SQL, API ou DB de destino.

Testes: fonte Local descartável gera dados tipados e o decoder confirma
exatamente o agregado; fixture Clojure determinística → AES-GCM Python
em fragmentos que cruzam registros → Clojure confirma bytes tipados;
negativas de adulteração, escopo, truncagem, ordem, readback, injeção e
pending incerto. Nenhum CLI operacional, Compose, chave real, cópia real,
VPS ou dados reais.

### O mínimo que ainda falta para um importador operacional

1. Envelope interoperável persistido incrementando chunks e manifesto
   autenticado com identidade de fonte/recipient, prova física de cópia
   imutável, bootstrap real e autorização explícita; verificação independente
   das duas passagens de fonte e da entrega por ciphertext, recursos, fsync e
   retenção. Os limites sintéticos não representam a base real.
2. Classificação semântica de opaque EIDs/payloads (não adivinhar nem
   reescrever strings pelo número); schema/engine e diferenças nativas
   inclusive 019 comprovados para o wire format revisado. Não inventar
   continuidade entre gaps legítimos de t.
3. Executor nativo Pro exclusivo em storage/banco novos e identificados,
   bootstrap/gênese real independente. Integrar o planejamento por tx,
   tradução E/A/ref-V/tx por mapa persistente, alocação real, tx report
   completo e checkpoint durável com reconciliação nativa quando o
   commit é incerto. O modelo atual não transforma frames em forms reais.
4. Verificador RO independente do log inteiro, índice current/history
   e prefixos/as-of. Hash EAVT ordenado da fonte não é automaticamente
   comparável ao índice alvo (EIDs físicos mudam); mapear inversamente e
   prover ordenação canônica/externa em disco e compromissos equivalentes.
   Não deduplicar/reconstruir fatos ou alegar sucesso pela contagem.
5. Prova autenticada de conclusão da importação, storage/IDs/bases alvo,
   origem congelada/fechada, fencing físico e aprovação de cutover. Nunca
   converter status sintético em lease de produção.

### Ensaio CI: destino SQL sintético real, sem autoridade operacional

`test_persisted_frames.clj` gera seis transações em Local `:mem` com
atributos definidos progressivamente, referência, substituição e retração,
com compromissos independentes EAVT atual/histórico e `as-of` cada t. O
harness Python cifra o frame exato AES-GCM v1, testa adulteração tardia,
autentica a totalidade e reconstrói os frames antes do processo Peer. Só
há nomes e valores artificiais fixos; nenhum arquivo de origem externo.
O artefato temporário de teste não é uma assinatura de origem/autoridade.

No runner efêmero usa o Compose já canônico PostgreSQL/TLS/transactor,
perfil base, projeto e armazenamento inéditos, a versão oficial fixada pelo
`prepare-build.sh`, DB exclusivamente `odisseu-synthetic-rehearsal-core`.
O importador usa **o mesmo tradutor Peer nativo de #333**, instala o schema
progressivo, preserva `txInstant`, resolve `tempids` e IDs de transações e
refs por mapa bijetivo. O callback de auditoria grava a intenção única
com fsync antes de cada transação, e o aceite só após multiset normalizado
exato e releitura do log nativo e basis. Uma exceção/queda retém checkpoint
pendente; não há retry nem caminho de recuperação/escrita alternativa.
A leitura independente em outro processo Peer com URI read-only e output
RO confronta log persistido, atual/histórico, cada `as-of` e mapa, além de
hash dos frames e recibos. Nenhum dado externo, nenhuma VPS, WhatsApp ou
publicação; o runner é descartável. Prova de integração somente quando
este CI focal concluir verde. A fixture permanece limitada a seis txs;
streaming v2, mapeamento completo de semântica opaca e prova real
operacional continuam pendentes. Não há autoridade de migração ou deploy.

### Handoff v2 → replay SQL sintético (sem arquivo de frames aberto)

A matriz de CI mantém o ensaio v1 independente e executa outro runner inédito
para v2. O mesmo fixture Local de seis transações usa o produtor nativo de
frames e a camada criptografada v2, com chave efêmera, checkpoints fsync,
envelope X25519/Ed25519 para destinatário sintético e leitor autenticado em
duas passagens antes de transmitir frames por stdin ao Peer. Nenhum arquivo
com transações em aberto é gravado: em disco somente spool/manifesto/envelope
cifrados, hashes/contadores, schema bootstrap sintético e recibos privados
sintéticos. O witness de origem contém compromissos **independentes** do
índice atual, histórico e cada as-of, não os deriva do log exportado; o
bootstrap nativo e o hash de schema do decoder são compromissos distintos.

O destino recebe no máximo 16 MiB de frames em memória, verifica integralmente
o decoder tipado e compromisso da fonte antes da primeira escrita, usa mesmo
tradutor e journal nativo de #345, compara a paridade de índices mapeados com
os hashes independentes; novo processo Peer read-only recebe novamente o
mesmo stream autenticado e verifica o SQL persistido e journal. Chaves do
ensaio não são persistidas. A igualdade de índices do **fixture** não prova
paridade de fonte real, nem resolve valores opacos, mapeamento em escala,
retomada de importação incerta, custódia operacional ou fencing. A execução
continua restrita a runner GitHub hospedado descartável, sem portas públicas,
VPS, dados reais, WhatsApp, deploy ou autoridade de publicação. Não declare
homologação até o CI específico v2 efetivamente passar.
