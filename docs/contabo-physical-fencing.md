# Fencing físico: fundações sem autoridade operacional

A composição Pro da #336 inicia a bridge real em **frozen**, confere identidade
integral e basis dos dois bancos, schemas e recibos e exige observações
independentes. Nenhum flag, marker, health HTTP, relógio, segredo, mutex ou
assinatura sozinho autoriza produção. Este incremento não instala controlador
ou signer, não libera HOLD, não inicia WhatsApp, não realiza importação
nem altera o Compose canônico. O novo helper de composição aceita apenas
`:synthetic`; a produção permanece sem entrypoint.

## Implementação

- Claim durável da primeira geração: diretório root fixo 0700, arquivo 0600
  canônico O_EXCL, fsync de arquivo e diretório, concorrência com um único
  vencedor, sem substituir claim parcial. Retorna **CLAIMED_NO_AUTHORITY**.
  Segunda tentativa (inclusive idêntica) e geração >1 recusadas. Sem
  sign/grant/release/reset. O hash exato do claim liga os pins do verificador
  (host/boot, storage, source fence e import proof, topologia, instância/lease,
  containers writer e peer e IDs integrais dos bancos). O mapeamento de pins
  não comprova a exclusividade física.
- Verificador JVM Ed25519, chave pública matriculada por autoridade externa
  (não por env/HTTP/JSON de usuário). Payload ASCII canônico com linhas ordenadas,
  inteiros positivos, assinatura 64 bytes, <=4096 bytes. Pins exatos incluem
  hash claim + source fence + import proof + topologia, identidade de host/boot,
  storage, lease/instance e containers/DBs. Bases nativas positivas e
  monotônicas, janela máxima 10s, sequência crescente. Duplicata exata nunca
  estende prazo; assinatura/pins inválidos, regressão, expiração ou revogação
  fecham permanentemente a instância. Hot path em memória sem lock/I/O no
  verificador. O verificador não lê Docker, não assina, não confere credenciais
  de infraestrutura e não aceita geração sucessora.
- Testes: assinatura genuína com chave descartável, replay/expiração/erro de
  identidade/hash/geração, revogação concorrente e bridge real sintética frozen
  com Local descartável (não prova física Pro); claim concorrente, parcial,
  symlink/mode, digest divergente. Nenhum teste usa conta, segredo, host ou
  dados reais.

## Controlador independente ainda obrigatório

1. Matrícula privada e autenticada de chave pública Ed25519; chave privada
   nunca em container ou processo acessível ao writer/Node. Instância/boot/lease
   identificados pelo controlador, não reutilizados após crash. A entrega de
   observações deve ocorrer continuamente inclusive durante startup, fora do
   hot path. O helper sintético aqui não é o loop operacional.
2. Destino em storage PostgreSQL separado de origem e de todas as provas
   sintéticas. Rede storage interna sem portas publicadas, somente PG,
   transactor, peer e leitor nativo autorizado explícito. Rede client interna
   exclusiva de um peer e um JVM writer por IDs imutáveis. Node sem credencial
   SQL/Peer, acessa bridge autenticada em namespace privado. Peer real exige
   TLS com hostname verificável. Recusar containers/portas/mounts/redes/credenciais
   extras, Docker socket, host networking, privilégios e imagens divergentes.
3. Confirmar origem sem writer ativo ou sessão WhatsApp concorrente,
   autorização específica de cutover, backup imutável e importação verificada por
   leitor independente com histórico/estado/recibos/mapeamento opaco, IDs
   integrais e basis nativo do target. Nenhuma fixture ou contagem isolada é
   autoridade. Criar containers parados, verificar imagens/IDs/mounts e claim
   durável antes de liberar qualquer capacidade writer. Só depois de
   comprovação independente da posse física, emitir observação assinada.
4. A posse continua ocupada mesmo se o witness expira: fechar admissão,
   drenar sob supervisão, desligar/fence writer e peer exatos e negar
   credenciais de forma física. Reconciliar transações em voo via history/bases
   e recibos independentes. Não permitir sucessor ou fallback por timeout,
   marker, lock livre, simples health ou restart. A transição typed closure
   e uma eventual segunda geração precisam de implementação/testes/revisão
   separados. Não apagar o claim para liberar.
5. Rollback é outra operação protegida que reconcilia dados posteriores
   ao cutover; não reativar origem ou restaurar backup potencialmente antigo
   automaticamente. Sem prova, manter ambos congelados.

## Sequência de liberação, ainda necessária

A) Provas sintéticas HTTP, backup/restore de storage distinto e replay lógico
já executadas; B) controlador físico no staging sintético com negativas
de holder estranho, credencial concorrente, perda de witness, crash/commit,
closure/recuperação; C) export/import real somente por autorização explícita e
verificação independente; D) composição congelada, ensaio Node sem sessão
WhatsApp; E) nova autorização para parada da origem e corte final, clique do
proprietário, único writer e sessão exclusiva. Não há deploy automático.

## Preflight físico não assinante

O novo módulo `physical_topology.py` implementa a próxima fronteira local
**somente leitura**. Ainda não é controlador de autoridade. Vincula um plano
canônico ao hash do claim durável, host/boot, IDs integrais dos containers e
redes. Confere storage de produção separado, imagens e usuário imutáveis,
digest de comando/ambiente/mounts, credenciais por arquivo/role, rede privada
sem portas publicadas, limites, ausência de privilégio e reinício automático,
sem holders extras ativos **ou parados** com redes, mounts ou credenciais
sobrepostos. O leitor nativo permanece parado nestas observações estáveis.
Escopo explícito `prepared` (peer/writer parados) ou `active` (peer/writer
exatos ativos). Exige dois inventários locais coerentes e revalidação do
claim, incluindo PID/StartedAt/RestartCount e endpoints das duas observações, retornando apenas `TOPOLOGY_VERIFIED_NO_AUTHORITY`.

O adaptador futuro root usa somente `container ls`, `container inspect`, `network inspect`,
`volume ls/inspect` (driver local sem opções e mountpoint canônico) e
`info --format DockerRootDir` com raiz de dados fixa, IDs completos,
endpoint Unix local e saída/prazo limitados;
sem comandos de alteração. Não há CLI. Nenhum valor de ambiente, segredo,
identificador privado ou log bruto é retornado. Configurações reais jamais
foram consultadas neste incremento. Testes usam metadados sintéticos e
simulam o adaptador. O plano é estrito e requer futura validação com o
Compose real, sem flexibilização automática. Ausência de uma condição
exata ou caminho inseguro recusa.

**Ainda não comprova** isolamento do kernel/firewall/SSH/Docker group e
credenciais, source fence/closure ou importação efetiva, basis independente
contemporâneo, reconciliação de commits, renovação contínua ou lease exclusivo.
Esses verificadores independentes precisam existir e passar antes de qualquer
signer, real entrypoint, restart ou cutover. Em particular, a inspeção Docker
não prova que outro ator root autorizado não alterará a topologia depois da
leitura; o controlador deverá supervisionar isolamento efetivo e revogação.
Repetir o preflight ou ler a palavra "VERIFIED" nunca cria autoridade.
