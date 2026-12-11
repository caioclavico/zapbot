# Conferência do registro oficial e do escopo na VM

Conferência em 2026-12-11 UTC a partir de `5818feb325c1bdde7a897bda64023369cf109452`. Somente leitura na VM; não é aceite operacional.

| Controle | Resultado |
| --- | --- |
| Registro oficial A6 | 49 planos válidos para a enumeração, nenhum para `ec0c73e`. O índice não mudou entre as duas leituras. |
| Papéis no plano vigente | Cadeia histórica da preparação verificada. Node ativo `18f55620…`; hotfix `2a840595…` retido, parado e distinto do Node. JVM `13dc135`. Isso não constitui registro oficial da candidata. |
| Socket Unix por caminho | As duas conexões verificaram o processo no namespace do Node e o UID esperado. O inode ficou intacto. Nenhuma requisição de aplicação foi enviada e nenhum ID de grupo foi lido ou registrado. |
| Antes e depois | Inventário protegido, plano, diário, trava, Datomic, contêineres e rollbacks inalterados; HOLD ativo. Serviço consumidor inativo. Não houve acesso à fila nem ao painel, alteração de flags, assinatura nova, arquivo de autorização ou deploy. |

**Ponto de parada:** a primeira condição do aceite não passou: a candidata não consta no registro oficial, e esta etapa não permite criá-lo. A leitura autenticada pelo adaptador também exige prova Sigstore fresca vinculada à candidata e ao plano; não foi usada prova vencida, criada prova nova ou contornada a verificação. Conectar ao socket não equivale a obter duas leituras de escopo.

O ensaio completo com o v59, incluindo recuperação após perda de resposta, continua comprovado apenas no [runner Linux isolado](https://github.com/caioclavico/zapbot/actions/runs/48722070448). Os seis negativos em memória constam na [validação de provisionamento inerte](a6-ec0-inert-host-provisioning.md). Esses testes não foram repetidos como aceite operacional, nem usados para acionar vínculo. Antes de ligar o consumidor, ainda é necessário um registro oficial da candidata que preserve o hotfix retido e uma validação autenticada com o escopo e a prova válidos.
