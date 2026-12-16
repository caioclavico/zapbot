# Prova de backup frio por snapshot (A6)

A prova do snapshot e a prova T0 de cópia são contratos diferentes. O snapshot
feito antes de retomar a JVM protege a preparação e o rollback. Não substitui
a cópia T0 de uma janela posterior: depois da retomada, o Datomic pode ter
recebido outras escritas. Nenhuma falha de prova de snapshot vira fallback
para a cópia; nenhuma montagem gravável é excluída da política da cópia.

## Responsabilidades do coordenador privilegiado

- Usar a guarda da operação e o HOLD. Conferir origem, JVM, objeto anterior e
  disco realmente montado. Comunicar quiescência pelo procedimento oficial e
  não seguir sem saída voluntária observada no diário e ausência de escritores.
- Capturar o manifesto da origem enquanto quiescente; sincronizar o filesystem.
  Observar disco, snapshot e disco restaurado por API autenticada do Compute,
  guardando referências exatas, não só nomes. A criação precisa ser posterior à
  saída voluntária. Nunca iniciar um clone do disco de produção como disco boot.
- Anexar a restauração em leitura no ambiente isolado, verificar a condição de
  leitura no kernel e comparar o manifesto inteiro. Auditar o Datomic em cópia
  de trabalho isolada. A sonda de seed A/B é exclusivamente de laboratório;
  a produção precisa da auditoria lógica sem seed, comparada à referência
  calculada para a origem quiescente.
- Usar `a6_snapshot_archive_link.issue_linked` apenas do coordenador root confiável, não com
  JSON fornecido pelo runner. O registro vincula saída voluntária, manifesto,
  auditoria, objeto anterior, nome e identidade do snapshot e identidade da
  restauração. Ausência ou divergência de prova impede emissão.
- `a6-root-backup --snapshot-status WINDOW` lê o recibo privado e não expõe IDs.
  Esse status é histórico. Para decidir substituição, corte ou rollback, usar
  `require_retained` com observação autenticada nova do snapshot; nunca aceitar
  um arquivo cacheado como prova de retenção. O runner só tem sudo de leitura
  do recibo, não de emissão. Não apagar o snapshot de produção até depois do
  deploy e da decisão de rollback.

A integração do executor de produção e a substituição transacional do objeto
Docker anterior são operações separadas da emissão/consulta deste recibo. Este
módulo por si só não para, recria ou remove contêiner; também não abre uma
janela nem libera o HOLD.


## Vínculo com o arquivador

O coordenador root registra `snapshot-archive-link.json` separadamente do
recibo. Ele amarra a janela bloqueada, o snapshot, a restauração e a definição
original. Prova sem esse segundo registro pode ser consultada, mas não serve
para arquivar a JVM equivalente. A versão vinculada aparece como
`archiveLinked: true` em `--snapshot-status`; o verbo continua apenas de
leitura e não emite, completa nem revalida a prova.

`ArchiveBinding.park` exige o vínculo e relê o snapshot autenticado antes de
aceitar a JVM candidata e aposentar o objeto original. O arquivador com
`--snapshot-window WINDOW` aceita só uma substituição comprovadamente
concluída, com prova da mesma janela bloqueada e leitura atual do Compute.
Depois de validar a JVM estacionada, não exclui nenhum holder da política
Datomic. O modo antigo continua separado.

`ComputeRead` não aceita token do operador. Usa o token da própria VM apenas
contra a API Compute e não segue redirecionamentos. O preflight deve
confirmar leitura autenticada do disco e de um snapshot específico antes
de manutenção; erro de permissão não pode ser tratado como prova de retenção.
O teste descartável consulta o Compute por um operador autenticado e injeta
os documentos observados no ponto da identidade GCE, mantendo Docker,
Datomic, snapshot, a checagem de conteúdo e o arquivador reais.
