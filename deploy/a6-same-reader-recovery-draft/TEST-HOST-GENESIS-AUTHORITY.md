# Limite de autoridade para origem teste

A leitura do código mostrou que provisionar um plano é distinto de aceitar o backup e inscrever um host protegido:

- `scripts/a6_post_v3_plan.py::install` exige entrada privada, código de auditoria, imagens e contêineres de origem verificados, e capacidade. Registra o plano; não atesta inscrição de um novo host de teste.
- `scripts/a6_snapshot_window_host.py::main` admite somente o host nomeado pelo contrato de produção e exige política de disco, chave verificadora e geração vinculados. O finalizador real fica atrás dessa admissão. Na VM descartável, satisfazer a checagem copiando nome, identidade ou política de produção é inadmissível.
- O instalador incremental também pressupõe predecessor e fechamento de uma janela de produção (unidade, intenção, recibo do opener, pares e papéis observados). A existência de uma geração de teste não torna válido esse predecessor.

Há evidência anterior de restauração isolada e de arquivamento real em Docker no laboratório, com a observação e os papéis próprios do ensaio. Isso não inscreveu um host de teste pelo supervisor protegido. Outro ensaio foi expressamente sem assinatura e sem emissão de prova. O candidato novo continua sem o backend oficial que inscreve um plano e aceita um backup **para este host de teste**, bem como sem a ativação oficial específica de teste. A restrição não será substituída por observador sintético, flags ou recibo fabricado.

**Rota fria anterior:** `a6_root_backup.backup` observa metadados GCE, hostname, contêineres e volumes e chama `a6_production_backup.execute_copy`. Este, assim como `copy_authorized_isolated`, exige que `vm_matches` confirme todos os campos da VM de produção. A consulta `status` apenas relê o artefato já concluído. Em contraste, `a6_fresh_snapshot_emission.fresh_status` requer seleção oficial, snapshot retido e selo correspondente antes de retornar `archiveLinked`. O recibo frio não substitui essa prova.

Em leitura do GCE, a VM de teste estava desligada, sem interface pública; suas regras permitiam apenas a negação integral de entrada e saída. Não foi necessária abertura ou remoção de exceção.
