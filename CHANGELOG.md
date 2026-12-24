# Versões do Odisseu

## 0.24.1 — candidata, ainda não publicada

- Moderação: `!ban` reconhece os identificadores PN e LID da sessão do próprio Odisseu, inclusive quando o grupo utiliza LID; preserva a verificação de administrador e a confirmação da remoção.
- Pokémon: as missões dos eventos temáticos exibem o objetivo abaixo do nome, quando são diferentes, e mantêm progresso, recompensas e comandos de resgate.

## 0.24.0 — publicada

- Pokémon: ovos com progresso suficiente voltam a chocar automaticamente, inclusive após interrupções, sem duplicar a entrega.
- Poção e Poção Máxima funcionam no turno de batalha de ginásio NPC; `!pk cura` usa o item de cura de status apropriado, sem recuperar HP gratuitamente.
- A abertura dos desafios da Elite e do Campeão envia a imagem do Pokémon na primeira mensagem.
- A contagem de territórios de ginásio acompanha as posses reais, inclusive depois do reset semanal.
- Frambo Dourada recupera 100 de motivação no ginásio e multiplica por 2,5 a chance de captura em caçadas e raids, sem acumular com outra fruta. O uso está explicado na ajuda.
- Capturas pendentes de raids anteriores continuam disponíveis enquanto uma nova raid está aberta. Se houver mais de uma captura, selecione pelo código.
- Missões diárias e semanais rotativas por faixa de nível, com progresso preservado no período e até 24h para resgatar recompensas concluídas no período anterior.
- Natal em Kanto (23 a 29/12/2026) e Festival da Virada (30/12/2026 a 03/01/2027): banners, objetivos e recompensas temáticas nos grupos habilitados; resgate por até 24h após o fim, no fuso configurado.
- Moderação: `!ban` verifica o administrador do grupo e a conclusão da remoção antes de enviar uma mensagem de banimento.
- Música: `!musica Holy Diver | Dio` busca por título e artista; `!musica genero rock` recomenda por gênero.
- `!status` mostra a versão instalada e seu changelog, além das informações de saúde já disponíveis.
- Telemetria: melhora a identificação anonimizada e a deduplicação de usuários ativos; a contagem parcial indica o mínimo confirmado, sem inventar valores.

## 0.23.1 — candidata, ainda não publicada

- `!bloquear` atualiza a verificação de admin no próprio grupo, sem exigir lista manual no `.env`.
- `!pk liga` mostra os oito líderes e separa os territórios ocupados; Liga e Insígnias têm atalhos no rodapé.
- `!pk ranking` nomeia os ginásios e evita mensagens repetidas quando não há defesas.
- Na loja, cada produto à venda mostra seu comando de compra copiável logo abaixo do preço.
- A retomada da atualização aplica a migração da escolha entre Ash, Brock e Misty sem alterar os saves.

## 0.23.0 — publicada

- O `!ajuda` geral separa Grupo, Utilidades, Jogos e Administração.
- Admins podem escolher se o grupo recebe avisos do Odisseu com `!bloquear anúncio` e `!desbloquear anúncio`.
- A moderação verifica o cargo atual no WhatsApp antes de agir.
- `!pk liga` mostra a jornada de Kanto, com cartas de vitória da Elite e acesso ao desafio do Campeão.
- O perfil ganhou as opções Ash, Brock e Misty; insígnias, conquistas e títulos têm menus próprios.
- `!pk eventos` diferencia festival e surto. Os surtos têm rotação e dão espaço a espécies menos capturadas.
- Corrige abertura de raids, golpes repetidos e consultas de itens de evolução. A loja ficou mais enxuta.
- A temporada de territórios termina toda segunda à meia-noite no horário de São Paulo. A telemetria também usa esse fuso.

## 0.22.0 — publicada

- `!pk info`: mostra a versão instalada, o que dá para jogar e os comandos mais úteis.
- `!pk novidades [versão]`: consulta as mudanças recentes ou uma versão do histórico no WhatsApp.
- `!pk eventos`: mostra a arte do evento temático ativo ou um card do surto de caça atual.
- `!pk gym`: mostra a arte da Liga de Kanto, com cards também nos ginásios, no ranking, no histórico e no time.
- A vitória pelo título de Campeão de Kanto tem um card com troféu. O prazo semanal dos territórios aparece no `!pk gym` e no `!pk temporada`.
- Anúncios de atualização: registra confirmações tardias sem reenviar mensagens já enviadas.

## 0.21.1 — publicada

- Novos visuais para eventos e presentes.
- As aberturas dos eventos mostram os tipos Pokémon favorecidos.

## 0.21.0 — publicada

- Quando um sprite falta, aparece a silhueta da espécie ou da forma no lugar do ícone genérico.

## Deploys com comprovante, sem tag própria

Marcos de produção de dezembro de 2026, do mais recente ao mais antigo. A lista
registra as janelas com conclusão confirmada e as revisões verificadas em produção;
não é um inventário de todas as tentativas. O número no pacote não identifica
sozinho o que foi publicado.

| Revisão | O que mudou |
| --- | --- |
| [`f7e538c`](https://github.com/caioclavico/zapbot/commit/f7e538c701a8db023789ebc6def1c70955e439bd) | A abertura dos eventos nomeia os tipos favorecidos; o anunciador respeita os grupos aprovados. Primeiro deploy pelo painel, ainda no pacote `0.21.1`. |
| [`c0995b9`](https://github.com/caioclavico/zapbot/commit/c0995b9c7bec7a46743a3ec7a4763a8818b961de) | Pacote `0.21.1` de eventos e presentes. |
| [`fda51b6`](https://github.com/caioclavico/zapbot/commit/fda51b61782a04525d4334e73eab5339995a5f3d) | Silhuetas locais da espécie e da forma no lugar do ícone genérico; pacote declara `0.21.0`. |
| [`501298d`](https://github.com/caioclavico/zapbot/commit/501298d2e0148e9dce3e768d6c40e516c929998e) | Atualização visual Pokémon, da retrospectiva e da formatação dos comandos. |
| [`deb2e1d`](https://github.com/caioclavico/zapbot/commit/deb2e1d32b847462db6062fd8a7d1dc6b0a13372) | Mensagens de ginásio, busca de itens e ajuda revisadas. |
| [`58a2e98`](https://github.com/caioclavico/zapbot/commit/58a2e985751764d971a5fadf8ec2ed365ad08f9d) | Outro Eu por faixa de horário e dois históricos verificados. |
| [`a98be60`](https://github.com/caioclavico/zapbot/commit/a98be60af6cdb80e96cadc5366a453384f6b41df) | Liberação da Retrospectiva por grupo. |
| [`05d6baa`](https://github.com/caioclavico/zapbot/commit/05d6baa2ca6246cd19c6934f7b6af7ddcb6d97c6) | Piloto dos ajustes da retrospectiva no Boot Jogos. |
| [`bb08791`](https://github.com/caioclavico/zapbot/commit/bb08791630cb09154f7d5875f7c8b504438584a9) | Ajuste no reconhecimento de variações únicas de nome. |
| [`acea07e`](https://github.com/caioclavico/zapbot/commit/acea07e9d16c3f4e0fa3e92d73a3e6904d274eff) | Confirmação do vínculo de autoria no histórico de 2026. |
| [`47ee7b0`](https://github.com/caioclavico/zapbot/commit/47ee7b0f1f0ffab5d09ceca2caac0330e113cd82) | Complemento de mídias do histórico importado. |
| [`c457f9b`](https://github.com/caioclavico/zapbot/commit/c457f9b592ea02c17c4fd03e7e99e6b291cefd3a) | Retrospectiva com enquetes, mídias e conquistas Pokémon, com aviso sobre a cobertura do histórico. |
| [`d2fb02c`](https://github.com/caioclavico/zapbot/commit/d2fb02c2909056410ef450eb4b93a58920d8c67e) | Soma do histórico importado e da contagem automática, sem duplicar períodos. |
| [`bde25e3`](https://github.com/caioclavico/zapbot/commit/bde25e37c185ba9f5b085b8870ac8d91a4f53dcc) | Contagem automática individual sem armazenar o texto para a retrospectiva. |
| [`8cc786a`](https://github.com/caioclavico/zapbot/commit/8cc786a1464ca8128f2733db1fc4c6c1b0ad7192) | Primeira janela da Retrospectiva no Boot Jogos. |
| [`3e7479f`](https://github.com/caioclavico/zapbot/commit/3e7479ff12735e239f13baf28b64a72d9e85ae04) | Sprites disponíveis na abertura de batalhas sem depender da rede. |
| [`cb6ec02`](https://github.com/caioclavico/zapbot/commit/cb6ec02143855ffe0e7f64e5a8465b6077befa13) | Ajustes de ginásio, incluindo reaproveitamento do time salvo na defesa. |
| [`0f49fa4`](https://github.com/caioclavico/zapbot/commit/0f49fa44c71f04c9140ec87e131c49bdbd22518f) | Processamento mais leve nos turnos de caça e raid. |
| [`773c8b4`](https://github.com/caioclavico/zapbot/commit/773c8b4aa74e0f1401c3a16f63ab0f5bf849c326) | Piloto de raid com seleção explícita. |
| [`2c4c26c`](https://github.com/caioclavico/zapbot/commit/2c4c26cd59058ebf2b8fba49c6fac238f93842c0) | Contagens e avisos do Pokemômetro. |
| [`8266407`](https://github.com/caioclavico/zapbot/commit/826640704db661b7d50df0b823d4fe14d839f6af) | Aviso de confirmação sem resumo antecipado. |

## Versões com tag no Git

Tags existentes no repositório, verificadas em 8 de dezembro de 2026. A existência
da tag confirma a referência no Git, não implica um deploy na VM atual. Os destaques
abaixo resumem o marco identificado no commit de cada tag.

| Tag | Destaque |
| --- | --- |
| [`v0.18.0`](https://github.com/caioclavico/zapbot/commit/29be1ba3a2fef389f4ea0a3090f7610d3bd4449c) | Raids nos ginásios e escalação automática. |
| [`v0.17.1`](https://github.com/caioclavico/zapbot/commit/a247c5609b9b566475e007a73c03075ab0c0409b) | Migração da coleção e confirmação mais curta. |
| [`v0.17.0`](https://github.com/caioclavico/zapbot/commit/d25b9944c4019266e1a9acebc10ae714b2c64d4d) | Coleção única e cartões de XP do Professor. |
| [`v0.16.1`](https://github.com/caioclavico/zapbot/commit/c1d12ba8784acf9c3facee792c00aadd117ec968) | PC paginado e expansões de 50 vagas. |
| [`v0.15.5`](https://github.com/caioclavico/zapbot/commit/eef5dc437ca738a2c47115c16b13a36e47a546b6) | Versão registrada; o commit da tag só identifica a preparação da versão. |
| [`v0.15.4`](https://github.com/caioclavico/zapbot/commit/154d58a50db3c0afcbc2cb999d9217b29dbff649) | Proteções para as rodadas de ginásio. |
| [`v0.15.3`](https://github.com/caioclavico/zapbot/commit/dd0fc43638bc62777cfc6c530e2759d3a3112b1c) | Correções de batalha e ampliação de recursos Pokémon. |
| [`v0.15.2`](https://github.com/caioclavico/zapbot/commit/073fefd11ee5dbdac715c6a39fa06dc662c23131) | Correção do XP de ginásio e ampliação de poções. |
| [`v0.15.1`](https://github.com/caioclavico/zapbot/commit/b5d57cfcb5f4d99f438bffcc0577e2de8126f921) | Ajustes no XP das batalhas de ginásio. |
| [`v0.15.0`](https://github.com/caioclavico/zapbot/commit/66d5e695f7174b060d3f78f3c015c46bb4f2e6be) | Expansão da exploração e dos visuais Pokémon. |
| [`v0.14.16`](https://github.com/caioclavico/zapbot/commit/f576ce9e99361993b8207449fd69e242bd404acd) | Motivação exibida nos defensores. |
| [`v0.14.15`](https://github.com/caioclavico/zapbot/commit/62d5bb4c4235e32e963fb027bc264ed94a8f4f11) | Introdução da motivação nos ginásios. |
| [`v0.14.14`](https://github.com/caioclavico/zapbot/commit/40e338dd207e6ff394487e6f8e882de49e221c5a) | Separação das imagens do atendimento da Enfermeira Joy. |
| [`v0.14.13`](https://github.com/caioclavico/zapbot/commit/c7c8f54bbd30bc1824a31d5519ea7d3d163d2439) | Persistência das batalhas e melhorias visuais. |
| [`v0.14.12`](https://github.com/caioclavico/zapbot/commit/4674a9f89ea325480c3796d5ff475c76ffe24a2a) | Correção geral no envio de imagens. |
| [`v0.14.11`](https://github.com/caioclavico/zapbot/commit/a03c37a07188d88b881681f9cb9aeab88fa0ad5d) | Correção na inicialização e nas respostas do bot. |
| [`v0.14.10`](https://github.com/caioclavico/zapbot/commit/c3b3d90d6187015a05dc202bf0a6f80a681449a7) | Correção no envio de imagens do jogo. |
| [`v0.14.8`](https://github.com/caioclavico/zapbot/commit/637147952a975d3b2115833249ccf33a7dedbc63) | Melhorias visuais e no XP dos ginásios. |
| [`v0.14.2`](https://github.com/caioclavico/zapbot/commit/98fb8f07d3ada497ce517cef0ef3fdd34c264218) | Ampliação dos visuais Pokémon. |
| [`v0.14.1`](https://github.com/caioclavico/zapbot/commit/e3450559e6b65fec1db2f1d3929bc8f8f113c5d5) | Correções nos efeitos visuais de batalha. |
| [`v0.14.0`](https://github.com/caioclavico/zapbot/commit/704b78b6b9e325e8cb94bfab321fd1ed8e9acebe) | Novos recursos visuais Pokémon. |
| [`v0.13.2`](https://github.com/caioclavico/zapbot/commit/967c4e410c410c04cfa3abe6c9785e08cd6e3f97) | Arenas visuais e atalhos. |
| [`v0.13.0`](https://github.com/caioclavico/zapbot/commit/49c5ad5fd16ed3e675ed4040d16bfaf07d443f4c) | Evoluções especiais. |
| [`v0.12.1`](https://github.com/caioclavico/zapbot/commit/c217807d6f91ba6912ccd324354b62c5efd54133) | Ajustes em raids, presentes e missões. |
| [`v0.12.0`](https://github.com/caioclavico/zapbot/commit/3629423b80988f40f3a2c4649f8175fa0db1b907) | PE, Pokémon shiny e líderes de ginásio. |
| [`v0.11.0`](https://github.com/caioclavico/zapbot/commit/be8fb4271e3485ed254d00943297fc14d28c1c32) | Guias Pokémon e ordenação do time. |
| [`v0.9.2`](https://github.com/caioclavico/zapbot/commit/a76cb4e9ea88a7b35fa2f8aeb4fe54ebf23a71ea) | Pareamento de liga e novas tentativas de captura. |
| [`v0.8.2`](https://github.com/caioclavico/zapbot/commit/46617e35b54c32b766b117c070e684869af56fc9) | Filtros de raridade e ficha do Pokémon ativo. |
| [`v0.4.0`](https://github.com/caioclavico/zapbot/commit/36292d55c406d90b6b5e84d3f94b2acb562cec71) | Nível de treinador separado do ranking, ajustes na progressão e limite de dificuldade na caça. |
| [`v0.3.2`](https://github.com/caioclavico/zapbot/commit/de6e43a8de4229de15a7402f060a84b489b2cfae) | Limite de força dos Pokémon de caça e nível exibido no time e na caça. |
| [`v0.3.1`](https://github.com/caioclavico/zapbot/commit/7e63189725c25268e6add5221df328f265a789c4) | Barra de HP em uma linha própria no time. |
| [`v0.3.0`](https://github.com/caioclavico/zapbot/commit/662f57c96761b9e3e41aa25566139356425e62b1) | Doação, progressão de nível e evolução de Pokémon. |
| [`v0.2.1`](https://github.com/caioclavico/zapbot/commit/dea6a7187c97b1a593fe35a29b2d89b18e58c0c6) | Migração de itens antigos do inventário da loja. |
| [`v0.2.0`](https://github.com/caioclavico/zapbot/commit/e31f2ed89277ea9180892e3b1010e69b755cdca4) | Captura e treinamento persistentes, com inicial, caça e coleção. |
| [`v0.1.0`](https://github.com/caioclavico/zapbot/commit/9b05c28ddf481831cfc0c9bb374d3c0402e05f1c) | Registro da convenção de tags do projeto. |

## Como publicar uma versão

- Use o SemVer já adotado pelo projeto. Use patch para correções e minor para
  novos recursos compatíveis. Revise mudanças incompatíveis separadamente.
- Atualize `package.json` e os campos de versão raiz do `package-lock.json`
  juntos e descreva as mudanças numa seção de versão deste arquivo. O WhatsApp lê
  os destaques diretamente daqui e a versão do pacote presente na imagem em
  execução, não da última tag do Git. O teste de versão bloqueia divergências.
- Depois da janela oficial e da validação em produção, crie uma tag anotada
  `vX.Y.Z` no SHA exato validado. Publique explicitamente a tag, nunca mova
  uma tag já publicada e não use a tag para autorizar um deploy.
- Confira que `!pk info` mostra a versão que acabou de ser etiquetada.
