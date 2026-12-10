# Catálogo e imagens Pokémon locais
O Datomic continua sendo a fonte de verdade dos saves e do estado de jogo. As referências Pokémon são versionadas e reconstruíveis. O pacote de imagens vem do SHA da PokéAPI gravado no índice das silhuetas; o Docker o constrói antes do deploy e grava em uma camada separada e imutável. Não há serviço Redis ou download de imagens em tempo de partida. A mesma camada pode ser compartilhada entre versões quando seu conteúdo não muda.

## Imagens
- Durante as batalhas, procura a sprite frontal e, se não houver, a arte da mesma variante. Na Pokédex e nos retratos, prioriza a arte oficial.
- Se a imagem estiver ausente, inclusive shiny, usa a silhueta da espécie ou forma correta. Se nem a identidade for verificável, não inventa outro Pokémon.
- O índice registra a cobertura por forma e as lacunas de shiny. A imagem de execução é recusada se alguma forma coberta pelo catálogo de silhuetas não tiver imagem colorida normal. Arquivos vivem na camada de leitura da imagem Docker; não acumulam em volumes. O cache das cores é limitado a 8 MiB na memória; o tamanho total das cores é limitado a 120 MiB no build.
- Em desenvolvimento sem pacote é possível continuar testando o fluxo anterior. Na imagem Docker oficial, `ODISSEU_LOCAL_POKEMON_ART_DIR` já aponta para o pacote validado.

## Mensuração
Para medir renderização isolada, use `ODISSEU_LOCAL_POKEMON_ART_DIR=/caminho/do/pacote node scripts/benchmark-pokemon-local-art.cjs`. São renderizadores de verdade para caça, ginásio e raid, com rede desabilitada, 3 aquecimentos e 20 amostras por comando. Não confundir esse resultado com latência do comando no WhatsApp.

Na homologação e depois do deploy, comparar em um grupo de teste p50/p95 do total do comando, das etapas JVM/seleção, das etapas de mídia (`pokemon_jvm_media_hunt`, `pokemon_jvm_media_gym`, `pokemon_jvm_media_raid_start`, `pokemon_jvm_media_raid_atk`) e do envio. Registrar a versão, modo imagem/texto, amostra fria/quente e número de eventos. Não registrar texto, telefone nem nome.
