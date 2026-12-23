# Segregação da origem: conferência medida e limite da homologação

**Medição em produção, somente leitura:** 72 de 72 hashes das guardas coincidiram com o catálogo ativo. Três membros são registros do ambiente, não material exportável:

- `guarded/reconciliation-binding.json`: vinculado à tentativa e ao diário de produção; referencia os dois registros abaixo.
- `guarded/operational-baseline-evidence.json`: contém referência exata a uma transação existente no diário oficial de origem.
- `guarded/operational-role-candidate.json`: identifica objeto e imagem observados na produção.

Nenhum byte, hash ou identificador desses registros foi exportado. Os outros membros ficam em quarentena até classificação afirmativa; bater com o catálogo não prova portabilidade. `guarded/operational-baseline-approved-text.txt` é conferido por hash em quatro componentes Python das guardas, mas essa comparação não classifica o conteúdo como registro privado nem como conteúdo portátil.

**Inspeção do caminho oficial:** o instalador plano inicial não provisiona as guardas, o supervisor e o opener. O caminho incremental exige geração e ACL anteriores, intenção e recibo do opener e histórico protegido; o fluxo chamado `first_origin` abre em leitura um lock já existente e depende de plano, contexto inscrito e backup oficial pré-existentes. Nenhum desses caminhos instala a origem segregada em host vazio. Copiar registros ou inventar antecedentes para satisfazer essas verificações não é equivalente.

**Teste de código:** três testes em memória do contrato candidato passaram com dados descartáveis. Não houve instalação, ativação, reversão em systemd, pareamento ou prova de recuperação. VM isolada não foi ligada para esta verificação.
