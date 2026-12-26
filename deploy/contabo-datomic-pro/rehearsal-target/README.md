# Destino privado de ensaio — candidato não operacional

O perfil `rehearsal-target` do único Compose canônico é candidato executable,
**ainda não autorizado nem testado em VPS**. O launcher protegido
`provision_target.py` exige plano canônico root-owned 0600 e SHA aprovado
externamente, host/boot/IP/operator previstos, inventário e código exatos,
imagens já instaladas, armazenamento ausente, espaço e memória. Sem claim
durável e arquivo de admissão privado, o perfil não inicia. Não selecionar
esse perfil diretamente: a criação de recursos não é uma autorização.

O launcher nunca lê fonte, importa dados, inicia jogo/WhatsApp, publica portas,
faz limpeza ou reinicia qualquer serviço existente. O preflight futuro
somente lê inventário e recursos; devolve fingerprints/digests e capacidade,
sem URI ou credenciais. Exige material preparado root-owned no caminho
fixo de candidato, separado do destino e da origem. Uma autorização para
preflight não é autorização para provisionamento.

Após autorização específica e plano selado: claim exclusivo antes de gerar
chaves/TLS ou Docker, recursos isolados, PG/transactor em execução,
bootstrap one-shot dos dois bancos vazios e verificação nativa RO em outro
processo (IDs integrais, basis, 272 datoms, namespaces, log vazio, digest). Todos os serviços são criados
parados e têm imagem, comando, caps, recursos, mounts e rede conferidos por
ID imutável antes de iniciar. Lock root exclusivo serializa o launcher e
checagem de capacidade se repete a cada criação/start.
Peer é criado **parado**; nenhuma prova Client ou autoridade de importação
é emitida. Falha preserva arquivo/containers/volume e exige revisão; nunca
reinicia claim nem retenta ou remove bancos. Prova pública final somente
mediante duas leituras nativas idênticas e preservação do inventário anterior.

## Contrato a preservar no launcher protegido futuro

- Projeto único `odisseu-rehearsal-<UUID da tentativa>`; volume
  `<projeto>_rehearsal_pg`, rede bridge interna `<projeto>_rehearsal_storage`.
  PostgreSQL 17.12 e Pro 1.0.7745 já fixados no Compose. Nenhum volume, rede,
  banco, segredo ou container de staging/sintético/produção é reutilizado.
- SQL database `odisseu_rehearsal`, role `datomic_rehearsal` sem
  superuser/CREATEDB/CREATEROLE/replication; tabela KVS exclusiva com acesso
  SELECT/INSERT/UPDATE/DELETE apenas, TLS verify-full e certificado de
  hostname `rehearsal-postgres`. HBA rejeita todo restante.
- Transactor dedicado (hostname `rehearsal-transactor`), Peer dedicado,
  sem porta publicada. Bootstrap somente dois bancos Datomic
  `odisseu-rehearsal-core` e `odisseu-rehearsal-platform`: inventário
  vazio prévio, claim durável por tentativa antes de qualquer create; somente
  primeira criação confirmada, sem retry/reutilização após resultado incerto.
  Postcondition: dois IDs integrais opaque com prefixo nome, sem inferir o sufixo, datoms bootstrap 272,
  log vazio, basis, digest do bootstrap, leitura independente por Peer nativo
  e Client. Não aceitar sufixo UUID, conn basis cache ou mera contagem.
- Recursos atuais são 2 GiB PG, 3 GiB transactor, 2 GiB bootstrap/verify transitório,
  Peer parado; exige 9 GiB MemAvailable e >=40 GiB disco no preflight, não executar se host não tiver folga mensurada para serviços
  existentes e picos, disco/ciphertext/mapa/journal/reserva. O profiler deve
  medir o host real sem capturar valores privados; esta revisão não mede.
- Root deve criar e guardar numa nova área privada 0700, arquivos0600,
  chave recipient X25519 e ACK Ed25519 exclusivas por tentativa. O
  receptor só recebe sender Ed25519 público e fingerprint SHA256
  independentemente autenticado. Expor somente public raw32 hex e hashes,
  nunca chave privada, senha, env ou URI. O helper de contrato é sintético; o launcher futuro gera chaves reais
  somente após claim/autorizações e retorna apenas public pins. Não há
  signer/ACK real, nem exportação de chave privada nesta versão.
- Digests de target distinguem projeto, volume, IDs imutáveis da rede/PG/
  transactor/Peer, SQL role/db, UUID da tentativa, kind e ID/basis/bootstrap
  verificados. `target_identity_sha256` distinto por banco entra no scope
  autenticado v2. Não emitir scope real baseado em exemplo/fixture.
- Antes de qualquer operação real: autorização nova e específica; inventário
  root-only exato (incl volumes/aliases, DockerRootDir, rede e portas), prova
  de ausência de sobreposição com dados existentes, plano/claim autenticados
  e recursos suficientes. Não iniciar bot nem publicar. Limpeza futura só
  dos IDs próprios comprovados, sem prune/volumes gerais, preservando
  evidências e qualquer resultado incerto até revisão.

## Testes

`python3 -B -m unittest discover -s deploy/contabo-datomic-pro/rehearsal-target -p 'test_*.py'`

Testa chaves efêmeras em diretório temporário, permissões e não sobrescrita,
hash do ID integral de ambos os bancos e recusa de storage, basis e identidade
divergentes. Os testes do launcher são mocks sem Docker/host, incluem recusa de recurso pré-claim, claim retido em falha, identidade divergente e Peer nunca iniciado. Não é prova de execução SQL/Contabo nem autorização de ingestão;
a fixture SQL sintética é responsabilidade do outro estágio de homologação.

## Limitações verificadas

- O host atual pode não ter 9 GiB disponíveis mantendo toda a stack sintética
  existente. A recusa é deliberada: nenhuma pausa é feita pelo launcher.
  Se necessário, uma nova decisão de capacidade ou pausa isolada autorizada
  é necessária; não reduzir limites automaticamente.
- O alvo ainda não está pronto para importar. O Peer fica parado após
  criação: falta prova Client Pro com TLS/hostname, IDs integrais exatos e
  basis imutável. Somente então derivar os hashes por-kind para o scope v2.
- Teste real Docker/Pro deste launcher não executado neste ambiente: Docker
  indisponível. Fixtures Pro anteriores não homologam automaticamente a
  receita nova. Requer CI sintético isolado e revisão antes de qualquer
  execução de host. Não há comando de deploy.

### CI de homologação sintética da receita

O workflow dedicado separa os mocks/configuração do teste SQL em runner
GitHub **efêmero**. O segundo usa a mesma distribuição Pro fixada e o mesmo
build das provas anteriores, cria role/banco PostgreSQL/TLS e dois bancos
Datomic vazios com credenciais aleatórias da fixture, verifica o log vazio,
namespace/bootstrap 272, basis e identidade integral em dois processos
independentes, e encerra apenas o projeto descartável desse runner.
Não executa o launcher root de host, não usa um host real, não inicia Peer
ou WhatsApp e não imprime nem publica chaves/segredos. Sua aprovação prova
a receita SQL da fixture, não o preflight real, o inventário, a capacidade,
o Client Pro ou a autorização operacional de qualquer destino.

O host, operador, boot e endereços não são publicados em código:
`host_identity_sha256` vincula a observação privada exata do preflight ao
plano aprovado; apenas o digest entra no plano, e a equivalência é
reverificada no launcher. Nenhuma autoridade é inferida de um hash isolado.
