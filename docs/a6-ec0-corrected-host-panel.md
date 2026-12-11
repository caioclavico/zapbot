# Integração da transição corrigida e do painel privado

Somente código e ensaio. Nenhum pacote provisionado na VM, autorização
emitida, imagem carregada, contêiner trocado, recibo real enviado ou
painel publicado.

## Adaptadores operacionais, não provisionados

A entrada explícita `a6_preparation_corrected_host.execute_on_host`
exige root, os diretórios novos protegidos (não os cria), trava oficial,
origem amarrada à tentativa e registro anteriores, operador inscrito e
Sigstore genuíno. Verifica a imagem corrigida no ZIP/TAR/OCI e no cache
por ID imutável; não importa ou busca imagem. O controlador relê a
reserva exata e o estado protegido antes de permitir ação no Node.
A execução registra uma nova tentativa/observação sem escrever nos
diretórios do predecessor. O fluxo da primeira instalação permanece
com o comportamento anterior.

O driver preserva os dois binds e as quatro variáveis de escopo exatas,
sem adicionar ou substituir montagens. Exige socket e chave válidos e
o socket anterior estável. Só após parar o Node autorizado pode limpar
o inode canônico anterior se ele for exatamente o observado e não tiver
listener. Nunca retira um socket de outra origem ou um listener ativo.
O Node novo deve abrir o mesmo caminho e usar a mesma chave. Divergência
para a execução, sem fallback, remoção de contêiner ou rollback automático.

A entrada `publish_enrolled` exige `include_origin=True`, reconcilia as
duas observações, inspeciona imagens e backup, verifica duas leituras no
socket canônico e usa apenas a identidade de transporte do executor
inscrito. A origem v2 contém o hash atual e o do predecessor, sem
contatos, grupos, chaves ou assinatura de instalação.

## Painel privado, rascunho não publicado

O Worker foi preparado sobre v58 em pacote privado separado. No endpoint
de prontidão, a origem v2 exige o par novo exato, predecessor presente e
distinto, mesmo selo/JVM e a identidade autenticada do executor. A origem
v1 não dá elegibilidade à transição corrigida; a origem anterior é
preservada na cadeia pelo hash do seu registro. Não há migração ou
alteração de rotas, provas, regras de flags, fila ou audiência.

O ensaio usou Docker/inventário e identidade de transporte inertes;
o reconciliador e as entradas do executor/publicador foram invocados em
laboratório. O Worker compilado validou criptograficamente Sigstore
histórica no relógio do teste e usou SQLite em memória. Recebeu a origem
nova mesmo com flags OFF, mas não habilitou o botão. Recusou imagem ou
registro divergentes, reuso, origem velha/alterada, saúde vencida,
hotfix, laboratório, observador, transmissão adulterada e falta de
qualquer flag. Nenhum pedido de vínculo, nem mesmo no ensaio.

Próximo ponto de parada: revisão/provisionamento operacional do pacote,
ensaio do ciclo Docker/socket em Linux isolado e publicação privada
separadamente autorizada. Só depois, prova fresca e assinatura do
operador sobre a autorização nova. O painel publicado ainda é v58.
