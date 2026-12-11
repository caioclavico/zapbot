# Provisionamento inerte na VM

Foram instalados **somente** os dois módulos homologados do head `5a7be7b2fa4fc1feebdc55d9049cbc1d6070830e` em `/usr/local/libexec/odisseu-window-link/link-backup-adapter-inert-5a7be7b2fa4f`: diretório novo root-owned, modo 0700. Nenhum módulo ativo foi sobrescrito. Não foram instalados unidade, timer, credencial ou entrada produtiva de consumidor.

| Módulo | SHA-256 conferido após a cópia |
| --- | --- |
| `a6_link_backup_registry.py` | `1a84262e6fa2840274b49b466e36732f3e076ea52317983eddaa69cca6205407` |
| `a6_link_announcement_scope_ec0c73e.py` | `ad598f58423172d7761009c7fc5151894f119704ccbdf071e604dbdd8af67b9e` |

Compilação em memória e origem dos imports verificadas. O pacote de preparação por si só não carrega os arquivos Clojure de auditoria. O ensaio de leitura usou o código de auditoria da instalação A6 que corresponde ao hash do plano oficial, sem copiar arquivos de auditoria nem executar preflight que criaria um contêiner temporário. O leitor aceitou o plano oficial existente; a cadeia Node-only foi conferida verificando as assinaturas já existentes. Imagens da candidata conferidas em leitura. O Node ativo era `18f55620…`, o hotfix retido `2a840595…` era o rollback, e a JVM permanecia em `13dc135…`.

Com um registro **sintético somente em memória** e capacidade modelada, o módulo instalado aceitou a combinação exata e recusou seis casos: inversão de papéis, registro divergente, imagem divergente, assinatura divergente, verificador indevido e identidade de pedido indevida. O registro real ainda tem os mesmos 49 planos e nenhum da `ec0c73e`; a tentativa de leitura de uma candidata ausente foi recusada. A conexão Unix por caminho alcançou o processo já existente, sem enviar requisição de aplicação ou obter escopo. Não houve novo payload operacional, assinatura ou prova.

Antes/depois: inventário `6701a5c9…`, plano `196ee7a6…`, diário `66b8d7a9…`, índice dos 49 registros `794b0dd1…` e inode da trava idênticos. Datomic, contêineres, rollbacks e HOLD preservados. A unidade do consumidor segue ausente/inativa. Nenhum acesso à fila real ou ao painel publicado, nem alteração de flags, janela, troca ou deploy.

**Limite deste aceite:** o replay com perda de resposta e deduplicação no v59 continua comprovado pelo [ensaio isolado](https://github.com/caioclavico/zapbot/actions/runs/48722070448), não por um vínculo real ou replay completo na VM. A instalação dos módulos é inerte. Permanecem pendentes o registro oficial real da candidata, uma prova válida para a leitura autenticada de escopo e a homologação completa no host antes de habilitar o serviço.
