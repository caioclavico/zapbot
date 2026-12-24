# Referências curtas para captura de raid

A primeira captura de uma coorte usa os comandos comuns, por exemplo
`!pk raid capturar 3`. Quando uma segunda vitória abre outra captura ainda
pendente no mesmo grupo/jogador/save/fence, ela recebe `#2`; a terceira
recebe `#3`, e assim por diante. Ao encerrar a primeira, a segunda não
vira principal; novos números não reutilizam os slots já encerrados.

**Para usar #2, #3 etc., responda à mensagem original do bot** (por exemplo,
`!pk raid capturar 3 #2`). O ID exato da raid, não a posição de uma
lista, fica associada ao ID real da mensagem emitida pelo bot; não aparece no painel moderno. Em painel de uma captura
só, responder com os comandos comuns também seleciona aquela captura
exata. Um código curto avulso não é válido: o mesmo número pode pertencer
a outra coorte futura, e o bot não tenta adivinhar. O antigo código completo
`#<16 hex>` continua válido por correspondência exata.

O comando comum sem responder seleciona somente o principal atual
(ordinal 1), ou uma única captura legada ainda aberta. Caso o principal
tenha encerrado enquanto a #2 continua, consulte `!pk raid capturas` e
responda ao painel; não há redirecionamento silencioso. Um painel velho
cuja captura já expirou, encerrou ou mudou de save/fence é recusado antes
de usar bola ou fruta.

## Persistência

Migration 045 é aditiva: duas chaves únicas por valor (referência da raid
e reserva de ordinal), identificador da coorte e ordinal. Só atribui
registros na transação canônica da vitória, para participantes elegíveis,
com os CAS de revisão do save e da raid que já serializam prêmio e
fechamento. O máximo do histórico da coorte é mantido mesmo após
encerrar capturas intermediárias; coorte nova somente quando não há
pendências nesse escopo. Não altera XP, moedas, chances de captura,
recompensas, regras de liberação ou ponteiro de raid ativa.

Capturas existentes sem registro novo continuam legadas até encerrarem.
Não há backfill nem tentativa de inferir sua ordem. Uma nova vitória
enquanto ainda existem capturas legadas permanece no formato legado.
Migration idempotente e verificação de schema antes de retomar tráfego
em futura janela aprovada. Esta entrega não aplica nada na produção.

A autenticação de citação exige uma mensagem originalmente enviada pelo
bot (`fromMe`), com identificador estável, no mesmo grupo e pertencente ao
mesmo jogador, save e fence. Apenas envelopes próprios de captura, reconhecidos por identidade de objeto privada (não por propriedades serializadas), podem
registrar suas referências no ID retornado por `Message.reply` após envio
real. Outros fluxos do bot que ecoam texto não registram nada. O mapa é
limitado a 4096 mensagens, TTL de 35 minutos, mantém apenas referências e
digest do texto (não o corpo) e não é persistido. Após reinício/expiração/
evicção, consulte um painel novo; ordinais duráveis e tokens longos exatos
continuam válidos. O painel moderno não mostra token longo nem assinatura.

Na vitória coletiva, o painel citado pertence a quem desferiu o golpe final; os demais participantes consultam o próprio `!pk raid capturas`.
O seletor confere o ID exato da raid (não só hash) e ordinal (quando aplicável)
na lista autorizada atual, mantendo o controle de save/fence e os
recibos de operações existentes. Colisões e referências malformadas
são recusadas.
