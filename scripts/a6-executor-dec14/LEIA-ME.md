# Odisseu A6 — candidato de execução para laboratório, não instalar

**Bloqueio deliberado:** a entrada do host valida a admissão e depois recusa
enquanto não houver um backend operacional elegível. O driver antigo tem
identidade e topologia de outro perfil e pode voltar ao Node legado sem guarda.
Não existe fallback, passagem de argumentos ao Docker nem emissão de chaves,
assinaturas, janelas, pedidos ou autorização de manutenção. A política é
material de ensaio para leitura pelo visudo, não deve ser instalada.

A admissão experimental vincula os cinco registros completos, o perfil,
a versão, o hash do recibo de ambiente e a transação, com teto de 120 segundos.
O OpenSSL é exercitado com o vetor público pré-assinado da RFC 8032 §7.1.
As autorizações de fluxo dos testes são simuladas. Guarda, marcador persistente,
reserva antes do driver e consulta sem repetição são testados em raiz
descartável. A atuação sobre contêineres não está ligada em produção.

O provisionamento reserva a guarda persistente no host e o bind somente leitura
no Node, mais socket e chave do leitor como dois binds privados distintos.
Não cria data de recuperação em estado normal por conveniência: em operação o
marcador sinaliza tentativa não resolvida e instalação não o pode apagar.

O TAR de pré-checagem anterior continua separado; não é promovido por renomear.
O rollback retido 2a840595… continua externo a este kit. Nenhum dado ou segredo
de produção está incluído.
