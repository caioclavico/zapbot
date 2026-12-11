# Consumidor de vínculo: registro oficial de backup somente em leitura

Ensaio do PR #217, sem acesso à VM ou ao D1 publicados. Nenhum serviço foi instalado ou iniciado, nenhuma chave foi carregada, nenhum pedido real foi lido ou alterado e não houve assinatura, payload operacional, troca, backup ou deploy.

| Papel | Identidade esperada |
| --- | --- |
| Node de preparação ativo | `66463cfc…`, `sha256:18f55620…` |
| Hotfix retido que será o rollback Node da candidata | `13dc135…`, `sha256:2a840595…`; parado e sem Auto-remove |
| JVM do hotfix | `13dc135…`, `sha256:80c8c415…`; ativa e preservada |

O adaptador concilia a cadeia Node-only pelo reconciliador existente, com o verificador inscrito, e lê o plano oficial pelo leitor de preflight A6, sem chamar o provisionador. O **Node do plano selado**, identificado também no hotfix retido, vira o **rollback Node do plano da candidata**; o Node de preparação em execução não vira rollback. Os rollbacks mais antigos continuam protegidos separadamente. Confere os pins das imagens da candidata, o hash canônico e a capacidade declarada no preflight, o selo e a estabilidade das leituras. O adaptador entrega à preparação somente o plano exato já registrado para o ticket. Nas retomadas de stage, confere novamente o plano e a prova do hash; o host continua responsável pela evidência selada dos scripts, pela trava e pela prova exata de uma troca já aplicada. O adaptador não oferece fallback para provisionar, substituir ou gravar registros.

## Resultados

- **38 testes Python**: 5 novos do registro/consumidor e 33 regressões do host canônico, leitor pós-troca, contratos e transição. O laboratório usou o parser real de `POST_V3_UPGRADE` com arquivos efêmeros e validação dos hashes de código. Propriedade root, capacidade, inventário e verificação de assinatura foram modelados, sem assinar. Inversão, registro ausente/divergente, imagem errada, marcador de assinatura incorreto, identidade indevida e mudança no hash selado foram recusados antes de avançar. Os bytes e inodes dos registros de ensaio não mudaram.
- **9 testes no v59 isolado**: o plano produzido pelo consumidor foi entregue ao coordenador real com SQLite local e verificação de assinatura modelada; a repetição de stage e activate após perda de resposta manteve uma única mudança de geração e zero autorizações de deploy. Uma identidade divergente ou preparação no lugar do hotfix não avançou o ponteiro. Nenhuma autorização operacional assinada foi gerada.
- A repetição **com socket Unix real** não pôde escutar neste ambiente (`EPERM`); não foi contabilizada. Os testes do adaptador canônico em Python passaram.

Reprodução Python: `python3 -B scripts/test-a6-link-backup-registry.py`. O ensaio separado com o Worker usa o mesmo teste Python em modo `--stage-fixture`, apenas para obter o plano fictício.

## Limite antes de ligar qualquer serviço

A integração foi homologada em laboratório, não enrolada na VM. A leitura do registro não instala o plano candidato por efeito colateral. Se ele não estiver registrado e verificado pelo caminho oficial, o consumidor deve recusar; o provisionador legado ainda exige que o par rollback esteja ativo e saudável e não foi afrouxado para aceitar o hotfix retido. A integração live do host (incluindo o registro oficial da candidata, a trava, a prova selada e a credencial inscrita) continua em etapa separada, com autorização própria. Não reivindicar pedido em produção para testar.
