# Preparação da autorização do registro A6 (sem emissão)

Este documento descreve o contrato e o ensaio. **Não é uma autorização e não contém material para assinar.** Nenhum pedido da fila foi lido ou modificado.

| Elemento | O que deve ser conferido em uma etapa operacional separada |
| --- | --- |
| Candidata | `ec0c73e`, versão `0.23.0`, e o hash exato do manifesto da PR #216. Não aceitar a revisão anterior. |
| Identidade e escopo | Domínio `odisseu-a6-retained-registration-only-v1`, com verificação pela chave pública inscrita do operador. Uma assinatura de instalação, observação ou vínculo não autoriza o registro. |
| Origem e destino | O selo do plano atual e os registros assinados atual e predecessor são vinculados à autorização. O Node `18f55620…` é o Node ativo de preparação; o hotfix `2a840595…` é o rollback retido, não o Node ativo. O hash do plano novo vincula a candidata exata, as imagens e o rollback. |
| Pedido e prazo | O identificador deve ser legítimo e corresponder à operação que o consumidor espera; não inventar, reaproveitar um pedido vencido nem consultar a fila nesta etapa. A entrada exige emissão não futura, expiração estrita e validade de no máximo 120 s, limitada também pela prova de saúde. |
| Saúde e registro | Vincular o digest de uma prova Sigstore fresca. No uso operacional, confirmar a origem e duas leituras autenticadas do socket, sem publicar IDs. O destino é um registro novo, imutável; uma retomada válida relê o mesmo registro em vez de reescrever. |

Os testes exercitam a forma canônica (campos exatos, sem duplicados ou bytes extra), a vinculação do manifesto, prova e cadeia, a separação de domínios e os limites de tempo. O cenário completo também recusa inversão dos papéis, divergência de registro, imagem, assinatura ou identidade e confirma retomada após perda de resposta sem gerar outro vínculo. A sincronização de inicialização do par Unix mudou **somente no fixture**; o timeout e os controles de produção não mudaram.

**Resultado:** 59 testes aprovados: [20 no runner Linux](https://github.com/caioclavico/zapbot/actions/runs/48733411004/job/149807917270), com socket Unix por caminho e prova considerada fresca no relógio do ensaio; 30 regressões do adaptador canônico, leitor pós-troca e contratos; 9 testes do v59 em SQLite local. O preparo Linux manteve o hash de laboratório já aceito no replay v59. O marcador de verificação do laboratório não é uma assinatura. Não foi usada prova viva, vencida ou simulada para autorizar produção.

**Ponto de parada:** não foi emitido arquivo operacional, não se abriu janela, não houve assinatura, não se acessou a VM, o painel publicado ou a fila, e nada foi registrado em produção. Para sair deste ponto, uma etapa autorizada separadamente deve confirmar a origem do identificador, renovar e validar a prova de saúde e organizar emissão e assinatura pelo operador. A assinatura e a chave privada não entram no PR; o serviço permanece desligado.
