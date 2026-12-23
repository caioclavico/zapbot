# Testemunho de dispositivo e diretório separado do broker

A variante do Node de teste responde no canal autenticado do leitor, com
compromissos HMAC para a conta e o dispositivo vinculado e indicador de novo
QR. O verificador exige a resposta nova, vincula desafio, tentativa, sessão,
mesmo objeto, perfil e incarnação observados e registra só o compromisso
combinado. O hash de grupos não substitui o testemunho. A variante recusa
atribuir dispositivo se a versão do WhatsApp Web não expuser a identidade
vinculada com a conta correspondente. Nenhum identificador pessoal ou chave
é transportado ou registrado em claro.

O broker usa uma montagem própria, somente leitura no Node. O diretório é
root:1000 em 0750; o socket é root:1000 em 0660. Esse é um endereço de teste
separado, com a única alteração de literal no bootstrap nativo; o opener,
announcement-scope.sock, opener-claim.sock e as guardas seladas não são
alterados. A retirada do socket do próprio broker é separada, exige
encerramento voluntário, confirmação de ausência de descritores, reserva
durável e observação. Um resultado incerto não habilita segunda remoção.

Para reinscrever o novo OCI, os dois módulos de substituição são instalados
com os nomes internos replace-stopped-test-node.py e
review-isolated-node-definition.py. Preservam a auditoria do OCI, do objeto
nunca iniciado e da definição inteira; só admitem o artefato vinculado e a
montagem adicional do broker, com digest atualizado no contexto de teste.

O build e os testes de protocolo não substituem observação de conta e
dispositivo após pareamento, nem comprovam registro em systemd, reversão ou
prontidão do botão. A autoridade oficial de atuação ainda é exigida e não é
obtida por este manifesto de fontes.
