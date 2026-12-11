# Pacote completo na VM; registro oficial não efetuado

Conferência em 2026-12-11 UTC, a partir de `e8af4c9e4e8a1c77c0d0d0a77be969c6dbd62254`.

**Pacote:** instalados oito arquivos em um diretório novo, versionado, protegido e sem serviços. Inclui a entrada oficial de `58ad8e1a92bb`, o leitor A6, os adaptadores inscritos e os dois arquivos de auditoria homologados. A releitura conferiu todos os bytes; SHA-256 do mapa canônico de hashes: `408a209b1ca9d845551e108cc7d52167e9b7e416d427dbdaee72a60e191312b0`. O hash combinado da auditoria corresponde ao selo `d5d015e3f9ce39006a08f4b2ef6496df862c7ce8cf0e268e2f255f1988c1a9dd`. O pacote anterior e a trava legada não foram modificados.

**Verificação na VM:** a entrada carregada do pacote novo leu e validou o plano e os arquivos de auditoria, com os controles inscritos e a trava oficial existente. Confirmou novamente `18f55620…` como Node ativo, `2a840595…` como rollback retido e JVM `13dc135`, além das imagens exatas da candidata. O erro de arquivo de auditoria ausente não ocorreu no pacote novo. A verificação desta etapa não repetiu o replay ou os testes de escopo; os [52 testes e as duas leituras autenticadas da etapa anterior](a6-ec0-audit-package-and-fresh-readiness.md) continuam evidências distintas.

**Ponto de parada:** `register_enrolled` exige uma autorização assinada pelo operador **para o domínio de registro separado** e uma prova Sigstore que esteja válida durante a operação. Nenhuma autorização desse domínio foi fornecida. A prova da tentativa 15 tinha validade até 07:01:54 UTC e não foi reutilizada nesta etapa. A instrução para registrar não substitui o material criptográfico, e esta etapa não autoriza gerar os bytes ou assinar. Não se reaproveitou autorização de instalação, recibo do observador, ensaio ou plano do hotfix. A função de registro não foi invocada.

**Antes/depois:** os 49 planos oficiais ficaram idênticos, ainda sem `ec0c73e`. Inventário, janela, plano, diário, trava, contêineres, JVM, Datomic, HOLD, socket e rollbacks preservados. Nenhum acesso à fila, alteração de flags, assinatura, vínculo, serviço ou deploy.
