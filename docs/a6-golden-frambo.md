# Frambo Dourada (#266)

A Frambo Dourada continua rara, não é vendida na loja, e mantém a obtenção já existente: uma a cada sete resgates diários consecutivos, possíveis prêmios de nível e o prêmio especial do nível 50.

## Comandos
- Após vencer uma caçada: `!pk frambo-dourada` (também `!pk fruta-dourada`, `!pk frambo dourada`). Depois, `!pk capturar 1|2|3`.
- Após vencer uma raid: `!pk raid frambo-dourada` e `!pk raid capturar 1|2|3`.
- Para defender seu próprio território: `!pk gym frambo-dourada fogo 1`. Recupera +100 pontos de motivação do defensor 1, limitado a 100%. Não gasta se a motivação já estiver cheia. Aceita também `gin dourada` e nomes canônicos ou aliases de ginásio.

## Balanceamento
A Frambo comum mantém ×1,5. A Dourada aplica ×2,5 sobre a chance depois de status/raridade e bola, com arredondamento e tetos existentes (90% Poké/Grande na caça, 95% Ultra; 95% em raids). Não acumula com outra fruta, não garante captura, não altera número de tentativas, fuga ou XP. Preparar verifica estoque e não debita; só a tentativa válida consome uma unidade da fruta selecionada. Cancelar/liberar não debita. Retry com mesmo operationId não consome novamente.

Referência sem status, Ultra Bola: selvagem lendário 7% → 18% com Dourada, mítico 4% → 10%; raid lendário 16% → 40%, mítico 8% → 20%.

## Persistência e homologação
A migration aditiva `044-raid-capture-frambo-item` registra tipo e contador da tentativa, sem reescrever dados preexistentes. A preparação da Frambo comum legada continua no boolean; o marcador separado da Dourada impede que o runtime antigo a interprete como fruta comum, ou que se reutilize um bônus cuja tentativa avançou. O schema é instalado no bootstrap normal e validado no caminho oficial de retomada antes de abrir o gate de manutenção.

Testes locais usam Datomic descartável, HTTP autenticado, RNG injetado somente em testes e o adaptador de comandos com cliente WhatsApp simulado. Nenhuma mensagem ou alteração de conta real.
