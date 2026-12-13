# Odisseu A6: candidato de laboratório, não instalar

Alvo validado no ensaio: 0.23.1 / e9403a04715ca3ba6e7c67be638d805b262a6c6a. Base de execução anterior: 0.23.0 / ec0c73e. Este ZIP é código e resultado de laboratório, não kit oficial nem autorização operacional.

## Mudanças
- A entrada aceita literalmente /app/data/validated-release/control.json. Abertura via descritores com O_NOFOLLOW, diretório e arquivo verificados, JSON estrito, sem link ou alias, e o conteúdo do estado é vinculado à autorização. A entrada só constrói o driver mutável depois de a autorização passar e reservar.
- Driver novo exige o controle efetivo suspenso, sem atividade e com guarda mantida, independentemente da flag RELEASE_ANNOUNCER_ENABLED. O perfil legado segue com suas recusas. Os dois digests de build, versão, origem, prévia, backup, rollbacks, saúde, JVM escritora exclusiva e HOLD são checados antes da mutação.
- CLI resume e initialize-open usam o broker sem fallback. O broker valida exatamente o alvo, a trava compartilhada existente e a ausência de recuperação pendente antes de editar o controle. Ingress oficial não inicializa mais um controle ausente; recusa antes de criar diretório ou colocar intenção na fila quando o controle faltar ou estiver suspenso. Bootstrap e publicador não receberam rota nova de escrita.
- O verificador de produção requer evidência de cobertura das rotas de abertura nos runtimes ativos e de recuperação. Não há produção ligada a este ZIP; o backend de ensaio fornece essa evidência fictícia para o caminho positivo. Em produção seria preciso provar que a trava tem o mesmo inode para host e processos do Node (inclusive após recuperação), que a persistência da recuperação pendente é mantida pelo host autorizado e que não há versão legada com caminho de escrita desprotegido. Arquivos ready/recovery-pending e a montagem compartilhada não foram criados na VM.

## Medido e simulado
Rodaram 29 testes em Linux: 12 do host, 10 da transação, 3 do driver legado e 4 do ingress. Sistema de arquivos e modos, trava entre processos, execução local do broker e CLI, relógio de laboratório e OpenSSL com vetor Ed25519 público já existente foram reais. Foram simulados Docker, medições de produção (incluindo leitura dos IDs de imagem e relógio no caso atrasado), provas de recuperação e do backend do host, autenticação integrada, destinatários, recibo, fila e envio. Apenas os caminhos físicos do contêiner foram relocados nos testes.

## Repetir fora da VM
Em diretório temporário, com Python, Node, OpenSSL e unshare:
    unshare -Ur python3 -B lab_host.py
    unshare -Ur python3 -B lab_entry.py
    unshare -Ur python3 -B test-a6-node-reader-maintenance-docker.py
    python3 -B lab_ingress.py

O último teste roda como usuário normal. O primeiro usa processos separados para as tentativas de reabertura. Não requer conexão, chaves, Docker real ou permissões na VM.
