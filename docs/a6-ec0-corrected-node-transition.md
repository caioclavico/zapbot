# Transição do Node de preparação para o overlay corrigido

Contrato e ensaio isolados para a candidata `ec0c73e`. Não são um
executor operacional nem autorização de deploy ou vínculo. A primeira
instalação, os pins de release de Node/JVM e seu publicador não mudaram.

## Identidade do artefato

Build [48703866420](https://github.com/caioclavico/zapbot/actions/runs/48703866420),
artefato 16482583122, 397374403 bytes. O perfil fixa a revisão
`66463cfc49c9325526554bf04024244ceb0bccbf`, o ID OCI
`sha256:18f55620e2755f767caa51d6fc745b243501795ed10cca98b3c590d570b86d8e`,
e os hashes completos do ZIP, TAR, configuração OCI, core e módulo
canônico em `scripts/a6_preparation_corrected_transition.py`. O ZIP
exato foi testado pelo novo verificador offline, sem importação.

## Cadeia, autorização e ensaio

- O ponto de partida é o Node `c6f148e` já observado no registro
  válido da instalação original. O verificador anterior reconcilia
  a tentativa, a observação, a assinatura do operador, o Node retido
  e o inventário atual. Não se reutiliza a autorização anterior como
  permissão para a segunda troca.
- Novo domínio e ação exclusivos; a mensagem canônica liga o
  predecessor, o inventário/selo atuais, as montagens, a imagem nova,
  os pins do artefato e da candidata, a prova Sigstore fresca e uma
  transação inédita. A validade continua limitada a 120 s e à prova.
- O modelo reserva o uso único antes da substituição fictícia.
  A tentativa e a observação novas são anexadas em armazenamento
  de ensaio separado; os registros anteriores não são regravados.
  A leitura compara o ID imutável, plataforma e rótulos. Não há
  caminho de importação ou fallback. JVM, Datomic, trava, diário,
  HOLD e rollbacks permanecem protegidos; a observação exige as
  mesmas montagens e a retenção do Node imediatamente anterior.
- Para o corpo de prontidão, reconciliar a cadeia completa duas
  vezes e usar o adaptador canônico, com duas leituras iguais. O
  corpo de ensaio contém só a origem resumida e a validade de 35 s,
  sem lista de grupo, assinatura ou permissão para publicar.
- A prova e as identidades do operador no ensaio são simuladas. O
  teste rejeita novos pins divergentes, registro anterior divergente,
  identidade indevida, assinatura antiga ou inválida, expiração,
  ausência de trava/HOLD, reuso e leituras divergentes.

## Ponto de parada

A implementação é deliberadamente destacada: não provisiona a VM,
não contém entrada real de execução ou de publicação e não muda o
painel v58. Antes de qualquer ativação, integrar e homologar o driver
operacional que mantém as montagens privadas já existentes e preserva
o socket no reinício, provisionar as raízes reais, validar o recebimento
da nova origem no painel e obter autorização separada para a imagem
exata. Gerar a autorização somente quando houver prova nova e o operador
estiver pronto; o registro original permanece imutável. Nenhum recibo
real ou ativação de flags nesta etapa.

Na cópia do Worker **v58** publicada, `executor-readiness.mjs` exige a
origem `c6f148e`/`c44ec16a…` por igualdade explícita. O novo corpo do modelo
não será aceito pelo Worker atual. Uma futura revisão do painel deve
homologar a origem nova, sem relaxar o vínculo a plano, diário, registro
validado, assinatura do executor, prova Sigstore, prazo e flags. Não
publicar essa alteração como parte deste ensaio.
