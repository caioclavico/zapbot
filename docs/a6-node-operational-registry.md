# Procedimento operacional: registro exclusivo do Node

Este é um caminho separado da pré-checagem legada de deploy e do
registro de ensaio. Não é um executor de troca de imagem. A
homologação usa uma assinatura descartável e uma observação candidata
em memória; não inscreve a chave operacional, não grava registro e não
autoriza nenhuma ação em produção.

## Inscrição e autorização (etapa separada, não executada no ensaio)

- Inscrever, com autorização própria, um diretório de registros
  root-only e uma chave pública Ed25519 de operador, distinta da
  identidade do executor e do observador. A chave privada não pertence
  à VM nem ao repositório.
- Capturar o inventário protegido da origem enquanto a pré-checagem
  oficial atual ainda passa. Preservar o plano ativo e o diário
  terminal. Conferir o artefato autenticado do Node, permitidas apenas
  as alterações do build de preparação verificadas anteriormente.
- Uma autorização operacional nova e independente deve assinar a
  transação, a origem, o diário, o instantâneo protegido, os IDs e
  revisões separados das imagens, o artefato e as duas montagens
  exatas. A autorização vale por no máximo 5 minutos e só serve para
  registrar o Node efetivamente observado após uma troca autorizada.
  O recibo ou a assinatura de ensaio não pode substituí-la.

## Verificação e registro

A entrada `register_node_only_observation` do registrador de backup
usa o inode existente da trava oficial, sem criá-lo nem removê-lo.
Mede a origem, o HOLD e os quatro contêineres no Docker somente por
inspeção. Exige Node e JVM saudáveis, mount points de origem
preservados, diretório privado do socket e chave montada só para
leitura. Recusa alteração de janela, plano, diário, Datomic, JVM ou
qualquer rollback. O Node já deve estar em execução com o ID e a
revisão da autorização; ausência ou divergência falha fechada.

Só então a operação root anexa um registro imutável para a transação,
sem sobrescrever, sem alterar o plano, sem abrir janela, sem tocar na
fila, sem acionar o Node e sem liberar HOLD. O registro marca
`fullDeployAuthorized:false`. O fluxo de deploy antigo segue
exigindo sua própria prova e continua recusando `digest_mismatch`
se receber o par misto sem o procedimento específico.

O registro não é a prontidão da v0.23.0. Ler o socket de escopo,
renovar a saúde, emitir a prontidão e habilitar o painel são etapas
separadas. Não iniciar troca real ou habilitação de flags com base
nesta homologação. Se o Docker do host observar um ID diferente
do artefato autenticado, interromper em vez de reetiquetar.
