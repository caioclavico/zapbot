# Escopo do anúncio de uma versão

A bridge JVM só aceita registrar um anúncio em lote quando recebe uma
configuração operacional explícita da implantação da JVM. Esse escopo
fica na configuração privada, nunca no repositório nem no corpo de
uma chamada HTTP. A janela oficial só aceita `A6_RELEASE_BATCH_SCOPE`
quando o anúncio após recibo estiver ativo e a prévia root-owned
corresponder à versão e ao conteúdo. O materializador entrega o escopo
somente à JVM e não herda escopos de janelas anteriores. Formato: `RELEASE_ANNOUNCEMENT_BATCH_SCOPE` é
`versão|hash-do-conteúdo|id-do-grupo,id-do-grupo`.

O conjunto deve vir da lista de grupos ativos congelada para o anúncio
aprovado, depois da verificação do recibo, da versão e do conteúdo.
Não copie IDs de mensagens ou listas estáticas do bot. Antes de retomar
uma remessa parcial, exclua os destinos com entrega confirmada ou
resultado incerto. Preserve os registros existentes e a mesma chave de
idempotência. O Node ainda verifica que cada destino continua ativo
antes de encaminhá-lo. DMs, destinatários fora do escopo e combinações
de versão/conteúdo não aprovadas são recusados.

Sem a variável, continua valendo somente o piloto já configurado. Se
a variável existir, não há fallback para o piloto: um escopo inválido
bloqueia a criação. A configuração é específica para uma autorização,
não pode ser reaproveitada para outra versão. Não limpe recibos, não
reinicie o bot nem altere produção como parte de um teste deste contrato.
