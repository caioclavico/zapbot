# Entrada de registro A6: verificação dos controles inscritos na VM

Conferência somente em leitura em 2026-12-11 UTC. Os módulos exatos do PR #217 foram carregados em memória com conferência dos blobs Git; não foram instalados. A função que grava o registro não foi invocada.

| Controle | Resultado |
| --- | --- |
| Trava, HOLD e Datomic | Trava oficial existente adquirida brevemente para a verificação e liberada, sem abrir janela. HOLD ativo e detentores do Datomic conferidos. |
| Origem e imagens | Node `18f55620…` ativo, hotfix `2a840595…` retido em papel separado, JVM `13dc135`. Imagens da candidata `ec0c73e` confirmadas. O reconciliador inscrito recusou a inversão injetada somente em memória. |
| Identidade | Chave pública inscrita com o fingerprint esperado; assinatura histórica da cadeia verificada. A mesma assinatura, adulterada ou aplicada ao domínio de registro separado, foi recusada. Isso não é uma autorização nova da candidata. |
| Socket, Sigstore e capacidade | Socket e metadados da chave inscritos conferidos; verificador dedicado 2.107.0 e raízes fixadas conferidos; capacidade suficiente. Nenhuma consulta de escopo foi enviada. |
| Leitor oficial do plano | **Bloqueado:** `FileNotFoundError`. Faltam `a6_post_v3_restore_audit.clj` e `xp_reconciliation.clj` no pacote que a nova entrada usa. Há cópias protegidas em releases A6 anteriores cujo hash combinado coincide com o selo do plano. Não foram copiadas, e o leitor não foi redirecionado. |
| Antes/depois | Os mesmos 49 planos oficiais, zero para `ec0c73e`; inventário, janela, plano, diário, trava, socket, contêineres, rollbacks, JVM e Datomic invariáveis. Consumidor inativo. Sem acesso à fila ou ao painel, nova assinatura, autorização, flag ou deploy. |

A última prova disponível do workflow fixado expirou às 06:24:47 UTC. Não foi reutilizada e não foi emitida prova nova. A entrada completa, a leitura autenticada de escopo desta etapa e o replay v59 com prova fresca na VM **não receberam aceite**. Os 56 testes de [homologação isolada](a6-ec0-enrolled-registration-entry-lab.md) não foram repetidos como aceite operacional.

Próximo requisito: empacotar o par de auditoria com os hashes do plano selado no diretório esperado pela entrada, sem mudar a trava legada. Depois, validar a entrada completa com prova fresca e autorização própria do registro, em etapa explicitamente autorizada. Manter o consumidor desligado.
