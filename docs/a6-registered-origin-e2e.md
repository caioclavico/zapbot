# Ensaio de origem pós-troca: v57 publicada vs correção privada

Sem assinatura, instalação, publicação, mudança de flags ou pedido de
vínculo. O Node da VM foi apenas observado. O executor testado usa modelo
em memória; socket e identidade de transporte são marcadores inertes e o
Worker valida a prova Sigstore histórica contra a raiz TUF no relógio do
ensaio. Em produção não há recibo novo.

## Diagnóstico reproduzido

- Origem `odisseu-hotfix-13dc135-20261209`, plano
  `196ee7a6a0a7143551b37183672d19f90c6bf70d40760f3a24f243abb5d28fbb`,
  diário `66b8d7a9bb2e65a41add4c9199f82a719d6be683e76b50f36eb1ffb4f53877ce`.
- Antes, `checkpoint.binding.nodeDigest` e `docker inspect .Image` do Node
  ativo coincidem em
  `sha256:2a8405955f58867255e94857fff4172dbaccbe4aafdeb6ad0096fc7d480d5813`.
  Depois no modelo, o novo registro Node-only e o artefato esperam
  `sha256:c44ec16a06c952a864b56a54d0ddadc49ed9ce2cf3a470a011039049a61121bf`
  (`c6f148e`). O leitor pós-troca confirma esse novo ID; o observador anterior
  compara com o campo imóvel do hotfix e retorna `digest_mismatch`. A JVM
  permanece `13dc135`,
  `sha256:80c8c4155210badd4abe0d8cc81e547c0e2649d1812de8173eff7a74f3ef7c9b`.
- No Worker publicado v57 (SHA `0a34d87d…`) as flags desligadas retornam
  `link-disabled`. Com ambas ligadas **só no fixture**, mesmo com o recibo
  válido de ensaio, a v57 devolve `preparation-blocked` pelo observador.

## Correção homologada em cópia privada (não publicada)

Leitor: reconcilia duas vezes o registro Node-only, a assinatura inscrita,
a tentativa consumida, janela/plano/diário, HOLD, JVM, Datomic, rollback de
ambos os serviços e as montagens do Node novo. A cadeia testa ainda imagem
candidata, backup oficial e duas respostas iguais do cliente de escopo,
com peer/nonce/verificação da autenticação sob ambiente simulado.
O modo explícito `include_origin=True` só coloca no envelope um resumo
das reconciliações idênticas; o modo antigo permanece disponível para
compatibilidade e nenhum endpoint novo é chamado automaticamente.

Painel: a migração D1 0018 acrescenta o resumo autenticado ao mesmo registro
que contém a prontidão e o hash da prova Sigstore. Só aceita o resumo do
executor dedicado, para este par, esta origem e diário, vinculado ao
ponteiro estável, à prova fresca e à prontidão de 35 s. Não reinterpreta
`digest_mismatch` como autorização: usa o resumo verificado **apenas para
esse par registrado**, sem alterar o observado pelo legado. Outros
bloqueios de origem e observações ausentes/vencidas ainda bloqueiam. A
prontidão genérica antiga não substitui o registro pós-troca. A inclusão
eventual na fila também repete os predicados de origem/ponteiro/provas no
SQL; o teste apenas compila esse SQL com EXPLAIN, sem inserir pedido.
A trava real e `_leftovers` ficaram intocados.

84 testes Python e 10 testes do painel passaram. O teste Python→Worker
usou prova histórica Sigstore autenticada pelo Worker e verificou o caso
positivo e os negativos (flags, versões/identidades indevidas, transporte
alterado/replay, prazos, registro ausente/divergente, outras falhas de
origem). O teste Unix real do laboratório não pôde abrir AF_UNIX neste
ambiente; o cliente real foi exercitado contra syscalls e MAC simulados,
incluindo peer errado, MAC errado e duas leituras diferentes.

SHA do pacote privado de revisão (sem dados operacionais ou assinatura):
`0bd7918b3d57c731d25326926911ae2cfbff2ca2129ab8f3f51d345b11b7c27e`.
SHA do Worker corrigido: `2339bb587a470e52ad4bfd44d93a1b3a23fa098cf1c5c544407ca471b16c2ffb`.

## Flags: procedimento em etapa separada

1. Somente com nova autorização: publicar a revisão privada com a migração
   0018, flags desligadas. Confirmar a identidade e o público do Site, sem
   alterar ambiente, plano ou HOLD.
2. Em etapa autorizada distinta, instalar o Node, comprovar registro e
   socket pós-troca, renovar a prova e receber o primeiro recibo real.
   Modo observação pode receber a prontidão sem abrir o endpoint de vínculo.
3. Após aceite real, Caio, proprietário autenticado do Site, pode autorizar
   a alteração na configuração oficial protegida do Site das duas flags
   `ODISSEU_WINDOW_LINK_REQUEST_ENABLED` e
   `ODISSEU_WINDOW_LINK_PROMOTION_ENABLED`. Não é por SSH, pelo publicador
   ou pelo botão. Conferir configuração e revisão, mantendo a audiência e as
   demais variáveis. A autorização de instalação não autoriza essa etapa.
4. Se o recibo de 35 s vencer durante a configuração, obter nova emissão
   válida por leitura real, sem aumentar prazos. Cada flag desligada
   individualmente mantém `link-disabled` mesmo com ambas as evidências.
   O controle geral preexistente também precisa estar ativo. Não clicar para
   testar habilitação, e manter aprovação de deploy separada.

Não abrir a janela de assinatura até que a correção e a coordenação das
etapas estejam prontas. O ensaio não é evidência real da execução.
