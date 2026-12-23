# Prova autenticada de sessão e saída do broker

O observador do Node de teste exige a variante do protocolo com identidade de
conta e dispositivo. O HMAC cobre o desafio fresco, os grupos e ambos os
compromissos do testemunho; o host produz só o compromisso combinado para
o baseline. O pedido assinado de recuperação vincula esse mesmo compromisso.
Recibos emitidos exigem o hash original após o reinício, recusam novo QR mesmo
com grupos iguais, e exigem a observação protegida da retirada exclusiva do
socket do broker. Sem os componentes vivos, o gerador de recibos continua
fechado; o pareamento inicial não constitui homologação.

A saída do broker nova exige o diretório exclusivo root:1000 0750, o socket
root:1000 0660, o mesmo registro de criação e a saída voluntária confirmada.
Percorre as referências de processo e namespaces antes da remoção, grava a
intenção, verifica novamente e registra a observação; não repete se incerto.
Esse socket não integra a lista dos dois sockets residuais. A revisão da
unidade não habilita o serviço sem a autoridade real dos observadores.

Os testes desta fonte são de código. Nenhum recibo de sessão, pareamento,
recuperação em systemd ou indicação de prontidão de produção decorre deles.
