# Natal em Kanto e Festival da Virada — #280 / #281

Dois eventos sazonais únicos, dependentes do PR #278 (eventos de chocagem
entregue e deduplicação de raid). Sem migração destrutiva.

| Evento | Início (inclusivo) | Fim (exclusivo) | Resgate até (exclusivo) |
|---|---|---|---|
| Natal em Kanto | 23/12/2026 00h | 30/12/2026 00h | 31/12/2026 00h |
| Festival da Virada | 30/12/2026 00h | 04/01/2027 00h | 05/01/2027 00h |

Fuso padrão `America/Sao_Paulo`; as datas locais vêm de `seasonal-window`
no catálogo e são interpretadas com `POKEMON_EVENTS_TIMEZONE`.
O início real é o primeiro tick válido dentro da janela. Não se concedem
missões retroativas nem se estende o fim absoluto por ativação tardia.

## Agenda e segurança

- Requer `POKEMON_THEMATIC_EVENTS_ENABLED=true` e agenda temática do chat
  previamente habilitada; não habilita grupos automaticamente.
- Não participa do sorteio recorrente nem pode ser forçado via comando
  administrativo. O tick HTTP usa relógio real do servidor, salvo no modo
  de testes explícito. ID sazonal estável por chat/edição; ocorrência e
  outbox são persistidos atomicamente sob revisão da agenda.
- Se evento normal estiver ativo, espera seu fim dentro da janela sazonal,
  sem cancelar nem prolongar nenhum. A transição Natal→Virada na fronteira
  encerra um e inicia o seguinte na mesma transação, sem sobreposição.
- Mantém a política recorrente; depois das janelas, slots vencidos
  avançam pela cadência original sem reproduzir os perdidos. Políticas
  administrativas forçadas permanecem intactas.
- A desativação da flag interrompe processamento; não apaga estados,
  recibos ou histórico. Reativação na janela não cria outra ocorrência.

## Gameplay e prêmios

Bias de 20 pontos percentuais para Gelo no Natal, Elétrico na Virada,
somente na faixa de encontros fora dos surtos; 35pp de clima e 45pp de
bioma, surtos mantidos nos seus 25%. Sem garantir espécie, raridade,
captura ou raid especial.

**Natal**, por save:
- Capturar 3 Pokémon de Gelo: 4 Pokébolas, 2 Grandes Bolas, 2 Frambo.
- Chocar 1 ovo efetivamente entregue: 1 Ultra Bola, 1 Frambo Dourada,
  2 doces Snorunt.
- Participar de 1 raid normal: 2 Grandes Bolas, 1 Frambo Dourada,
  2 doces Spheal.

**Virada**, por save:
- Evoluir 1 Pokémon pelo comando de evolução: 2 Grandes Bolas e
  1 Pedra do Trovão, item evolutivo existente.
- Capturar 3 tipos diferentes: 4 Pokébolas, 2 Grandes Bolas, 2 doces
  Pikachu. Pokémon de dois tipos válidos pode contribuir dois tipos;
  capturas repetidas do mesmo tipo não acumulam.
- Participar de 1 raid normal: 1 Ultra Bola e 2 doces Voltorb.

Teto Natal de 2 Frambo Douradas por save/edição; na Virada nenhuma
Dourada. Não são concedidos moedas ou XP adicionais pelas missões.
Missões concluídas são resgatáveis até 24 horas após o fim absoluto, mesmo
se o tick de encerramento atrasar. Nenhum progresso depois do fim.
O resgate Natal permanece disponível enquanto a Virada está ativa.
Itens que não couberem na mochila ficam nas recompensas pendentes.
Recibos conferem operação, identidade, chat/save e payload.

## Interface e artes

- `!pk evento` / `!pk eventos`: evento ativo, tempo restante, banner e
  resgates sazonais disponíveis.
- `!pk missoes evento`: progresso e prêmios; resgates disponíveis.
- `!pk missoes evento resgatar natal` e
  `!pk missoes evento resgatar virada`: seleção explícita, mesmo que outro
  evento esteja ativo. Seleção inválida não resgata outro evento.

Os banners aprovados de abertura são PNG 1600×900 em
`assets/pokemon-events/`, sem datas. A arte de cada personagem usa
artwork oficial da fonte de sprites já empregada pelo Odisseu:
[PokeAPI Delibird](https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/other/official-artwork/225.png)
e [Pikachu](https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/other/official-artwork/25.png).
O loader valida IDs permitidos, assinatura PNG, dimensões e tamanho;
as antigas artes JPEG permanecem iguais. Encerramento usa texto temático
correto, sem reaproveitar o banner de abertura como imagem de finale.

## Validação

Todos os testes usam dados sintéticos e armazenamento descartável.
`clojure -M:test-fase1281` roda os cenários temáticos, transição,
concorrência, relógio, resgate e ações canônicas; `npm test`,
`npm run test:http` e `npm run build` validam o bot.
Publicação como PR não autoriza integração, deploy ou anúncio real.
