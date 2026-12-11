# Entrada oficial A6 para a topologia com hotfix retido

Código em `58ad8e1a92bb85ac11b345f19867ec4f9f971ead`. A entrada explícita `a6_link_enrolled_registration.register_enrolled` só registra o plano; não tem CLI, unidade, rota de painel, leitura de fila, assinador, publicador, troca ou deploy. Não foi instalada na VM. O provisionamento legado, sua inspeção de Node ativo e a CLI ficaram inalterados.

A implementação usa as verificações do host, sem selecionar adaptadores ou diretórios por argumentos da operação: UID root, registro oficial protegido, trava A6 existente, HOLD e integridade da origem via cadeia Node-only, detentores do Datomic, verificador público inscrito do operador, imagens por ID imutável, audit-code e orçamento de capacidade. Confere `18f55620…` como Node de preparação ativo e `2a840595…` como hotfix parado e retido, mantendo a JVM `13dc135`. O Node ativo não é gravado como rollback. É necessária autorização separada, vinculada ao registro exato, à cadeia, à candidata, à prova e à validade; autorização de outro domínio não serve.

O leitor faz duas consultas autenticadas ao socket inscrito, com a chave e o socket conferidos e com Sigstore dedicado explícito. Os IDs ficam só na memória do leitor. Antes da gravação, a origem, as imagens, a vigência e a trava são verificadas novamente. O plano novo é publicado de forma imutável e relido no formato canônico. A retomada após perder a resposta não reescreve o arquivo; um registro divergente falha de forma fechada.

## Ensaios

- [Runner Linux isolado](https://github.com/caioclavico/zapbot/actions/runs/48729349028/job/149794587075): 17 testes, incluindo o socket Unix por caminho na própria entrada, recusa da inversão e de divergências de registro, imagem, assinatura e identidade, e a retomada após perda simulada da resposta. A entrada nova e o ensaio anterior produziram exatamente os mesmos bytes de preparo de laboratório (SHA-256 `010f40105ccefb72680b9991aa35cde942a21872e06e1c05ebf477c8ebd7b102`).
- Mais 30 regressões de registro, adaptador canônico, leitor pós-troca e verificação de autorização, e 9 testes do Worker v59 privado em SQLite local. O replay v59 usou o preparo produzido pela entrada nova e deixou um único vínculo simulado, sem autorização de deploy.
- Socket, parsing, vinculação de dados, reconciliação, hash da auditoria e gravação/releitura foram exercitados no ensaio. As observações do ambiente, a autorização e a atestação Sigstore foram simuladas nas fronteiras. Nenhuma assinatura nova foi gerada, não foi usada prova expirada como aceite real e não se verificou material real de autorização/saúde nessa entrada na VM.

Nenhum acesso à VM, à fila ou ao painel publicado. A candidata não foi registrada em produção; não houve janela, troca, flags, serviço novo ou deploy. Antes de habilitar o consumidor, ainda faltam uma homologação operacional separada com os controles inscritos e o registro oficial da candidata.
