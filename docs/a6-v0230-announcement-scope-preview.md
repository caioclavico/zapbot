# Consulta de destinatários do anunciador

A rota local `GET /ops/maintenance/announcement-scope` usa a autenticação de manutenção já instalada. O próprio processo do Odisseu consulta a sessão WhatsApp duas vezes e aplica a mesma preferência por grupo usada no preparo do lote. A rota devolve só a versão e os totais; não devolve nomes ou IDs, não cria intenção, não atualiza fila e não publica mensagens. Falta de sessão, leitura divergente, ou limite excedido não são tratados como lista vazia. A política definitiva é conferida novamente no momento de enviar.

A prévia não é aprovação e não substitui o escopo exato exigido pela JVM para autorizar o lote. Para disponibilizar a rota ao vivo é preciso publicar o código novo; o Node da v0.23.0 em produção não é alterado por este patch.

## Texto da v0.23.0: revisão pendente

Retirar a afirmação de que a identificação de admins foi corrigida. Enquanto o problema continuar, não anunciar essa correção. A seção **Correções** passa a ser:

> Corrigimos falhas nas raids automáticas, golpes repetidos e consultas de itens evolutivos.

O restante da prévia permanece igual. O texto alterado não reaproveita o hash nem o aceite anterior para enviar.
