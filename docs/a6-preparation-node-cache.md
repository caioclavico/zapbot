# Node de preparação: caminho somente cache

A tentativa 7 validou a assinatura, reservou o uso único e carregou a imagem.
O prazo de 120 s acabou na guarda anterior à troca. A reserva permanece
consumida. Não reutilizar nenhuma das autorizações anteriores.

## Verificação na VM, somente leitura

O ZIP fixado foi revalidado pelo perfil da candidata `ec0c73e`:
ZIP `88a04bfba9649398802d09eed85efcb6c26e43e3f0d9807fac2aef18551b60d4`,
TAR `1385a6bf6b040236c3267e89ccf057f1fcbc4c44143230130e57d66fae783328`,
configuração OCI `sha256:2bc9dca476a9976337373c29f8ba8afb323667c5d716b71cabff1873981dc3ae`.
Docker reportou o ID exato `sha256:c44ec16a06c952a864b56a54d0ddadc49ed9ce2cf3a470a011039049a61121bf`,
`linux/amd64`, revisão `c6f148e`, base `13dc135` e escopo
`node-preparation-only`. A tag foi conferida para diagnóstico; não
é fonte de autoridade para instalar.

## Contrato

A entrada específica de instalação do Node de preparação exige a imagem
já presente no cache. A validação integral do ZIP, origem selada, HOLD,
trava oficial, backup, JVM, Datomic, rollbacks, prova Sigstore fresca e
assinatura nova do operador continuam obrigatórias. O executor consulta
o cache por ID imutável, valida plataforma, usuário e rótulos e recusa
ausência, divergência ou falha de inspeção; não chama `docker load`,
`pull` ou fallback. A checagem é repetida sob a trava depois da reserva
durável. A guarda relê a reserva Node-only corrente e exige os bytes
exatos antes de permitir ações do driver. O próprio driver também
confere o ID antes de criar o contêiner.

A reserva de uma transação anterior não autoriza outra e não deve ser
apagada. O registro de instalação bem-sucedida é criado **depois** da
troca e continua obrigatório para prontidão. Uma reserva, um registro
ou a imagem no cache sozinhos não liberam vínculo, deploy ou anúncio.
O limite é 120 s, também limitado pela validade da prova; expiração
antes da troca continua fatal. O fluxo legado não mudou.

## Ensaio e próxima etapa

O controlador e o driver reais foram ensaiados com Docker inerte e
relógio modelado: o caminho positivo chega a `replace_node` a 70 s
de uma autorização sintética de 120 s, sem importação. É uma checagem
de comportamento, não medição de latência em produção. No instante
exato de expiração, não chega à troca. A suíte cobre ID ausente/divergente,
metadados e mudança do cache, reserva ausente/divergente, reuso e
concorrência, proteção do inventário e do selo, assinatura de identidade
incorreta e evidências vencidas, de laboratório, do hotfix ou do observador.
Não se produziu assinatura, payload operacional, recibo ou alteração na VM.

Esta alteração não instala a revisão nova no pacote protegido. Antes
de outra assinatura, provisionar e conferir essa revisão separadamente,
mantendo Sigstore dedicado e suas dependências. O coordenador anterior,
que exigia ledger vazio, também precisa distinguir a tentativa nova da
reserva histórica consumida sem removê-la. Não abrir a janela antes disso.
