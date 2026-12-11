# Pacote de auditoria, nova prova e replay isolado

Validação em 2026-12-11 UTC; nenhum registro oficial de candidata foi gravado.

## Pacote validado apenas em laboratório

Os dois arquivos protegidos foram conferidos contra as fontes no hotfix `13dc135ad76feba54673ad77c4dd57b08cc653c6`, sem reaproveitar ou alterar seu plano:

| Destino no pacote | SHA-256 |
| --- | --- |
| `a6_post_v3_restore_audit.clj` | `9257762a101b41b20a32d18eb38a4d9c974e82da66f2379458b264aa204d4e8d` |
| `xp_reconciliation.clj` | `211462602711b344de270632cfc0ace1ece8fb08cae08c263a470ab0ab2c7cde` |

O primeiro vem de `scripts/a6_post_v3_restore_audit.clj`; o segundo de `modules/pokemon/infrastructure/pokemon/infrastructure/datomic/xp_reconciliation.clj`. O hash canônico do mapa de hashes é `d5d015e3f9ce39006a08f4b2ef6496df862c7ce8cf0e268e2f255f1988c1a9dd`, o do selo do plano. O leitor A6, carregado de uma cópia isolada com os dois arquivos ao lado, abriu o plano por sua via de leitura e validou a auditoria. A cópia temporária na VM foi removida; o pacote de produção não foi alterado.

## Prova fresca e leituras na VM

A [tentativa 15 de saúde isolada](https://github.com/caioclavico/zapbot/actions/runs/48657373196/attempts/15) concluiu com HTTP 200 em Node e JVM, usando as imagens exatas da candidata `ec0c73e`. Artefato `16495301257`; digest do ZIP `sha256:915305f23e6e81b1f89a6b49b7942c2c23408abf04520f3b3b0ba0a344bf569f`; SHA-256 do documento de saúde `3de74e32c07d3b93fed089a0aeeb72a20c17e8e38f9c8b8d726ba433c525a0ca`. Emitida às 06:51:54 UTC, válida até 07:01:54 UTC.

Com a cópia de laboratório na VM, a origem e os controles inscritos foram verificados: Node ativo `18f55620…`, hotfix retido `2a840595…`, JVM `13dc135`, trava, HOLD, Datomic, capacidade, imagens e chave pública. A inversão de papéis e assinaturas adulteradas ou de outro domínio foram recusadas. O leitor da nova entrada verificou o Sigstore dedicado e retornou duas leituras iguais do socket Unix às 06:52:39 UTC, sem emitir IDs ou recibo.

## Replay e limites

Fora da VM, os 9 testes do v59 isolado rodaram com o **mesmo documento de saúde**, conferido pelo SHA-256 aceito na VM e dentro da validade. A fronteira do verificador foi simulada e exigiu os bytes exatos; não houve segunda verificação criptográfica no Worker, uso de chave privada ou chamada ao painel publicado. O replay manteve um vínculo simulado após perda de resposta, sem autorização de deploy; recusou divergências de papéis, registro, imagens, assinatura ou identidade. Passaram mais 43 testes Python de entrada, registros, adaptador canônico, leitor e contratos; o teste integrado com listener por caminho no ambiente local foi pulado, pois exige o runner Linux que já o validou.

Antes/depois: inventário, janela, plano, diário, trava, contêineres, rollbacks, Datomic e HOLD preservados. Mesmo registro oficial com 49 planos e nenhum para `ec0c73e`. Sem acesso à fila, serviço novo, mudança de flags ou autorização de operador. A função de registro de produção não foi chamada. Para o aceite operacional ainda faltam provisionar o pacote homologado e validar a autorização própria da entrada; o replay fora da VM não substitui esse aceite.
