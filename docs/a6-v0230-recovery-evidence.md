# Evidências de recuperação antes da janela da v0.23.0

Conferência somente leitura, 11/12/2026. Não é uma ordem de remoção, um plano inscrito ou um recibo para ativação.

- As duas imagens exatas da candidata `ec0c73ed3d3ca0045322d37bc89b7b05160ea2da` já estão disponíveis na VM: Node `sha256:56001eb33e3f71bfc97981b45b9464d018daed836a70e537386e92e691960793`, JVM `sha256:10689586c4e35f772f57d794709c70443992a76c8b14dc83601b09007767dffd`. Nada foi importado.
- O leitor oficial de backup aceitou a prova física da janela `odisseu-hotfix-13dc135-20261209`. O manifesto coincide com o do restore já auditado e o par de rollback da janela é `0359b658…`. Isso é evidência histórica, não um backup fresco do Datomic atual. A janela antiga da própria v0.22.0 não devolveu prova válida nessa leitura (`post_v3_record_invalid`); não usar como substituto.
- No inventário do volume Datomic, o resolvedor classificou a JVM parada da v0.22.0 como `required_for_rollback` contra o plano vigente. Portanto ela **não** é resíduo removível. Um rename não elimina seu vínculo ao volume. O hotfix Node `2a840595…` também está retido em contêiner próprio; não é o Node ativo de preparação.
- O modo separado de registro só distingue os papéis na inscrição; não torna o runner legado apto a executar uma origem mista. Na execução ele ainda exige o digest ativo do Node igual ao digest Node do rollback e rejeita holders extras. Assinar a inscrição, sozinho, não resolve o cutover.
- Passaram 40 testes locais de resolução, runner, plano e autorização. O teste de restore real não rodou por falta de Clojure no ambiente; os testes integrados root/Docker e o teste de integração do socket não foram exercitados nessa passada. A prova histórica lida não substitui um novo ensaio.

## Decisão operacional pendente

Antes de mudar qualquer contêiner, homologar como recriar o rollback da JVM antiga em ambiente isolado sem tocar no volume live. Só desvincular ou remover um contêiner protegido se existir um procedimento suportado, com autorização específica, prova de recuperação e preservação de imagem, configuração e dados. Não reclassificar o objeto por conveniência.

Separadamente, homologar o retorno oficial do Node de preparação ao hotfix saudável antes de usar o registrador legado, ou homologar de ponta a ponta um runner compatível com origem mista. Em ambos os casos, confirmar as imagens e o plano exato da nova janela, fazer T0 e restore isolado pela rotina oficial antes de trocar os serviços. Nenhum deploy, merge, remoção ou alteração de HOLD nesta verificação.

## Ensaio real de recuperação

O auditor oficial abriu uma **nova cópia** de 0,14 GiB do restore da janela do hotfix com a imagem imutável da JVM v0.22.0. O contêiner de ensaio ficou sem rede e sem montagem do Datomic live. O resultado reproduziu integralmente a auditoria histórica do manifesto `15ce23f1bddbb2410a1d62a9f0d582581bb35d2f0f196cd635415d8811da4929`. A prova física foi revalidada depois; os quatro contêineres operacionais permaneceram com as mesmas identidades, imagens e estados. Isso verifica a recuperação de dados com a imagem antiga, não o boot completo dos serviços ou a sessão do WhatsApp.

O plano em memória da v0.23.0 passou nas verificações oficiais de imagens, selo do auditor e capacidade. Na simulação dele, a JVM v0.22.0 saiu da categoria de rollback exigido e foi classificada como histórica. **No plano oficial vigente ela continua sendo rollback protegido.** A verificação da origem do plano novo ainda retornou `post_v3_source_image_mismatch`: o Node ativo `18f55620…` difere do hotfix `2a840595…` que o provisionador exige em execução. Portanto nenhum plano foi inscrito, nenhum contêiner antigo foi removido e a janela da v0.23.0 não foi aberta.

Uma checagem somente leitura confirmou que o Node do hotfix é um contêiner retido, com health check, Auto-remove desativado e sem processo. A rede coincide, mas o conjunto de montagens não coincide nem após excluir as montagens conhecidas da preparação. Portanto não promover o contêiner retido apenas por rename/start. Antes de um retorno oficial ao hotfix, reconciliar as montagens e ensaiar com a mesma configuração, sem sessão WhatsApp de produção. A alternativa é homologar a execução real para origem mista, não apenas seu registro.
