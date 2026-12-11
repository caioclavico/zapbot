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

### Ensaio do plano e inscrição do painel

O utilitário administrativo `a6_post_v3_plan.py --window-id <id-de-ensaio> --check-only`
usa a mesma validação do instalador: arquivo protegido, SHA, hashes de auditoria,
identidades das imagens, contêineres de origem saudáveis e capacidade. O modo não
cria arquivo temporário, não instala plano, não chama o executor e não prova que
uma autorização foi concedida. A entrada continua sendo preparada pelo caminho
administrativo autorizado; o ensaio não concede escrita ao painel no host.

Para o GitHub, registrar uma identidade dedicada, instalar só em `caioclavico/zapbot`
e guardar a credencial fora do código. O dispatch precisa de Actions: write; para
as consultas existentes, Contents: read e Variables: read. Não ampliar a
permissão do App da VM que administra o HOLD. Antes de ativar, confirmar o ator
do GitHub em uma sondagem somente de leitura; não presumir o login do ator a
partir do nome visível do App. Nenhum token pessoal é necessário no painel.

## Plano por execução (opt-in)

O modo automático não aceita planos enviados pelo painel. O workflow já existente
obtém OIDC de curta duração depois de transferir o build e reler a `master`. A
prova tem uma audiência vinculada à janela `gha-<run ID>`, ao SHA e aos dois
Image IDs em ordem. Ela chega pelo stdin, nunca por arquivo, linha de comando
ou logs. O modo usa a variável já preservada pelo sudo, sem alterar a
delegação OS Login. A VM compara a referência pública da `master` antes da importação,
e o helper protegido relê a referência antes da validação e antes de gravar.

O helper valida a assinatura contra as chaves públicas do emissor oficial e
exige repositório e ator inscritos, workflow exato, execução iniciada pelo
botão, primeira tentativa e runner hospedado. Sob HOLD protegido, o helper
escolhe o rollback apenas se os dois contêineres ativos e saudáveis corresponderem
a um par do registro protegido, com a mesma configuração Datomic e a mesma
auditoria da referência inscrita. Valida as imagens, auditoria e capacidade pela
via já existente. Cria um plano `0600` de forma atômica, reutiliza o idêntico
e não sobrescreve divergências. O executor ainda relê esse plano pelo preflight
oficial; a preparação não abre diário nem altera o fluxo de backup ou rollback.

### Habilitação em duas etapas

1. Publicar a geração administrativa pelo instalador existente, depois das
   revisões e do CI. Inscrever `/etc/odisseu-a6/automatic-plan.json` como
   arquivo regular root-owned `0600`, com exatamente `repositoryId` (ID
   numérico do repositório em texto), `actorId` (ID GitHub numérico, em texto,
   **do usuário bot**, não o ID do App) e `bootstrapWindow` (janela existente
   no registro protegido que identifica o sistema/banco e a auditoria atuais).
   Não colocar chaves, tokens, IDs de grupos ou dados no arquivo ou no Git.
2. Com o HOLD intacto, homologar o helper `--post-v3-auto-plan-check` num
   ambiente que tenha as imagens e a prova legítima da revisão exata. Esse
   modo não grava o plano nem roda a troca. Só então ativar a variável
   `ODISSEU_A6_AUTOMATIC_PLAN_ENABLED=true` mediante o processo operacional.
   Ausência da variável mantém o caminho legado; ausência ou divergência da
   política/prova no modo novo bloqueia antes do starter. Não abrir uma
   janela real somente para homologar este pré-requisito.

O endpoint de referência da GitHub API precisa continuar público e disponível
na VM; limite de requisições, indisponibilidade ou mudança para repositório
privado bloqueiam o modo novo com segurança. A prova não concede autorização
de deploy e não modifica HOLD, fila, anúncios ou flags do painel.


## Recibo de validação separado da troca

A sondagem chama apenas `--post-v3-auto-plan-check`. O token da sondagem tem
audiência `check-only`; o helper de gravação recusa esse token, mesmo para
o mesmo SHA, janela, imagens e prévia. A sondagem também recusa tokens de
deploy. O recibo identifica a revisão, os dois digests, a janela e o hash do
plano que foi validado sem gravar; se foi pedida uma prévia de anúncio, a
aprovação privada é validada antes de devolver sucesso. HOLD é exigido e
permanece intacto.

A interface da sondagem não inicia o executor, não abre janela, não importa
imagens nem autoriza envio. Ela falha fechada até que as imagens exatas
estejam disponíveis no host. Ainda é necessário conectar o gatilho
automático a essa sondagem, preparar os artefatos pela entrada oficial e
publicar ao painel apenas o recibo vinculado à revisão atual. Um recibo
de check-only nunca substitui a nova prova da janela real ao clicar em
Fazer deploy.


O transportador da sondagem já usa o mesmo workflow federado, mas roda
somente o job `plan-validation`. Esse modo tem flag própria, é recusado
com HOLD aberto, exige CI/CD da master e envio de dois Image IDs exatos
já disponíveis na VM. O job de deploy não roda em `validate_plan`;
não há SCP, importação de imagens, chamada ao starter ou emissão de
anúncio por esse caminho. O único artefato é o recibo restrito.

Antes de habilitar a flag: instalar o pacote correspondente, preparar
as imagens pelo fluxo oficial e verificar o escopo privado do anúncio.
O painel ainda precisa enviar `validate_plan=true` e vincular a leitura
do recibo à revisão solicitada e ao ID da execução. Não usar envio
automático de deploy como substituto para a sondagem.
