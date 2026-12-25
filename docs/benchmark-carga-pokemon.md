# Ensaio de capacidade sintético — Pokémon Odisseu

## Objetivo e limites

Medir a capacidade de processamento de comandos Pokémon antes de estimar quantos usuários/grupos podem jogar simultaneamente. **Não é um teste de produção.** Não usa VM, HOLD, WhatsApp, Chromium, dados reais nem banco compartilhado. A capacidade do WhatsApp e a entrega das mensagens não estão medidas.

O ensaio sobe uma JVM com Datomic Local em diretório temporário novo; o cliente HTTP oficial e o presenter Node são usados, com identidade extraída de mensagens fictícias. O transporte apenas verifica os envelopes; não envia mensagens. O adaptador CLJS inteiro, as filas do WhatsApp e a rede real não participam. O catálogo é local; renderizações passam pelo Sharp e podem usar silhuetas quando falta arte local. Downloads externos do renderizador são proibidos. A comparação com a VM de produção exige medir Chromium, concorrência de outros módulos e o mesmo perfil de hardware, armazenamento e base histórica.

## Reprodução

Requisitos: Java 21, CLI Clojure, Node 24 (ou versão de runtime homologada), dependências do projeto disponíveis no cache local. Não copie .env, sessões, configurações de produção ou bancos existentes.

```sh
PUPPETEER_SKIP_DOWNLOAD=true npm ci --no-audit --no-fund
clojure -P
node scripts/benchmark-pokemon-load.cjs > resultado.json 2> benchmark.log
```

Opcional: `CLOJURE_BIN` com caminho da CLI. Variáveis `BENCH_USERS` (80), `BENCH_GROUPS` (20), `BENCH_SECONDS` (30). São limitadas; o processo cria uma porta loopback livre, tokens descartáveis e uma base nova, limpa ao finalizar. A JVM recebe heap 2 GiB, inicial 256 MiB, quatro processadores ativos; o servidor HTTP usa 8 workers e o cliente Node compartilha 4 sockets (comportamento existente). O timeout do cliente é 8 s. Não use este script como load generator contra uma URL existente.

## Método

Aquecimento de 10 segundos a 1 comando/s, depois 1, 3, 5 e 10 comandos/s durante 30 s por etapa; burst de 10 s a 20 comandos/s. Carga aberta: o relógio não espera a resposta anterior para emitir a próxima. Limite de 80 em voo e um comando por usuário em voo; chegada que exceda o limite é contabilizada como descarte, não silenciosamente ignorada. O histórico do jogo sintético permanece entre etapas, respeitando cooldown, estoque, limites e regras atuais.

Mix por 10 comandos: dois perfis, duas mochilas, uma missão, uma consulta de raid, quatro ações de caçada (iniciar, atacar ou capturar conforme estado). Uma consulta sem raid ativa é leitura vazia, não simula o custo de uma batalha de raid. A contagem de ações realizadas é registrada; não tratar elegibilidade bloqueada por regra do jogo como captura ou batalha executada.

## Métricas

- Ofertados, aceitos, completados, descartados, erros por código, pico em voo, taxa real de conclusão por segundo (incluindo drenagem).
- Latência p50/p95/p99 do instante de chegada programada ao envelope; inclui atraso de agendamento, HTTP e preparação de mídia/texto.
- Latência HTTP individual (inclui Datomic/bridge) e imagem separadas; o tempo interno do Datomic não é isolado. Métricas por classe de comando.
- RSS e %CPU do processo Node/JVM por segundo (amostras do `ps`; %CPU pode representar média histórica, não utilização instantânea), atraso p99 do event loop.
- Número de mensagens, bytes de imagem e tentativas de download bloqueadas. Não há ACK do WhatsApp.

A recomendação de capacidade só deve ser emitida após medir as etapas e repetir os resultados; considere margem, p95/p99, erros e descarte, não apenas média. Nenhuma estimativa preliminar é capacidade comprovada.

## Resultado parcial — renderização isolada

Execução cloud Linux x86_64, Node v24.24.0, 9 CPUs lógicas, 9,7 GiB de RAM visíveis; revisão de jogo `9eda014f5852b6033537dc3d542d28ba9753ce90`. Comando: `node scripts/benchmark-pokemon-load.cjs --images-only`. Três aquecimentos + 20 amostras sequenciais por cartão, usando silhuetas locais e sem rede. Foram bloqueadas 96 tentativas de obter sprites remotos (zero downloads); esse teste não reproduz cache de arte completo.

- Caçada: p50 42,65 ms, p95 59,31 ms, p99 83,58 ms; 44.825 bytes.
- Treinador: p50 174,14 ms, p95 217,63 ms, p99 218,01 ms; 114.034 bytes.
- Raid: p50 33,43 ms, p95 45,44 ms, p99 57,49 ms; 29.768 bytes.

Arquivo bruto: [pokemon-carga-imagens.json](benchmarks/pokemon-carga-imagens.json). Treinador foi o cartão mais caro neste ensaio; não é limite de processamento de comandos. Os 49 testes existentes do cliente, comandos e presenter Node foram aprovados; não substituem a execução de carga com Datomic.

## Bateria 1 — Datomic + bridge + Node (30 s por taxa)

80 treinadores sintéticos provisionados em 20 grupos; 10 comandos de aquecimento não incluídos abaixo. Cinco raids abertas pelo endpoint oficial; a carga inclui consultar raids reais quando ativas, não executar ataques de raid. Estado inicial de treinador novo, não cópia dos dados de produção. Não confundir 80 identidades com 80 comandos simultaneamente em voo.

| Ofertado (cmd/s) | Ofertados/completos | Completos/s¹ | P50 ms | P95 ms | P99 ms | Pico em voo |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 30/30 | 1,03 | 86,59 | 262,85 | 316,77 | 1 |
| 3 | 90/90 | 3,03 | 58,13 | 258,69 | 385,56 | 2 |
| 5 | 150/150 | 4,97 | 56,00 | 318,96 | 576,07 | 3 |
| 10 | 300/300 | 9,94 | 66,09 | 397,27 | 603,45 | 5 |
| 20 (burst 10 s) | 200/200 | 19,67 | 112,29 | 523,22 | 674,04 | 8 |

¹ Taxa calculada do primeiro agendamento ao último comando concluído, incluindo drenagem. Como o último agendamento ocorre antes do término nominal, taxas pequenas podem aparecer ligeiramente acima da nominal.

**770/770 comandos concluídos, zero falhas, zero descarte.** Os resultados de negócio incluem 25 caçadas iniciadas, 56 turnos reais, 11 tentativas de captura, 27 leituras com raid ativa e 216 bloqueios de elegibilidade na caçada (cooldown, outro jogador no grupo, Pokémon indisponível etc). Esses bloqueios são respostas válidas, não transações de batalha executadas. O mix e o nível de carga de escrita variam com o estado do jogo.

No burst, HTTP individual p95 91,98 ms; imagem p95 536,68 ms; atraso p99 do event loop 38,73 ms. RSS máximo observado: JVM 612,35 MiB, Node 257,29 MiB. CPU média histórica de processo ao longo do burst atingiu 55,6% JVM e 32,7% Node (100% equivale a um núcleo; não é utilização total do host). O renderizador tentou buscar sprites 480 vezes, todas bloqueadas localmente; o fallback de silhuetas não representa a latência da arte remota. O heap configurado é 2 GiB, mas RSS não é ocupação do heap.

Dados brutos incluindo recursos por segundo, latências de endpoint, imagens e classes de comando: [pokemon-carga-30s.json](benchmarks/pokemon-carga-30s.json).

## Bateria 2 — repetição (60 s por taxa)

Mesma máquina e mesmo código de jogo, nova base sintética, 80 treinadores/20 grupos, cinco raids abertas. Comando: `BENCH_SECONDS=60 node scripts/benchmark-pokemon-load.cjs`.

| Ofertado (cmd/s) | Ofertados/completos | Completos/s | P50 ms | P95 ms | P99 ms | Pico em voo |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 60/60 | 1,02 | 58,47 | 273,69 | 293,05 | 1 |
| 3 | 180/180 | 3,01 | 61,98 | 270,69 | 413,68 | 2 |
| 5 | 300/300 | 5,01 | 60,83 | 297,27 | 365,92 | 3 |
| 10 | 600/600 | 9,99 | 72,05 | 453,49 | 586,71 | 5 |
| 20 (burst 10 s) | 200/200 | 19,30 | 113,27 | 554,85 | 659,99 | 8 |

**1.340/1.340 completos, zero erros/descarte.** O pior p95 a 10 cmd/s nas duas baterias foi 453,49 ms. Nesta execução: 38 inícios de caçada, 97 turnos, 23 tentativas de captura, 43 consultas com raid ativa e 378 bloqueios de elegibilidade em caçada. No burst, HTTP p95 108,86 ms; imagem p95 563,92 ms; event loop p99 49,25 ms. RSS máximo: JVM 732,04 MiB, Node 261,32 MiB. CPU de processo histórica no burst: JVM 40,5%, Node 34,7%. 798 buscas externas bloqueadas pelo modo offline.

Total combinado das duas baterias: 2.110/2.110 comandos, excluindo aquecimento. Não houve saturação no patamar sustentado testado, 10 cmd/s, nem no burst curto a 20 cmd/s. O limite máximo sustentável ainda não foi encontrado. A relação entre p95 das requisições HTTP e imagens indica que a renderização merece acompanhamento especial quando aumentar a proporção de perfis/cartões; não se pode atribuir causalidade só comparando percentis de populações distintas.

Dados brutos: [pokemon-carga-60s.json](benchmarks/pokemon-carga-60s.json).

## Ondas simultâneas (30 e 80)

`node scripts/benchmark-pokemon-load.cjs --waves-only`: nova base com 80 treinadores/20 grupos. Aquecimento, depois 30 e 80 comandos agendados para o mesmo instante, todos de usuários distintos por onda; não altera o limite de 4 sockets do cliente. Latências incluem aceitações e rejeições HTTP, não ACK do WhatsApp.

| Onda | Aceitos pelo gerador | Envelopes completos | Rejeições de negócio | Descartados | P95 ms | P99 ms | Drenagem |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 30 | 30 | 27 | 3 | 0 | 1.435,54 | 1.452,88 | 1,45 s |
| 80 | 80 | 68 | 12 | 0 | 2.848,19 | 2.919,54 | 2,92 s |

Todas as 15 rejeições foram `CHAT_HUNT_BUSY`: duas caçadas concorrentes no mesmo grupo competiram pela regra que permite somente uma. O backend recusou o conflito, em vez de iniciar caçadas duplicadas; o presenter tem mensagem correspondente para esse código. O harness registra essa rejeição pelo código HTTP sem executar a formatação de erro do adaptador. Portanto, 110/110 solicitações terminaram (95 envelopes normais + 15 rejeições de negócio), sem perda, timeout ou falha de infraestrutura; **não** são 110 operações bem-sucedidas. Não há prova de 80 comandos simultâneos sustentados; é um burst sincronizado de uma rodada.

Na onda de 80, HTTP p95 1.341,96 ms, imagem p95 1.192,53 ms, atraso p99 do event loop 35,59 ms. Pico em voo 80, RSS amostrado JVM 588,66 MiB/Node 220,43 MiB. Dados brutos: [pokemon-carga-ondas.json](benchmarks/pokemon-carga-ondas.json).

## Recomendação operacional

- Começar com **3–5 comandos Pokémon por segundo globalmente** como orçamento inicial de uma homologação controlada, sem prometer capacidade em produção. A fila pode ser regulada por grupo e usuário para evitar tempestades de comandos; não há proposta de alteração de runtime neste PR. Os dois ensaios suportaram 10/s sustentados nas janelas curtas testadas e 20/s por 10 s, com margem de latência local, mas não encontraram o ponto de saturação.
- Monitorar latência fim-a-fim real (p95 inicialmente < 2 s, p99 < 5 s como objetivos a validar), erros de infraestrutura (< 1%), filas, tempo de entrega do WhatsApp, GC/heap, RSS de Node/JVM/Chromium e volume de renderização. Não tratar cooldown e concorrência de caçada como incidentes de infraestrutura.
- Fazer ensaio de maior duração (30–60 min), com base sintética histórica representativa, mistura de PvP, batalhas e capturas/raids ativas efetivamente executadas, imagens presentes no cache e frio, tarefas agendadas e outros módulos do bot. Avaliar o mesmo perfil de recursos/disco e container da VM, incluindo limite de memória real.
- Validar o transporte real apenas em ambiente próprio de homologação autorizado, com grupos de teste e política de envio preservada, não em produção. Contagem de usuários/grupos sustentáveis depende de frequência de comandos por pessoa e distribuição nos grupos; não há uma conversão única de comandos/s para usuários.

Não medimos latência isolada de transações Datomic, ocupação heap/GC, latência WhatsApp nem Chromium; CPU do `ps` é média histórica, os RSS são amostras (podem não observar transientes). O comportamento de relatórios/consultas e batalha local varia com os RNGs das regras reais. O procedimento é reproduzível, mas não garante os mesmos números.
