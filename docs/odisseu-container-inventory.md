# Odisseu: inventário Docker e caminhos legados

O caminho de produção é a janela oficial **A6**: Node/Chromium e JVM/Datomic.
O build isolado [gera os dois artefatos por revisão][image-build]; a janela
[restaura em isolamento, valida e preserva rollback][a6-deploy]. Não substitua
a janela por `docker compose up` em produção. Arquivos chamados
`production` ou `release` podem pertencer a um caminho antigo.

## Um Compose para a arquitetura nova

A fonte canônica é [`deploy/contabo-datomic-pro/compose.yaml`](../deploy/contabo-datomic-pro/compose.yaml).
Ela contém o conjunto sintético homologado PostgreSQL + Transactor + bootstrap +
Peer Server, e o perfil `qa` contém somente a prova Client-Pro.
Não há uma segunda receita da arquitetura nova. A instrução padrão para **nova
homologação sintética autorizada**, em host dedicado e vazio, é a do
[README Contabo](../deploy/contabo-datomic-pro/README.md); o script seleciona
explicitamente arquivo, projeto e diretório, e não importa um `.env` ambiente.
A CI verifica apenas configuração de um contexto fictício, sem iniciar serviços.

Existem ainda **sete** receitas antigas executáveis rastreadas (eram nove). Dois modelos documentais foram arquivados byte a byte como texto, fora dos caminhos Compose ativos. Não são escolhas alternativas
para instalar o novo Odisseu. A produção atual continua no fluxo protegido A6;
nem os seus caminhos instalados nem o rollback foram modificados. A tabela
abaixo é a lista de preservação, não uma autorização para executar Compose antigo.

A próxima fase é incorporar Node, bridge JVM Client-Pro e, opcionalmente,
dashboard **ao mesmo arquivo canônico**, só depois de comprovar a integração real
da aplicação (#328 e provas posteriores), isolamento, custos/recursos, backup/
restore e autorização operacional. Não existe perfil de produção nem aplicação
habilitada nesta entrega. O projeto sintético, redes, volumes e segredos atuais
são reservados à QA; produção deverá ter identidade de projeto, dados, credenciais,
certificados, redes e volume próprios, sem reaproveitar nomes ou arquivos da QA.
Não abrir portas PostgreSQL/Transactor/Peer/bridge. Não ativar WhatsApp, worker,
outbox ou anúncios em QA. O limite de memória atual da infraestrutura persistente
é 7 GiB, sem contar tarefa temporária; não presumir que a VPS de 12 GiB comporta
o bot completo junto a ela sem medição e ajuste.

### Condições para retirar as sete receitas antigas

- **Bootstrap/recovery A6:** `docker-compose.odisseu-core.yml`,
  `docker-compose.release-battle-idle.yml` e
  `docker-compose.a6-ai-drain-sandbox.overlay.yml` só após substituir e testar
  seus consumidores instalados, ensaiar rollback e restaurar a versão antiga por
  digest/backup; não mover caminhos assinados enquanto GCP A6 estiver ativo.
- **Homologações A6/antiga:** `docker-compose.a6-staging.yml` e
  `docker-compose.staging.yml` só após prova do substituto e atualização
  de scripts/CI, sem relaxar isolamento.
- **Node/Cassandra legado:** `docker-compose.yml` e
  `docker-compose.production.yml` só após expirar formalmente a necessidade de
  reprodução/restore e retirar os scripts/testes que os consomem.
### Modelos documentais arquivados (não são arquivos Compose ativos)

Os dois exemplos abaixo não tinham referência em scripts, CI ou mecanismos
assinados nesta revisão; os consumidores eram documentos de laboratório e
corte. Os bytes originais e o histórico Git foram preservados. A reprodução
histórica exige recuperar o arquivo no caminho original em checkout isolado,
com autorização própria; não use os modelos para subir serviços atuais.

- [Overlay de corte A6](../archive/docker/a6-cutover-overlay.yml.txt), antes
  `docker-compose.release-a6-cutover.example.yml`; template antigo com imagens
  placeholder e limites obsoletos, não é plano de publicação.
- [Overlay de dashboard de laboratório](../archive/docker/dashboard-staging-overlay.yml.txt),
  antes `deploy/dashboard/compose.staging.example.yml`; não integra o perfil QA
  Contabo nem o fluxo produtivo atual. O arquivo permanece disponível como
  referência para a futura integração do dashboard.

## Templates de ambiente: uma referência da aplicação, sem segredos

O Compose Contabo sintético não utiliza `.env`: usa segredos por arquivo e o
homologador seleciona explicitamente `--env-file /dev/null`. O template raiz
`.env.example` é a referência atual das opções da aplicação; não é uma
configuração de produção pronta para Datomic Pro. A futura integração deverá
revisar esta referência, sem compartilhar valores reais entre ambientes.

De seis templates rastreados, ficam cinco. O
[modelo de RC de corte A6](../archive/config/a6-cutover-rc.env.example.txt)
antigo foi arquivado sem alterar bytes, antes `.env.a6-cutover-rc.example`:
seus consumidores eram documentos históricos. Os quatro templates restantes
além do raiz ficam até a substituição de seus consumidores:

- `.env.odisseu-core.example`: instalação/bootstrap/validação Core, smoke M9;
  não alterar enquanto houver caminhos operacionais A6.
- `.env.a6-staging.example`: audit estático e teste de isolamento A6.
- `.env.staging.example`: scripts staging/bootstrap/simulado anteriores.
- `src/legacy/pokemon-service/.env.example`: documentação de configuração do
  pacote Cassandra independente conservado para testes e recuperação.

Não mover os arquivos reais de ambiente, não copiar valores/credenciais, não
usar um mesmo ambiente para produção e homologação. A regra Git permite
somente os cinco templates exatos; Docker exclui variantes `.env` nos contextos.



| Arquivo | Uso | Consumidor ou motivo para preservar |
| --- | --- | --- |
| `.dockerignore` | Build A6 | Contexto raiz usado pelos Dockerfiles Node/JVM. |
| `Dockerfile` | Build A6 | Imagem Node/Chromium no build isolado. |
| `Dockerfile.jvm` | Build A6 | Imagem JVM/Datomic e ensaio de build da imagem de rollback. |
| `Dockerfile.a6-ops-tests` | Teste | Executado por `scripts/test-a6-ops-docker.sh`. |
| `Dockerfile.contract-tests` | Teste/recuperação | Receita da imagem `odisseu-contract-tests`, exigida pelo ensaio histórico A6.3. |
| `deploy/contabo-datomic-pro/.dockerignore` | Contexto Pro sintético | Allowlist restrita exclui segredos e dados. |
| `deploy/contabo-datomic-pro/Dockerfile` | Build Pro sintético | Imagem homologada de transactor/peer/bootstrap/QA. |
| `deploy/contabo-datomic-pro/compose.yaml` | **Canônico novo, somente sintético** | Homologação Contabo #326; perfil QA; nenhuma aplicação real habilitada. |
| `docker-compose.a6-ai-drain-sandbox.overlay.yml` | Homologação/recuperação | Consumido por `a6-gameplay-rc-disposable-rehearsal.sh` e `homolog-compose-overlay-check.sh`; também citado em histórico de runtime. |
| `docker-compose.a6-staging.yml` | Homologação | Validado por `a6-staging-static-audit.sh`. |
| `docker-compose.odisseu-core.yml` | Bootstrap/recuperação | Usado por scripts `odisseu-core-*`, pela preparação de corte e pelo ensaio de restauração. Não é o comando de atualização live. |
| `docker-compose.production.yml` | Legado ainda referenciado | Compose Node/Cassandra antigo, consumido por `scripts/deploy_compose.py` e testado; não aplicar na VM A6. |
| `docker-compose.release-battle-idle.yml` | Histórico/recuperação | Overlay histórico ainda exigido por `a6-cutover-t0-prep.sh` e `a6-fase7-cold-restore.sh`. |
| `docker-compose.staging.yml` | Homologação antiga | Consumido pelos scripts `staging-*`; não confundir com o staging A6. |
| `docker-compose.yml` | Desenvolvimento legado | Sobe Cassandra local usado pelo fluxo antigo descrito abaixo da seção de requisitos do README. |
| `src/legacy/pokemon-service/.dockerignore` | Serviço legado conservado | Contexto separado da extração Pokémon; manter junto das receitas desse diretório. |
| `src/legacy/pokemon-service/Dockerfile` | Serviço legado conservado | Receita do serviço independente; suas mudanças selecionam a trilha Pokémon na CI. Não é a imagem JVM A6. |
| `src/legacy/pokemon-service/Dockerfile.historical-recovery-tests` | Recuperação | Usado por `src/legacy/pokemon-service/scripts/test-a63-recovery-e2e.sh`. |
| `archive/docker/Dockerfile.hasynced-catchup` | Arquivado | Receita pontual para uma imagem-base de novembro. Sem consumidor versionado no checkout auditado; preservada só para investigação histórica. |

O perfil [seccomp](../docker/chromium-seccomp.json) e o
[entrypoint da JVM](../docker/jvm-storage-entrypoint.sh) continuam nos
caminhos atuais. O arquivo arquivado não é uma alternativa oficial ao
rollback por digest.

## Regras para a próxima etapa

- Preserve as referências de build, imagens de rollback e rotas de
  restauração antes de remover qualquer código legado. Verifique
  consumidores indiretos por imagem, scripts instalados e referências em
  hosts de operação: ausência de referência no Git, sozinha, não autoriza
  remover um caminho com histórico de operação.
- Separe legado em lotes: homologação antiga, deploy Node/Cassandra,
  serviço Pokémon extraído e ferramentas de recuperação. Só retire um
  lote depois de verificar seus consumidores, documentar substituto e
  ensaiar build, recuperação e rollback de forma isolada.
- Atualize este inventário ao criar, mover ou retirar um arquivo Docker ou
  Compose. Checagem local sem Docker nem acesso à VM:
  `python3 scripts/check-container-inventory.py`.
- Esta organização do Git não altera nem remove imagens, volumes,
  configurações instaladas ou dados em produção.

[image-build]: ../.github/workflows/a6-image-build.yml
[a6-deploy]: a6-auto-deploy.md
[dashboard]: odisseu-165-dashboard.md
