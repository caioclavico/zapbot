# Prova de ports reais, isolada do runtime

A infraestrutura sintética inicial provou Datomic Pro/PostgreSQL, Peer Server,
Client-Pro e persistência após reinício. Ela **não** provou o domínio do Odisseu.
Esta composição é o próximo incremento, sem alterar Datomic Local, bridge,
A6, WhatsApp, flags ou configuração de produção. Não entra em `deps.edn` padrão.

## Contrato
- Dois modos fixos: `initial` exige a ausência de schema de domínio; instala
  as migrations já versionadas pelo `trainer/bootstrap!`, pelo port real e
  `DatomicTrainerStore` existente. Nenhuma criação ou exclusão de banco aqui.
- Um treinador fictício, saves A/B, recompensa de gameplay **com fence**,
  repetição da mesma operação (duplicate), payload alterado (recusado), mudança
  A→B, writer anterior recusado. Estado, recibo e histórico confirmados.
- `verify` é só leitura, não chama bootstrap, não instala migrations e não
  repete a recompensa. Qualquer estado parcial exige diagnóstico, nunca reset.
- O composition root exige `APP_ENV=staging` e
  `ODISSEU_SYNTHETIC_APP_FIXTURE=1`, endpoint fixo `app-peer:8998`, banco
  **odisseu-synthetic-app**, segredos dedicados `app_peer_access` e
  `app_peer_secret`. Não permite apontar para a base de smoke, outro endpoint,
  produção ou usar o provider Local por fallback. Sem comandos WA/HTTP.
  O hostname do Peer Server não é validável pelo Client-Pro; rede privada
  exclusiva é requisito, não publicar a porta.
- Testes Locais em memória com a implementação real do store e migrations
  (não mocks de persistência): initial, verify, tentativa de repetir initial
  recusada sem novo t; mock apenas da seleção explícita do cliente. Código
  também carrega com a biblioteca oficial Pro 1.0.7745/Client-Pro 1.0.91.

Reprodução local na raiz do repositório (somente memória, Datomic Local):

```sh
clojure -Sdeps '{:aliases {:synthetic-app-test {:extra-paths ["deploy/contabo-datomic-pro/app-fixture"] :main-opts ["-m" "odisseu.staging.application-probe-test"]}}}' -M:synthetic-app-test
```

Resultado local: 4 testes / 22 assertions, zero falhas/erros. O namespace de
produção do fixture também carregou no classpath da distribuição Pro oficial,
sem conexão. Isso não comprova o teste remoto completo do port real. Na Contabo, o banco
sintético separado e o Peer responderam, mas a primeira instalação de schema
foi recusada antes de qualquer escrita. Diagnóstico Client-Pro em leitura
confirmou que pull inexistente retorna {} (Local retorna nil); os dois checks
de existência do schema agora exigem a identidade solicitada e recusam formato
inesperado. O teste adicional usa a implementação Local real com ausência
representada por {}. O diagnóstico remoto confirmou with-db/with hipotético
para schema-meta sem mudança de basis; a execução integral ainda é gate.

## Gate operacional (NÃO executado)
Após revisão e autorização específica, provisionar somente o banco novo
`odisseu-synthetic-app` pelo Peer API oficial, com uma única claim de
provisionamento e sem executar `delete-database`. Novo Peer Server dedicado
ao banco novo, rede clients-app interna separada, credenciais somente root
local e mounts por serviço; nenhum endpoint público. Não alterar o Peer
Server do smoke nem a configuração de armazenamento do runtime existente.
Copiar para imagem de QA **apenas** código JVM e migrations versionadas da
revisão aprovada e fixture, usando distribuição Pro pinada, sem arquivos
de home, volume do jogo, sessions ou segredos do usuário. O comando de
QA deve ser destacado, com timeout e exit code retido, como no smoke anterior.
Não iniciar smoke e QA simultaneamente. Reservar RAM antes de um Peer
adicional (limite inicial 2 GiB + QA 2 GiB, retirar apenas o Peer de smoke
se necessário após autorização, manter PostgreSQL/transactor).
Executar `initial` uma vez, `verify` depois de restart controlado; prova
deve vincular SHA de código, imagem, DB e saída estática. Não afirmar que
a API do jogo ou o fluxo de eventos passou antes desse teste externo.

## Backup/restore sintético separado
1. Medir disco/RAM e provar identidade do banco PostgreSQL dedicado e volume.
   Parar somente processos sintéticos consumidores/escritores no momento
   aprovado; snapshot consistente sem concorrência do transactor.
2. `pg_dump` custom com PG17, com credencial local root e TLS verificado;
   guardar hash do arquivo, tamanho, versão e contagem de prova. Criptografar
   com chave exclusiva local (não imprimir nem transferir a chave); a cópia
   no mesmo host comprova processo, não disaster recovery.
3. Restaurar **outro** volume/DB PostgreSQL em stack independente de nome
   e redes privadas, novo TLS e credenciais/role mínimos. Não sobrescrever
   fonte, não reutilizar volume nem publicar porta. Se recursos insuficientes
   para duas stacks, parar somente a stack sintética fonte sob autorização e
   usar execução sequencial; o volume fonte fica preservado.
4. Usar versão Pro e Peer equivalentes, apontar somente para destino isolado,
   executar a prova de dados/histórico/receipt em modo leitura. Validar
   restart no destino e distinguir resultado de restore do resultado do
   banco fonte. Sem restauração em fonte, sem exclusão de backup/volume automático.
5. Só então considerar procedimentos futuros para dados reais e migração,
   fora deste escopo, com plano de rollback e aprovação independente.

Eventos/outbox e ingresso fair de ADR002 são incremento posterior: teste
de consumidores/ordem/recibos/drain sobre ports com transporte sintético;
não habilitar flags, não usar sessão WA e não inferir capacidade a partir
da prova acima.
