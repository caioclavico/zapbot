# Issue #165: auditoria de latência, dimensionamento e migração de VM

## Estado e evidências

**Diagnóstico da produção pendente de acesso.** O coletor abaixo é somente leitura e
não foi executado na odisseu-core neste trabalho. Não se conhece uma causa
comprovada, ganho de latência, saldo disponível, custo ou configuração live por
esta entrega. O checkout, os históricos e os exemplos do repositório não
substituem essa evidência. Nenhum resize, alteração de flags, escrita no Datomic,
backup live, mudança de hold, deploy ou cutover é parte deste ensaio local.

## Coleta inicial (sem alterações de produção)

1. Resolva instância, projeto e zona no ambiente autorizado, com o procedimento
   usado pelo operador para o A6. Use uma leitura seletiva; não exporte
   metadados, chaves, endereços ou contas:

   ```sh
   gcloud compute instances describe odisseu-core --project "$PROJECT" --zone "$ZONE" \
     --format='table(name,zone.basename(),machineType.basename(),status,disks[].diskSizeGb)'
   ```

   Registre a configuração junto com a data UTC. Registre a capacidade dos
   volumes e o saldo/validade dos créditos em sua fonte autorizada (Cloud
   Billing), não em logs ou artefatos públicos. Verifique a identidade do
   release live no relatório oficial; o SHA na branch Git não é o SHA live.

2. No computador autorizado, execute o auditor por stdin no host Linux,
   sem copiar código ou criar arquivos na VM. Conserve apenas o NDJSON agregado
   localmente, com permissões privadas. A conta operacional precisa de acesso
   já autorizado ao Docker; não amplie grupos, não habilite SSH nem altere IAM
   para contornar falta de acesso:

   ```sh
   umask 077
   gcloud compute ssh odisseu-core --project "$PROJECT" --zone "$ZONE" \
     --ssh-flag=-T --command 'python3 - --samples 41 --interval 30' \
     < scripts/odisseu-latency-audit-ro.py > odisseu-165-antes.ndjson
   ```

   Se o contrato oficial exige executar consultas Docker com sudo não
   interativo, o operador pode usar o mesmo acesso já concedido, sem
   incluir credenciais ou executar scripts alternativos com privilégios.
   A coleta nominal é de 20 minutos; o tempo real aumenta se o host não conseguir
   cumprir o intervalo. A primeira linha só estabelece a referência para
   deltas. Duas imagens exatas, SHA OCI quando rotulado, limites Docker,
   indicadores de OOM e cgroup v2 são emitidos sem inspecionar o ambiente
   completo. Leia em paralelo apenas a saúde local e o último snapshot
   já cacheado de `/diagnostics`, reutilizando `zapbot.recursos` e
   `zapbot.desempenho`; não há varredura de chats, leitura ampla de logs,
   transação Datomic nem envio de mensagens. A coleta inicia um processo
   curto no container Node por amostra; não há necessidade de rodá-la de forma
   contínua. Leituras ausentes/inacessíveis ficam como `null`, sem inferir zero.
   `--host-only` testa o coletor localmente e não produz dados do A6.

3. Use uma janela normal e outra de pico por pelo menos 20 minutos cada.
   Anote o volume real, proporção de comandos simples, combate, mídia e
   chamadas externas, cache frio/quente e incidentes externos. Para teste
   ativo use staging isolado, conta/sessão de teste e massa autorizada; nunca
   inicie teste de carga em grupos reais. Não ligue flags ou reinicie só para
   preencher métricas faltantes. Se estiverem desligadas, o baseline de host
   continua útil, mas etapas internas não observáveis devem ficar explícitas.
   Recolha percentis por classe e etapa usando a instrumentação agregada do
   release candidato; não calcule p95/p99 de latência a partir das médias do
   monitor legado, nem misture a rota Cassandra com A6 Datomic.

4. Compare com o mesmo mix, volume, janela, flags e condição de cache no
   candidato homologado e, após mudança autorizada, no live. Registre (n)
   por classe e etapa, p50/p95/p99 (ms), erros, fila, GC/event loop, código
   de resultado, recursos e cobertura. Não some percentis de etapas
   concorrentes ou aninhadas. Compare amostras de JVM/Datatomic com o mesmo
   orçamento de recursos e volume, incluindo leitura e transação separadas.
   Eventos internos não instrumentados, limites efetivos de heap/GC da JVM,
   diagnósticos JVM detalhados, descarte de amostras e tipos sem tráfego não
   podem ser preenchidos a partir do coletor de host. Quando necessário,
   use configuração efetiva revisada ou métricas JVM já habilitadas; não rode
   heap dump, `jcmd` ou habilitação de GC/debug na primeira coleta passiva.

## Como interpretar a evidência

| Hipótese | Evidência necessária | O que não comprova |
|---|---|---|
| CPU/limite Docker | CPU sustentada, crescimento de `nr_throttled`/tempo de throttling, etapa/filas aumentam nas mesmas janelas e recuam em teste controlado | CPU Docker alta isolada; `100%` pode representar só um núcleo |
| Heap/memória ou swap | Queda sustentada de memória disponível ou aproximação do limite, pressão/major faults/swap/OOM e pausas de GC/event loop correlacionadas | Swap alocado ou RSS alto isolados |
| Disco/host | I/O wait, alta latência de armazenamento observada, faltas de espaço/inodes ou steal sustentado; correlação com as etapas afetadas | I/O wait/steal é um sinal inicial, não atribuição direta ao Datomic |
| Fila interna | Espera antes do processamento domina, pendências e tempo de escoamento crescem com carga | Média das operações concluídas sem incluir ainda pendentes |
| JVM/Datomic | Decomposição mostra leitura, transação ou contenção; comparação controlada com a ponte e perfil do mesmo comando | Um tempo de ponte inclui rede, serialização, lógica e banco |
| Integrações/mídia/WhatsApp | Demonstre espera externa, renderização ou envio com os demais recursos estáveis nas mesmas janelas | Atraso que só aparece no total, sem separar as etapas |

Para Chromium, RSS somado pode repetir páginas compartilhadas. Compare com o
cgroup total. Percentis do event loop são do histograma Node, não tempo de CPU
nem resposta a usuários. O relatório host não coleta PID, nome de chat, número,
participantes, texto de mensagens, configuração completa, stacktrace ou payload.
Mesmo assim, reserve as séries de infraestrutura para operadores e publique só
medidas aprovadas.

### Modelo mínimo para o relatório do PR

| Evidência | Antes | Depois | Referência e cobertura |
|---|---|---|---|
| Imagens/digests/SHA/flags | não medido | não medido | janela UTC, origem e configuração |
| Tipo de VM, RAM, disco, swap e limites | não medido | não medido | instância verificada e amostras |
| Comandos e HTTP interno (RPS, n, erros) | não medido | não medido | separar 1m/5m e classes |
| Fila e p50/p95/p99 fim a fim | não medido | não medido | volume/mix e condição de cache |
| Ponte, Datomic, externo, imagem, envio | não medido | não medido | percentis e contagem por etapa |
| CPU, throttling, steal, I/O, GC/loop e OOM | não medido | não medido | correlação com etapas |
| Causa e mudança isolada | não comprovada | não comprovada | contraprova sob carga equivalente |
| Saldo, validade, custo incremental e margem | não verificado | não verificado | preço público + saldo privado |
| Integridade e recuperação | não executado | não executado | backup/restore, auditorias em ambiente isolado |

## Dimensionamento e migração futura (não executar nesta issue)

- **Decisão de recursos**: não redimensione com base em uma amostra ou no
  histórico da VM. Com gargalo comprovado, simule o menor aumento reversível
  de CPU ou RAM no mesmo perfil. Calcule o custo incremental com região,
  tipo de máquina, impostos/câmbio quando aplicáveis, horas até a migração,
  discos/snapshots, tráfego e margem. Compare com créditos elegíveis, saldo e
  expiração, incluindo custos que continuam mesmo com VM parada. Sem saldo
  confirmado, saúde equivalente ou backup validado: **NO_GO**.
- **Inventário privado**: registre digests compatíveis com a arquitetura
  alvo, definições e limites de ambos os containers, UID/GID dos mounts e
  modos/owner, portas internas e TLS, IDs dos backups e manifestos de
  integridade. Registre o backend e a versão Datomic e seus mounts, mídia,
  sessão WhatsApp/Chromium e armazenamento de telemetria separado. Preserve
  as chaves da telemetria no cofre para manter continuidade de pseudônimos;
  não copie segredos para o bundle. Não trate caches descartáveis como
  estado canônico.
- **Higiene de rede e credenciais**: deixe bridge e `/diagnostics` em
  loopback/rede interna. Provisione somente os serviços existentes, proxy
  TLS e rotas públicas/admin separadas; bloqueie escrita externa, faça
  controle de acesso admin no servidor e verifique a API pública com
  allowlist. Use variáveis e secrets próprios do alvo, sem dependência do
  caminho de disco, IP fixo ou API do provedor anterior para a aplicação.
- **Ensaio**: restaure backup oficial em rede isolada, mounts separados,
  writer JVM único e WhatsApp real desligado. Use sessão de teste apenas se
  autorizada; não mantenha dois clientes usando a mesma sessão. Valide
  disponibilidade, arquitetura, permissões, rotas/auth e processamento
  simulado. Compare manifestos do mesmo ponto de corte para saves,
  treinadores, Pokémon e custódia, inventário, economia, ovos,
  eventos/idempotência e integridade da sessão. Não use uma cópia mascarada
  para inferir integridade da cópia canônica de produção.
- **Reserva e rollback**: retenha VM e imagens anteriores até a validação da
  nova em janela oficial. Antes de abrir nova janela, valide hold, runner,
  ausência de janela concorrente e backup frio após quiescência/drain,
  com restauração isolada testada e instrução explícita de rollback.
  A execução é prevista nos [gates de produção A6](a6-auto-deploy.md),
  no [runbook de produção](pokemon-a6-4-production-runbook.md) e nas
  [regras de quiescência](odisseu-a6-maintenance-quiescence.md), e precisa
  de autorização de janela. Não use stop, resize, sincronização, DNS ou
  restore live pelo script de coleta. Se a migração falhar após começar
  a aceitar escrita, planeje reconciliação dos commits e sessão antes de
  reabrir o ambiente antigo; não faça reativação cega nem permita split-brain.

### Sprites de combate fora do caminho do turno

Hunt/ginásio/PvP em quadros de turno e respostas de ataque/item de raid usam
memória primeiro, depois o índice local. Se não houver sprite, renderizam a
silhueta e pedem preenchimento em segundo plano, sem aguardar rede.
Aberturas mantêm a busca original em caso de falta, mas reaproveitam o
mesmo índice. Não há alteração na gravação do turno, regras, sessão ou Datomic.

O índice usa espécie canônica, forma, variante normal/shiny e versão da
representação. É cache descartável, não é autoridade de jogo. O volume
opcional `ODISSEU_SPRITE_CACHE_DIR` precisa ser privado (0700), gravável
pelo Node e separado dos saves e da sessão do WhatsApp. Sem a variável,
usa armazenamento temporário do container, não persiste em recriação e
pode ser apagado sem migração ou restore. São 128 slots de até 128 KiB
(16 MiB de dados estáveis; no máximo o dobro contando arquivos
intermediários), 32 entradas em RAM para esse índice e até dois
preenchimentos em paralelo, sem backlog ilimitado. Falta de espaço ou
corrompimento produzem cache miss; não bloqueiam regra de jogo.
