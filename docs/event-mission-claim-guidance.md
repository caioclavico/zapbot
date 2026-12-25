# Resgate de missões de evento

`!pk missoes evento resgatar` seleciona apenas uma ocorrência temática informada pelo Core como ativa ou resgatável no prazo de graça, com pelo menos uma missão concluída e não premiada. Prioriza a ocorrência ativa pronta, ou a anterior resgatável se não há recompensa pronta na ativa. `!pk missoes evento resgatar natal` e `... virada` restringem ao evento indicado. A lista distingue missão pendente, concluída e premiada, sem sugerir resgate quando nada está pronto.

Antes, o cliente selecionava a primeira ocorrência ativa independentemente do progresso e o Core respondia `MISSION_NOTHING_TO_CLAIM`, exibido literalmente. A nova mensagem também cobre uma tentativa que perde uma corrida para outro resgate. O Core não foi alterado: janela, save/fence, progresso, recibos, CAS/idempotência e itens permanecem autoridade exclusiva. Troca de save entre leitura e resgate exige consultar novamente.

O erro sozinho não prova que um objetivo deixou de contar: confira `!pk missoes evento` no save ativo. Fixtures Datomic descartáveis verificam conclusão, resgate repetido, ausência de recibo quando nada pode ser resgatado e expiração. Nenhum dado real foi consultado ou alterado.
