# Composição Pro — portas da aplicação e contrato de autoridade física

`odisseu.bridge.pro-runtime/start!` compõe os dois stores reais e a bridge real,
via Client Pro. Não é chamado pelo entrypoint Local e não há main, configuração
automática, Compose ativo, flag, seed, migração ou fallback que o habilite.

A configuração admissível é fechada: endpoint e nomes fixos por escopo,
identidades dos bancos observadas no Client API e fornecidas pela autoridade,
IDs completos opacos dos DBs (nome-prefixado, sem inferir UUID), IDs UUID
canônicos de instância/lease, quatro segredos distintos e diretório de
manutenção preexistente e congelado. A proposta de nomes Contabo
`odisseu-pokemon` e `odisseu-platform` não provisiona bancos. O escopo real
requer validação de hostname do Peer; somente o escopo sintético preserva o
contrato TLS já estabelecido da prova privada. O certificado e a rede
exclusiva do ambiente real ainda precisam de homologação.

## Fronteira de confiança

O `PhysicalLeasePort` é uma porta **in-process** não bloqueante, implementada
por futuro adaptador host confiável. Não existe hoje uma implementação que
possa aceitar JSON, variável de ambiente, arquivo auto-declarado, mutex
cooperativo, TTL ou assinatura não verificada como autoridade física.

O host deve conferir, contra a operação autorizada, identidade/boot da
máquina, container e imagem, geração do holder, identidades imutáveis dos dois
DBs (identificadores opacos completos do Peer nativo) e bases nativas frescas,
exclusividade de acesso de rede e credenciais de escrita e prova de
fencing do holder anterior, incluindo reconciliação de operações/recibos
incertos. Deve manter um mecanismo físico que impeça outro writer enquanto
a instância antiga ou transações admitidas ainda possam escrever. Expiração
não é prova de término. A observação é local, monotônica e
limitada a 30 segundos e só renovável para o mesmo holder/generation,
com bases nativas positivas e monotônicas desde a observação v2 inicial; não pode reemitir geração
revogada. O processo não aceita outra geração sem nova instância.

A bridge inicia congelada antes da abertura do socket local. A admissão de
leituras, mutações, ACKs e sweeper passa pelo gate existente. Perda/erro de
observação é latch permanente de recusa dentro daquele JVM; o status expõe
essa recusa sem segredos. As rotas legadas de auditoria/reconciliação A6
que passavam fora da admissão permanecem acessíveis apenas no caminho Local
original; a bridge guardada aceita exclusivamente controles de manutenção. Resume exige zero leituras/escritas ativas, observação
ainda válida e revalidação somente leitura dos dois bancos. O caminho Local
sem guard mantém a API/comportamento existente.

Os atributos de schema (ident, tipo, cardinalidade, unicidade) e o conjunto
exato de recibos de migração Pokémon são verificados, não aplicados.
A observação v2 deve vincular as bases do Peer nativo às identidades exatas;
a bridge compara nome/ID completo no conn e no valor DB observado, e usa
somente a base t do valor DB fresco, nunca t potencialmente cacheado no conn.
As mesmas bases são verificadas novamente pela observação final sob o lock,
imediatamente antes de persistir a abertura. Se uma testemunha monotônica
avançar entre o fim da inspeção e essa observação final, a bridge permanece
congelada até nova inspeção independente. Revogação ou regressão continua
inadmissível para essa instância, sem mudança de identidade. O store da plataforma é criado
somente após verificação do schema, sem a
transação incondicional do bootstrap. Isso não substitui paridade completa
de migração, verificação de dados opacos, histórico nem prova externa de
reconciliação.

`quiesce-and-stop!` fecha a admissão, drena, congela, aguarda leituras e
solicita o encerramento da bridge apenas após o drain confirmado antes do
deadline. O timeout das consultas de schema é explícito, mas o lock do gate
pode estar ocupado por uma verificação remota: o supervisor do host ainda
precisa impor seu próprio limite de tempo. Health HTTP é liveness, não prova
de admissão. Não libera lease, não garante
encerramento do processo nem classifica um commit remoto incerto como
inexistente. Falha preserva o bloqueio de novas leituras/escritas e exige operador.

## Provas e pré-requisitos

A regressão executa stores e bridge reais sobre Local descartável, injeta
identidades sintéticas observadas e uma autoridade de teste exclusivamente
in-process. Verifica startup congelado, recusa sem lease/endpoint/DB/schema
corretos, token, operação permitida somente após resume, perda de lease,
bloqueio de leitura e ACK de outbox, latch e drain. Não é homologação física
nem prova de integração Pro por si só. A regressão #335 separada usa o Client
Pro fixado para carregar o namespace e prova o contrato HTTP por Node/Local;
a execução Pro real continua um passo operacional separado.

Antes de ativação: implementação e prova independente do adaptador físico,
gateway privado autenticado com hostname válido, configuração de container
imutável e segredo/volume de manutenção privados, exportação lógica Local→Pro
de cópia imutável autorizada e verificação completa, testes de perda de lease
sob carga/commit incerto, restart e backup/restore real, e autorização de
cutover. HTTP e WhatsApp devem ser fases distintas: nenhuma sessão WA ativa
no destino antes da prova de parada da origem e exclusividade de writer.
A volta após novas escritas exige reconciliação segura, não restauração cega
de um snapshot anterior.
