# Contabo · Datomic Pro · homologação isolada

**Não é deploy do Odisseu e não é migração.** Esta infraestrutura usa somente dados fictícios.
Não lê arquivos, dados, sessões de WhatsApp ou credenciais da VM GCP/Hostinger.
Nenhum DNS, domínio ou publicação de portas. O bridge existente continua Datomic Local.

## Compose canônico

Este `compose.yaml` é a única definição de infraestrutura da arquitetura nova.
O perfil explícito `qa` contém a tarefa de prova; não há serviço Node/JVM de jogo
nem perfil de produção enquanto o adaptador da aplicação não estiver homologado.
A futura composição do jogo deverá ampliar este mesmo arquivo, sem habilitar o
runtime nesta etapa. O projeto `odisseu-contabo-synthetic` e seus recursos são
exclusivos da prova; não usá-los para dados reais. Veja a
[lista de receitas históricas e condições de aposentadoria](../../docs/odisseu-container-inventory.md).

O script de homologação usa caminho de arquivo e diretório absolutos, nome fixo
do projeto e `--env-file /dev/null`, recusando seletores Compose ambientes e
endpoints Docker remotos. Não existe configuração genérica de produção via
variável de ambiente. A validação de CI é somente `docker compose config` sobre
uma cópia da receita num diretório temporário com segredos fictícios.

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
./homologate.sh
```
O script é inicialização única: exige Docker dedicado vazio, verifica TLS PostgreSQL, usa tarefas desacopladas e saída por código de término, retém evidências e não repete uma escrita incerta. Em falha, mantém volumes e segredos, para apenas Peer/transactor e exige diagnóstico. O segundo smoke exige estado anterior já persistido, relê o histórico e não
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

## Evidência de homologação real (25/12/2026)
Ambiente novo dedicado Contabo: Ubuntu 24.04 LTS amd64, 6 vCPU, 12 GB RAM,
200 GB SSD, Docker 29.10.2 / Compose 5.8.1. Chave SSH independente verificada,
usuário não-root com sudo, somente porta SSH publicada. Não houve acesso à
produção ou dados de jogadores.

- Primeiro transactor recusou parâmetros JDBC; PostgreSQL role/TLS/tabela
  estavam corretos. A URL JDBC direta com `sslmode=verify-full` e CA privada
  passou em conexão/SELECT real, e o transactor passou a operar sem reinícios
  com quatro conexões TLS. Não houve relaxamento da validação.
- Bootstrap desacoplado terminou com código 0; health do Peer Server passou.
  `logging: none` permaneceu, mas anexar Compose às tarefas causou espera
  indevida; tarefas posteriores usaram início desacoplado + espera limitada.
- Antes de qualquer nova escrita, uma consulta Client-Pro verificou o valor
  sintético final 2 e histórico exato de assert/retract/novo assert. Portanto
  a escrita não foi repetida. Após parar e iniciar os mesmos transactor/Peer,
  a prova somente leitura terminou com código 0, e o encerramento reportou
  `SYNTHETIC_STAGING_PASS` (última etapa 1m32,7s). PostgreSQL healthy,
  transactor/Peer running; redes internas, nenhuma porta publicada.
- Prova referente à execução sintética com a correção de URL e tarefas detached;
  o script consolidado inclui as mesmas etapas e guardas para instalação nova.
  Não é evidência de desempenho do jogo, integração integral do bridge,
  restauração de backup fora do host, migração ou prontidão de produção.
