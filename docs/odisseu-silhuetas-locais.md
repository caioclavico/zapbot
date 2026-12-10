# Silhuetas locais de batalha

1. Usa a arte colorida quando ela estiver disponível.
2. Quando o cache estiver frio ou a imagem estiver inválida, desenha a máscara
   preta transparente da mesma espécie/forma. Não espera baixar uma imagem em
   turnos de ataque ou item.
3. Se a identidade não for verificável ou a máscara estiver danificada, deixa
   a área da arte vazia. Nunca usa a bola azul ou o desenho de outro Pokémon.

O pacote em assets/pokemon-silhouettes tem 1.025 espécies e 1.351 entradas de
espécie/forma da revisão fixada. São só máscaras, sem incluir os sprites
coloridos. Shiny usa a mesma silhueta da sua forma. Formas futuras fora do
catálogo não são adivinhadas. A versão do conjunto PokéAPI/sprites e dos CSVs
está no index.json. As artes subjacentes pertencem a seus titulares.

O Docker copia o pacote para a própria imagem e falha o build se o verificador
encontrar ausência, erro de identidade ou divergência de hash. Portanto não
depende de um cache alimentado nem do volume de dados da VM. O cache de PNGs
em memória mantém até 32 entradas. Para regenerar fora da VM, use
scripts/build-pokemon-silhouettes.cjs com os dois SHAs fixados no índice e
valide com scripts/verify-pokemon-silhouettes.cjs.
