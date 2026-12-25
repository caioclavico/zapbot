# Contabo · Datomic Pro · homologação isolada

**Não é deploy do Odisseu e não é migração.** Esta infraestrutura usa somente dados fictícios.
Não lê arquivos, dados, sessões de WhatsApp ou credenciais da VM GCP/Hostinger.
Nenhum DNS, domínio ou publicação de portas. O bridge existente continua Datomic Local.

## Arquitetura

```
QA Client-Pro (perfil explícito) --> Peer Server :8998 [rede clients privada]
                                    |
                                    +--> Transactor :4334 [rede storage privada]
                                    +--> PostgreSQL 17 :5432 (storage Datomic)
                                          ^ transactor também grava aqui
```

Datomic é a persistência do domínio; PostgreSQL é apenas storage KVS do Datomic,
não uma segunda fonte de verdade. Os ports/use cases e outbox do Odisseu permanecem
no domínio/aplicação hexagonal. O adaptador separado `datomic-pro-staging` não é
ativado pelo runtime; não ativa worker, outbox, PvP, mensagens ou flags. O Peer
Server não cria bancos: o bootstrap usa Peer API explicitamente para a base
`odisseu-synthetic-staging`, depois o Client-Pro valida transação, consulta e
histórico. Nenhum endpoint de jogo é aberto nesta fase.

### Recursos iniciais (12 GiB)
- PostgreSQL 2 GiB, 1,5 vCPU, volume exclusivo.
- Transactor 3 GiB (heap 2 GiB), 2 vCPU.
- Peer Server 2 GiB (heap 1,5 GiB), 1,5 vCPU.
- Bootstrap/QA temporário 2 GiB, não executar simultaneamente os dois.
- Reserva normal 3–5 GiB para SO/cache/Docker. Não dimensionar produção a partir
  desse teste sem métricas reais. Disco: data permanece em volume dedicado;
  acompanhar uso e preservar espaço para backup/restore.
- Single host não é alta disponibilidade; restart não substitui backup fora
  do host. Não prometer tolerância a perda da VPS.

## Identidade e acesso (primeiro, antes de instalar)
1. No painel autenticado do provedor, confirmar ID da VPS, IPv4 alocado, OS e
   fingerprint SSH Ed25519 através do console. Não confundir com a VM existente.
2. Criar usuário de operação individual, instalar apenas chave pública dedicada,
   confirmar a chave via fingerprint no cliente e testar acesso em segunda sessão.
   Não compartilhar senha ou chave privada, não usar `StrictHostKeyChecking=no`.
3. Inventariar SO, CPU/RAM/disco, contas administrativas, serviços ativos, Docker,
   firewall, volumes e portas. Se não for servidor novo e dedicado, parar.
4. Instalar Docker Engine + Compose pelo repositório oficial do OS, após confirmar
   o OS e verificar a assinatura do pacote. Não usar instalador remoto por pipe.
   Validar conexão SSH alternativa antes de restrição de login. Ajustes de
   firewall/sshd requerem autorização específica, teste `sshd -t`, janela e
   console de recuperação. Nenhuma porta de banco/Peer será publicada.

## Artefatos e segurança

- Datomic Pro 1.0.7745, Apache 2.0 sem cobrança de licença, JVM 21, Client-Pro 1.0.91.
  Arquivo recebido da URL oficial com SHA-256 **observado localmente** e pinado
  no script; o documento oficial não informa checksum independente.
- PostgreSQL 17.12-bookworm e Eclipse Temurin 21.0.13.1_2-jdk-noble, manifestos
  amd64 da Docker Official Images verificados por digest; build para amd64.
- DDL equivalente à tabela oficial `datomic_kvs`, removendo OIDS obsoleto e
  concessão PUBLIC do script original; role dedicada com apenas CONNECT/USAGE
  e DML naquela tabela. SSL PostgreSQL `verify-full` e CA privada local.
- Transactor usa canal criptografado; Peer Server fornece HTTPS e credenciais
  dedicadas. A documentação oficial informa que Client-Pro não suporta validação
  de hostname SSL do Peer Server. Isso é aceitável aqui **somente** porque o
  Peer e cliente estão na rede interna exclusiva, sem host ports; não ampliar
  fronteira sem projeto de TLS e teste.
- Credenciais aleatórias locais, somente arquivos montados explicitamente.
  Diretório host 0700, arquivos de segredo 0444 para o UID do container,
  CA privada 0600 e nunca montada. Nunca versionar/copiar segredos, não usar
  `docker compose config --environment`, não imprimir arquivos de segredo.
- Driver de log none para processos com URI/credenciais; diagnóstico por
  status/health e mensagens estáticas. Nunca coletar stderr bruto do banco.
- Serviços Datomic sem root, filesystem RO, capabilities removidas, tmpfs,
  limites, redes internas; PostgreSQL imagem oficial inicia com root para
  preparar volume e rebaixa a postgres. Sem acesso ao socket Docker.
- Certificado de PostgreSQL expira em 90 dias; planejar rotação antes da
  expiração. Nenhum compartilhamento de CA com sistemas existentes.

## Homologação (somente após identidade e aprovação operacional)
Rodar na VPS nova verificada; comandos abaixo não são instruções para o servidor
atual. Confirmar projeto/volumes dedicados ausentes antes do primeiro uso:
```sh
# como root ou sessão sudo autorizada
cd /opt/odisseu-contabo-staging
./prepare-build.sh
./init-secrets.sh
docker compose config --quiet
docker compose build transactor
docker compose up -d postgres transactor bootstrap peer
docker compose ps --all
# bootstrap precisa terminar com código 0; PostgreSQL healthy; Peer running.
# Confirmação sem acessar logs que possam conter segredos:
docker compose exec -T peer curl --silent --fail --insecure https://127.0.0.1:8998/health >/dev/null
docker compose --profile qa run --rm --no-deps smoke
# teste durabilidade apenas do ambiente fictício:
docker compose stop peer transactor
docker compose up -d transactor peer
# aguardar 2xx do /health interno, então:
docker compose --profile qa run --rm --no-deps smoke smoke-restart
```
O segundo smoke exige estado anterior já persistido, relê o histórico e não
concede recompensa nem envia mensagem. O próprio smoke nunca faz delete.
Não usar `docker compose down -v`, reset, restore ou limpar volumes.
Para preparar uma nova infraestrutura real, são etapas separadas: backup
Datomic verificável, restore em ambiente descartável, comparação de dados,
plano de migração, rollback e aprovação da troca de tráfego. Este trabalho
não cobre nenhuma delas. Nenhum merge/deploy automático.

## Critérios de aceite
- Identidade SSH verificada, acesso por chave não-root, acesso anterior preservado.
- Nenhuma porta de storage/Peer/bridge publicada; firewall auditado.
- PostgreSQL TLS validado e role sem superuser/CREATE DB; schema exclusivo.
- Artefatos pinados e containers iniciados, limites observados.
- Bootstrap fictício, Client-Pro transação/consulta/histórico; restart e segunda
  prova persistente passam. Sem acesso a dados reais.
- Somente então dizer “staging homologado”; testes estáticos não bastam.

Fontes oficiais: [Datomic Pro releases](https://docs.datomic.com/releases-pro.html),
[storage SQL](https://docs.datomic.com/operation/storage.html),
[transactor](https://docs.datomic.com/operation/transactor.html),
[Peer Server](https://docs.datomic.com/operation/peer-server.html),
[Client getting started](https://docs.datomic.com/operation/client-getting-started.html),
[PostgreSQL Docker](https://hub.docker.com/_/postgres),
[Temurin Docker](https://hub.docker.com/_/eclipse-temurin).
