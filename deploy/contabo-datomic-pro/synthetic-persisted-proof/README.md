# Terceiro banco sintético: prova persistida de histórico (somente homologação)

**Ainda não executado no PostgreSQL/Contabo.** O ensaio Local→Pro mem anterior
e este teste local verificam o algoritmo, guardas de arquivo e roteamento SQL
por mocks. Eles não provam persistência SQL, leitura RO real ou recuperação
após reinício. Não habilita migração de produção, deploy, edição de dados
reais, limpeza ou recuperação automatizada. O terceiro banco
`odisseu-synthetic-history-replay` só pode ser criado sob autorização
separada, depois da revisão do app sintético e backup/restore comprovado.

## Entrada sintética exata, revisão independente antes da operação

1. Em checkout isolado e limpo da revisão
   `f82fa097c5f0b7df181fbeef3093626a8af2810c`, executar **somente** o
   gerador `synthetic-history-proof/history.clj` (SHA256
   `f114ae9633b031266d3c895e462b89f40898b4d89f36c2c930d27a54d388fb7b`)
   com Local **1.0.301**, Clojure **1.12.1**, classpath
   `src/clj:src/clj/resources:test/clj`, memória e escala exatamente 30:

       java -Xmx1536m -cp "src/clj:src/clj/resources:test/clj:$CLASSPATH_LOCAL" clojure.main \
         deploy/contabo-datomic-pro/synthetic-history-proof/history.clj source "$private/source.edn" 30

   Esperar 100 transações (98 de aplicação), seis páginas e exatamente uma
   duplicidade nativa da migração019, 2.296 histórico e 1.958 corrente,
   541 mapeamentos; contadores de opaque idênticos ao #329. A prova da
   geração não é um importador de dados externos. Nenhum dump real é aceito.
2. Operador/revisor deve comprovar geração real acima e revisão exata,
   conferir os contadores, calcular **independentemente** SHA256 dos bytes
   do arquivo e obter o compromisso EDN gerado pela própria fixture. Apenas
   então criar o arquivo separado `source-approval.edn` com valores
   exatos verificados (não preencher a partir de EDN não confiável):

       {:format "odisseu-synthetic-source-approved-v1"
        :file-sha256 "<64 hex observado>"
        :commitment "<64 hex observado na geração>"
        :kernel-sha256 "f114ae9633b031266d3c895e462b89f40898b4d89f36c2c930d27a54d388fb7b"
        :source-revision "f82fa097c5f0b7df181fbeef3093626a8af2810c"}

   O compromisso é testemunho operacional da entrada **sintética**, não
   assinatura independente de origem nem autorização para exportar dados.
   O helper valida também shape/escala/contagens exatas, identidade dos
   Pokémon artificiais, controle opaque e todo o contrato histórico do #329.
3. Na homologação **dedicada e previamente autorizada**, criar
   `.input/` e `.output/` privadas mode0700 UID10001 sob
   `deploy/contabo-datomic-pro/synthetic-persisted-proof/`. Copiar somente
   os dois arquivos acima para `.input/` UID10001 mode0600, sem symlinks/
   hardlinks. `.output/` deve estar completamente vazia. Input e código
   montados RO; output RW só no replay, RO no verificador. O Compose canônico recusa
   criar diretórios ausentes implicitamente. Não commitar artefatos privados.

## Pré-condição operacional (não executar daqui)

Verificar revisão/código/hash exatos, imagem já existente
`odisseu-datomic-pro-staging:1.0.7745` por ID e imagens/artefatos oficiais
revisados (não somente tag), projeto Compose
`odisseu-contabo-synthetic`, rede
`odisseu-contabo-synthetic_storage` interna, DNS postgres para o serviço
PostgreSQL existente, nenhum porto publicado, sem containers competindo
ou acesso cliente ao terceiro banco, capacidade de memória/disco e
backup/restauração da homologação aprovados. Não iniciar, parar, criar
ou alterar PostgreSQL/transactor/peer pelos serviços opt-in. Identity de
staging é a role existente `datomic_staging` e apenas secrets montados
`/run/secrets/datomic_password` e `/run/secrets/pg_ca`, SSL verify-full.
Nunca imprimir credenciais/URI, linhas ou EIDs; logging none.
Os únicos irmãos admitidos são **odisseu-synthetic-staging** e
**odisseu-synthetic-app**. Listagem de nomes fica interna e limitação
por nome fixo, com bases t lidas por conexão RO antes/depois, sem
transações/consulta de conteúdo dos irmãos. Qualquer drift recusa.
O serviço Peer existente não deve servir o banco novo.

O operador deve inspecionar a configuração resultante do Compose canônico sem
imprimir secrets, em sessão Bash exclusiva no host dedicado, sem outros
operadores/automação que possam mudar imagens, containers, rede ou
arquivos durante a prova. Usar exatamente a imagem previamente verificada,
nenhum pull/build ou rede externa. A pré-checagem replica a proteção
de seletores do #330 e fixa contexto/socket local, diretório, projeto,
um único arquivo Compose e ausência de arquivo de ambiente implícito.
Os serviços de histórico estão exclusivamente no perfil `history-replay`;
não integram o modelo padrão nem o perfil `qa`. Nunca usar `up` com
esse perfil, habilitar perfil ambiente ou iniciar ambos juntos. O
`VERIFIED_HISTORY_IMAGE_ID` deve ser o ID `sha256:...` obtido da
verificação independente da imagem aprovada, **não** da simples leitura
da tag no momento da operação.

    set -euo pipefail
    shopt -s inherit_errexit
    umask 077
    cd deploy/contabo-datomic-pro
    [[ $(id -u) == 0 && $(uname -m) == x86_64 ]]
    # Nenhum seletor Compose ambiente, inclusive os do homologate.sh #330.
    assert_local() {
      local selector
      for selector in COMPOSE_FILE COMPOSE_PROJECT_NAME COMPOSE_PROFILES \
          COMPOSE_ENV_FILES COMPOSE_PATH_SEPARATOR COMPOSE_DISABLE_ENV_FILE \
          COMPOSE_COMPATIBILITY COMPOSE_REMOVE_ORPHANS DOCKER_TLS_VERIFY \
          DOCKER_CERT_PATH DOCKER_CONFIG DOCKER_DEFAULT_PLATFORM; do
        [[ ! -v "$selector" ]] || return 2
      done
      [[ -z $(compgen -e | grep '^COMPOSE_' || true) ]] || return 2
      [[ -z ${DOCKER_HOST:-} || ${DOCKER_HOST:-} == unix:///var/run/docker.sock ]] || return 2
      [[ -z ${DOCKER_CONTEXT:-} || ${DOCKER_CONTEXT:-} == default ]] || return 2
      [[ -S /var/run/docker.sock ]] || return 2
      [[ $(docker context show) == default ]] || return 2
      [[ $(docker context inspect --format '{{.Endpoints.docker.Host}}') == unix:///var/run/docker.sock ]] || return 2
      [[ $(docker --context default context inspect default --format '{{.Endpoints.docker.Host}}') == unix:///var/run/docker.sock ]] || return 2
    }
    assert_local
    docker_local=(docker --context default)
    compose=("${docker_local[@]}" compose --project-name odisseu-contabo-synthetic \
      --project-directory "$PWD" --file "$PWD/compose.yaml" --env-file /dev/null)
    tag=odisseu-datomic-pro-staging:1.0.7745
    [[ ${VERIFIED_HISTORY_IMAGE_ID:-} =~ ^sha256:[0-9a-f]{64}$ ]]
    assert_image() {
      local actual
      assert_local || return 2
      actual=$("${docker_local[@]}" image inspect --format '{{.Id}}' "$tag") || return 2
      [[ "$actual" == "$VERIFIED_HISTORY_IMAGE_ID" ]] || return 2
    }
    assert_image
    "${compose[@]}" --profile history-replay config --quiet
    [[ $("${docker_local[@]}" network inspect -f '{{.Internal}}' odisseu-contabo-synthetic_storage) == true ]]
    ports=$("${docker_local[@]}" ps --format '{{.Ports}}')
    [[ "$ports" != *'->'* ]]
    for service in transactor peer; do
      sid=$("${compose[@]}" ps --quiet "$service")
      [[ "$sid" =~ ^[0-9a-f]{64}$ ]]
      [[ $("${docker_local[@]}" inspect -f '{{.Image}}' "$sid") == "$VERIFIED_HISTORY_IMAGE_ID" ]]
      [[ $("${docker_local[@]}" inspect -f '{{.State.Status}}' "$sid") == running ]]
    done

Após todas as demais pré-checagens e autorização específica, preparar
somente o serviço de replay. Os serviços opt-in no Compose canônico não declaram dependências para
os dois serviços de prova; `create` seleciona apenas o serviço nomeado,
sem recriar outros containers. Não usar `run -d` que iniciaria a tarefa
antes de conferir seu ID de imagem. A função abaixo exige ausência
prévia e valida o container **criado, nunca iniciado**, antes do start.
Se alguma checagem falhar, preservar o que existir e parar.

    create_once() {
      local service="$1" cid existing
      [[ "$service" == synthetic-history-replay || "$service" == synthetic-history-verify ]] || return 2
      assert_image || return 2
      existing=$("${compose[@]}" --profile history-replay ps --all --quiet "$service") || return 2
      [[ -z "$existing" ]] || return 2
      timeout -k 5s 120s "${compose[@]}" --profile history-replay create \
        --no-build --no-recreate --pull never "$service" >&2 || return 2
      cid=$("${compose[@]}" --profile history-replay ps --all --quiet "$service") || return 2
      [[ "$cid" =~ ^[0-9a-f]{64}$ ]] || return 2
      [[ $("${docker_local[@]}" inspect -f '{{.Image}}' "$cid") == "$VERIFIED_HISTORY_IMAGE_ID" ]] || return 2
      [[ $("${docker_local[@]}" inspect -f '{{.State.Status}}' "$cid") == created ]] || return 2
      [[ $("${docker_local[@]}" inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$cid") == odisseu-contabo-synthetic ]] || return 2
      [[ $("${docker_local[@]}" inspect -f '{{index .Config.Labels "com.docker.compose.service"}}' "$cid") == "$service" ]] || return 2
      printf '%s\n' "$cid"
    }

    # O operador aprovado inicia somente o container recém-criado verificado.
    existing_verify=$("${compose[@]}" --profile history-replay ps --all --quiet synthetic-history-verify)
    [[ -z "$existing_verify" ]]
    rid=$(create_once synthetic-history-replay)
    assert_image
    [[ $("${docker_local[@]}" inspect -f '{{.Image}}' "$rid") == "$VERIFIED_HISTORY_IMAGE_ID" ]]
    [[ $("${docker_local[@]}" inspect -f '{{.State.Status}}' "$rid") == created ]]
    "${docker_local[@]}" start "$rid" >/dev/null
    replay_exit=$(timeout -k 5s 300s "${docker_local[@]}" wait "$rid")
    [[ "$replay_exit" == 0 ]]
    assert_image
    [[ $("${docker_local[@]}" inspect -f '{{.Image}}' "$rid") == "$VERIFIED_HISTORY_IMAGE_ID" ]]
    [[ $("${docker_local[@]}" inspect -f '{{.State.Status}} {{.State.ExitCode}}' "$rid") == 'exited 0' ]]

Se não houver exit0 **pare**, não remover, retentar, limpar claim ou
reutilizar o banco. Timeout de `docker wait` encerra somente o cliente de
espera, não a tarefa: em timeout/transporte incerto, inspecionar o estado
do container de ID/nome exato somente por leitura, nunca iniciar verify,
repetir, parar ou remover automaticamente. Se ainda estiver executando,
reportar e aguardar ou solicitar parada controlada separadamente. O próprio replay exige ausência prévia de DB e de
toda evidência da tentativa, grava tentativa de forma exclusiva e
durável antes de `create-database`, exige retorno true e bootstrap
prístino (forma observada em Pro mem1.0.7745: 272 datoms, log vazio,
contagem exata de idents de sistema). Se o SQL real diferir, recusa
antes de aplicar o primeiro tx de aplicativo; preserva o banco novo/
claim para revisão, não adapta a prova automaticamente. Cada tx é
reproduzida uma vez e conferida; mapa injetivo, hashes/IDs de provas e
basis nativo persistidos na `.output/proof.edn` somente após verificação
integral; `.output/attempt.edn` permanece e ambos têm escrita exclusiva,
fsync arquivo/diretório e permissões privadas. Hash de helper e
kernel, source approval e bytes da tentativa vinculam a prova.

Depois da confirmação da fase replay e da **nova JVM verificadora**
autorizada (nenhum cliente escrevendo a terceira DB), executar:

    assert_image
    [[ $("${docker_local[@]}" inspect -f '{{.Image}}' "$rid") == "$VERIFIED_HISTORY_IMAGE_ID" ]]
    [[ $("${docker_local[@]}" inspect -f '{{.State.Status}} {{.State.ExitCode}}' "$rid") == 'exited 0' ]]
    vid=$(create_once synthetic-history-verify)
    assert_image
    [[ $("${docker_local[@]}" inspect -f '{{.Image}}' "$vid") == "$VERIFIED_HISTORY_IMAGE_ID" ]]
    [[ $("${docker_local[@]}" inspect -f '{{.State.Status}}' "$vid") == created ]]
    "${docker_local[@]}" start "$vid" >/dev/null
    verify_exit=$(timeout -k 5s 180s "${docker_local[@]}" wait "$vid")
    [[ "$verify_exit" == 0 ]]
    assert_image
    [[ $("${docker_local[@]}" inspect -f '{{.Image}}' "$vid") == "$VERIFIED_HISTORY_IMAGE_ID" ]]
    [[ $("${docker_local[@]}" inspect -f '{{.State.Status}} {{.State.ExitCode}}' "$vid") == 'exited 0' ]]

Na verificação a conexão oficial SQL usa parâmetro
`read-only=true#jdbc:` ([docs Datomic](https://docs.datomic.com/operation/read-only.html)).
É uma leitura imutável direta de storage, sem depender do transactor,
e sem comando de create/replay/transact. Verifica a entrada/claim/
manifesto e mapeamento privado; compara log nativo (multiset da 019
preservado), snapshot bootstrap, current, history e todos os 100 as-of,
basis e sibling t. Nova conexão RO final revalida basis para detectar
drift durante a inspeção. Apenas exit0 prova essa execução; é observação
pontual, não compromisso sobre escritas futuras. Verificador não escreve
arquivos, não reabre banco, não modifica config ou secrets. Qualquer
erro/timeout/manifesto incompleto deixa evidência preservada e exige
decisão nova. Na incerteza de `docker wait` do verificador, inspecionar
somente a tarefa exata por leitura; não presumir encerramento nem repetir
ou parar sem decisão separada. A reserva de rollback/backup e o teste de restart/restore
são operações separadas; este código não as executa.

## Teste local (sem staging SQL)

`test-local.clj` é somente harness de regressão; usa a entrada sintética
regenerada em Local, Pro mem real para replay/normalização, mocks para
roteamento SQL e sibling bases e arquivos privados temporários. Não
confira este teste como prova de nova JVM RO persistida.

    java -Xmx1536m -Dlogback.configurationFile=deploy/contabo-datomic-pro/synthetic-persisted-proof/logback.xml \
      -cp "$PRO_DIR/peer-1.0.7745.jar:$PRO_DIR/lib/*" clojure.main \
      deploy/contabo-datomic-pro/synthetic-persisted-proof/test-local.clj "$private/source.edn"

Resultado local observado: **34 verificações PASS**, incluindo replay
nativo de todos os 100 tx em Pro mem, prova independente, mapas,
arquivo write-once, falsa criação, tentativa parcial, alerta de DB
existente, drift dos irmãos, hash/modo de arquivo inválido e rota RO
simulada. Não executa qualquer URI SQL nem se conecta a servidor.
A prova Pro mem conserva todos os 100 tx compartilhados; conexão mem única
é mantida viva (release destrói DB descartável), logo não simula
durabilidade/restart/novo JVM. O SQL/postgres/docker reais não estão
disponíveis nesta máquina de teste. Não inferir paridade operacional.
