# Ensaio separado de identidade do botão A6

Este workflow de diagnóstico não é um gatilho de deploy. Ele só pode prosseguir
quando despachado pelo App dedicado, na `master`, na primeira tentativa e
com o HOLD ativo. A própria revisão precisa corresponder ao SHA solicitado
e à ponta atual de `master` relida no GitHub.

A prova OIDC é verificada e descartada no runner. O identificador do workflow
e a audiência são distintos dos exigidos pelo plano A6. Assim, mesmo uma
prova emitida nesse workflow com a audiência do plano não passa no verificador
de produção. Não há autenticação GCP neste workflow, emissão de artefato,
deploy, transferência de imagem, acesso à VM ou alteração de estado.

O script também pode validar uma prova em stdin, sem argumentos ou logs com
o token. Essa interface não instala transporte: antes da homologação da VM,
definir um canal autenticado separado, sem reaproveitar a credencial de
deploy ou persistir o token. O operador deve obter os valores esperados da
inscrição protegida, nunca a partir das alegações do token. A saída é só
`A6_IDENTITY_CHECK_OK` ou `A6_IDENTITY_CHECK_REFUSED`.

## Limites antes de liberar o botão

- A condição WIF observada permite qualquer workflow deste repositório na
  master. Antes de promover ou habilitar o ensaio, restringir a condição
  para listar somente os workflows de produção já autorizados. Não basta
  omitir a autenticação GCP do YAML. Sem habilitação explícita da variável
  de diagnóstico, o novo job permanece bloqueado.
- Homologar o workflow na revisão promovida com o App real, sem publicar ou
  usar dados do token como artefato.
- Instalar de forma revisada a geração administrativa e a inscrição da VM.
  O diagnóstico de identidade não valida imagens, capacidade ou o plano
  completo: homologar separadamente o modo oficial somente em leitura
  antes de habilitar o plano automático.
