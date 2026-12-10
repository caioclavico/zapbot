# Catálogo Pokémon local e cache de referências

`scripts/lib/pokemon-catalog-v1.json` é um snapshot versionado da
[PokéAPI](https://github.com/PokeAPI/pokeapi/tree/5787c890a4d0650e4c624bf1d17e5e7286b4500c/data/v2/csv).
Ele é distribuído dentro da imagem Node, sem serviço ou volume adicional.
A coleta usa apenas CSVs públicos, sem dados de jogadores.

- A caça e os surtos consultam índices em memória por ID ou slug. O snapshot de
  geração 9 cobre todo o intervalo de sorteio (1–1025) e formas complementares.
  Os limites, elegibilidade, validação de fence, raridade e gravação continuam na JVM.
- Evoluções e escalações de NPCs reutilizam o catálogo quando a espécie/forma
  está presente. Referências além do catálogo usam PokéAPI com cache limitado,
  prazo máximo do fetch e uma consulta por chave em voo.
- A Pokédex pública de espécie mantém sua consulta enriquecida de descrições
  e cadeias, mas usa cache limitado dos dados públicos e agrupa consultas
  simultâneas da mesma espécie. Traduções rodam em paralelo com prazo.
- Não cacheia inventário, XP, saldo, encontro, turno, captura, save, nem
  cooldown. Imagens mantêm seu cache e fallback de silhuetas existentes.
- Falhas HTTP não viram entradas no cache de dados; catálogo local é
  independente de rede. Caso uma lista de surto não tenha espécie conhecida,
  não troca por uma espécie de outro surto.

Para atualizar em uma janela de desenvolvimento, prepare os CSVs do
repositório oficial de um SHA exato e execute, a partir da raiz:

```sh
python3 scripts/build-pokemon-catalog.py /diretorio/dos/csvs SHA_COMPLETO
npm run test:pokemon-catalog
```

O runtime não muda o catálogo nem tenta baixá-lo. Confira diferenças de
stats, golpes e presença das espécies antes de publicar um novo snapshot.
