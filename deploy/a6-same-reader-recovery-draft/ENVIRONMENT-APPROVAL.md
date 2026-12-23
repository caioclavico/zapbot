# Aprovação separada por ambiente e catálogo fechado

O registrador exige uma classificação assinada de exatamente 72 nomes, igual ao inventário revisado daquela geração: membro fora da classificação, falta, valor de classe desconhecido ou registro sem receita provoca recusa antes de qualquer unidade ser persistida. O ambiente de teste gera um texto sintético explicitamente sem envio e um leitor com referência de teste, vinculados ao documento do painel de teste assinado, à inscrição, ao diário e ao digest do texto. O leitor não exporta a API operacional de produção nem pode autorizar envio. A aprovação é lida novamente antes de confirmar a preparação da geração.

Em produção, o predicado novo é apenas de leitura: exige documento de aprovação assinado pela autoridade de produção, mesma referência já instalada e todos os bytes exatamente iguais aos da geração anterior, recusando aprovação ou registro de teste. Não foi instalado na cadeia de produção, e nem o código nem os registros da produção foram modificados.

O catálogo de classificação e o conjunto de receitas suportadas são verificações diferentes. Os três registros já separados e os dois de aprovação têm receitas no candidato. O instalador recusa qualquer classificação que declare outro registro sem receita confiável; não resolve a incompatibilidade copiando conteúdo de produção ou reclassificando dados como código. A conferência de nomes e hashes é distinta do julgamento semântico e da homologação no systemd. Estes testes de código não criam painel, unidade ou operação em VM.

## Classificação integral medida

`guard-disposition.json` lista os 72 nomes, 37 como código e 35 como registro do ambiente. A medição conferiu todos os 72 hashes com o catálogo ativo, sem publicar nenhum hash individual ou conteúdo da produção. Código inclui implementação e receitas estáticas que consomem dados protegidos sem transportar seus próprios valores de produção; o launcher guardado é distinto do launcher de topo e fica inerte no teste. Registros incluem dados e provas, configuração concreta (inclusive unit e sudo), procedência de artefatos/papéis vinculados e módulos mistos com valores de aprovação, geração, alvo ou papéis já inscritos. Essa separação não autoriza alterar os originais.

O registrador agora exige correspondência completa com a disposição revisada e assinada. Há receitas para cinco dos 35 registros; os outros 30 ainda não são gerados pelo caminho oficial de teste. O pacote portanto recusa a instalação antes de gravar unidades, e nenhum conteúdo operacional foi exportado. As guardas que o destino aceitar como código devem continuar idênticas byte a byte. O aceite de backup de teste medido anteriormente continua preservado e não constitui prova de systemd.

## Kit portátil: verificação física, sem instalação

As 37 guardas de código foram reunidas privadamente e comparadas byte a byte com o catálogo ativo; três fontes foram triadas separadamente antes da transferência, sem carregar registros do ambiente. Os três executores e os dois launchers (um nas guardas, outro no topo da instalação) mantiveram seus bytes e permissões. A releitura do arquivo portátil verificou o manifesto e a lista exata de **41 membros**: 37 guardas de código (inclui o launcher guardado), 3 executores e o launcher de topo. Não contém os 35 registros de ambiente. Nem o arquivo, nem inventário privado, hashes individuais ou valores de produção foram enviados ao PR ou à VM.

O bloqueio não é mais a reunião do código portátil. O instalador continua recusando antes de gravar unidades porque só cinco dos 35 registros de ambiente têm receita autenticada de geração para teste. Faltam 30. Não houve instalação, reversão ou committed-kept em systemd.
