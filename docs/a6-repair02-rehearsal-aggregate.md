# Inspeção agregada para ensaio de migração (repair02; sem exportação)

**Código administrativo para revisão. Não instalar, executar ou coletar dados
reais sem autorização específica.** É uma etapa de medição, não migração,
backup de release, auditoria semântica, reparo ou publicação. Não modifica o
Datomic vivo nem dá autoridade a outro programa. O ensaio completo de
transferência/autenticação/importação continua separado.

## Escopo fechado do incidente

- Baseline operacional seq14 exata, SHA
  `b5bac8f0fefe37303806ab5938aa81fbbc7bce5dc89559820d0e9a270fdf770a`.
  Exige recibo root de fechamento **sem escrita**, nenhum reparo aplicado,
  histórico seq13 verificado, 0.24.0 saudável, HOLD ativo, locks originais,
  checkpoint histórico e nenhuma operação de recuperação concorrente.
- Única origem: `/var/backups/odisseu-a6-repair-apply/repair-apply-0241-20261225-02/restore-isolated`,
  ligada ao recibo físico SHA
  `cfad3ce9b62c0e41790afb02a129e9a3c603d3c79d1b9ef61c04f4667f370e19`.
  O helper existente comprova o manifesto e **as duas cópias** (data e
  restore-isolated), a claim, intent, testemunho frio e fechamento original.
  É a cópia anterior à tentativa de reparo, **não** a base atual após
  gameplay retomado. Preserva ambos os originais e recusa qualquer alias,
  montagem sobreposta (inclusive container parado) ou handle aberto a eles.
- Imagem JVM local preexistente fixada ao digest 0.24.0
  `sha256:8ffe2daf211b68d10c3e4d0f0725a81894d369b5310e7191c69d98560ee3c3b8`;
  sem pull. Somente root, mesmo host e pacote ativo validado. Não amplia
  sudoers. Origem/pasta/DB/URI/chave não são argumentos configuráveis.
- Preflight mede espaço (bytes da origem + 1 GiB livres) e memória
  (`MemAvailable>=3 GiB`), revisa todos os recibos sem criar claim, cópia
  ou container. Recusa qualquer pasta temporária/tarefa anterior incerta.
  Depois de autorização da inspeção, claim exclusiva antes da cópia;
  raiz 0700 e terceira cópia descartável, nunca a origem original montada.
  Container sem rede, sem portas/secrets/socket, rootfs RO, volume implícito da imagem mascarado por tmpfs inerte de 1 MiB, apenas a
  terceira cópia gravável e código exato montado RO; 2 GiB RAM e swap cap,
  1 CPU, 256 PIDs, heap de 1.25 GiB, timeout de cliente 600 s. Logs
  desabilitados e saída capturada limitada a 64 KiB, nunca salvos dados
  brutos. Tempo de preflight/cópia e verificações é adicional ao timeout;
  não há pausa nem reinício do bot. Locks administrativos permanecem
  ocupados durante observação. Não exija silêncio do gameplay por
  parada; se um gate saudável não puder ser observado, recuse.
- A referência independente de bootstrap é um **novo banco Local persistente**
  sintético, com storage em diretório novo 0700 no tmpfs privado de `/tmp`
  (256 MiB), criado atomicamente, sem apontar para a fonte ou volume do host.
  A imagem/engine é a mesma pinada. Esta é a única criação de banco no
  código. O CI anterior recusou o bootstrap de referência :mem; a prova
  sintética Local 1.0.301 demonstrou que :mem e persistente têm schema/basis
  iguais, mas log nativo distinto. Duas referências persistentes independentes
  têm igualdade exata; nenhuma normalização de entidades ou timestamps. A terceira cópia usa somente o cliente Local em caminho fixo
  e conexão a `core` existente, sem ensure-db!/transact/repair. Compara
  bootstrap log+schema completos, deriva primeira tx de aplicação,
  verifica basis imutável e duas paginações independentes de tx-range,
  atuais/históricos. O resultado informa contagens, t de janela,
  compromisso agregado, categorias opaque **não verificadas**. Não
  reescreve strings ou identifica EIDs. Preserva a divergência XP;
  não infere auditoria semântica do fechamento NO_WRITE.
- Se a prova falhar/tempo esgotar ou container incerto, **não repetir**:
  preserva claim, cópia e estado. Se resultado válido, selo privado
  vinculado a versão do admin kit, hashes dos três scripts, fonte/corpo
  agregado. Recuperação de recibo existente verifica novamente a fonte,
  locks, runtime, claim e ausência do container, não lê/repete a terceira
  cópia. A terceira cópia também fica retida até decisão posterior.
  Todas as autoridades (snapshot, rollback, repair, release, export,
  migration) são explicitamente falsas.

## Exemplo somente para uma futura decisão autorizada

O pré-flight e inspeção são comandos root separados de cada um dos
comandos de reparo; nenhuma capacidade nova de sudo ou automação de deploy.
O código só permite a autorização exata que vincula a janela, baseline e
recibo físico. A aprovação futura deve distinguir:

1. Instalar o pacote administrativo revisado, sem alterar runtime/HOLD.
2. Executar, de forma somente leitura, o pré-flight da **cópia existente**
   (sem nova claim, custo de infraestrutura, snapshot ou parada).
3. Somente se todos os gates passarem, uma única inspeção agregada com
   terceira cópia privada e executor local temporário, sem exportação,
   e sem comunicação de registros/PII. A cópia ocupava aproximadamente
   213 MB no testemunho anterior; deve medir o estado real antes de copiar,
   não assumir tamanho/tempo. Resultado agregado pode permitir dimensionar
   o ensaio futuro; não equivale a migração nem autoriza leitura de outras
   cópias.

O próximo ensaio de transferência de dados privados exige outra decisão:
exportador autenticado com fragmentos/prova completa, política de
destinatário/chaves, storage segregado, replay nativo e verificação RO
independente no Pro. Não use o resultado de agregados como prova de
equivalência entre índices ou de interpretação de valor opaco. Não reaplique
o reparo ao vivo; eventual correção no destino e cutover são decisões
separadas, com preservação de rollback e um único escritor.

## Testes (exclusivamente sintéticos)

- `python3 -B scripts/test-a6-rehearsal-aggregate-host.py`: mock de provas,
  mounts, claims, autorização, destino, comando e resultado; nunca chama
  Docker nem abre banco de produção.
- `clojure -J-Xmx1g -M scripts/test-a6-rehearsal-aggregate.clj`: Local real
  em :mem e storage persistente, bootstrap independente nativo, schema/ref/retract,
  mudança de basis, recusa de origem/DB incorretos e de referência de backend
  incompatível, e wire agregado do entrypoint persistente. A construção da
  nova referência só pode criar DB sintético separado e privado, nunca a fonte.
- Fixture Linux já existente no CI de imagem sem deploy testa também o
  comando real com storage sintético persistente, máscara do VOLUME e
  referência persistente separada em tmpfs; aguardar o resultado oficial (não foi executado
  localmente).
- Teste do bundle administrativo e CI existentes comprovam inclusão dos
  arquivos exatos. Sem alteração de árvore runtime ou de Compose.
