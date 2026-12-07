# Retrospectiva dos grupos

No grupo, use **!retrospectiva** para o ano atual ou **!retrospectiva 2025** para um ano específico. O ano atual segue RETROSPECTIVA_TIMEZONE (padrão America/Campo_Grande). Um ano ausente não é substituído por outro.

O grupo vê suas contagens no ano solicitado. Quem executa o comando vê também os próprios agregados desde a entrada confirmada ou desde seu primeiro registro, até o fim do ano solicitado. O cartão mostra as datas disponíveis, não promete cobertura completa nem infere datas de entrada. “Comandos enviados” conta mensagens com o prefixo configurado; não prova execução nem sucesso. Quando o importador recebe um autor de bot confirmado, informa suas mensagens separadamente, sem chamá-las de respostas a comandos.

## Preparar um grupo autorizado

Use uma exportação autorizada em TXT ou ZIP sem mídia, em português, com datas dia/mês/ano. Execute o importador offline. Cada ano gera seu próprio JSON no diretório RETROSPECTIVA_DIRETORIO (padrão data/retrospectiva). O texto exportado e o mapa de vínculos devem ficar privados, nunca no Git, no painel ou no container.

Exemplo de comando (substitua o ID de exemplo pelo ID do grupo autorizado):

    python3 scripts/importar-retrospectiva.py exportacao.zip --grupo 123@g.us --ano 2025 --vinculos vinculos-privados.json --diretorio data/retrospectiva

O mapa associa o ID exato do autor recebido pelo bot aos nomes verificados na exportação:

    {"111@c.us":{"autores":["Nome confirmado na exportação"],"entrada":"2024-03-12"}}

A entrada é opcional e só deve ser incluída se houver confirmação. Não inclua homônimos indistinguíveis no arquivo exportado; o comando nunca procura por apelido. Sem vínculo confirmado, mostra apenas o total do grupo e informa que não pode atribuir números pessoais. O exportador gera só datas e agregados, sem mensagens, nomes de autores ou dados individuais de outras pessoas na resposta.

O bot não busca mensagens históricas, não cria contadores automaticamente e não recolhe conversas novas com este comando. Reimporte o ano para atualizar o cartão. O protótipo antigo, sem ano no nome do arquivo, precisa ser reimportado. Para validar:

    python3 -B scripts/test-importar-retrospectiva.py
    npx shadow-cljs compile test && node target/test.js

## Contagem automática (piloto, inativa por padrão)

O WhatsApp mostra um único total do grupo e uma seção de participação pessoal,
sem separar os números por fonte. A contagem automática
começa na ativação, não recupera histórico nem presume a data de entrada. Depois
da ativação em um grupo piloto informado aos participantes, use
`RETROSPECTIVA_LIVE_GROUP` com o ID exato desse grupo, junto com a chave
persistente `ODISSEU_TELEMETRY_HMAC_KEY` (64 dígitos hexadecimais). Sem ambos,
nenhuma mensagem nova é contabilizada. Não reutilize a configuração de uma raid
como autorização implícita. Na janela supervisionada use
`A6_RETROSPECTIVA_LIVE_GROUP` para ativar explicitamente ou `off` para desativar;
sem o parâmetro, preserva-se a configuração existente do Node. A troca da chave impede ler a série anterior;
preserve a chave durante migrações autorizadas.

O bot guarda só contagens diárias, chaves protegidas por HMAC com domínio próprio
e identificadores de deduplicação em janela curta. Não persiste nomes, texto,
lista de membros ou números de telefone nessa função. Os dados de até três anos
calendário ficam apenas no volume persistente privado do Node. Só é possível
pedir os próprios números, no grupo do piloto; a API de telemetria não recebe
esses dados. Uma reconexão longa ou falha de escrita pode perder mensagens
não vistas ou ainda não gravadas. Alterar/remover a env desativa o coletor, mas
não descarta automaticamente o arquivo privado.

### Somar o histórico à contagem automática

Reimporte a mesma exportação para gerar os agregados diários com o fuso correto
(`--timezone`). O comando só apresenta o total combinado se o último horário
possível na exportação for estritamente anterior ao início da contagem automática
e ambos estiverem no mesmo fuso. Um horário sem segundos reserva o minuto inteiro.
Se as fontes se cruzam ou o arquivo antigo não tem a informação de corte, o
resumo do grupo usa apenas o histórico e avisa que os registros são parciais.
Não inferimos números para intervalos sem coleta. Dias ativos de uma pessoa
confirmada são unidos sem duplicatas; sem vínculo histórico, só são exibidos
seus números novos, se houver. Nenhum vínculo vem do nome ou do apelido.

Para reimportar um arquivo mais recente que atravesse a ativação, use
`--antes-epoch-ms` com o horário de início confirmado pelo contador. O importador
deixa de fora eventos no corte ou depois dele e minutos imprecisos que cruzem o
limite. Isso não cruza nem reconcilia autoria automaticamente.

As contagens de figurinhas, fotos, vídeos e áudios usam somente o tipo informado
pelo WhatsApp a partir da ativação desse recurso. O bot não baixa nem guarda a
mídia. Marcadores genéricos de mídia na exportação não são classificados.

Enquetes observadas após a ativação no grupo piloto entram no próprio resumo:
total de enquetes registradas, maior número de votantes distintos e as opções
líderes, quando o WhatsApp disponibiliza os votos. Reentregas não duplicam
enquetes, alterações de escolha substituem o voto anterior e múltiplas escolhas
contam como um votante. O bot guarda só o título e as opções exibidas de forma
abreviada, com totais agregados; identidades e votos individuais não são salvos.
O bot não recupera enquetes antigas do arquivo de exportação nem faz varredura.

Para complementar um cartão existente com um ZIP **já autorizado**, use
`--completar-cartao` apontando para o cartão anterior e `--antes-epoch-ms`
com o início verificado do coletor. O histórico existente não é substituído:
somente mensagens estritamente posteriores ao cartão e anteriores ao coletor
são acrescentadas. Os tipos de mídia são identificados pelos nomes dos
anexos referenciados no TXT até esse corte, sem abrir os anexos; sem vínculo
verificado, nenhum número antigo é atribuído a uma pessoa. Guarde somente o
novo agregado e uma cópia do cartão anterior no volume privado.

### Confirmação do histórico de 2026

Prepare um índice privado a partir das fontes autorizadas e do cartão de 2026
já instalado, com o mesmo fuso e corte da coleta. O importador só aceita se
reproduzir exatamente as mensagens por dia e o total de comandos do cartão.

    python3 scripts/importar-retrospectiva.py exportacao.zip --grupo 123@g.us --ano 2026 --antes-epoch-ms CORTE --indice-confirmacao CARTAO --diretorio DIRETORIO_PRIVADO

Se o cartão foi completado com uma segunda exportação, passe também
`--historico-extra` e `--base-ate` (último timestamp da primeira fonte, inclusivo).
Se há vínculos manuais no cartão, `--vinculos` deve reservar explicitamente os
nomes já confirmados. Não envie os TXT, ZIP nem o mapa de reservas ao bot.
Instale apenas o arquivo `*-2026-candidatos.json` (permissão 0600) no volume
privado, além do cartão que já está em uso. Qualquer mudança no cartão exige
verificação e regeneração do índice. O piloto usa um único processo escritor.

O comando compara o nome que o WhatsApp retorna para a conta do solicitante com
a autoria no índice. A variação ignora maiúsculas e sinais decorativos, mas\nmantém acentos e palavras inteiras. Se mais de um nome virar a mesma\nforma, não oferece nenhum vínculo. O comando não aceita nome digitado. Candidatos não recebem números históricos antes de confirmar.
A confirmação dura 10 minutos e vale só para a conta, grupo e versão do índice.
Um nome reservado ou já confirmado por outra conta não pode ser reaproveitado.
O arquivo durável de vínculos guarda apenas o ID e o digest do nome, sem texto
das conversas. O índice também não contém nomes em texto. Sem índice, o comando
continua funcionando sem atribuir o histórico a quem não tem vínculo.
A identidade de um homônimo histórico não pode ser provada pelo TXT.

### Coleta em todos os grupos atendidos

Uma janela supervisionada pode passar `A6_RETROSPECTIVA_ALL_GROUPS=true` e
manter `A6_RETROSPECTIVA_LIVE_GROUP` para o grupo piloto original. Sem essa
opção, o comportamento permanece o do piloto; `false` desativa a coleta nova
fora dele, sem apagar dados. Somente o Node recebe a opção. O bot observa
apenas grupos de WhatsApp que a configuração normal já permite atender.

Cada grupo usa um arquivo de contagem separado no volume privado, com chaves
protegidas e limite de coletores ativos em memória. Grupos não compartilham o
histórico, índice de nomes, contagem ou vínculos. Se um grupo não tiver um
histórico próprio importado, o comando mostra apenas os dados contados desde
que o bot começou a observar ali. A exportação antiga só entra no grupo
verificado e em datas que não se sobrepõem à contagem automática.


Use `A6_RETROSPECTIVA_REQUIRE_HISTORY_GROUPS` com os IDs exatos e separados
por vírgulas para conversas que não podem publicar a retrospectiva de 2026
sem o próprio histórico validado. Nessas conversas, uma contagem automática
existente não substitui um cartão histórico ausente. O coletor continua
isolado por grupo. Preencha esta opção só na janela de liberação autorizada.

### Seu outro eu no grupo
Em grupos com contagem automática, o resumo pode mostrar o participante cujo ritmo
mais se parece com o seu. Cada pessoa aceita aparecer com
`!retrospectiva outro-eu participar` e pode sair com `!retrospectiva outro-eu sair`.
A comparação usa só os números do ano pedido no próprio grupo: dias ativos,
mensagens por dia ativo, proporção de comandos e distribuição entre madrugada
(0h–6h), manhã (6h–12h), tarde (12h–18h) e noite (18h–0h), no fuso configurado
no Odisseu. Os horários só entram quando há pelo menos cinco eventos classificados
para cada pessoa; não são estimados retroativamente. Não usa mensagens exportadas nem
texto das conversas e não revela as contagens do par. Não mostra um nome quando
ele for ambíguo, quando faltarem dados ou quando ninguém for suficientemente parecido.


A comparação pode começar no primeiro dia, com pelo menos cinco mensagens
automáticas de cada pessoa. O WhatsApp mostra só o par atual. Repetir
o comando ou inverter os participantes não soma o mesmo par de novo no painel.
O painel privado mostra totais históricos por grupo e no Odisseu, sem nome,
número ou dados individuais. Matches anteriores à ativação do registro não são estimados.

Depois de exibir um par, o Outro Eu só o troca se uma pessoa recém-inscrita
no mesmo grupo for estritamente mais parecida que o par atual. Consultas da retrospectiva continuam no resumo,
mas não influenciam o pareamento. Quem ainda não teve par pode encontrar o
primeiro quando tiver dados suficientes. Sair interrompe as menções, e uma
nova escolha para o par anterior aguarda outra adesão.

Na primeira consulta sem escolha, a retrospectiva pode sugerir participar ou
`!retrospectiva outro-eu agora-nao`. Recusar não bloqueia a retrospectiva,
não desfaz uma adesão existente e não impede aderir depois. No aviso de vínculo,
`!retrospectiva confirmar` só vincula o histórico; `!retrospectiva confirmar participar`
vincula e ativa o Outro Eu neste grupo. Um pedido de vínculo expirado,
inválido ou de outra conta não ativa o Outro Eu.
