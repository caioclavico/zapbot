# Reconciliação administrativa de recuperação concluída (A6)

Uma janela pós-v3 que terminou após a recuperação de memória pode ter o par
canônico correto no ar, mas o recibo histórico de normalização ainda se
refere ao par anterior. Não normalize/reinicie o Node só para atualizar esse
recibo. Não edite o diário de deploy ou o registro do painel.

O modo separado de reconciliação exige execução root no host inscrito,
HOLD protegido, bloqueio de recuperação ausente e locks existentes de janela e
anunciador, presos aos respectivos inodes. A janela aceita modo 0600 ou
o modo legado 0660 estritamente quando o grupo primário do operador está
comprovadamente dedicado a ele (inclusive resolução de grupos suplementares),
o diretório é 0700, proprietário e grupo coincidem, e ambos os nomes/inodes
continuam intactos. O lock do anunciador não recebe essa exceção. Nenhuma
permissão é alterada para fazer o check passar:

```text
python3 scripts/a6_operational_baseline.py --reconcile-completed gha-<run> \
  --topology canonical --authorization autorizar-reconciliar-recuperacao-concluida-a6
```

Não é um comando de deploy. A identidade de root não torna o checkpoint do
operador autoritativo: ele só complementa o plano e a prova T0 root-owned
existentes. O leitor oficial `a6_post_v3_backup.status` reverifica manifesto
e restore isolado; `gate_status` reverifica o gate root-owned original,
os IDs exatos das JVM/Node aprovadas, os digests do plano, hash da prova,
auditoria e exclusividade do writer. Não reemite o gate nem congela o jogo.
A fase concluída, as 19 etapas, ausência de pending/blocked, rollback,
prova de recuperação do heap e origem dos recipientes são cruzadas com
baseline predecessor selado e normalização original, além de saúde atual,
HOLD e testemunha de parada voluntária dos predecessores, corroboradas pela geração
selada (StartedAt/restartCount), exit code por serviço e ordem UTC em
nanossegundos entre parada e substituição. O heap atual é medido de novo com
o probe oficial PID 1/jinfo limitado ao ID imutável da JVM, verificando
3 GiB de limite do container, 2 GiB de heap efetivo e mesma geração antes e
depois; o valor anotado no diário não basta. O envelope
Ed25519 admitido no Site é um recibo de painel, não uma nova autorização
de host; não é reapresentado nem reemitido aqui.

O recibo histórico fica intocado. A cópia do checkpoint e predecessor é
arquivada sob root, com hashes e permissões 0600; só então um novo baseline
encadeado é publicado atomicamente. O mesmo archive íntegro é reutilizado
em caso de falha parcial antes da troca do ponteiro ativo. Depois de gravar
o arquivo final, HOLD, saúde, IDs, provas, checkpoint e locks são conferidos
novamente imediatamente antes da troca ativa. Ausência ou
divergência da prova, lock, identidade ou janela impede a reconciliação.
O modo de verificação posterior relê gate/prova e o contexto arquivado;
não se apoia no checkpoint ativo, que pode pertencer à próxima janela.

## Slots não resolvidos por este modo

O resultado não arquiva, remove ou renomeia containers, nem modifica a
exclusividade de holders. Em especial, um JVM anterior parado continua
montando Datomic. Permanece o bloqueio de slots/holder até o fluxo oficial
de snapshot frio, restore isolado e substituto de rollback atestado, mediante
autorização específica.

Depois da reabertura comprovada e antes de estacionar o rollback, o mesmo
ID da JVM pode ter outro StartedAt. Um reseal comum não deve aceitar essa
divergência. O comando separado abaixo depende do coordenador de snapshot
concluído (não deve ser executado na ausência desse código homologado):

```text
python3 scripts/a6_operational_baseline.py --reconcile-completed-after-snapshot cold-<id> \
  --authorization autorizar-resselar-apos-snapshot-comprovado-a6
```

Ele requer prova selecionada root-owned de snapshot, reabertura e
identidades pelo helper `completed_snapshot_reopen_check` sob locks
existentes; só permite diferenças esperadas de timestamp/restart da JVM
e mantém Node, versão, IDs, digests, mounts, histórico e HOLD válidos.
Persiste a evidência em `completedSnapshotReopen`, incluída no hash do
baseline e na resposta de verificação, para o coordenador comprovar a
mesma manutenção antes de park. Sem restore/reabertura comprovados, não
ressela nem permite park. Nenhuma imagem, dado, volume, backup ou container
é alterado por este módulo.

Testes: `python3 -B scripts/test-a6-admin-post-recovery-release.py`.
