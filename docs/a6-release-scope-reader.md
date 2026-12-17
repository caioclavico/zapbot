# Consulta privada de escopo antes da release

A consulta só lê a associação ativa do WhatsApp, a allowlist própria de
anúncios e os bloqueios hidratados pelo Node. O servidor não recebe transporte
de envio, anunciador, fila nem funções de manutenção. Fica desligado por
padrão, inclusive no modo de bootstrap e autenticação QR.

A ativação futura exige Node homologado e configuração inscrita pelo processo
oficial. Use diretório privado novo (0700) montado no Node, basename
`announcement-scope.sock` e chave exclusiva de 32 bytes em montagem 0400
somente leitura. O servidor não remove um socket existente. A inscrição usa
`ODISSEU_RELEASE_SCOPE_SOCKET`, `ODISSEU_RELEASE_SCOPE_KEY_FILE`,
`ODISSEU_RELEASE_SCOPE_SOURCE_WINDOW`, `ODISSEU_RELEASE_SCOPE_SOURCE_PLAN_HASH`,
`ODISSEU_RELEASE_SCOPE_TARGET_SHA`, `ODISSEU_RELEASE_SCOPE_TARGET_NODE`,
`ODISSEU_RELEASE_SCOPE_TARGET_JVM` e `ODISSEU_RELEASE_SCOPE_PREVIEW`.
O transporte recusa origem, destino, imagens e prévia divergentes. O leitor
do host exige root, confirma UID/PID pelo kernel e faz duas leituras novas,
iguais, relendo a origem e a identidade. O chamador precisa obter UID/PID,
origem e revisão pelas fontes oficiais, nunca de valores vindos do painel.

Não é uma autorização de release nem substitui o check-only A6. IDs só
podem alimentar a inscrição protegida do anúncio; painel, logs e artefatos
não recebem IDs. Esta mudança não inclui troca do Node, não grava a política
de anúncio em produção e não altera HOLD, fila nem executor.
