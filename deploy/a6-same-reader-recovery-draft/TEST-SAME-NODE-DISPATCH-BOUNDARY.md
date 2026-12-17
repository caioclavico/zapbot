# Registro candidato para o dispatcher do Node de teste

A autorização tipada associa a identidade do host inscrito, tentativa, mesmo
objeto, imagem, definição persistente Docker, escopo não vazio, diário, sessão,
boot, nonce e janela de até 120 segundos à autoridade de teste. O livro de
registros do candidato usa lock e criação exclusiva. Não usa gravação parcial
como registro válido, rejeita reuso e põe a reserva durável antes da chamada.
Se o resultado for incerto, relê a evidência da mesma tentativa e não reenvia o
comando. Uma confirmação depende de observação independente, não da resposta
da chamada.

A inscrição e o observador de recuperação agora usam o mesmo digest para o
objeto, comando, definições, montagens e rede persistentes. Estado, PID,
endereço IP e identidade efêmera do endpoint não entram na definição.

Seis novas receitas de teste entram no catálogo: admissão inicial, vínculo de
unidade, opener e estágio do leitor como registros declarativos; e par OCI e
procedência do artefato de reversão, condicionados ao manifesto de papéis
assinado pelo emissor do laboratório e conferência dos layouts reais.
Nenhuma receita é uma permissão para drenar, remover sockets, iniciar o Node ou
emitir prova. O total é 22 das 35 receitas; 13 ainda não são admitidas.

O despachante continua candidato. O ponto de entrada real não inventa o
backend de atuação: sem serviço registrado, recusa com
same-node-official-recovery-dispatcher-not-registered. Não há emissão oficial,
registro na VM ou homologação systemd neste commit. A rota antiga não é usada
no laboratório. Nada altera os executores, guardas portáteis, launcher ou os
registros de produção.
