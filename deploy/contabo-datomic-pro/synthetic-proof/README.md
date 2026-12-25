# Prova sintética de replay Local → Pro (não é migrador)

Escopo exclusivamente descartável: JVM de origem **Datomic Local 1.0.301**
(Client API, storage :mem e nome UUID) e outra JVM **Datomic Pro 1.0.7745**
(Peer API, datomic:mem e nome UUID). Não aceita URI de banco, endpoint,
credenciais, storage de produção, dump real ou tarefa de manutenção. O
arquivo EDN é somente a amostra construída pelo modo de origem; não fornece
autoridade de migração ou publicação. Nenhuma rede é necessária depois de
resolver as dependências públicas oficiais.

Execução a partir deste checkout:

    # CLASSPATH_LOCAL deve conter com.datomic/local 1.0.301 e Clojure 1.12.1
    # resolvidos pelo Maven Central; não inclua Peer Pro nele.
    # PRO_DIR deve apontar à distribuição oficial Pro 1.0.7745 verificada.
    work="$(mktemp -d)"
    java -Xmx1024m -cp "$CLASSPATH_LOCAL" clojure.main \
      deploy/contabo-datomic-pro/synthetic-proof/replay.clj source-local "$work/source.edn"
    java -Xmx1024m -cp "$PRO_DIR/peer-1.0.7745.jar:$PRO_DIR/lib/*" clojure.main \
      deploy/contabo-datomic-pro/synthetic-proof/replay.clj target "$work/source.edn"

O código cria 9 transações reais, schema e fatos de aplicação, datas de 2020
(inclusive repetidas), identificadores opacos sem reescrita de string, refs
cíclicas criadas na mesma transação, ref à própria transação, recibos de
compensação na mesma transação, substituições cardinalidade-um, retrações e
retractEntity (entidade extinta), UUID, double finito, boolean, long e instant.
Origem: tx-range nativo em três páginas de 3, comparado com uma consulta
independente ilimitada e prefixo bootstrap observado antes da semeadura;
EAVT corrente/histórico e as-of independentes para cada t. Destino: mapa
injetivo de EID/atributos/ref-V/tx, entidades identificadas de sistema por
ident, tempids para entidades novas, datom integral na confirmação nativa
de cada transação, log nativo idêntico após inversão, corrente/histórico
e todos os 9 as-of idênticos no escopo das transações sintéticas.
A ordem é por t, não por relógio.

Em cardinalidade-um, o Pro gera automaticamente a retração na troca.
O replay evita repetir **somente o input** de retração redundante, se o
schema observado e os dois datoms de origem provam troca no mesmo e/a.
Nenhum datom de resultado é filtrado. Se a retração não for emitida, houver
datom extra, repetição ou diferença de tipo, o teste recusa. IDs são números
inteiros lógicos (Client pode devolver atributo Integer e Peer Long); só V
tipado ref é mapeado, valores opacos são preservados.

Resultado observado: 9 transações, 3 páginas, 38 IDs mapeados, 75 datoms
históricos, 59 correntes, 9 as-of; 12 negativos (compromisso alterado e
inconsistências re-hashadas), todos recusados. O compromisso SHA256 de EDN é
um compromisso **sintético**, não autorização assinada nem formato canônico
de exportação de produção. A prova não afirma identidade física dos números
EID, bytes do banco, genesis/sistema entre engines, nem migração de toda a
base real. Schema fixo sintético; cardinalidade dinâmica, exotipos, função de
transação arbitrária, regras de schema/partições, payloads que interpretam
EIDs embutidos em strings, registros de negócio e critérios operacionais
precisam de prova própria. A API Peer mem não prova desempenho, autenticação,
durabilidade, backup ou recuperação do transactor PostgreSQL remoto.
