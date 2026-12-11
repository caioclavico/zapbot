# Fazer deploy: uma confirmação, com bloqueio até terminar

A mudança foi homologada isoladamente e não está ativa no painel publicado. Produção, VM e fila antiga não foram alteradas.

- Merge na `master` continua rodando CI. O workflow A6 de produção deixa de reagir a push; recebe o disparo do botão para o SHA exato em `master`, com identidade dedicada inscrita e ID único do pedido. SHA divergente, ator não inscrito, outro ref e reexecução são recusados antes de iniciar os checks de produção.
- O painel privado usa um único clique autenticado em **Fazer deploy**. O caminho novo não requer o fluxo de vínculo, frase digitada, recibo curto nem assinatura manual do operador para disparar o Actions. Não publica anúncio. Autenticação, HOLD, identidade da revisão, checks e o executor oficial (janela/trava, plano A6, imagem, backup/reconciliação e rollback) continuam exigidos.
- O botão é desabilitado antes do POST. A reserva é durável, única por revisão e global enquanto qualquer deploy do painel estiver aberto, inclusive com outra aba ou outro SHA. O painel reconsulta o Actions e só libera o bloqueio global quando o **mesmo** run, associado ao SHA e ao ID único do pedido, chega a um estado terminal confirmado. Resposta perdida, API indisponível ou run divergente não liberam a trava nem causam reenvio automático. O SHA que já foi solicitado não volta a disparar por duplo clique ou recarga.
- Verificação isolada: 30 regressões do workflow/runner e do HOLD, 11 testes do painel com D1/Actions simulados, além de compilação do Worker. Sem dispatch real.

**Antes de ligar em produção:** além de publicar o painel privado e aplicar a migração, é preciso integrar a identidade do Actions e homologar o preparo automático do plano para a janela `gha-<run>` com a topologia atual da VM. O runner já recusa plano ausente antes do cutover; a nova interface não contorna esse requisito. O HOLD atual e a fila de vínculo existente permanecem como estão. Não foi feito merge, publicação do painel, deploy ou desativação de proteções operacionais.

## Ordem de ativação

1. Revisar este recorte em `dev`. Validar em ensaio que o workflow reconhece a identidade do painel e que o estado terminal corresponde ao mesmo SHA e pedido.
2. Homologar, sem cutover, a criação do plano da janela derivada do run e a compatibilidade da identidade federada para `workflow_dispatch` na `master`. Não reutilizar a identidade de um operador ou credencial de outro serviço.
3. Promover o workflow em uma release revisada. Com o HOLD preservado, conferir que a promoção não dispara a publicação e que o painel não pode solicitar ref diferente da `master` nem SHA diferente do confirmado.
4. Só habilitar a ação do painel depois de validar a identidade dedicada, a migração e a autorização operacional da janela. A instalação não deve disparar nenhuma solicitação nem publicar anúncio.
