# ZapBot 🤖

Bot para WhatsApp escrito em **ClojureScript**, rodando sobre Node.js com a
biblioteca [whatsapp-web.js](https://github.com/pedroslopez/whatsapp-web.js)
(automação do WhatsApp Web via navegador, não oficial).

## Produção atual: Odisseu A6

O Odisseu em produção usa **Node/Chromium + JVM/Datomic**. Para manutenção
e publicação, consulte a [janela oficial A6](docs/a6-auto-deploy.md) e o
[inventário Docker/Compose](docs/odisseu-container-inventory.md), que distingue
- [Arquitetura Pokémon: WhatsApp, JVM e legado](docs/pokemon-code-boundaries.md).
imagens oficiais, homologação, recuperação e arquivos históricos.
**Não use o Compose padrão ou o Compose legado de produção para atualizar o A6.**

O [serviço Pokémon HTTP extraído](src/legacy/pokemon-service/README.md) está preservado
para regressão e recuperação de dados históricos. O [relatório da migração](docs/pokemon-migration-report.md)
descreve esse caminho anterior com Cassandra. As instruções de instalação,
execução e persistência abaixo descrevem o **desenvolvimento legado**, não o
procedimento de deploy da produção atual.

## Código-fonte

As fontes de aplicação JVM, CLJS e CJS do Odisseu estão em `src/clj/`, `src/cljs/`
e `src/js/`, com testes de negócio em `test/clj/`, `test/cljs/` e `test/js/`. O [mapa de arquitetura](docs/architecture/estrutura-repositorio.md)
explica a compatibilidade das imagens com os helpers operacionais A6, as três
interfaces de paths históricos e o serviço legado independente. O layout do Git
não é autorização nem instrução de deploy.

## Funcionalidades

| Comando                    | Descrição                                                     |
|-----------------------------|----------------------------------------------------------------|
| `!piada`                    | Conta uma piada aleatória                                      |
| `!curiosidade`              | Conta uma curiosidade aleatória                                |
| `!noticias`                 | Mostra as últimas manchetes (feed RSS configurável)             |
| `!cotacao [PAR ...]`        | Cotação de moedas, ex.: `!cotacao USD-BRL EUR-BRL BTC-BRL`      |
| `!previsao [cidade]`        | Previsão do tempo para os próximos dias (também: `!tempo`, `!clima`)   |
| `!horoscopo <signo>`        | Horóscopo do dia (em português: aries, touro, gemeos, ...); sem signo, sorteia um |
| `!filme [nome]`             | Sinopse e nota IMDb de um filme (use o título original/inglês); sem nome, sugere um aleatório |
| `!traduza <frase>`          | Traduz uma frase qualquer para português                        |
| `!resuma [30m\|8h\|hoje\|ontem]` | Resume as mensagens do período (sem período: últimas 1.000 desde que o bot foi ligado, exceto comandos) |
| `!lembrete <tempo> <texto>` | Agenda um lembrete e marca quem o criou, ex.: `!lembrete 10s caçar` ou `!lembrete 30m reunião`; use `!lembretes` para listar e `!cancelarlembrete <ID>` para cancelar |
| `!enquete Pergunta \| Opção 1 \| Opção 2` | Cria uma enquete; vote com `!votar <número>` e encerre com `!enquete fechar` |
| `!pergunta <texto>`         | Faz uma pergunta livre para o bot responder com IA (Gemini)     |
| `!bola8 [pergunta]`         | Bola 8 mágica: manda uma imagem e uma resposta aleatória        |
| `!sorteio`                  | Sorteia uma pessoa conhecida do chat/grupo (marca com @)        |
| `!velha [1-9\|sair]`        | Jogo da velha entre duas pessoas do chat                        |
| `!adedonha [parar]`         | Sorteia letra e categorias pro grupo jogar STOP (também: `!stop`) |
| `!musica [nome]`            | Busca até 5 músicas pelo nome, com artistas e links do Spotify; sem nome, sorteia uma sugestão |
| `!musica Holy Diver \| Dio` | Busca pelo título com filtro opcional de artista |
| `!musica genero rock`        | Recomenda uma música por gênero; a sintaxe antiga `!musica rock` agora busca o título |
| `!ban`                      | Remove do grupo quem for citado/marcado (apenas admins)         |
| `!ajuda`                    | Lista os comandos disponíveis                                  |

O prefixo (`!`) e os padrões de cada comando podem ser alterados no arquivo `.env`.

> ⚠️ whatsapp-web.js é uma biblioteca **não oficial** que automatiza o WhatsApp
> Web via Puppeteer/Chromium. Use por sua conta e risco e evite enviar spam —
> contas podem ser bloqueadas pelo WhatsApp caso o uso seja abusivo.

## Requisitos

- [Node.js](https://nodejs.org/) 18 ou superior (necessário para `fetch` nativo)
- npm
- [Docker](https://www.docker.com/) + plugin `docker compose` (pra rodar o
  Cassandra usado na persistência - ver "Persistência (Cassandra)" abaixo).
  Sem Docker, dá pra apontar `CASSANDRA_CONTACT_POINTS` no `.env` pra um
  Cassandra já rodando em outro lugar (local nativo, VM própria, serviço
  gerenciado).

## Instalação

```bash
npm install
cp .env.example .env
# edite o .env se quiser mudar prefixo, cidade padrão, moedas, admins, etc.
```

## Executando

**Para rodar o bot de verdade (conectar ao WhatsApp), use sempre:**

```bash
npm run build
npm start
```

Na primeira execução, um **QR code** aparecerá no terminal. Escaneie-o pelo
WhatsApp do celular em *Aparelhos conectados > Conectar aparelho*. A sessão
fica salva em `.wwebjs_auth/`, então não será necessário escanear novamente

> ⚠️ `npm run dev` (`shadow-cljs watch app`) **apenas compila e fica observando
> mudanças no código** — ele não inicia o bot sozinho. É normal ver só avisos
> do compilador (`WARNING ... :infer-warning`, `:fn-deprecated`) e nada mais
> acontecer; isso não é um erro. Use `npm run dev` apenas se estiver
> editando o código-fonte e quiser recompilar automaticamente; para
> efetivamente ligar o bot, rode `node target/main.js` (ou `npm start`) em um
> outro terminal.
nas próximas vezes (a menos que você apague essa pasta ou desconecte o
aparelho pelo celular).

## Configuração (`.env`)

| Variável                | Padrão                              | Descrição                                             |
|--------------------------|--------------------------------------|--------------------------------------------------------|
| `PREFIX`                 | `!`                                  | Prefixo dos comandos                                    |
| `ADMIN_NUMBERS`          | (vazio)                             | Números com permissão de `!ban` mesmo sem serem admins do grupo (`5511999999999@c.us`, separados por vírgula) |
| `WEATHER_DEFAULT_CITY`   | `Sao Paulo`                         | Cidade padrão para `!previsao`                          |
| `NEWS_FEED_URL`          | feed do G1                           | Feed RSS usado por `!noticias`                          |
| `CURRENCY_DEFAULT`       | `USD-BRL,EUR-BRL,BTC-BRL`           | Pares padrão para `!cotacao`                            |
| `CASSANDRA_CONTACT_POINTS` | `cassandra`                       | Host(s) do Cassandra (separados por vírgula); `cassandra` já funciona direto com o `docker-compose.yml` deste projeto |
| `CASSANDRA_DATACENTER`   | `datacenter1`                        | Data center do cluster (o padrão do próprio Cassandra pra um nó único) |
| `CASSANDRA_KEYSPACE`     | `zapbot`                             | Keyspace usado pra persistência (criado automaticamente se não existir) |
| `APP_ENV`                | `production`                        | Com `development`, o bot só responde no chat `DEV_GROUP_ID` (evita respostas duplicadas nos grupos reais rodando uma instância local de teste junto com a de produção) |
| `DEV_GROUP_ID`           | (vazio)                             | Chat de teste usado quando `APP_ENV=development` |

## Persistência (Cassandra)

Rank, loja, treinadores, ginásios, raids, batalhas/caçadas Pokémon ativas,
admins conhecidos, participantes, histórico do quiz, lembretes e enquetes são persistidos pelo
`zapbot.armazenamento`. O estado corrente usa a tabela
`<keyspace>.estado_particionado`, com uma linha por módulo e partição do
primeiro nível (normalmente um chat, jogador ou item de cache):

```sql
modulo text,
particao text,
valor text,
PRIMARY KEY ((modulo, particao))
```

A tabela antiga `<keyspace>.estado` é mantida como cópia de segurança. Na
primeira inicialização, o bot divide automaticamente cada JSON legado em
linhas menores. O marcador de conclusão de cada módulo só é gravado depois
de todas as linhas, então uma interrupção pode retomar a migração sem perder
dados. Novas gravações atualizam somente partições alteradas, sem regravar o
estado inteiro do módulo. O conteúdo usado por `!resuma` continua apenas em
memória.

Pra rodar localmente com Docker Compose (recomendado - já vem configurado):

```bash
docker compose up -d cassandra   # só o banco, pra rodar o bot fora do container em dev
# ou
docker compose up -d --build     # bot + Cassandra juntos
```

Se o Cassandra ainda não tiver terminado de subir quando o bot tentar
conectar, `zapbot.armazenamento/iniciar!` tenta de novo algumas vezes antes
de desistir (e, se mesmo assim não conseguir, o bot sobe do mesmo jeito, só
que sem persistência nessa execução - nada trava por causa disso).

## Como o `!ban` funciona

- Só funciona em grupos, e apenas se o **bot for administrador** do grupo.
- Quem chama o comando precisa ser admin do grupo (ou estar em `ADMIN_NUMBERS`).
- Para escolher quem remover: marque a pessoa (`!ban @5511999999999`) ou
  responda (reply) a uma mensagem dela com `!ban`.

## Como o `!sorteio` funciona

- Sorteia entre as pessoas que já mandaram alguma mensagem no chat desde que
  o bot foi ligado (não busca a lista completa de participantes do grupo,
  pelo mesmo motivo do `!resuma` - ver `historico.cljs`).

## Como o `!velha` funciona

- `!velha` sem argumento: abre uma partida (você joga de ❌) ou, se já houver
  uma partida esperando adversário, você entra de ⭕ e o jogo começa.
- `!velha <1-9>`: joga na casa correspondente (1 = canto superior esquerdo,
  9 = canto inferior direito), só quando for a sua vez.
- `!velha sair`: cancela a partida em andamento naquele chat.
- O estado da partida fica em memória por chat e não sobrevive a um reinício
  do bot.

## Como o `!adedonha` funciona

- `!adedonha` sorteia uma letra e mostra 8 categorias (Nome, Sobrenome, Cor,
  Animal, Objeto, Fruta, País, Profissão); a galera manda as respostas no
  grupo mesmo (o bot não valida nem pontua automaticamente).
- Depois de 60 segundos o bot avisa que o tempo acabou.
- `!adedonha parar` (ou `!stop`) encerra a rodada antes da hora.
- Só uma rodada por vez em cada chat; o estado também fica só em memória.

## APIs usadas

- **Notícias**: RSS (via `rss-parser`) - grátis, sem chave
- **Cotações**: [AwesomeAPI](https://docs.awesomeapi.com.br/api-de-moedas) - grátis, sem chave
- **Previsão do tempo**: [wttr.in](https://wttr.in) - grátis, sem chave
- **Horóscopo**: [freehoroscopeapi.com](https://freehoroscopeapi.com) - grátis, sem chave
  (texto traduzido para PT via endpoint não-oficial do Google Translate)
- **Filmes**: [TMDB (The Movie Database)](https://www.themoviedb.org) - grátis, requer chave (ver `.env.example`)
- **Resumo de conversas e perguntas livres**: [Gemini API (Google AI Studio)](https://aistudio.google.com/apikey) - grátis, requer chave (ver `.env.example`)
- **Músicas**: [Spotify Web API](https://developer.spotify.com/dashboard) (Client Credentials) - grátis, requer credenciais (ver `.env.example`)

## Deploy grátis na Oracle Cloud Free Tier

A Oracle Cloud oferece uma VM ARM64 (Ampere A1) gratuita para sempre, com
recursos suficientes para rodar o bot 24/7. Puppeteer não tem Chromium
pré-compilado para ARM64, então usamos o `Dockerfile` deste projeto, que
instala o Chromium do sistema via `apt`.

### 1. Criar a instância

1. Crie uma conta na [Oracle Cloud](https://www.oracle.com/cloud/free/) (cartão
   é pedido só para verificação, o Always Free não cobra nada).
2. Crie uma instância **Ampere (ARM), VM.Standard.A1.Flex** (ex.: 1 OCPU / 6GB
   RAM, dentro da cota grátis), imagem **Ubuntu** ou **Oracle Linux**.
3. Na criação, abra a porta de saída (padrão) e garanta acesso SSH (porta 22)
   no *Security List* da VCN.

### 2. Instalar Docker na VM

```bash
ssh ubuntu@<ip-da-vm>
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
# saia e conecte de novo pra aplicar o grupo docker
```

### 3. Enviar o projeto e configurar

```bash
git clone <url-do-seu-repo> zapbot
cd zapbot
cp .env.example .env
nano .env   # ajuste PREFIX, ADMIN_NUMBERS etc. (PUPPETEER_EXECUTABLE_PATH já
            # vem certo pela imagem Docker, não precisa mexer)
```

### 4. Build e primeira execução (escanear o QR code)

```bash
mkdir -p data
docker compose up --build
```

Escaneie o QR code que aparece no terminal (do serviço `bot` - o Cassandra
sobe primeiro e o bot espera ele ficar saudável antes de conectar). Depois de
conectado, pressione `Ctrl+C` para parar (a sessão já ficou salva em
`.wwebjs_auth/` no host).

### 5. Rodar em segundo plano, permanente

```bash
docker compose up -d --build
```

O `restart: unless-stopped` de cada serviço (ver `docker-compose.yml`) garante
que tudo volte a rodar sozinho se a VM reiniciar. Para ver os logs do bot:
`docker compose logs -f bot` (ou `docker logs -f zapbot`).

### 6. CI/CD automático (GitHub Actions)

O workflow [`.github/workflows/deploy.yml`](.github/workflows/deploy.yml) identifica
os serviços afetados, executa testes e constrói imagens Linux AMD64 no GitHub.
Push na `master`, branch principal e de produção, publica imagens por SHA no GHCR
e atualiza somente os serviços afetados, depois da configuração inicial e de
autorização futura explícita para habilitar a automação.
PRs validam sem acessar secrets de produção. Deploy e rollback manual usam
`workflow_dispatch` na `master`, autorização prévia e as aprovações do Environment
`production`. A habilitação automática libera o agendamento dos jobs e preserva
essas aprovações.

As VMs não compilam. O deploy preserva a configuração efetiva dos containers,
`.env`, sessão WhatsApp, volumes e limites de recursos. Cassandra é independente
e não recebe deploy ou migração automática. A rotina verifica prontidão e
restaura a versão anterior quando a nova versão falha, inclusive por timeout.

Consulte [a configuração completa](docs/deploy-github-actions.md), com chaves
SSH exclusivas e restritas, verificação de host, GHCR, secrets, proteções do
Environment e ativação na branch `master`. O guia mantém a branch e o histórico;
esta revisão não habilita deploy automático. Os cadastros de secrets e variables
não foram auditados porque o conector GitHub disponível não oferece essas APIs.

### 7. Versões e retorno à imagem anterior

As imagens são `ghcr.io/caioclavico/zapbot:<SHA>` e
`ghcr.io/caioclavico/zapbot-pokemon:<SHA>`. A VM mantém referências privadas da
imagem funcional e do container anterior em `/var/lib/zapbot-deploy/<serviço>`.
Não é necessário clone Git nem compilador na VM. O rollback preserva o container
anterior e seus volumes; nunca reverte dados Cassandra.

Veja [deploy manual e rollback](docs/deploy-github-actions.md). Tags de release
continuam opcionais; push apenas de tag não dispara deploy.

### Evento Novo Recomeço — versão 0.19.0

De **27/09/2026 às 00h até 04/10/2026 às 00h**, no horário de São Paulo:

- Vencer **3 selvagens**: **10 Pokébolas**.
- Capturar **3 Pokémon**: **5 Grandes Bolas e 2 Reviver**.
- Consulte o progresso e a data final em `!pk eventos`.
- Cada objetivo paga automaticamente uma vez por jogador em cada chat.
  O progresso persiste entre reinícios e não zera diariamente. Só ações
  realizadas durante o evento contam.
- Itens que não couberem na mochila ficam pendentes em `!mochila resgatar`,
  inclusive depois que o evento encerrar.

O Festival da Coleção foi encerrado e seu bônus temporário de 300 vagas foi
removido. Compras de espaço e Pokémon já existentes são preservados. Quem
estiver acima da capacidade permanente precisa liberar ou comprar vagas
para novas aquisições. Caçadas com a bolsa cheia continuam concedendo XP.

## Estrutura do projeto

### Testes do jogo Pokémon

Os testes unitários ficam em `test/zapbot/pokemon`, separados pelo módulo que
eles verificam. Execute a suíte completa com:

```bash
npm test
```

O comando compila o alvo `:test` do Shadow CLJS e executa os testes no Node.js.

```
src/zapbot/
├── core.cljs        ; conexão com o WhatsApp e ligação dos eventos
├── router.cljs       ; interpreta o texto das mensagens e escolhe o comando
├── config.cljs       ; leitura do .env
├── armazenamento.cljs ; persistência em Cassandra (rank/loja/admins/participantes/quiz-historico)
├── piadas.cljs        ; !piada
├── curiosidades.cljs  ; !curiosidade
├── noticias.cljs      ; !noticias
├── cotacao.cljs       ; !cotacao
├── previsao.cljs      ; !previsao
├── horoscopo.cljs     ; !horoscopo
├── filme.cljs         ; !filme
├── traduza.cljs       ; !traduza
├── resumo.cljs        ; !resuma
├── gemini.cljs        ; wrapper da API Gemini (usado por !resuma, !pergunta e !quiz)
├── pergunta.cljs      ; !pergunta
├── bola8.cljs        ; !bola8
├── historico.cljs     ; mensagens/participantes conhecidos (usado por !resuma e !sorteio)
├── sorteio.cljs       ; !sorteio
├── velha.cljs         ; !velha
├── naval.cljs         ; !naval
├── pokemon/           ; módulos do jogo Pokémon
│   ├── core.cljs      ; comando !pokemon, batalhas e caçadas
│   ├── ajuda.cljs     ; guias do jogo
│   ├── treinador.cljs ; coleção e progressão
│   ├── ginasios.cljs  ; liderança e times reservados
│   ├── aventuras.cljs ; ginásios, pedras e eventos
│   ├── golpes.cljs    ; golpes e traduções
│   ├── pokedex.cljs   ; consulta de espécies
│   ├── shiny.cljs     ; sorteio de shiny
│   ├── loja.cljs      ; moedas, itens e recompensas
│   ├── missoes.cljs   ; regras das missões
│   └── resetar.cljs   ; script administrativo de reset
├── quiz.cljs          ; !quiz
├── adedonha.cljs      ; !adedonha
├── spotify.cljs       ; wrapper da API do Spotify (usado por !musica)
├── musica.cljs        ; !musica
├── status.cljs        ; !status
├── bloqueio.cljs      ; !bloquear / !desbloquear
└── moderacao.cljs     ; !ban
```

## Adicionando novos comandos

1. Crie um novo namespace em `src/zapbot/` com uma função que retorne a
   resposta (string) ou uma promise que resolva para uma string.
2. Registre o comando em `zapbot.router/processar` (dentro do `case`).
3. Atualize `zapbot.router/texto-ajuda` com a descrição do novo comando.

### Perfil do treinador Pokémon

Use `!pokemon treinador` para ver o nível e PE do treinador, Pokémon ativo com seu número no time, sequência atual, recorde de capturas e insígnias conquistadas ou bloqueadas. O treinador recebe 1 PE por vitória comum, PE por insígnias e missões, e os bônus de ginásio descritos abaixo. Precisa de 5 PE para o nível 2, mais 7 para o nível 3, mais 9 para o nível 4 e assim por diante (+2 PE no custo de cada próximo nível); Pokémon continuam recebendo XP. As insígnias reconhecem 1, 10, 50 e 100 vitórias, além de sequências de 3, 5, 10 e 20 capturas.

O recorde é preservado quando uma sequência termina. Para contas antigas, parte da sequência atual salva: sequências anteriores à implementação não podem ser recuperadas.

O time pode ser filtrado por tipo, raridade, nome parcial ou nível, sem alterar a
numeração usada pelos outros comandos: `!pokemon time fogo`, `!pokemon time lendario`,
`!pokemon time char` e `!pokemon time nivel 25`. O número no início agora
seleciona a página: `!pokemon time 2`; use `nivel N` para filtrar por nível. As raridades aceitas são comum, incomum, raro, épico,
lendário e mítico, com ou sem acento e também no plural. A visualização
envia uma página por consulta, com até 12 Pokémon, e orienta o uso dos filtros na
legenda da imagem. Os filtros podem ser combinados com lógica cumulativa, por exemplo
`!pokemon time char fogo lendario nivel 25`: o resultado precisa corresponder ao
nome, tipo, raridade e nível informados. Mais de uma raridade funciona como
alternativa, por exemplo `!pokemon time lendario mitico`. Todos eles valem
também no modo texto, `!pokemon time txt` (veja abaixo). Os mesmos
filtros funcionam na Pokédex pessoal com `!pokemon pokedex fogo`,
`!pokemon pokedex raro`, `!pokemon pokedex char`, `!pokemon pokedex nivel 25` ou
combinados como `!pokemon pokedex char fogo lendario nivel 25`; um número sozinho continua abrindo a ficha
do Pokémon naquela posição. O resumo da Pokédex e o perfil do treinador identificam
o Pokémon ativo pelo respectivo número no time. Use `!pokemon time ativo` para abrir
a ficha completa do ativo, com HP, atributos, golpes, XP, tipos e item equipado.


### Ligas Pokémon (0.7.0)

O PvP usa times de três Pokémon da coleção, sem ajustar seus níveis reais:
Iniciante (1–10), Bronze (11–25), Prata (26–40), Ouro (41–60) e Diamante (61–100).

- `!pokemon liga`: consulta as faixas, a liga selecionada e sua escalação.
- `!pokemon liga iniciante`: seleciona a liga; a escolha fica salva por jogador e chat.
- `!pokemon liga time 1,3,5`: salva os três números da coleção (`!pokemon time`) na ordem de entrada.
- `!pokemon`: abre ou entra numa batalha usando o time salvo da liga selecionada.

É necessário ter três Pokémon diferentes da faixa e nenhum desmaiado. Após cada
nocaute, o próximo da escalação entra automaticamente e recebe a vez. A vitória,
rank e moedas só são concedidos quando os três adversários caem.

Desde a versão 0.7.2, o XP é calculado por Pokémon, pelo número de adversários que
ele derrotou na mesma partida: **0 nocautes = 1 XP, 1 = 3 XP, 2 = 5 XP e 3 = 7 XP**.
Todos que entraram em campo recebem, inclusive os derrotados; reservas que não
lutaram não recebem XP. Os nocautes são registrados antes de cada substituição,
e as recompensas são pagas apenas ao terminar a partida. Quedas por status ou
recuo contam para o Pokémon adversário que estava em campo; no nocaute simultâneo,
ambos recebem um nocaute. Empate, desistência e tempo esgotado continuam sem XP.
A contagem começa do zero a cada partida, sem sequência entre partidas.
O resumo final mostra os nocautes e XP de cada participante. Cada 9 XP dão um nível.

Ao subir além da faixa, ele sai automaticamente da escalação, mas continua na
coleção; a liga e as outras vagas permanecem salvas. Use o comando de escalação
para preencher as vagas antes da próxima batalha. Doação e enfermaria também
desocupam a vaga, preservando a identidade dos outros integrantes.

A batalha aberta aceita somente adversários da mesma liga. Comparando os dois
times ordenados por nível, cada par deve ter diferença de no máximo cinco níveis.
Sem adversário compatível, a batalha continua aguardando até o limite habitual de
30 minutos. A escalação fica bloqueada enquanto o jogador participa da batalha.
As caçadas continuam disponíveis para capturar Pokémon e formar novos times.



### XP por sequência de capturas (0.7.2)

O Pokémon usado na caçada recebe o XP da raridade mais um bônus pela sequência:
primeira captura **+0 XP**, segunda **+1 XP**, terceira e seguintes **+2 XP**.
O resultado mostra o total e a divisão entre raridade e sequência. Uma captura
comum rende 2, 3 e 4 XP, respectivamente; uma mítica rende 7, 8 e 9 XP.
O bônus pertence à sequência do treinador naquele chat, mesmo trocando o Pokémon.
Falha de captura, fuga ou desistência reiniciam a sequência; a próxima captura
bem-sucedida volta ao bônus zero. O recorde de capturas permanece salvo.


### PE do treinador por insígnias (0.7.2)

Cada insígnia contribui uma única vez para o PE total do treinador:

| Vitórias | Capturas seguidas | PE por insígnia |
|---|---|---:|
| Primeira vitória (1) | Capturador (3) | 3 |
| Batalhador (10) | Caçador (5) | 6 |
| Veterano (50) | Especialista (10) | 12 |
| Campeão (100) | Mestre da captura (20) | 24 |

As duas insígnias de cada linha são independentes e cada uma concede o valor
indicado. O perfil `!pokemon treinador` mostra os valores, as conquistas e o total
de PE por insígnias. As conquistas antigas também contam automaticamente.
Repetir uma sequência, consultar o perfil ou reiniciar o bot não duplica o bônus.
Quebrar a sequência não retira PE, pois vale o recorde permanente de capturas.
O bônus não conta como vitória para desbloquear outras insígnias e não concede XP
aos Pokémon. O novo nível do treinador também é usado na calibragem das caçadas.

O XP total existente é preservado ao aplicar a curva de níveis da versão 0.7.2.
O nível exibido é recalculado pela nova curva e pode diminuir, sem perda de XP
ou insígnias. O custo dos níveis dos Pokémon continua sendo 9 XP.

Pokémon novos começam com pelo menos um ataque ofensivo de um de seus tipos.
Quando ainda não aprenderiam um por nível, recebem um ataque básico do tipo
principal (por exemplo, Jato de Água para Squirtle). Coleções antigas recebem
a correção no próximo comando Pokémon fora de batalha; com quatro golpes, apenas
o último é substituído. A correção também elimina duplicatas e mantém o ataque obrigatório; remover o último ataque do próprio tipo é bloqueado.


### Golpes em português e sem duplicatas (0.7.3)

O bot identifica os golpes pelo slug da PokeAPI, preservado junto com o nome
traduzido. Assim, `Water Gun` e `Jato de Água` representam o mesmo golpe.
O catálogo local cobre os 937 golpes consultados em 09/09/2026. Usa os nomes em
português disponíveis no conjunto público [pogo-data-api](https://github.com/WatWowMap/pogo-data-api/tree/master/data/v1/translations),
complementados por traduções locais do bot; nem todos os nomes são oficiais.
Os identificadores vêm do [catálogo PokeAPI](https://github.com/PokeAPI/pokeapi/tree/master/data/v2/csv).
Golpes futuros ainda desconhecidos mantêm seu nome original até atualizar o catálogo.

A correção da coleção é aplicada ao próximo comando Pokémon fora de batalha:
traduz os nomes, elimina repetições sem preencher automaticamente as vagas extras
e garante ao menos um ataque ofensivo de um dos tipos. Pokémon na Joy passam pela
mesma correção ao retornar. O histórico de golpes esquecidos também é normalizado,
para impedir que a troca de idioma permita reaprendê-los. A garantia do ataque do
próprio tipo, introduzida durante o desenvolvimento, faz parte da versão 0.7.3.


### Aprendizado e reaprendizado (0.8.0)

A cada cinco níveis, o Pokémon recebe um golpe disponível para sua espécie e
nível que ainda não conhece e que ainda não foi oferecido. Havendo vaga entre os
quatro golpes, aprende automaticamente. Com quatro golpes, a oferta fica salva
no próprio Pokémon, sem expirar. Novas ofertas entram numa fila, preservando as
anteriores. Consultar a oferta não altera os golpes.

- `!pokemon escolher 2`: seleciona o Pokémon nº 2 da coleção.
- `!pokemon aprender`: mostra a primeira oferta pendente e os golpes atuais.
- `!pokemon aprender 3`: substitui o terceiro golpe pela oferta.
- `!pokemon aprender aceitar`: aceita a oferta se houver vaga livre.
- `!pokemon aprender recusar`: descarta a oferta, preservando os golpes atuais.
- `!pokemon reaprender`: lista golpes esquecidos ou recusados, por 50 moedas cada.
- `!pokemon reaprender 1 3`: recupera o primeiro golpe dessa lista no lugar do
  terceiro golpe atual. Com vaga livre, basta `!pokemon reaprender 1`.

O serviço aparece na `!loja`; a compra e a escolha do golpe são feitas juntas
pelo comando `!pokemon reaprender`. As moedas só são cobradas após validar saldo,
disponibilidade e substituição. Golpes repetidos e a remoção do último ataque do
próprio tipo são bloqueados. Nenhuma troca é permitida durante a batalha ou uma
remoção pendente. Golpes removidos em versões antigas também podem ser
reaprendidos, com consulta à PokeAPI quando o histórico completo não está salvo.
Ofertas e histórico acompanham o Pokémon na coleção, em doações e na enfermaria.
Não é mais necessário apagar um golpe antes de subir de nível. Ofertas começam
nas próximas subidas para níveis múltiplos de cinco; níveis anteriores não geram
ofertas retroativas.

A Pokédex pessoal também aceita filtros por tipo e raridade: `!pokemon pokedex fogo`,
`!pokemon pokedex água`, `!pokemon pokedex lendario` ou `!pokemon pokedex miticos`.
Aceita nomes em português com ou sem acento e identificadores de tipo em inglês.
Pokémon de dois tipos aparecem em ambos os filtros. Os números da coleção são
preservados; `!pokemon pokedex 2` continua abrindo a ficha do Pokémon nº 2.
Sem argumento, mostra todos os registros. Registros antigos sem tipos são
completados pela PokeAPI e salvos na primeira filtragem.


### Aprendizado e consulta da liga (0.8.3)

`!pokemon aprender` verifica o marco mais recente de cinco níveis quando ele
ainda não foi concluído. Se a espécie não tiver golpe novo nesse nível, o bot
avisa. A consulta concluída não concede ofertas extras ao repetir o comando.
`!pokemon liga time` consulta a escalação salva com números, níveis, HP e vagas,
inclusive durante batalhas. Para alterar, use `!pokemon liga time 1,3,5`.


`!pokemon time liga` é um atalho de `!pokemon liga time`: mostra a escalação
salva da liga selecionada, cujo nome aparece na resposta.
Para listar todos os Pokémon da coleção na faixa de uma liga, use
`!pokemon time bronze` ou `!pokemon time liga bronze`. Aceita iniciante, bronze,
prata, ouro e diamante e combina com os filtros existentes, por exemplo
`!pokemon time bronze fogo`. Ordena por nível decrescente; em empate, pela soma
dos atributos máximos, e depois pelo número original da coleção. Esses números
são preservados tanto no texto quanto nos cartões. O filtro não muda a liga
selecionada nem a escalação salva e pode incluir Pokémon desmaiados.

### Novidades da versão 0.9.1

- Mochila inicial com 50 vagas e expansões de +25 por 200 moedas; recompensas sem espaço ficam pendentes.
- Captura após a derrota com escolha entre Pokébola, Grande Bola e Ultra Bola, cada uma com teto de chance diferente.
- Bolas obtidas apenas pelo kit inicial, missões, bônus diário manual e nocautes PvP; estoques antigos são preservados.
- Bônus diário com três bolas aleatórias e recompensa de uma bola por nocaute conforme a liga PvP.
- Missões diárias com dificuldade e recompensas proporcionais ao nível, renovadas à meia-noite de São Paulo.
- PE do treinador, Pokébolas garantidas e chances de Grande Bola (25%), Ultra Bola (10%) e Reviver (20% independente) por missão.
- Reviver exclusivo das missões, com recuperação de 100% do HP e remoção de status fora de combate.
- MT de Ataque por 200 moedas e insígnias por 1, 10, 50 e 100 doações.

### MT de Ataque e doações

- `!loja comprar mt`: compra um MT de Ataque por **200 moedas**.
- `!pokemon mt`: consome um MT para adicionar um ataque aleatório compatível ao Pokémon ativo, se houver menos de quatro golpes.
- `!pokemon mt 2`: substitui o segundo golpe por outro ataque compatível e diferente dos conhecidos. Preserva ao menos um ataque do próprio tipo.
- O MT só é consumido quando o aprendizado dá certo; seu uso fica bloqueado durante combate ou remoção pendente.
- A primeira doação concluída com `!pokemon doar` conquista a insígnia **Doador de Pokémon**, com 3 PE do treinador. Doações anteriores à atualização não entram na contagem.
- Ao completar 10, 50 e 100 doações, conquista **Doador Generoso** (6 PE), **Benfeitor Pokémon** (12 PE) e **Mestre das Doações** (24 PE), respectivamente. As recompensas são cumulativas e concedidas uma única vez por insígnia; a contagem já salva vale para esses marcos. Consulte as conquistas com `!pokemon treinador`.

### Mochila e bolas de captura

Use `!mochila` (ou `!pokemon mochila`) para ver o inventário e a capacidade.
A mochila começa com **50 unidades**: cada bola, cura, MT ou item guardado ocupa
uma vaga; itens equipados não ocupam espaço. `!loja comprar mochila` custa
**200 moedas** e adiciona **25 vagas permanentes**, podendo ser comprado várias
vezes. Inventários antigos são preservados e recebem capacidade suficiente para
os itens já guardados. Compras sem espaço não gastam moedas.

| Bola | Multiplicador | Teto de chance | Fontes principais |
| --- | ---: | ---: | --- |
| Pokébola normal | Base × 1 | 75% | Kit, missões, diário e PvP Iniciante/Bronze |
| Grande Bola | Base × 1,5 | 88% | Missões, diário e PvP Prata/Ouro |
| Ultra Bola | Base × 2 | 95% | Missões, diário e PvP Diamante |

Após derrotar o selvagem, o bot mostra a quantidade e a **porcentagem de captura
para cada bola**, já considerando espécie, raridade, status e sequência. Escolha
com `!pokemon capturar pokebola`, `!pokemon capturar grande-bola` ou
`!pokemon capturar ultra-bola`. Os tetos são **75%**, **88%** e **95%**, respectivamente,
para que Grande Bola e Ultra Bola continuem diferentes mesmo com uma chance-base alta. Há uma
única tentativa: a bola é consumida ao lançar, inclusive em caso de falha, e o
selvagem foge se escapar. Durante a escolha, não é possível continuar atacando.
É permitido resgatar bolas antes de lançar. A escolha expira em
5 minutos; `!pokemon sair` permite desistir. Consultar o menu não renova o prazo.

As bolas não são vendidas na loja. Para obtê-las:

- `!mochila kit`: **10 Pokébolas**, uma única vez por treinador no chat.
- `!mochila diario`: **3 bolas aleatórias** por dia; cada sorteio tem 60% de
  Pokébola, 30% de Grande Bola e 10% de Ultra Bola. É preciso resgatar manualmente.
- PvP concluído: cada jogador recebe **1 bola por nocaute**. Iniciante e Bronze
  dão Pokébola; Prata e Ouro dão Grande Bola; Diamante dá Ultra Bola.
- Missões diárias continuam concedendo Pokébolas e sorteios de Grande/Ultra Bola.
- Recompensas sem espaço ficam pendentes; libere vagas e use `!mochila resgatar`.
  O kit inicial exige 10 vagas livres e continua disponível se não houver espaço.

Desistência, inatividade e batalhas sem adversário não concedem bolas. O bônus
diário renova à meia-noite no fuso configurado para as missões e não acumula
entre dias.

A mochila, a expansão, o kit e as recompensas pendentes são persistidos por chat
e treinador. Batalhas PvP, desafios de ginásio e caçadas — inclusive a fase de
captura — ficam temporariamente no Cassandra e são retomados após reiniciar o bot.
Estados concluídos, abandonados ou expirados não são retomados; um marcador
terminal curto evita ressuscitar uma batalha antiga durante a premiação e é
limpo depois. Estados que ainda estavam em preparação também são descartados.

### Missões diárias

Use `!missoes` ou `!pokemon missoes` para acompanhar o progresso. As missões
renovam à **meia-noite no horário de São Paulo** (`America/Sao_Paulo`, configurável
por `MISSOES_TIMEZONE`). O progresso conta a partir desta atualização, por chat
e treinador; não é necessário abrir o menu antes de jogar.

| Missão | Objetivo do dia | PE do treinador | Pokébolas simples |
| --- | --- | ---: | ---: |
| Explorador (níveis 1–5) | Derrotar 3 selvagens | 2 | 3 |
| Colecionador (níveis 1–5) | Capturar 2 Pokémon selvagens | 3 | 4 |
| Desafiante (níveis 1–5) | Vencer 1 batalha PvP | 3 | 3 |

`!missoes resgatar` entrega todas as missões concluídas ainda não resgatadas.
Cada missão inclui **um sorteio**: **25%** de chance de receber **1 Grande Bola**,
**10%** de receber **1 Ultra Bola** e **65%** de não receber bola bônus. Esse bônus
é adicional às Pokébolas simples garantidas; Grande e Ultra não saem juntas no
mesmo sorteio. Nos níveis 1–5, completar as três dá **8 PE do treinador e 10 Pokébolas simples**,
além de até três bolas bônus. O PE não altera o nível do Pokémon nem o contador
de vitórias e permanece no perfil após a virada do dia.

O resgate é único por missão e dia e salva PE, bolas e conclusão juntos. Mochila
cheia não perde prêmios: os três tipos de bola ficam pendentes e podem ser
retirados com `!mochila resgatar`, conforme houver espaço. As recompensas já
resgatadas e pendentes sobrevivem à renovação e ao reinício. Missões não
resgatadas expiram na virada do dia. Desistências não contam como vitória;
falhas de captura não contam como captura. O aviso de missão concluída aparece
no resultado da ação que completou o objetivo.

A dificuldade acompanha o nível do treinador: a cada **5 níveis**, acrescenta-se
um multiplicador às metas, ao XP e às Pokébolas simples. Nos níveis **1–5** vale
×1; **6–10**, ×2; **11–15**, ×3; e assim por diante. Por exemplo, nos níveis 6–10
as metas são 6 selvagens, 4 capturas e 2 vitórias, com total de 16 XP e 20
Pokébolas simples. As chances de Grande/Ultra continuam em 25%/10%, com um sorteio
por missão. A faixa é fixada ao consultar as missões ou realizar a primeira ação
válida do dia; subir de nível depois disso só muda as metas no dia seguinte.

### Reviver — exclusivo das missões

Cada missão resgatada tem **20% de chance independente** de dar **1 Reviver**,
além dos outros prêmios. A chance não muda com o nível do treinador. O item não
pode ser comprado. Se não houver espaço, fica pendente para `!mochila resgatar`.

Use `!pokemon reviver` para o ativo ou `!pokemon reviver 2` para o segundo Pokémon
do time. Só funciona fora de batalhas e caçadas, em Pokémon desmaiados: recupera
**100% do HP máximo** e remove o status. Uma tentativa
inválida não consome o item. Pokémon na enfermaria devem aguardar o atendimento.

### Time em texto puro

`!pokemon time txt` responde com a listagem do time em uma única mensagem de
texto, sem gerar os cartões com as fotos. Mostra todos os resultados dos filtros, a barra de HP, o XP de cada um e o bloco da Enfermeira
Joy, e pode ser pesquisada dentro da conversa no WhatsApp.

O marcador `txt` (ou `texto`) pode vir em qualquer posição e combina com todos os
filtros existentes: `!pokemon time txt fogo lendario`, `!pokemon time bronze txt`
ou `!pokemon time txt char nivel 25`. Os modos `!pokemon time ativo`,
`!pokemon time csv` e `!pokemon time liga` seguem inalterados, assim como o
`!pokemon time` sem argumento, que continua enviando os cartões.

Para ordenar o time pela soma dos atributos (HP máximo, ataque, defesa,
ataque especial, defesa especial e velocidade), use `!pokemon time >`
do mais forte ao mais fraco ou `!pokemon time <` na ordem inversa.
Funciona nos cartões e no modo texto, combinado com filtros, por exemplo:
`!pokemon time fogo >` ou `!pokemon time txt bronze <`.
A ordenação preserva os números usados para escolher cada Pokémon e,
quando combinada com uma liga, substitui a ordem padrão por nível.

### Correções de retorno do ginásio (0.15.2)

- Ganhos grandes processam todas as subidas de nível e conservam apenas a sobra
  de XP. Progressos antigos como `15/9` são corrigidos automaticamente ao iniciar.
- Ao ser derrubado, o time defensor volta desmaiado e precisa ser revivido ou
  enviado à Enfermeira Joy; subir de nível não cura um Pokémon desmaiado.
- `!pokemon pocao [número]` recupera 40% do HP do Pokémon indicado, usando o
  ativo quando o número é omitido. A nova `!pokemon pocao-maxima [número]`
  custa 60 moedas e restaura todo o HP.

### XP de combate nos ginásios (0.15.1)

- Tentativas de ginásio dão XP-base a cada participante e +1 XP individual por
  defensor nocauteado, valorizando o progresso mesmo antes da vitória completa.
- Derrota concede 3 XP-base, primeira vitória 7, revanche diária 4 e vitória
  repetida no mesmo dia 2. Moedas, pedras e PE mantêm seus limites diários.

### Exploração, vínculo e progressão diária (0.15.0)

- `!mochila diario` mantém uma sequência: começa com 3 bolas, cresce até 7
  e entrega uma Fruta Frambo Dourada a cada 7 dias consecutivos.
- `!pokemon clima` mostra o bioma atual, os três biomas da rotação diária e,
  separadamente, somente os biomas que não podem ser acessados por horário.
  `!pokemon cacar floresta` escolhe uma delas. Floresta, praia, caverna,
  cidade, lago e vulcão possuem tipos, cores e cenários próprios; o clima
  aumenta a presença dos tipos favorecidos.
- Nas imagens de batalha, os Pokémon ficam mais afastados nas laterais e os
  golpes aparecem maiores, lado a lado, no corredor central.
- A área automática usa o horário do fuso configurado no bot. Estados de
  caçada restaurados também recuperam corretamente o cenário do bioma.
- Fruta Frambo recupera 20 pontos de motivação no ginásio e pode ser comprada.
  A dourada recupera tudo. Exemplos: `!pokemon ginasio fruta pedra 1` e
  `!pokemon ginasio fruta-dourada pedra 1`.
- `!pokemon pokedex descobertas` mostra espécies vistas, capturas, shiny,
  primeiras descobertas e silhuetas ainda desconhecidas. Cada espécie registra
  também o maior nível capturado.
- Conquistas liberam títulos. Consulte e escolha com `!pokemon titulo [número]`;
  o título selecionado aparece no perfil do treinador.
- `!pokemon amizade [número]` mostra o vínculo de 0 a 255. Ganhar XP concede
  10 pontos e receber poções ou curas concede 2; evoluções por amizade continuam
  sendo verificadas ao subir de nível.

### Ginásios, evolução, trocas e eventos (0.10.0)

Consulte `!pokemon ajuda` para começar ou abra um guia específico:
`!pokemon ajuda batalhas`, `!pokemon ajuda ginasios`,
`!pokemon ajuda cacadas`, `!pokemon ajuda ligas`, `!pokemon ajuda time`
e `!pokemon ajuda evolucao`. Os guias explicam preparação, comandos e regras
com exemplos. Também aceitam a ordem `!pokemon ginasio ajuda`,
`!pokemon cacar ajuda` ou `!pokemon liga ajuda`, inclusive com acentos.
A consulta funciona durante partidas sem gastar turno nem acionar o líder.

- `!pokemon ginasio`: lista cinco ginásios em sequência — Pedra, Água,
  Elétrico, Planta e Fogo — com líderes de níveis 10, 20, 30, 40 e 50.
  `!pokemon ginasio agua` mostra o time do líder e sua pedra.
- `!pokemon ginasio time 1,3,5` escala três Pokémon saudáveis.
  `!pokemon ginasio desafiar pedra` inicia a batalha 3 × 3, usando os
  comandos habituais de ataque, defesa, cura e poção. O líder joga
  automaticamente e o próximo Pokémon entra após um nocaute. A escalação
  é persistida; doações e envio para a enfermaria deixam vagas que precisam
  ser preenchidas novamente.
- Somente Pokémon que entraram no combate recebem XP. O valor-base é 3 na
  derrota, 7 na primeira vitória, 4 na revanche premiada do dia e 2 nas demais
  vitórias do mesmo dia. Cada defensor nocauteado concede +1 XP ao Pokémon
  responsável; por exemplo, perder após dois nocautes rende 5 XP. A primeira
  vitória também dá insígnia, 100 moedas e uma pedra; a revanche premiada dá
  25 moedas e 25% de chance da pedra. Esses prêmios reiniciam à meia-noite de
  São Paulo, mas o XP de combate continua valendo. O treinador recebe 6 PE na
  primeira vitória, 3 PE na revanche premiada e 1 PE na derrota. Desistências
  e expirações não dão XP. Ginásios não dão pontos no ranking PvP nem
  Pokébolas por nocaute.
- Quem vence assume a liderança naquele chat. Os três Pokémon escalados
  saem da coleção disponível e ficam **inativos e reservados** até outro jogador
  derrubar o líder. Não podem ser usados, doados, trocados ou alterados nesse período.
  `!pokemon ginasio` e `!pokemon ginasio pedra` mostram líder, permanência e time.
  Cada defensor começa com 100% de motivação, perde 5 pontos por hora completa
  e mais 12 depois de cada defesa vencida, até o mínimo de 20%. A motivação reduz
  gradualmente o HP e os atributos usados nas batalhas; no mínimo, o Pokémon luta
  com 60% da força original. Um coração acima de cada defensor mostra visualmente
  a motivação restante e vai esvaziando junto com ela. O líder pode usar
  `!pokemon ginasio pocao pedra 1` para gastar uma Poção de Vida e recuperar
  40 pontos da motivação do defensor escolhido. Uma poção não é consumida se a
  motivação já estiver cheia ou se o número for inválido. Ao ser liberado, o time
  retorna ao fim da coleção preservando os dados e HP de quando assumiu.
  Confira a nova numeração com `!pokemon time` e refaça as escalações necessárias.
- As imagens das batalhas e encontros selvagens usam sprites maiores, mantendo
  a diferença proporcional de altura entre as espécies.
- Mais de 6 horas de permanência dão **50 moedas**, pagas ao antigo líder
  somente quando ele for derrubado, uma vez por ocupação. Exatamente 6 horas
  ainda não dão a recompensa. A liderança persiste após reiniciar o bot.
  Você não pode desafiar seu próprio ginásio. É possível reconquistar a liderança
  no mesmo dia; as recompensas de vitória continuam limitadas a uma por dia.
- **PE (Pontos de experiência)** é o nome da progressão do treinador.
  O progresso antigo é preservado; XP continua sendo a progressão dos Pokémon.
- Cada encontro de caçada tem **1/512** de chance de ser **✨ Shiny**, com
  imagem especial da [PokéAPI](https://pokeapi.co/docs/v2#pokemon).
  Shiny não muda atributos nem a chance de captura e é preservado na evolução,
  nas doações, nas trocas e no time reservado do ginásio.
- `!pokemon evoluir 3 pedra-agua` usa uma pedra compatível. Estão
  disponíveis `pedra-agua`, `pedra-trovao`, `pedra-fogo`,
  `pedra-folha` e `pedra-lua`. A forma evoluída é consultada na
  [PokéAPI](https://pokeapi.co/docs/v2); a lista de compatibilidade desta
  versão fica em `src/zapbot/pokemon/legacy/aventuras.cljs`. Evoluções regionais ou com
  outras condições não são inferidas. Nível, XP e item equipado são
  preservados, e os atributos são recalculados no mesmo nível.
  Pedras recebidas com mochila cheia ficam pendentes para `!mochila resgatar`.
- `!pokemon negociar 1 2 @pessoa` oferece seu Pokémon nº 1 pelo nº 2 da
  outra pessoa. Também pode responder a uma mensagem dela. O destinatário
  usa `!pokemon negociar aceitar <id>` e o autor conclui com
  `!pokemon negociar confirmar <id>`. Ambos podem usar
  `!pokemon negociar cancelar <id>`. Propostas expiram em cinco minutos
  ou ao reiniciar o bot. Mudanças nos Pokémon invalidam a proposta; os
  dois participantes precisam estar fora de combate. Os registros completos,
  incluindo itens equipados, são trocados juntos. Evoluções por troca simples
  acontecem automaticamente; Karrablast e Shelmet exigem um ao outro como
  parceiro. Evoluções por troca segurando item ainda não estão disponíveis,
  pois esses itens evolutivos não existem no inventário. `!pokemon trocar`
  continua selecionando o ativo.
- Itens oficiais de troca — Revestimento Metálico, Escama de Dragão, Upgrade,
  Protetor, Pedra do Rei, Eletrizador, Magmarizador, Tecido do Ceifador,
  Escama Prisma, Chicote Doce e Sachê Perfumado — são obtidos nas missões.
  Equipe com `!pokemon equipar <número> <item>` antes da negociação; o item
  correto é consumido apenas quando a evolução acontece. A Pedra Solar é
  usada diretamente com `!pokemon evoluir <número> pedra-solar`.
- A amizade começa em 70 e sobe 10 pontos sempre que o Pokémon recebe XP em
  batalhas, ginásios, caçadas ou raids. Evoluções por amizade são verificadas
  ao subir de nível e respeitam os requisitos de dia/noite da PokéAPI.
- Condições sem equivalente direto no WhatsApp — item de troca, local, clima,
  gênero, atributos, golpe conhecido, espécie no time, passos, giro e modo
  cooperativo — usam o **Catalisador Evolutivo**. Ele é recompensa garantida
  nas missões diárias difíceis e semanais. Use
  `!pokemon evoluir <número> especial [destino]`; quando houver ramificações,
  o bot lista os destinos válidos antes de consumir o item.
- `!pokemon eventos` mostra o surto atual. A cada seis horas, alternam-se
  quatro eventos globais. Cada caçada tem 50% de chance de escolher uma das
  quatro espécies do evento; os outros encontros seguem o bioma.
  O evento aparece na mensagem do encontro. Permanecem as três tentativas
  de captura, o consumo de bolas, a chance de fuga e o cooldown.

`npm run build` gera o bot.

### Correções visuais e de batalha (0.15.3)

- A imagem de evolução mostra lado a lado a forma anterior e a forma evoluída.
- Respostas aninhadas do turno automático do líder são convertidas corretamente em texto, sem `[object Object]`.
- Quando o líder troca um Pokémon derrotado, o estado intermediário não revela o menu de golpes do NPC.
- `!pk bug` registra a mensagem respondida — ou, sem resposta, a mensagem anterior — e a versão atual no Cassandra. Administradores podem consultar com `!pk bugs [versão]`, detalhar com `!pk bug ver <número>` e encerrar com `!pk bug resolver <número>`.
- `!pk favorito <número>` marca um Pokémon favorito e o torna ativo quando ele voltar saudável da Joy ou de um ginásio. Use `!pk favorito remover` para desmarcar.
- Escalações nomeadas não reservam Pokémon: `!pk time salvar os fodoes 1,4,7`, `!pk times`, `!pk time ver os fodoes`, `!pk time usar os fodoes liga|ginasio` e `!pk time excluir os fodoes`.
- Atalhos adicionais: `!pk pdx` para a Pokédex e `!pk gin des pedra` para desafiar o ginásio.
- `!pk ajd` exibe em uma única página todos os comandos Pokémon abreviados; `!pk ajuda atalhos` é equivalente.
- Atalhos também funcionam em subcomandos, por exemplo `!pk tm usa os fodoes gin`, `!pk lig tm`, `!pk gin hist pedra` e `!pk raid atk 1`.
### Captura e mensagens de batalha (0.15.5)

- Rodapés de luta resumidos com `!pk atacar ajuda` para ataques, defesa, curas e poções. Nomes e descrições no menu de golpes não geram efeitos visuais de status.

- Capturar um selvagem na primeira bola dá +1 XP ao Pokémon ativo, além dos bônus de raridade e sequência. O menu mostra estoque, chances e tentativas; instruções completas em `!pk cap ajuda`.

### Ginásios: proteção das rodadas e menu simplificado (0.15.4)

- A lista de ginásios mostra apenas líderes e desbloqueios. Regras, recompensas e comandos ficam em `!pk gin ajuda`.
- O coração de motivação aparece apenas nos defensores de jogadores, não nos NPCs.
- Quando o último golpe do líder derrota o time desafiante, a mensagem preserva o ataque e o dano antes do encerramento da batalha.
- Se o líder cair por recuo/status, seu reserva conclui o turno automaticamente; `!pk bug` e `!pk bugs` não avançam a batalha.
- O líder só responde a uma ação de combate do desafiante que efetivamente passou a vez. Consultas, comandos inválidos e comandos de terceiros não acionam ataques; comandos Pokémon do mesmo chat são processados em sequência, incluindo a resposta automática do líder.

O inicial só pode ser escolhido uma vez por treinador em cada chat.
Mandar o único Pokémon para a Enfermeira Joy, doá-lo ou ficar com a equipe
vazia não libera outro inicial. Contas antigas são reconhecidas pelo
histórico; dois pedidos simultâneos também não entregam dois iniciais.

### Novidades Pokémon — 15/09/2026

- `!pokemon ginasio ranking [nome]`: rankings por defesas vencidas e tempo acumulado de liderança, por ginásio. Inclui o tempo da ocupação atual; defesas anteriores à atualização não podem ser recuperadas.
- `!pokemon ginasio historico [nome]`: últimos 10 resultados, com data, desafiante e líder. São armazenadas as últimas 50 batalhas de cada ginásio.
- `!pokemon time shiny`: fotos dos shiny disponíveis, combinável com filtros, ordenação e `txt`. `!pokemon shiny` ou `!pokemon pokedex shiny` consulta a coleção histórica de espécies. Capturas, recebimentos e evoluções ficam registrados mesmo após transferência; ao evoluir, as duas espécies permanecem no histórico. Shiny antigos ainda disponíveis, na enfermaria ou em ginásios são recuperados ao consultar.
- `!pokemon missoes semanais [resgatar]`: vencer em 2 ginásios diferentes (60 moedas), capturar 5 tipos diferentes (50 moedas) e vencer 3 batalhas PvP (60 moedas). Reinicia às segundas-feiras no fuso configurado para missões. Resgate uma vez por missão, antes da virada. Progresso e pagamento são salvos na mesma conta da loja.

#### Raid cooperativa

1. `!pokemon raid abrir <liga>` abre inscrições para 2 a 6 jogadores.
2. Todos, inclusive o criador, enviam `!pokemon raid entrar [número]`. Sem número, inscreve o ativo. O Pokémon precisa ter HP, pertencer à liga e possuir um ataque de dano.
3. O criador envia `!pokemon raid iniciar`.
4. Na sua vez, use `!pokemon raid atacar <1-4>`. `!pokemon raid` mostra HP, participantes e golpes disponíveis.

O chefe é Snorlax. A raid usa uma cópia do Pokémon e do HP da inscrição; dano não altera a coleção. O chefe contra-ataca a cada ação que não o derrota. O dano considera poder e atributos físicos/especiais; status, itens e vantagens de tipo não são usados neste modo. Pokémon desmaiados deixam de receber turnos.

Inscrições expiram após 15 minutos e o combate após 30 minutos. O chat tem intervalo de 6 horas entre inícios. `raid sair` remove a inscrição; o criador pode usar `raid cancelar` antes do combate. Na vitória, quem causou dano recebe 40 moedas, 6 PE para o treinador e 6 XP para o Pokémon inscrito, inclusive se desmaiou, com limite de uma recompensa diária por jogador/chat no fuso das missões. O XP acompanha o Pokémon mesmo que a ordem da equipe mude. Se ele estiver na enfermaria, reservado em um ginásio ou transferido, o XP fica pendente na conta do participante até o mesmo Pokémon voltar à equipe e o jogador usar um comando Pokémon. Subidas de nível processam evolução e aprendizado de golpes normalmente. Raid e turnos são persistidos e respeitam os prazos após reiniciar o bot.

Guias: `!pokemon ajuda raid`, `!pokemon ajuda shiny` e `!pokemon ajuda semanais`. Novidades também disponíveis em `!status`.

### Atualização 0.12.1

- Raids marcam com @ quem deve atacar e descrevem golpe, Pokémon, alvo e dano, incluindo o contra-ataque do Snorlax.
- `!missoes` mostra todas; `!missoes diarias` e `!missoes semanais` filtram. Adicione `resgatar` para receber as recompensas da categoria. `!missoes resgatar` continua resgatando as diárias.
- Todas as missões garantem Pokébolas. Capturas diárias garantem também Grandes; PvP diário e missões semanais incluem Ultras. Recompensas diárias crescem junto das metas a cada cinco níveis.
- Compre cartões por 20 moedas com `!loja comprar cartao-presente` e envie com `!presente @amigo` (também `!pokemon presente @amigo`). Cada cartão entrega automaticamente 3 Pokébolas (65%), 2 Grandes (25%) ou 1 Ultra (10%). Sem espaço, as bolas ficam em `!mochila resgatar`.
- Missões de presentes: 2 envios diários na faixa inicial e 10 semanais. Envios para si mesmo não são permitidos.


### Coleção Pokémon, espaço e professor

- `!pk tm` mostra todos os Pokémon disponíveis da coleção, incluindo os que estavam no antigo PC. Uma imagem por consulta, com até 12 Pokémon. `!pk tm 2` abre a página seguinte.
- Filtros e ordenação: `!pk tm fogo >`, `!pk tm shiny raro`, `!pk tm bronze`, `!pk tm nivel 20`. Para continuar: `!pk tm 2 fogo >`. Os números dos cards são os originais da coleção. `!pk tm txt` e `!pk tm csv` exportam a listagem completa.
- Ginásios e ligas continuam com escalações de três Pokémon. O ativo, os favoritos e as escalações existentes são preservados. A migração adiciona o antigo PC ao fim da coleção, sem reordenar os índices atuais, inclusive durante combates, e é aplicada já na leitura do Cassandra.
- Estoque inicial de 26 Pokémon; cada compra em `!pk espaco comprar` acrescenta 50 vagas por **200 moedas**, preço fixo em todas as compras. Expansões já adquiridas continuam valendo. `!pk espaco` mostra a capacidade e as vagas já compradas, incluindo as do antigo PC sem nova cobrança. `!pk pc` apenas orienta a usar a coleção; `!pk pc comprar` continua aceito por compatibilidade. Não há depósito separado.
- Pokémon com a Joy e defendendo ginásios também contam no estoque. Seus retornos sempre são preservados. Quem já está acima do limite mantém todos os Pokémon e pode usá-los, mas precisa liberar/comprar vagas para novas aquisições. Caçadas, bolas de captura e doações recebidas verificam a capacidade antes de consumir recursos.
- `!pk professor enviar <número>` prepara uma transferência **definitiva**, individual. A mensagem mostra o Pokémon e o comando `!pk professor confirmar <código>`, com código de 3 dígitos válido por 5 minutos. `!pk professor cancelar` desiste. Sem confirmação, nada é enviado. Favoritos são protegidos; Pokémon na Joy ou em ginásios precisam voltar à coleção. Batalhas, caçadas, raids e alterações pendentes bloqueiam a operação.
- Cada transferência libera uma vaga e concede **1 cartão da família evolutiva** (Pidgey, Pidgeotto e Pidgeot usam a família Pidgey). O item equipado retorna à mochila. Cartões e remoção do Pokémon são persistidos no mesmo registro; confirmação repetida não entrega outra recompensa. Mudanças no Pokémon invalidam o envio.
- `!pk professor cartoes` mostra o saldo. `!pk professor usar <número>` consome um cartão da família correspondente e concede **+3 XP**: três cartões completam os 9 XP de um nível. No nível 100, não consome. XP e consumo são persistidos juntos, preservando identidade, shiny, itens, HP/status e o progresso existente. Ao subir de nível, seguem as regras usuais de golpes e evolução; as evoluções por item e troca continuam funcionando.
- Ajuda: `!pk tm ajuda`, `!pk pc ajuda`, `!pk professor ajuda`.

### Estabilidade e saúde do WhatsApp

Consulte [o relatório e guia de operação](docs/estabilidade-whatsapp.md) para
estados, timeouts, limites da verificação, deploy e rollback preservando a sessão.

Para CPU, RAM, latência e possíveis processos órfãos, consulte
[o diagnóstico de recursos do Chromium e Node](docs/recursos-chromium.md),
incluindo as variáveis para desativar as novas flags e a coleta de métricas.

```bash
sudo docker exec zapbot node scripts/healthcheck.js
sudo docker logs --since 10m --timestamps zapbot
```

Somente `READY` com navegador conectado e página aberta retorna saúde `ok`.
O watchdog de 180s é diagnóstico; não reinicia o bot.
