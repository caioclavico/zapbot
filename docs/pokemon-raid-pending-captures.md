# Raids: captura pendente independente do combate (#270)

O grupo continua tendo **uma** raid em inscrições/combate. A agenda automática
não cancela a manual e pula o horário se o grupo ainda estiver ocupado.

A vitória mantém a janela atual de captura (30 minutos, no máximo três
tentativas), mesmo se outra raid abrir. A leitura procura vitórias em que
o jogador causou dano e a captura ainda não foi concluída, descartada ou
expirada, no mesmo grupo, save e fence carimbados. Não há nova migração
ou alteração de recompensas, chance de captura, expiração ou estoque.

Comandos:

- `!pk raid`: mostra a raid do grupo e as capturas pendentes do save ativo.
- `!pk raid capturas`: lista apenas capturas com código estável e prazo.
- `!pk raid capturar #<código>`: mostra as chances/estoque daquela vitória.
- `!pk raid capturar 3 #<código>`: tenta capturar com Ultra Bola.
- `!pk raid fruta #<código>`: prepara Frambo para aquela captura.
- `!pk raid liberar #<código>`: encerra aquela oportunidade sem gastar bola.

O código pode ser omitido apenas quando houver exatamente uma captura
pendente. Se houver duas ou mais, o bot solicita escolha sem consumir
itens. O código não expõe a raiz do ID da mensagem WhatsApp; ele não é uma
credencial, pois o backend valida grupo/jogador/save/fence/prazo. Ao concluir
uma vitória anterior, o ponteiro da raid nova permanece intacto.

As operações de captura/preparo/liberação usam um operationId por mensagem,
independente do resultado da seleção. Se o mesmo comando voltar após o
ponteiro ou o único pendente mudar, o recibo não aceita payload da outra
raid. A validação transacional do direito à captura continua valendo.

Na integração com #269 (Frambo Dourada), conservar os campos de fruta
preparada e estoque de ambas as frutas no helper de UI da captura, remover
o token seletor antes de interpretar tipo de fruta, e manter o raidId
selecionado também no re-fetch após preparo. Este PR não altera regras
de Frambo Dourada.
