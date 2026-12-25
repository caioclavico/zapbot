# Prova de histórico sintético real do Odisseu — Local → Pro

Não é migrador nem prova de base de produção. Checkout isolado do código de
desenvolvimento; somente entidades artificiais. Não aceita URI, host,
credenciais, volume real nem banco externo. Origem Datomic Local **1.0.301**
(:mem), destino Datomic Pro **1.0.7745** (Peer :mem), JVMs separadas.
Dependências públicas oficiais previamente resolvidas; não usa rede na
execução. Nenhum dado sai do computador.

## Rodar

Na raiz do checkout, com Java 21, o classpath oficial de Local/Clojure 1.12.1
resolvido isoladamente e a distribuição oficial Pro verificada:

    app_cp="$(python3 -c 'import re,pathlib; print(":".join(re.findall(r"\"([^\"]+)\"",pathlib.Path("deps.edn").read_text().split(";; Host canônico")[0])))')"
    work="$(mktemp -d)"
    java -Xmx1536m -cp "$app_cp:$CLASSPATH_LOCAL" clojure.main \
      deploy/contabo-datomic-pro/synthetic-history-proof/history.clj source "$work/history.edn" 30
    java -Xmx1536m -cp "$PRO_DIR/peer-1.0.7745.jar:$PRO_DIR/lib/*" clojure.main \
      deploy/contabo-datomic-pro/synthetic-history-proof/history.clj target "$work/history.edn"

Escala sintética 0..100 vitórias reais via porta da aplicação, padrão 30.
Usa os seeds existentes de teste XP histórico/compensação e Professor
Carvalho, apenas substituindo a construção de conexão por uma única
conexão Local descartável. Esquema/migrações, reconciliação, envio,
confirmação, uso de cartão e registro de vitória executam código real.
Compensação histórica e Professor são caminhos em treinadores sintéticos
distintos na mesma base; isso não identifica a linha real da produção
nem prova a sequência incidente do mesmo Pokémon. Não testa reconstrução
de custódia de ginásio, e não executa auditoria histórica de XP pela Client
API sobre Pro; a igualdade demonstrada é do log/índices nativos Peer.

## Invariantes

- Captura bootstrap anterior à semeadura, tx-range real completo depois,
  páginas de no máximo 17 por t, compara com consulta independente ilimitada;
  preserva ordem e instants mesmo quando iguais.
- Esquema dinâmico por t, ident/valueType/cardinality observados via as-of.
  Recusa transformação dos tipos/cardinalidade/ident já instalados e tipos
  não suportados, tuplas/funções/noHistory. Migração 019 real muda
  unique identity→value: a origem emite *duas* retrações iguais no log
  nativo, uma no índice. Aceita exclusivamente esse formato ligado ao
  marcador pokemon/019-operation-receipt-unique-value, exatamente uma vez.
  Reconstitui o input de retração + adição uma única vez e exige multiset
  nativo Pro idêntico, sem descartar nenhum datom de saída. O índice de
  histórico é conferido separadamente. Outros duplicados/schemas recusados.
- Mapeamento injetivo E/A/ref-V/tx; ident do sistema obtido do bootstrap,
  novos IDs pelo resultado de tempids; inversa mantida por transação.
  ID físico não é preservado. Tipo long lógico admite Integer ou Long
  de transporte (não coage outros escalares). Strings são opacas e
  comparadas integralmente. Relatórios e log nativo do Pro iguais em cada t,
  incluindo multiplicidade; índices EAVT corrente/histórico equivalentes;
  provas SHA256/contagem para cada as-of reconstruído e conferido. O
  hash EDN é compromisso de teste, não formato canônico/assinado real.
- Detector estático separado: EDN/JSON e prefixo compacto odisséu, procura
  chaves de EID e inteiros/strings decimais que coincidem exatamente com
  EIDs sintéticos (não números de sistema pequenos). Controle artificial
  plain+compacto distinto das métricas de aplicação usa codificador e
  decodificador reais de batalha. Nunca altera string. Coincidência não
  prova semântica, ausência sinalizada não prova segurança de todo payload,
  Base64/gzip apenas amostras sintéticas controladas; para dados reais é
  preciso decodificação limitada e revisão dos formatos/proveniência.

## Resultado e limite

O ensaio inicial com 30 vitórias reais produziu 100 transações (98 de
aplicação e 2 de controle), 6 páginas, 540 mapeamentos, 2.295 datoms no
histórico, 1.957 correntes e 100 as-of; 12 negativos recusados; Local
14,85s de processamento e Pro 10,53s (~12,75s de processo Pro). Artefato
sintético ~2,65 MB. Na versão final (controle compacto + verificações
adicionais): 100 tx, 98 de aplicação, 6 páginas, 541 mapeamentos, 2.296
datoms históricos, 1.958 correntes, 100 as-of, 16 negativos recusados.
Local 13,48s, Pro 12,81s de processamento. EDN 2.647.161 bytes. Detector
de aplicação: 298 strings, 15 estruturadas, 0 não parseadas, 0 chaves ou
coincidências de EID; os dois controles separados (plain/compacto)
detectaram cada classe esperada 2 vezes. Heap configurado 1,5 GiB,
somatório observado dos picos dos pools de heap Local 407 MiB, Pro 480 MiB
(aproximação superior, não RSS simultâneo). Esses números são somente do
ensaio local, não extrapolação de tempo ou capacidade da produção.

O algoritmo mantém mapas e prova de schema por transação; a enumeração
completa EAVT/as-of nesta amostra é pequena. Uma base real exige medição,
limites, processamento streaming e prova de equivalência, armazenamento
persistente/autenticado do mapa, política para payloads com EIDs e exceções
de schema/engine, além de backup e teste de durabilidade/autenticação/
recuperação no transactor PostgreSQL. Nenhuma autorização de migração,
pause, exportação, apply ou publicação é concedida por este ensaio.
