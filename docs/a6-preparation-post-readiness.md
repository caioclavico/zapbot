# Prontidão pós-instalação do Node de preparação

O executor de instalação grava a tentativa append-once com a hora da
reserva, o Node de origem e o hash da pré-checagem, antes de importar.
A observação final aponta para essa tentativa e inclui a assinatura do
operador e o hash do Node realmente observado. Ambos os documentos
ficam em diretórios root-only. A observação nunca concede vínculo,
deploy ou anúncio.

O leitor pós-instalação verifica separadamente a assinatura inscrita,
a reserva dentro dos 120 s, a origem selada, os dois rollbacks, a JVM,
o volume Datomic, o Node anterior retido e as montagens exatas do Node
novo. Só aceita o registro da operação consumida que corresponde ao
inventário **real**. A autorização expirada não vira permissão de
instalar novamente: o registro só prova uma instalação já observada.
A pré-checagem legada de deploy continua intacta e não é usada para
fingir que o Node novo tem o digest do Node antigo.

`host_after_install_enrolled` é somente leitura e entrega o **corpo**
de prontidão de 35 s, sem assinatura ou publicação. Ele confere os IDs
oficiais das imagens da candidata, a evidência de saúde e lê duas vezes a
interface privada de escopo; IDs de grupo nunca entram no corpo. O
transporte inscrito e o painel continuam verificações independentes.

O ensaio não usa Docker de produção, WhatsApp, chaves operacionais ou
assinaturas reais. A cópia de laboratório do painel v56 usa os pins de
ec0c73e e a autenticação simulada: com as flags **do laboratório**
habilitadas, saúde e corpo de prontidão autenticado habilitam o botão;
sem as evidências ou com as flags desligadas ele não habilita. Isso
não publica o painel, não registra recibo operacional e não muda flags.
