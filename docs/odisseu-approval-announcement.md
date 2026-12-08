# Anúncio revisado de deploy

1. Escreva a ficha da versão com `version`, `contentHash`, `highlights`,
   `fixes`, `newCommands` e o grupo já autorizado. Use
   `playerVisibleChanges: false` para indicar uma atualização interna.
2. Rode `node scripts/preview-release-announcement.cjs ficha.json`. Envie somente
   a prévia no ChatGPT para Caio antes de publicar a versão. Aguarde confirmação
   explícita. O comando não aprova, não grava e não publica.
3. O processo de publicação registra `approval.messageId` da resposta de Caio
   e `approval.previewDigest` da prévia. Se mudar texto, versão, identidade da
   release ou destino, gere nova prévia e peça novo aceite.
4. Somente depois da validação da janela oficial, o operador da janela grava
   a intenção confirmada na área privada lida pelo anunciador. Use
   `status: "confirmed"`, `deployedVersion` e `confirmedVersion` iguais à
   versão da ficha, e `rollbackComplete: true` apenas após validar retorno.
   Em falha, não deixe uma nova intenção confirmada. Nunca mude o conteúdo de
   uma versão já anunciada para forçar um novo envio.
5. O anunciador compara a versão instalada, confere a prévia aprovada e os
   gates existentes de produção. Ele só envia ao piloto configurado e
   autorizado. A confirmação do WhatsApp é registrada no Datomic para impedir
   reenvio. Entrega incerta deve ser reconciliada, não reenviada.
   
A aprovação é um registro operacional, não uma assinatura criptográfica de
Caio. Mantenha o arquivo de intenção sob o controle do operador. Não use
a função de prévia como fonte de autorização. O anunciador verifica novas
intenções mesmo se o WhatsApp já estiver pronto quando a janela for confirmada.

A instalação do produtor de comprovantes na janela oficial e a validação do
destino real são passos separados. A implementação não habilita grupos nem
dispara envios por conta própria.
