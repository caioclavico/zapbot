# Medir entrega de ataque de raid: imagem vs. texto

Fora dos grupos autorizados, o modo de teste está desligado. Em um ambiente separado ou janela autorizada, configure no Node POKEMON_RAID_TEXT_EXPERIMENT_GROUPS com os IDs exatos dos grupos piloto, separados por vírgula. Não publique esses IDs no Git ou nos relatórios. Na janela oficial A6, use A6_RAID_TEXT_PILOT_GROUP com somente um ID exato. Uma janela sem essa opção não reaproveita o piloto anterior.

- Controle: **!pk raid atacar 1** envia a imagem normal com a legenda.
- Variante: **!pk raid atacar 1 --texto** executa o mesmo golpe, envia o mesmo resultado em texto e não renderiza nem envia a imagem de combate ou de ovo.
- Sem grupo autorizado, a variante é recusada sem executar o golpe. O experimento não altera turnos, recompensas, idempotência ou saves.

Em uma raid de teste, alterne controle e variante em turnos comparáveis, no mesmo grupo e aparelho. Meça do envio do comando até a primeira resposta visível e registre a quantidade de casos, mediana, p95 e o tamanho das imagens. Não inclua golpes finais, anexos diferentes ou fallbacks silenciosos na mesma comparação de golpes normais.

Com métricas de desempenho já ativas, use os marcadores pokemon_jvm_raid_ab_texto, pokemon_jvm_raid_ab_imagem e pokemon_jvm_raid_ab_fallback nos registros agregados. Não trate pokemon_envio_whatsapp como comprovante de visualização no celular.
