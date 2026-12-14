# Odisseu A6 — candidato de pré-checagem operacional, não instalar

O TAR não abre janela, não publica, não envia e não contém credenciais, política
de execução, assinatura ou material de autorização. A entrada nova é somente
`--guarded-reader-check`, sem argumentos extras. Verifica o perfil fixado e os
arquivos antes de qualquer checagem do host. A lógica do deploy anterior não é
reautorizada nem recebe wildcard novo. Um resultado positivo não admite execução.

O TAR do host 2774bc9b… e o perfil de cinco papéis são insumos imutáveis de CI,
não o executor operacional. O instalador fornecido serve para o ensaio em raiz
descartável e rejeita /. O provisionamento declara a montagem futura. O marcador
`recovery-pending` bloqueia as rotas quando existe: não deve nascer como
um arquivo vazio em uma guarda limpa, nem ser removido por instalação ou reversão.
`ready` não deve ser publicado antes da prova de montagem. O socket e a chave do
leitor são dois vínculos distintos, somente leitura; nenhum segredo é incluído.

Bloqueio antes de produção: ligar e homologar a entrada mutável com o backend
autorizado e a assinatura para os digests corrigidos, sem reutilizar admissões
anteriores. É necessário um procedimento autorizado de instalação/recuperação
inclusive para interrupção brusca, validação da montagem persistente e uma
transição que não ative o contêiner legado como se fosse a variante corrigida.
O contêiner real retido (2a840595…) deve permanecer parado nesta fase. A instalação
de teste não prova o inode na VM. A reversão testada é a recuperação após falha
capturada da instalação na raiz isolada, não um teste de reinício do host.
