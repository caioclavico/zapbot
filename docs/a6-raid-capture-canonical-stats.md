# Raid — captura em nível 1 com atributos canônicos

## Diagnóstico

O registro reportado tinha Fuecoco Nv3, HP atual/máximo 546/579, Ataque 489, Defesa 546, Ataque especial 562, Defesa especial 473 e Velocidade 456. Não consultamos o save real, portanto a origem daquele indivíduo não está provada.

A causa concreta está em `raid-store/build-capture-tx`: após o sucesso, o código antigo copiava o mapa `chefe`, trocava somente o nível para 1, definia HP atual com o HP do chefe e gravava os atributos de combate diretamente com `pokemon-entity-map`. O chefe é construído por `raid-boss/materialize-boss` usando `gym/escalar-nivel` (1,03 elevado a nível−1) e os atributos suavizados do catálogo. A raid automática sorteia do catálogo e usa o nível correspondente ao ginásio da agenda (ex.: terrestre Nv70). O lobby também deriva vida total e defesas de combate do número/atributos dos participantes, mas esses campos de arena são separados do mapa `chefe`. Manual e automática convergem no mesmo TX de captura. Não houve alteração na seleção, dificuldade do boss, batalha, chance, bola, frambo, RNG, cooldown ou recompensas da vitória.

Reprodução real das funções Clojure, sem acessar a base de jogadores:

| Estado | HP máx. | Atk | Def | SpAtk | SpDef | Veloc |
|---|---:|---:|---:|---:|---:|---:|
| Stats suavizados da linha Fuecoco do catálogo de boss | 71 | 60 | 67 | 69 | 58 | 56 |
| Boss Nv70 | 546 | 461 | 515 | 530 | 446 | 430 |
| Captura antiga Nv1 (stats de boss copiados) | 546 | 461 | 515 | 530 | 446 | 430 |
| Captura antiga após 18 XP (Nv3) | **579** | **489** | **546** | **562** | **473** | **456** |
| Captura corrigida Nv1 | 69 | 60 | 67 | 69 | 58 | 56 |
| Captura corrigida após 18 XP (Nv3) | 73 | 64 | 71 | 73 | 62 | 60 |

Os seis valores máximos/atributos Nv3 reproduzem exatamente o print; a origem em uma raid automática terrestre é uma hipótese forte e testável via histórico, não conclusão sobre aquele save. O HP atual pode ter sido alterado posteriormente.

## Fonte canônica e correção

- `scripts/lib/pokemon-catalog-v1.json` contém stats brutos exatos do PokeAPI, revisão fixa `5787c890a4d0650e4c624bf1d17e5e7286b4500c`, ID/espécie e forma padrão. Snapshot JVM pequeno `raid_capture_base_stats_v1.edn` é gerado **offline** dessa fonte, com 1.025 pares de ID e espécie verificados contra o catálogo de chefe, soma BST e todos os seis valores suavizados históricos. O catálogo de boss permanece byte a byte intacto. `python3 scripts/build-raid-capture-base-stats.py --check` verifica reprodução exata; regenerar somente quando atualizar o catálogo oficial e reconciliar divergências.
- O snapshot de boss foi produzido com arredondamento Python (ties-to-even). As capturas novas normais utilizam `Math.round` em `hunt/suavizar-stat` / Node. A correção usa stats brutos e essa função existente para os cinco atributos; não desfaz a escala numericamente nem copia valores do boss. HP usa `species-hp-v1` com o **HP oficial bruto**, em nível 1, cheio. Não usa a inversa aproximada do catálogo suavizado. O arredondamento das estatísticas de combate do boss permanece idêntico.
- `pokemon.domain.raid-capture-stats/capture-template` resolve a espécie e, quando presente, o dex-id correspondente. `species` explícita inválida ou indisponível não cai em alguma espécie parecida; nome apenas para DTO legado sem species, com correspondência local exata. Se faltar/inconsistir fonte, aborta antes da rolagem, consumo de bola/frambo ou recibo; mensagem informa que a tentativa não foi registrada.
- Nível 1, HP máximo/current cheio canônico, XP residual e total zerados, versão `flat-9-v2`, amizade 70, sem estado de combate; conserva identidade de espécie, nome, tipos, shiny, movimentos, imagem e raridade do encontro, mas cria ID novo e não copia XP, nível, atributos de combate, status, IVs/itens/metadata arbitrária do chefe. A progressão posterior continua a mesma fórmula de jogo. Sem nova rolagem de shiny/IVs.
- A construção do registro ocorre dentro do caminho de captura já cercado por fence/save e idempotência. Recibo futuro acrescenta `raid-id`, `pokemon-id` e versão do catálogo de stats no sucesso. Mantém hash do payload e não muda replay de recibos antigos; não grava uma segunda captura. Sem migração de schema.

## Auditoria histórica (plano somente leitura/offline, requer autorização separada para dados reais)

1. Trabalhar exclusivamente sobre backup consistente **autorizado** e cópia descartável, nunca na VM ativa. Registrar hash do backup, versão da aplicação/schema e intervalo de origem; operação sem `transact`, sem scripts de reparo. Não coletar telefones ou nomes de jogadores; reportar contagens e IDs internos pseudonimizados, tabela de exceções restrita.
2. Consultar `d/history` para localizar datoms adicionados de `:operation-receipt/id` com `:operation-receipt/kind "raid-capture"`, resumo `:sucesso? true`. Unir pelo **mesmo transaction ID** com criação de `:pokemon/id-pokemon` (datom positivo) e transição `:raid-capture/capturou true` daquele participante. Confirmar `:pokemon/save` e `:operation-receipt/player-key`/`:operation-receipt/save-id` no snapshot as-of da transação. Usar `:raid-capture/raid-id` da entidade de captura (também as-of) para localizar `:raid/chefe-edn` e o contexto original. Os recibos anteriores não têm sempre id de raid/Pokémon no resumo; por isso a junção factual de datoms é crucial. Recibos novos terão correlação explícita adicional.
3. Somente classificar como **confirmado** quando houver uma única criação de Pokémon e transição de sucesso correlacionadas à transação, dono/save coerentes, espécie coincidente com o boss e histórico do registro recém-criado comprovando nível 1 e os seis atributos herdados do chefe. Comparar com os atributos canônicos esperados no momento da captura. Não classificar apenas por HP alto, espécie, data aproximada ou suspeita do usuário. Marcar falta de dado, compactação/histórico ausente, ambiguidade, migração ou múltiplas entidades como **inconclusivo**. Não reidratar automaticamente dados apagados.
4. Produzir relatório de evidência por indivíduo (pseudônimo, tx de captura, raid/tipo, nível inicial, valores persistidos originais, fonte, status/formula) e agregados por versão/origem. Separar captura antiga confirmada de outros mecanismos de inflação. Conferir o indivíduo Fuecoco do relato somente após ele ser identificável pela prova, sem presumir de antemão que foi capturado em raid. Não incluir dados reais em GitHub.
5. Qualquer proposta de correção posterior depende de autorização distinta e reconstrução do histórico individual: XP/grants, evolução, troca, perfil de stats/IVs/itens, vida atual/desmaio, versões e outros buffs. Avaliar evento a evento; preservar identidade, save, progresso, movimentos, shiny, relações, proporção de HP e não duplicar recompensas. Se a história não permitir concluir valor correto, manter em revisão (não normalizar em massa).
6. Uma eventual implantação de reparo precisará de procedimento próprio: backup/rollback verificado, ensaio offline, diff por entidade, gates, CAS/fences, idempotência/recibo, autorização expressa e checagens finais. **Este PR não executa auditoria de saves reais, não reescreve histórico nem altera qualquer Pokémon existente.**
