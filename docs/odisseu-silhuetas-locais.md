# Silhuetas locais de batalha

O Node continua priorizando a arte colorida. Quando ela falha ou não está no cache
durante um ataque, tenta o contorno escuro da espécie/forma correta no disco. Essa
consulta não usa rede nem escreve no Datomic; o cache colorido pode se recuperar
em segundo plano como antes. Uma forma não identificada **não** recebe a silhueta
de sua forma padrão. Se o pacote estiver ausente/danificado ou a identidade não
for resolvível, volta ao placeholder genérico e não impede o jogo.

## Geração (fora da VM)

Use as árvores de [PokéAPI/sprites](https://github.com/PokeAPI/sprites) e as tabelas
`pokemon.csv` / `pokemon_species.csv` de PokéAPI em revisões completas fixadas.
Somente a arte frontal PNG e quatro ícones oficiais de Scarlet/Violet são
necessários. As artes continuam sujeitas aos direitos dos seus titulares; este
repositório não inclui nem redistribui o pacote gerado.

```sh
node scripts/build-pokemon-silhouettes.cjs \
  /caminho/sprites /caminho/pokemon.csv /caminho/pokemon_species.csv \
  /caminho/novo/pokemon-silhouettes ART_SHA CSV_SHA
```

O gerador verifica a cobertura das 1.025 espécies e de cada linha de
`pokemon.csv`, exige um contorno visível e transparente, calcula SHA-256 de cada
PNG e recusa emitir um pacote se houver lacunas. As variantes da tabela são
identificadas por nomes canônicos ou IDs. Não há promessa para apelidos,
formas futuras ou variantes visuais sem identidade no catálogo. Shiny usa o
mesmo contorno da forma, pois a cor não altera a silhueta.

Instale o pacote completo separadamente da imagem do Node, no volume privado
persistente, em `/app/data/pokemon-silhouettes` (ou indique
`ODISSEU_SILHOUETTE_DIR`). Antes de ativar, rode
`node scripts/verify-pokemon-silhouettes.cjs /caminho/pokemon-silhouettes`
para validar cobertura, resolução por forma e todos os hashes. Não instale/atualize arquivos por cima de um diretório em uso: use outro
diretório e faça a troca em uma janela supervisionada. As leituras verificam o
hash de cada máscara e mantêm no máximo 32 PNGs em memória. Nenhuma consulta
contém dados de jogador.
