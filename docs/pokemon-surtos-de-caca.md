# Surtos de caça A6

O surto é independente dos eventos temáticos. A cada 6 h, uma das seis
temáticas entra na rotação: Festival das Águas, Faíscas no Campo, Trilha
em Chamas, Floresta em Festa, Ecos da Caverna e Ventos da Rota.

- Até quatro espécies elegíveis por vez, com duas listas disjuntas por tema
  para evitar repetição nas ocorrências consecutivas do mesmo tema.
- A seleção prioriza menos capturas selvagens confirmadas nos 30 dias
  anteriores ao começo da janela, comparando espécies da mesma faixa.
  Empates têm rotação determinística. O ranking agrega todas as capturas
  válidas do Odisseu sem expor registros individuais.
- Comuns e incomuns dominam. Em no máximo duas de cada oito ocorrências
  de um tema, pode entrar um Pokémon da faixa Raro, se elegível.
  Épicos, lendários, míticos e Paradox não são oferecidos.
- Em caso de leitura indisponível, o elenco continua variando sem ranking.
  Não há consulta por jogador nem escrita no banco. A consulta da janela
  tem cache local, tempo e tamanho limitados.
- O surto continua em 25% dos sorteios de caça. Nenhuma mudança na chance
  de capturar depois do encontro, nem na programação de eventos temáticos.
- O WhatsApp exibe os destaques do mesmo plano da caça; não usa a prévia
  estática do Festival das Águas com um elenco fixo.

Validação: `clojure -M:test-a41-explore`, smoke `a6-lote-b-mechanics`
(simulação de distribuição), e `node --test test/pokemon-jvm-a41.test.cjs test/pokemon-jvm-present.test.cjs`.

No `!pk eventos`, o evento temático e o surto aparecem em blocos equivalentes,
cada um com seu emoji. A contagem regressiva diz **próximo surto**, não
**troca de evento**. O card e o texto leem a mesma seleção do plano da caça.
