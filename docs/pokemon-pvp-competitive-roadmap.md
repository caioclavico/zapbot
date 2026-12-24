# Liga competitiva PvP do Odisseu — roadmap

Origem: proposta de 24/12/2026. Acompanhamento [#305](https://github.com/caioclavico/zapbot/issues/305)
e [#306](https://github.com/caioclavico/zapbot/issues/306) (F1).
Base auditada: dev `a7f1dcf0cde4eb876672d545b95b6fa891bfed08` (0.24.1).
Nenhuma fase é autorização de deploy. Implementações isoladas em dev,
testes reais com Datomic descartável, contrato HTTP e presenter Node,
revisão, CI e aprovação de merge; homologar a próxima versão na janela
operacional protegida. Não mudar master/HOLD/VM por este roadmap.

## O que existe de verdade

O runtime atual usa Clojure/JVM + Datomic (modules/pokemon), com transporte
Node/CLJS pelo HTTP; não duplicar regras no serviço legado.
- Desafio por grupo, espera 5 min, Pokémon ativo saudável e faixa ±3
  níveis da âncora. Um desafio por grupo; até 3 Pokémon distintos por
  jogador durante o combate, 3 trocas voluntárias com intervalo de 60 s,
  troca obrigatória após nocaute. Não há equipe competitiva fixa nem
  matchmaking hoje.
- Resultado `pvp-turn` normal x/o confirmado no mesmo commit da batalha
  e recibo canônico, CAS de turno/save e fence. Cancelamento, forfeit e
  idle-timeout têm outros caminhos; não interpretar mensagem ou timer
  como vitória normal. Vitória do outro lado pode resultar de turno do perdedor.
- Prêmio atual: 10 moedas, +1 vitória de treinador e bola (Pokébola até
  nível 25, Grande até 60, Ultra acima). XP de Pokémon por nocautes:
  1 + 2 × min(3,n). Desistência/expiração sem prêmio de vitória.
- Missões V1/V2: diária Desafiante vitoria PvP, semanal Desafiante
  3 vitórias; V2 rotativa e opcional em posição diária/semanal.
  A semanal V1/V2 reserva 60 moedas, 2 Ultra e 1 cartão quando selecionada,
  diária escala pela faixa de nível; V2 limita orçamento semanal total
  de moedas a 220. Só vencedor normal conta. Não existem missões de
  participação, adversários distintos, diversidade de equipe ou streak competitivos.
- PI dos ovos: vitória PvP 20, derrota 5; domínio já limita farm por
  adversário/dia. Não reutilizar PI como direito de prêmio competitivo
  nem alterar essa regra por efeito colateral.
- Missões usam ledger `:mission-event/key` unique/value, períodos locais:
  `MISSOES_TIMEZONE` (America/Sao_Paulo padrão), semana começando segunda,
  grace de resgate 24h; catálogo de cada período é selado. Não reescrever
  V1/V2, dados históricos ou resgates iniciados.

Referências no código: `pokemon.domain.pvp`, `pokemon.domain.battle`,
`pokemon.infrastructure.datomic.store/confirm-pvp-turn!`,
`pvp-store/winner-bonus-tx`, `mission-events/attach`,
`mission-catalog`, `mission-progress`, `adventure-activity`,
`egg-activity`. Docs anteriores: pokemon-pvp, pokemon-a4-3-2-mission-events,
pokemon-missions-rotation-v2.

## Fases e gates

### 1 — Missões e recompensas (prioridade muito alta)

**F1A (começar agora):** fundação default-off para novos desafios, resultado
canônico de ambos os participantes, save/fence originais, conclusão
normal, idempotência por batalha e par não ordenado/grupo/dia (não por save).
Métrica de participação, vitória elegível, rivais distintos diário/semanal.
Regra conservadora de ensaio: ambos devem causar dano ofensivo em pelo
menos um turno; primeira conclusão com engajamento desse par naquele
dia elegível. One-shot sem ação do perdedor não ganha progresso novo;
avaliar esse efeito na comunidade antes de ativar. Forfeit, empate,
idle/expiração e histórico não contam nesta versão. Testar replay, race,
rollback de commit, retomada, troca de save, dia/semana/fuso, reversão
da ordem do par, grupos diferentes e missão legado. Exibir leitura
provisória em missões; nenhuma moeda/item/título novo, nenhum claim.

**F1B (decisão de economia + catálogo/claim):** comparar telemetria de
participação real, distribuição de moedas e estoque/raridade de itens,
sem coletar informações pessoais extras. Proposta de:
- primeira batalha diária 50 moedas; primeira vitória 100;
- 5 batalhas/semana 3 Ultra Bolas e 5 vitórias doces raros;
- missões exemplo 3 batalhas 100 moedas, 5 vitórias 3 Ultra, vitórias
  com 3 equipes distintas 2 doces, 5 rivais 250 moedas, 3 consecutivas
  título temporário.
Não somar sugestões sobre o catálogo existente: só 50+100 já seriam
150 moedas adicionais na primeira vitória contra 10 base (15× o prêmio
base; com os 10 existentes, 160/16×), sem contar missões semanais.
O exemplo 250 moedas de uma única missão supera o orçamento semanal
V2 de 220. Recomendo manter valores zerados até medir o comportamento
e aprovar um orçamento total; testar incentivos não monetários e
recompensas substitutivas em vez de cumulativas. Não publicar esses
números como regras. Determinar se uma vitória e participação diária
acumulam, cota entre adversários, draw/forfeit, primeiro dia/semana,
limites e resgate, mochila cheia e rollback. Catálogo competitivo
versionado/selado sem interferir nos períodos V1/V2, recibos/ledger
econômico transacionais, duplicidade e desconexão. Título/streak e equipes
dependem de definição competitiva e identidade estável da equipe
(realmente utilizada, não ordem dos slots ou nome); não inventar
composições no PvP atual de ativo e trocas.

### 2 — Hora da Batalha (muito alta)

Uma fila inicial; horário proposto 19–21h, confirmar fuso, dias e público.
Não confundir janela de bônus com exclusividade do PvP normal. Bônus
depende do mesmo gate de elegibilidade/orçamento F1; agendamento
idempotente por chat/janela, sem anúncios fora do opt-in e sem duplicar
ao reiniciar. Testar DST, reinício, cancelamento, limite e horário limítrofe.

### 3 — Ranking, MMR e matchmaking (alta)

Separar modo casual e competitivo apenas se população suportar.
Faixas propostas: Bronze ≤799, Prata 800–1099, Ouro 1100–1399,
Platina 1400–1699, Diamante 1700–1999, Mestre ≥2000. Não definir MMR
inicial, K, piso/teto/decay ou fórmula sem simulação e aceite. Rating
somente por resultado autoritativo e participante elegível, disputa
simétrica, registro de delta imutável, pares repetidos, empate/forfeit e
save/account scope aprovados. Matchmaking com expandir janela gradualmente,
proteção de iniciantes e sem múltiplas filas precoces; testes de
concorrência, conservação/soma quando aplicável e manipulação.

### 4 — Temporadas mensais (alta)

Período/fuso explícitos, fechamento idempotente, snapshot de ranking e
maior divisão alcançada, mínimo de participações elegíveis e histórico
de campeões. Recompensas/pico/reset dependentes da política F3; testar
virada simultânea, empates, reinício, reclamação e rollback. Não alterar
ranking encerrado retroativamente.

### 5 — Estatísticas, títulos, anúncios (alta)

Perfil com vitórias/derrotas, taxa, streak, recentes, troféus, divisão
e histórico derivado de ledger real; denominação e período explícitos;
títulos versionados e sem dados históricos inventados. Notificações
de conquista só a público autorizado/opt-in, rate limit, dedup e
preview, sem expor IDs ou enviar WhatsApp real em teste.

### 6 — Torneios automatizados (média)

Inscrição antecipada, chaveamento e regras (exemplo eliminatório 8
jogadores, domingo). ID de torneio/partida, seeded random auditado,
desempate, ausências/forfeit e prêmio uma vez, retomada e reagendamento,
sem bloquear PvP normal. F3/F4/F5 fornecem identidade, resultados e
histórico; política anti-collusion antes do prêmio.

### 7 — Ligas temáticas e formatos especiais (média)

Iniciais, monotipo, sem lendários, não evoluídos, Kanto, duplas, limite
de poder, equipes aleatórias; validar catálogo e regras de batalha,
normalização de nível isolada, não modificar HP/XP/coleção permanentes
indevidamente. Casual sem perda de rank. Cada formato tem contrato,
regras e testes de compatibilidade; não criar todos simultaneamente.

### 8 — Clãs (futura)

Governança, acesso e convites, roster histórico, pontuação e proteção
contra multi-contas/farm; somente depois de consolidar torneios/formatos.

## Organização e decisões

#305 acompanha o roadmap, #306 acompanha F1 e seu PR inicial não fecha
F1 inteira. Abrir issues posteriores quando entrarem em execução,
priorizando não acumular pendências vazias. Antes de cada promoção,
avaliar compatibilidade de saves/backup, isolamento de grupo, custos
econômicos e privacidade. Não abrir janela real, não alterar telemetria
operacional, não publicar release neste trabalho.
