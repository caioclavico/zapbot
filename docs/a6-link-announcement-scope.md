# Leitura privada do escopo de anúncio A6

A interface usa o leitor de associação ativa do coordenador, sem
adicionar nenhum caminho de envio, fila ou ação administrativa. É
desligada por padrão e excluída da inicialização de homologação e QR.
A entrada aceita só a consulta de escopo, via socket Unix privado (não
TCP), vinculado à janela de origem, hash do plano e SHA da v0.23.0.

## Inscrição operacional (fora do ensaio)

O Node precisa iniciar com um diretório dedicado e privado, acessível
somente ao usuário do coordenador e ao root do host. O socket se chama
`announcement-scope.sock` (modo 0600 em diretório 0700). Providencie um
diretório privado novo para cada instância; o consumidor não apaga um
socket pré-existente. O Node precisa de uma montagem desse diretório para
publicar o socket e de uma montagem somente leitura para a chave própria
da consulta (32 bytes aleatórios, arquivo privado 0400). Nunca reuse a
chave do observador, a chave Ed25519 do executor ou uma chave de deploy.

Variáveis do Node: `ODISSEU_LINK_SCOPE_SOCKET`,
`ODISSEU_LINK_SCOPE_KEY_FILE`, `ODISSEU_LINK_SCOPE_SOURCE_WINDOW` e
`ODISSEU_LINK_SCOPE_SOURCE_PLAN_HASH`. O executor usa os caminhos fixos
inscritos no mesmo host, a mesma chave de consulta e o UID real previsto
do Node, validado por `SO_PEERCRED`. Passa o leitor para
`CanonicalHostAdapter.with_local_announcement_scope`. O leitor autentica
pedido e resposta com domínios distintos, exige nonce e relógio recente,
e confere a origem novamente após a leitura. IDs ficam apenas em memória
no transporte privado; não entram no painel, no recibo ou em logs. Duas
leituras diferentes bloqueiam a assinatura. Autorização de anúncio,
vínculo e deploy seguem separadas.

Ativar isso numa instância já existente requer que o Node carregue o novo
código e a configuração de socket. Não substitua a consulta por registro
antigo nem conecte uma ferramenta de depuração à sessão do WhatsApp.
Os testes exercitam o protocolo entre Node e Python com grupos fictícios
e um socket isolado, incluindo obtenção de recibo com provedor estável e
recusa antes da assinatura quando falta evidência.
