# Retrospectiva Pokémon

`!pk retrospectiva` mostra o ano atual no fuso do grupo (`America/Campo_Grande` por padrão).
`!pk retrospectiva 2025` consulta somente 2025. Não é a retrospectiva das mensagens do grupo.

A resposta usa eventos de jogo confirmados no Datomic para quem chamou o comando,
somando os saves do próprio jogador nesse chat. Mostra capturas selvagens, evoluções,
vitórias em PvP e ginásios, inscrições em raids e dias com atividade registrada.
Capturas de raid não são registradas neste mesmo conjunto de eventos e não entram
como capturas selvagens nem são estimadas. A coleção atual e os saves importados não
provam quando cada conquista aconteceu. Um ano sem eventos recebe um aviso, sem
confundir ausência de registros com ausência de atividade.

`GET /v1/trainer/retrospective` usa o Bearer interno da bridge e exige que o ator
seja o próprio jogador consultado. O bot extrai essa identidade da mensagem, nunca
de menções ou argumentos do comando. A consulta é somente leitura, não exporta
identidades, conteúdo, payloads de jogo nem modifica os saves.

Troféus de liderança usam apenas eventos confirmados no próprio chat e ano,
com pelo menos dois treinadores na categoria. Empates são compartilhados.
O ano em curso mostra liderança provisória. A resposta revela só os troféus
de quem pediu; não mostra outros jogadores, não grava troféus e não concede
prêmios ou vantagens. Se o conjunto de eventos ultrapassar o limite da consulta,
o resumo pessoal continua, sem afirmar liderança com cobertura incompleta.
