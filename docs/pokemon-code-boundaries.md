# Pokémon: fronteiras do código

| Camada | Onde fica | Responsabilidade |
| --- | --- | --- |
| Entrada WhatsApp (Node / ClojureScript) | `src/cljs/zapbot/pokemon/whatsapp/adapter.cljs` | Recebe comandos do router, prepara requisições, encaminha à JVM e entrega a resposta. Não importa o motor legado. |
| Cliente, apresentação e imagem (Node) | `src/js/adapters/http/pokemon-jvm-client.cjs`, `src/js/presentation/pokemon/{pokemon-jvm-present,pokemon-jvm-media}.cjs` | Contrato HTTP e apresentação no WhatsApp. Usam o resultado do jogo; não decidem nem persistem regras. |
| Regras do jogo (JVM) | `src/clj/pokemon/domain/` | Regras de captura, batalha, evolução, progressão, itens e eventos. |
| Casos de uso (JVM) | `src/clj/pokemon/application/` | Organizam as regras, portas de acesso ao estado e operações do jogo. |
| Persistência (JVM) | `src/clj/pokemon/infrastructure/datomic/` | Implementa as portas em Datomic. |
| Entrada HTTP e composição (JVM) | `src/clj/odisseu/bridge/` e a ponte HTTP do módulo | Conecta os casos de uso e o processo que atende o bot. |
| Jogo CLJS antigo | `src/cljs/zapbot/pokemon/legacy/` | Mantém a compatibilidade de reset/benchmark, catálogo e testes históricos. A migração standalone fica separada. Não é uma implementação alternativa do jogo A6. |
| Serviço Cassandra anterior | `src/legacy/pokemon-service/` | Aplicação independente com build próprio. Mantida para testes e recuperação; não mover ou remover junto com o jogo CLJS antigo. |

O caminho em produção é **router → adaptador WhatsApp → API JVM → casos de
uso, domínio e Datomic**. Regra nova entra na JVM; texto e imagens novos entram na
apresentação Node. A regressão `test/a6-live-boundary.test.cjs` verifica as
dependências locais transitivas da entrada do bot e impede que o motor legado
volte ao caminho ativo. O nome dos alvos de reset/migração/benchmark e as chaves
gravadas por eles não mudaram. Relatórios de janelas antigas podem usar os
caminhos anteriores.

Antes de excluir qualquer compatibilidade: documentar o substituto, remover os
consumidores remanescentes e rodar testes de recuperação isolados. Não usar o
reset ou a migração legados para alterar dados da JVM em produção.

A [organização de código-fonte](architecture/estrutura-repositorio.md) documenta a raiz `src` única, os paths legados mantidos **somente na imagem** JVM e as interfaces operacionais/legadas que ainda mantêm paths de compatibilidade.
