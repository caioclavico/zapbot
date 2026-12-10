# Registro oficial de identidades separadas — modo ensaio

O registrador de backup oferece uma API de observação separada,
`rehearse_node_only_registration`. O CLI e o formato do plano de
produção não mudam: o ensaio não abre uma janela, não escreve no
registro de produção e não emite um recibo aceito pelo executor.

1. Capture o estado protegido pelo verificador oficial da origem e HOLD.
2. Valide o pacote do build exclusivo do Node no GitHub, incluindo SHA
   do ZIP e dos arquivos internos, hashes dos dois arquivos alterados
   reconstruídos a partir da base, e a cadeia OCI até o config amd64.
   O Docker usado no build identifica a imagem pelo digest do índice
   OCI; não é o digest do config. O ensaio usa a identidade esperada
   pelo build sem presumir que a imagem foi carregada no host.
3. Proponha a identidade nova do Node em memória. O registro diferencia
   `nodeImageSha` e `jvmImageSha`. Não aceita mudar a JVM, Datomic,
   janela, plano selado, diário, HOLD, qualquer rollback ou montagens.
   Uma alteração de socket/montagem exige um contrato operacional
   separado; este ensaio não a aprova.
4. Leia novamente a origem. Qualquer divergência invalida o resultado.
   O registro tem `registeredForRehearsal:true`,
   `acceptedForDeploy:false` e `productionChanged:false`.

Esse registro não substitui autorização operacional para uma troca real,
não é recibo da v0.23.0 e nunca altera a regra de imagens do deploy.
