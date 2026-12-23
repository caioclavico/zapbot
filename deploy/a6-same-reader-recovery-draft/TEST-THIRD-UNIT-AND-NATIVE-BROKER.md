# Terceira unidade e fronteira do broker protegido de teste

A revisão pública descreve um caminho de execução sob a geração instalada.
O documento privado assinado da revisão deve vincular ambiente, identidade
do host inscrito, geração, diário, sessão, mesmo objeto e definição Docker.
Destinos, modos, hashes e nomes fechados são conferidos separadamente. O
registrador verifica a revisão e a autoridade do broker/observadores antes
de gravar qualquer unidade; a primeira instalação verifica as três unidades
e controla a reversão somente dos bytes que ela própria instalou. A nova
unidade não é aceita no caminho legado.

O código nativo do bootstrap faz uma única conexão UNIX antes do exec de
Node. O broker precisa existir antes do único start permitido, na mesma
invocação protegida em que ocorrerá a entrega. O serviço não usa a resposta
de sendmsg como confirmação, não reenvia após ambiguidade, e não inclui o
novo handoff.sock na remoção dos dois sockets antigos. Os leitores medem
identidade do processo, saída real da aplicação e o arquivo durável de
manutenção, além da incarnação e do escopo autenticado. Um ensaio de código
não confirma nenhum desses eventos em Docker/systemd real.

O pacote ainda recusa por falta da autoridade nativa completa e revisada:
é preciso prover tanto a abertura inicial isolada para pareamento do objeto
nunca iniciado quanto a renovação da sessão observada após o restart, e a
retirada oficial do socket criado pelo broker. A primeira abertura não pode
fingir que já houve drenagem. Não há registro oficial, pareamento, remoção
de sockets ou execução real neste commit. A geração de produção permanece
intocada e não admite estes módulos.
