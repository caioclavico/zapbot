# PvP competitivo — fundação da Fase 1

Escopo da issue #306: progresso experimental de partidas competitivas,
sem alterar as recompensas, missões V2, PI dos ovos ou economia legada.
O roadmap completo está em revisão na #305 / PR #307.

## Ativação e isolamento

- `PVP_COMPETITIVE_FOUNDATION=true` é a única ativação explícita no JVM.
  Por padrão, o comando de missões não exibe a nova seção e o fluxo PvP
  não gera registros competitivos. Não incluir a flag no deploy.
- Só desafios novos marcados enquanto a flag está ligada podem participar.
  Não há migração, alteração retroativa, backfill ou alteração de saves.
- A seção de `!pk missoes` e a resposta existente `GET /v1/missions` são
  leituras por grupo, jogador e save; nenhum endpoint novo de resgate.
- Resultado normal (vencedor X ou O), com oponentes e saves congelados e
  confirmados na transação terminal, registra participação de ambos.
  Empate, abandono, expiração, partidas antigas e evidência insuficiente
  de identidade não dão crédito. Ambos precisam ter realizado pelo menos
  um ataque canônico com dano positivo: one-hit antes do segundo jogador
  agir fica fora do progresso elegível nesta fundação.
- Um par não ordenado por grupo e dia local pode progredir uma vez, mesmo
  invertendo a ordem dos participantes ou trocando slots de save. O
  universo atual de grupos continua independente; não há identidade global.
  A regra reduz farming básico; não é prova de ausência de conluio/multicontas.

## Persistência e projeção

Registros versionados de conclusão, resultado por participante e par/dia
usam o ledger existente com chaves únicas e recibo canônico da transação
terminal. Ambos os fences e saves são checados e protegidos por CAS. Replays
não concedem progresso adicional. As projeções diárias e semanais expõem
partidas concluídas normais, partidas/vitórias elegíveis e adversários
distintos, sem IDs de adversários e sem resgate. Um limite de 4096 registros
na projeção atual retorna indisponibilidade explicitamente. A retrospectiva
legada não consome seu limite com os novos registros competitivos.

Tempo usa o relógio canônico das missões e o fuso existente
(`MISSOES_TIMEZONE`, ou padrão do jogo); não aceitar tempos do cliente para
determinar período. A virada de dia/semana não altera histórico.

## Recompensas e rollout

Os 50/100 coins e prêmios semanais do documento de proposta são sugestões
não calibradas. Atualmente a vitória PvP rende +10 coins: adicionar
50+100 em primeiro dia equivaleria a 15 vezes a recompensa base adicional
(16 vezes incluindo o ganho existente). Nenhum prêmio competitivo é
emitido pelo presente código. Próximo passo: validar telemetria e limites
com dados de teste, calibrar orçamento e definir política explícita de
prêmios, incluindo derrotas legítimas, one-hits, times distintos e sequência.
Não habilitar a flag em produção sem autorização e homologação separadas.

## Validação local

```sh
clojure -M -e "(require 'clojure.test 'pokemon.tests.competitive-pvp-test) (let [r (clojure.test/run-tests 'pokemon.tests.competitive-pvp-test)] (System/exit (if (zero? (+ (:fail r) (:error r))) 0 1)))"
node --test test/pokemon-jvm-missions.test.cjs
```

CI A6 executa o teste real Datomic de integração. A suíte testa resultado
canônico, leitura HTTP, replay concorrente, moedas legadas, par invertido,
slots, grupos, terceiros, períodos, abandono/expiração e isolamento da
retrospectiva. Testes locais não são teste WhatsApp real nem deploy.
