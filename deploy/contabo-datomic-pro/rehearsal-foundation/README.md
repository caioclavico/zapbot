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
