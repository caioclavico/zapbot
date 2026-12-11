# ec0c73e: do diagnóstico de escopo ao vínculo

PR #217: fluxo de preparação. PR #216: candidata
`ec0c73ed3d3ca0045322d37bc89b7b05160ea2da`.
Painel v58, migração D1 0018, flags de vínculo inicialmente desligadas.
Este roteiro não é autorização para instalar imagens, gerar assinatura do
operador, ligar flags antecipadamente, clicar em “Vincular versão”, promover
versões ou executar deploy.

## Parâmetros protegidos em todas as etapas

Manter a janela atual e os hashes do plano e diário, HOLD ativo, volume Datomic,
JVM `13dc135`, os dois rollbacks e Auto-remove desativado. Não reutilizar
a instalação/assinatura da tentativa 8, não gerar payload operacional e não
publicar escopo, IDs de grupo, chaves ou conteúdo de logs. Não usar dados de
laboratório, observador ou hotfix no lugar do recibo real. Parar e atualizar
o PR a cada controle que não passe; jamais pular uma etapa.

## 1. Diagnóstico em produção — concluído

- Prova isolada da candidata, tentativa 9, artefato 16482183826, verificada
  no prazo com o Sigstore dedicado. Node e JVM foram validados no ensaio.
- Instrumentação local exata do commit `3c653596ca8f` ativada com **um**
  reinício do mesmo contêiner Node `c6f148e`, com as mesmas montagens e JVM.
  O socket voltou, o Node estava saudável e os hashes protegidos não mudaram.
- As duas consultas somente leitura chegaram ao callback após autenticação
  e retornaram recusa. Código local: `provider-error`. Isso significa que
  `getGroups()` lançou/rejeitou antes de entregar a lista.
- Confirmação no bundle em execução: o callback avalia
  `zapbot.core.release_membership.activeAnnouncementGroupsInPage`, mas não
  existe atribuição de `zapbot.core.release_membership`. O overlay copiou o
  hook sem a declaração do módulo; o leitor em si existe. A referência ao
  módulo ausente lança antes de a função Puppeteer conseguir consultar a página.

**Saída obrigatória:** causa confirmada registrada no PR. Nenhum recibo produzido.

## 2. Correção e ensaio — concluídos no PR; correção ainda não está em produção

O gerador passa a transplantar a declaração exata de `release-membership`
junto com o hook, ou conservar a mesma declaração se já existir. Divergência
é recusada. Nada muda no protocolo, acessos, servidor, autenticador, HOLD
ou lógica da lista. Não há fallback, acesso de escrita ou envio de anúncio.

Testado nas fontes exatas de `13dc135` e do PR; a simulação da expressão
compilada reproduz o `TypeError` sem módulo. Com a dependência original
declarada, dois pedidos pelo socket real de laboratório retornam o mesmo
escopo sintético. O ensaio de prontidão forma o corpo sem IDs e rejeita
socket ausente, chave/peer incorretos, montagem e leitura divergentes.
Isso é homologação de fonte e laboratório, não build de uma imagem nem
evidência operacional.

**Ponto de parada atual:** o processo ativo ainda roda o bundle antigo. Aplicar
o overlay corrigido exigirá aprovar em separado o build, a validação da revisão
e sua ativação. Não alterar o bundle vivo nem repetir o reinício da etapa 1
nesta sequência. Sem as duas leituras oficiais em produção, não avançar.

## 3. Primeiro recibo real, com flags desligadas — bloqueado

1. Após ativação autorizada e validada da correção, renovar a prova Sigstore
   da `ec0c73e` com HTTP 200 dos dois serviços e os IDs exatos; conferir
   workflow, ref, commit, bytes, janela, plano e validade.
2. Conferir registro Node-only, inventário protegido, saúde e duas leituras
   autenticadas iguais pelo provedor canônico. Não considerar válida uma
   leitura direta, alternativa, fora do canal inscrito.
3. Somente então publicar o recibo real de 35 s com a identidade própria
   do executor e `include_origin=True`; a origem requer duas reconciliações
   iguais. Sem gerar nova autorização de instalação ou usar a assinatura
   do operador novamente.
4. Confirmar no D1 revisão, hash/validade da saúde, carimbo/validade do
   recibo e `registered_origin`. Fila de vínculo vazia, flags OFF. Sem
   todos esses dados, parar e registrar o motivo.

## 4. Flags pela configuração oficial do Site — bloqueada

Após registrar o primeiro recibo real e ter prova e prontidão atuais:
o proprietário autenticado (Caio), ou pela ação explicitamente autorizada
por ele, ativa na configuração oficial protegida do Site as duas variáveis
`ODISSEU_WINDOW_LINK_REQUEST_ENABLED` e
`ODISSEU_WINDOW_LINK_PROMOTION_ENABLED`, controlando a revisão da
configuração e mantendo os outros valores e a audiência. Documentar quem,
quando e a revisão observada. Nunca editar D1, Worker ou VM para forçar
tais valores; nunca habilitar as flags para contornar recibo ausente.

Verificar somente a capacidade do botão, sem clicar ou submeter pedido:
elegível só com ambas as flags, a saúde e o recibo válidos. Com uma flag
desligada, prova ou recibo vencido, hotfix, laboratório ou assinatura do
observador, permanece bloqueado. Negativos em ensaio, não desligando flags
de produção para testar. Se o recibo vencer antes da confirmação, obter
um novo pelo fluxo oficial com prova válida. Registrar resultado no PR;
o clique fica fora deste roteiro.
