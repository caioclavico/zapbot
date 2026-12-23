# Origem de rollback com manutenção somente do Node

O par normal continua vindo do registro A6 existente. Um Node diferente
continua sendo rejeitado, exceto quando há uma inscrição independente do
operador para aquele Image ID, com a JVM original. O leitor é somente
leitura: não instala chave, não gera autorização, não movimenta contêiner
nem grava registro. Só aceita prova root-only assinada com a chave pública
Node-only já inscrita e um plano de base A6 íntegro, sem encadear origens
mistas. A assinatura pertence a um domínio exclusivo. O plano manual legado
não aceita os campos novos.

A inscrição deve ser emitida pelo processo operacional oficial depois de
conferir a identidade e hashes do build de manutenção, a preservação da JVM,
do Datomic, da sessão, dos rollbacks e a observação autenticada do Node.
Seu conteúdo liga o SHA e os digests aos hashes do artefato, da observação e
do plano preexistente. Estes hashes são comparados com as evidências pelo
processo de inscrição, nunca escolhidos pelo painel. A verificação do plano
revalida a inscrição e exige o rótulo de revisão-base no novo Node, sem
aceitar tags como prova própria. A decisão registra revisões distintas e o
hash da inscrição; o hash do plano vincula a prova administrativa à decisão.
As imagens normais e o plano legado não ganham permissões novas.

Este PR não inscreve nenhum par real nem habilita sua execução. Antes de
ativar: revisão e testes Linux, identidade exata da imagem de manutenção,
ensaio do executor para a topologia completa e assinatura de operação
independente. O painel continua bloqueado se não houver prova oficial válida.
