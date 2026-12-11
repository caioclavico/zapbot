# Validação de leitura do registro e do socket no host

Resultado na VM: **bloqueado antes de habilitar o consumidor**.

- O diretório oficial de planos pertence a root e está protegido. Os 49 planos de leitura passaram pelas checagens de arquivo e formato; nenhum registra a revisão candidata `ec0c73ed3d3ca0045322d37bc89b7b05160ea2da`. O plano da janela atual contém o hotfix Node `2a840595…`; o Node em execução é `18f55620…` e a JVM é `13dc135…`. O consumidor não pode tratar o registro da janela atual como se fosse um registro da candidata.
- O socket está escutando no namespace do Node. A conexão Unix real retornou peer UID 1000 no namespace esperado; o inode e o modo 0600 permaneceram. Só foi estabelecida a conexão: não foi enviado frame, não se consultaram grupos e isso não comprova uma resposta de escopo. Não foi usada a evidência de saúde expirada nem produzida uma nova.
- O pacote provisionado de preparação não contém o adaptador de consumidor homologado; a unidade dedicada ao consumidor não foi encontrada. Nenhuma unidade foi instalada ou ligada.
- Inventário antes/depois idêntico (`6701a5c95075ec650…`), plano `196ee7a6…`, HOLD verdadeiro, JVM, diário, Datomic e rollbacks preservados. Sem consulta ou alteração da fila, troca, vínculo ou deploy.

O caminho de produção deve permanecer bloqueado. Ainda é necessário um registro oficial exato da candidata, a integração do adaptador no host e uma leitura autenticada de escopo com prova válida, em etapa separada. A ausência do registro não autoriza usar o Node ativo no lugar do hotfix retido, nem contornar o provisionador.
