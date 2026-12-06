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
