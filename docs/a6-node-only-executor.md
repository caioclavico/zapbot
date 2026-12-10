# Executor de transição exclusiva do Node A6

A transição do build de preparação `7c19c90` é distinta da publicação
da candidata `v0.23.0` (`8be1b9198ac22fa5c7f578a322c5ac00e2b93cb4`).
O executor não ativa flags, não libera HOLD, não publica no painel e não
submete vínculo. Não há integração com fila, systemd ou rota web.

## Ensaio e execução

- **Ensaio:** `rehearse_on_host` lê a origem selada, o diário terminal,
  o HOLD, o inventário real e o registrador oficial de backup. Confere os
  IDs/digests das duas imagens já presentes da v0.23.0. A importação e a
  troca são feitas por um modelo em memória, usando o comprovante do
  artefato que foi autenticado separadamente. A assinatura descartável
  serve somente para testar o verificador. A saída descarta autorização
  e assinatura, e declara `acceptedForDeploy:false`.
- **Execução futura:** `execute_on_host` exige autorização nova e
  assinatura Ed25519 do operador inscrito, não a do observador ou do
  ensaio. Exige a trava canônica, o ZIP autenticado fornecido em caminho
  fixado pelo operador e protegido por root, a chave pública e dois
  diretórios privados root-only já inscritos (tentativas e registros),
  além do diretório e da chave privada do socket com titularidade
  correta. Nada disso é inscrito pelo ensaio. O registro de tentativa
  é anexado antes do primeiro efeito para impedir replay.
- O driver aceita somente o Node identificado no inventário antes da
  operação. Confere o ID importado e a configuração da instância criada
  ainda parada antes de parar o Node atual. Preserva os dois
  `-previous` e retém o Node atual parado sob nome próprio da
  transação. Não aciona a JVM, não modifica o Datomic e não faz
  rollback automático. Uma falha após iniciar efeitos exige inspeção
  operacional; não repetir usando a mesma autorização.
- Depois da troca, o executor usa o verificador operacional de
  registro, não a pré-checagem legada sobre o par misto. Confere a
  saúde, os IDs, as montagens, os detentores do Datomic, os rollbacks
  e a identidade da origem. Em sucesso anexa o registro oficial à
  parte, com `nodeImageSha` e `jvmImageSha` separados, sem
  regravar o plano, selo ou diário. A trava legada não foi modificada.

O teste em memória não exercita o Docker `load`, `create` ou
`stop/start` reais. Antes de autorizar execução real, validar também a
compatibilidade do ID reportado pelo Docker do host, o contrato de
configuração e o fluxo de falhas num Docker isolado e sem WhatsApp
ou Datomic de produção. Não usar uma prova de ensaio para aprovar a
operação real nem confundir o registro com recibo de prontidão da
candidata. O painel permanece sujeito aos seus próprios bloqueios.
