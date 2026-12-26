# Pro: fixture HTTP privada e transporte sintético

Esta prova opt-in não é uma configuração de produção. Não modifica o composition root Local,
o Docker Compose canônico, o WhatsApp, flags de jogo nem os bancos sintéticos existentes.

- Usa o Client API oficial, dois bancos **pré-provisionados exclusivamente para esta prova**,
  `odisseu-synthetic-http-pokemon` e `odisseu-synthetic-http-platform`, via
  `bridge-peer:8998`. Não cria bancos, não aceita URI/nome do chamador nem usa fallback Local.
- A bridge e o Node executam na mesma rede/namespace privada, HTTP somente em loopback
  com porta efêmera; não configurar publicação de porta. O transporte é um simulador em
  memória, não importa WhatsApp nem envia mensagens.
- O armazenamento de estado dedicado `/staging-state` deve ser exclusivo, com permissões
  privadas e **nenhum outro cliente com acesso aos dois DBs**. O lock cooperativo e o marcador
  durável ligam os bancos distintos, fases e recibos de migração; não substituem a prova
  de exclusividade física de um ambiente de produção. Falha/interrupção não autoriza repetir
  a fase inicial nem reassociar bancos. Tokens HTTP e manutenção independentes.
- A abertura usa as rotas autênticas de manutenção da bridge; testa 401, negação de
  mutação congelada/entre fases, drain/freeze, idempotência de trainer e starter kit,
  leitura de recibo restrita ao ator, estado de plataforma e replay, entrega simulada
  com falha seguida de leitura do mesmo outbox, ACK idempotente. Reinício verifica
  estas evidências pela bridge, sem novas transações de migração/dados.
- Inicialmente o jogo recebe apenas IDs sintéticos fixos; uma agenda sintética prepara
  um evento de raid e é logo desativada. O tick automático da bridge fica desligado.

## Teste local

Executar a partir da raiz do depósito, com Java/Clojure e Node:

```sh
clojure -Sdeps '{:aliases {:synthetic-http-test {:extra-paths ["deploy/contabo-datomic-pro/http-fixture"] :main-opts ["-m" "odisseu.staging.http-proof-test"]}}}' -M:synthetic-http-test
```

A regressão usa Datomic Local descartável, duas conexões distintas, bridge e cliente
Node reais, e reconexão/novo servidor após congelamento. O teste confirma que o
basis-t de ambos os bancos não muda durante a verificação de reinício.

## Contrato de homologação Pro (não executar contra produção)

Cada nova execução requer revisão de orquestração, prova de capacidade e exclusividade dos
dois bancos novos, Peer Server dedicado, rede privada, state volume e um comando
operacional autorizado separadamente. Não expor acesso ao Peer Server nem reutilizar
os DBs da prova de TrainerStore, de restore ou de replay histórico.

Com imagem isolada que inclui Node, raiz do depósito, fontes e dependências fixadas,
as fases são JVMs separadas. Variáveis `APP_ENV=staging` e
`ODISSEU_PRO_HTTP_FIXTURE=1` são obrigatórias; os quatro arquivos de segredo de
64 dígitos hexadecimais em `/run/secrets` são `bridge_peer_access`,
`bridge_peer_secret`, `bridge_http_token` e `bridge_maintenance_token`.
O estado privado é preservado entre fases. Exemplo somente do entrypoint:

```sh
clojure -Sdeps '{:aliases {:synthetic-http {:extra-paths ["deploy/contabo-datomic-pro/http-fixture"] :main-opts ["-m" "odisseu.staging.http-proof"]}}}' -M:datomic-pro-staging:synthetic-http initial
# Após êxito e encerramento comprovado, outro processo, mesmos DBs e state volume:
clojure -Sdeps '{:aliases {:synthetic-http {:extra-paths ["deploy/contabo-datomic-pro/http-fixture"] :main-opts ["-m" "odisseu.staging.http-proof"]}}}' -M:datomic-pro-staging:synthetic-http verify
```

Prova local isoladamente não demonstra execução real contra Pro, reinício de contêiner, recuperação
de envio externo, migração Local→Pro, sessão WhatsApp, autorização de tráfego real
nem cutover. Nenhum desses passos fica automaticamente habilitado.

## Source package reproduzível e evidência Pro (25/12/2026)

A preparação lê o commit Git exato (somente arquivos rastreados do escopo
permitido; nunca os arquivos locais, segredos, sessões ou bancos):

```sh
python3 deploy/contabo-datomic-pro/http-fixture/package-source.py "$(git rev-parse HEAD)" /tmp/http-source.tar.gz
```

O pacote contém obrigatoriamente o `deps.edn` canônico da raiz, fontes JVM,
migrations, cliente Node HTTP e a fixture. Gera manifesto SHA-256 por arquivo
e do pacote. Não sobrescreve saídas; o CI exige duas construções idênticas.
Antes de qualquer marker ou TX, a fixture valida a raiz, lê todas as
migrations e verifica fontes Node necessárias.

**Evidência sintética real (isolada; não equivale a produção):**

- A execução original de uma cópia com 351 arquivos sem `deps.edn` chegou
  aos bindings dos dois DBs e à metadata de migration Pokémon, mas recusou
  antes da primeira migration. A reprodução SQL/TLS local confirmou a
  exceção exata da raiz ausente; adicionar apenas o arquivo canônico fez
  inicial e verificação em JVMs independentes passarem no Pro real.
- Na Contabo, uma nova dupla sintética exclusiva final foi criada, preservando
  os cinco bancos anteriores. A fase inicial V8 completou com código 0 e
  `SYNTHETIC_NODE_HTTP_PASS initial`: autenticação, 503 congelado, trainer,
  replay de recibos, plataforma, outbox, ACK e freeze.
- A tentativa V8 de verificação após restart terminou com código 2 no grupo
  `auth_and_frozen`. Não se inferiu a causa nem se repetiu a inicialização.
  Sua evidência e marcador foram preservados.
- A V9 independente usou Peer SQL estritamente somente leitura, cópia privada
  do marcador congelado e os mesmos dois bancos finais. Confirmou identidade
  e basis dos sete bancos antes/depois; respostas 401 (98ms), 503 (7ms),
  manutenção inválida 401 (72ms), resume 200 (7.369s), drain 200 (19ms),
  mutação drenada 503 (46ms), freeze 200 (14ms), leitura congelada 503 (46ms).
  Schema prévio 8.666s, schema do resume 7.340s. Trainer, recibo restrito,
  plataforma e outbox vazio foram conferidos sem novas TX; bases idênticas
  e stack sintética original saudável. `READONLY_NODE_PASS`,
  `READONLY_HTTP_RESTART_PASS`, `SYNTHETIC_HTTP_READONLY_RESTART_AND_PARITY_PASS`.
- A janela anterior de 8s tinha pouca margem real; a causa exata da recusa
  original permaneceu desconhecida. Só o timeout de resume do transporte
  **sintético** é ampliado para 30s e seu estágio/tempo identificados, com
  supervisionamento total de 90s. Nenhuma regra de auth, manutenção, domínio
  ou limite produção foi relaxada.

Esta homologação combinada comprova o ciclo sintético inicial e a verificação
independente somente leitura após restart, não afirma que a execução V8
original tenha concluído seu próprio marker de verify. Nenhum dado real,
WhatsApp, deployment, tráfego externo, ou migração de produção foi executado.
