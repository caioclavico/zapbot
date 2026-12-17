# OCI nativo observado no Docker do laboratório

A imagem Linux/amd64 do Node de teste foi construída a partir do código
versionado e da variante de pareamento/escopo isolada, sem copiar imagens,
registros ou sessão de produção. O Docker do laboratório carregou a imagem sem
criar ou iniciar um contêiner. A releitura protegida conferiu a árvore OCI
completa, 20 camadas por posição e o digest de configuração contra o Docker do
mesmo host. O transporte foi verificado por SHA-256. A normalização do tar
descarta somente metadados AppleDouble do empacotador e não reescreve blobs,
índice, manifesto ou configuração.

Isso mede o artefato e o Docker, não a inscrição do objeto Node, o registro
do dispatcher, o systemd do candidato, o pareamento ou a recuperação. Nenhum
recibo de recuperação foi emitido. Os dados privados da VM e a autorização
não estão neste pacote.
