# Adaptador canônico de prontidão (somente observação)

O adaptador lê a origem selada, usa a pré-checagem de origem
que preserva rollbacks registrados e lê os IDs imutáveis das imagens já
carregadas, depois da validação do GitHub pelo leitor oficial. O registrador
é consultado exclusivamente com `--post-v3-preflight` sobre a janela de
origem **já registrada**, conferindo seu plano, hash, imagens e capacidade.
Isso não registra a candidata nem gera backup.

O escopo de anúncio precisa vir do provedor oficial de associação ativa
do coordenador, por uma interface de leitura protegida. A VM não pode
substituí-lo por telemetria, lista de homologação, lista estática, estado
do hotfix ou uma lista informada pelo navegador. A checagem repete a
leitura e não inclui os identificadores de grupo no recibo. O anúncio
real continua sujeito à sua aprovação separada.

O painel mantém as travas operacionais existentes. Nenhum modo de
observação lê pedidos de vínculo ou abre outra janela. Sem provedor
canônico de grupos, o adaptador recusa com
`canonical-announcement-scope-provider-unavailable` antes de assinar ou
publicar. O verificador nunca usa resultado de fixture em produção.
