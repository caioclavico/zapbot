# Missões rotativas V2 — #276

O período diário é a data local e a semana começa segunda-feira, conforme
`MISSOES_TIMEZONE` (padrão `America/Sao_Paulo`). O catálogo V2 é válido
para períodos iniciados a partir de 2026-12-23 (semana a partir de
2026-12-28); qualquer estado V1 já iniciado conserva as metas, recompensas
e progresso originais. O catálogo selecionado fica persistido no EDN de
missões, sem alteração destrutiva de schema. A consulta continua pura.

Cada dia tem quatro posições: exploração solo, captura/variedade solo e
duas opcionais que alternam evolução, ovos, participação/vitória em raids,
ginásio, PvP ou presentes. A semana tem duas posições solo e duas opcionais.
A seleção usa a data/semana local e a posição; não depende de RNG nem
reinício. O nível diário é carimbado no primeiro evento/prepare.
Faixas 1–10, 11–20 e 21+ multiplicam metas e recompensas por 1, 2 e 3:
por exemplo, derrotar 3, 6 ou 9 selvagens. Os limites diários do catálogo
anterior não são ampliados. As semanais mantêm até 220 moedas e o orçamento
de itens anterior; V2 concede apenas um item evolutivo extra por semana,
não por resgates separados. V1 preserva a regra histórica.

## WhatsApp

- `!pk missoes` resume progresso, próximas missões, resgate e tempo restante.
- `!pk missoes diarias` / `!pk missoes semanais`: lista completa.
- `!pk missoes diarias resgatar` / `!pk missoes semanais resgatar`: período atual.
- `!pk missoes diarias resgatar anterior` / `!pk missoes semanais resgatar anterior`:
  recompensas já concluídas no período anterior elegível mais antigo, por até
  24 horas reais após o reset (inclusive em fusos com horário de verão). Se
  duas janelas se sobrepuserem, resgate primeiro a mais antiga. A janela não
  permite progresso retroativo.
- Eventos temáticos mantêm seus próprios prazos e resgate.

O progresso é derivado de recibos da operação canônica, não da mensagem:
ovos só contam após a entrega efetiva do Pokémon; a vitória da raid usa
os recibos de recompensa dos elegíveis, não apenas o atacante final. Um
  participante que trocou de save recebe crédito no save contemplado pela
  recompensa canônica, nunca no save novo. Uma
raid conta no máximo uma vez por tipo de objetivo, raid e save; no evento
temático participação não soma novamente na vitória se já foi contabilizada
na mesma ocorrência. Recibos históricos são consultados para deduplicação.
CAS, cercas de identidade, idempotência, isolamento de save e pendências
por mochila cheia são preservados. Não há reenvio ou crédito de dados
históricos nem remapeamento de missão já iniciada.

Mudanças futuras de regras devem criar uma nova versão, mantendo interpretação
dos dados V1/V2 até o término de sua janela de resgate.

Verificação local: `clojure -M:test-fase128` incorpora os cenários V2.
O teste Node de apresentação é incorporado em `npm run test:http`.
As expectativas antigas da suíte A4.3.3 foram alinhadas exclusivamente à
economia que já existia na dev 5c335d1 (Frambo/cartões); não há alteração
retroativa de recompensa V1.
