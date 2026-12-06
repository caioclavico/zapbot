# Retenção de transporte de releases A6
A cada pacote, a VM pode manter o arquivo compactado de transporte e as
camadas importadas de Docker simultaneamente. O TTL cobre **somente** o pacote
de transporte que já foi usado, não as imagens nem os dados.

- Criar `/var/lib/odisseu-a6/release-cache` como root, modo 0700. O stage
  aprovado da transferência deve ficar em um subdiretório root:root 0700
  com nome `<SHA completo>.<sufixo aleatório>`. Copiar os arquivos verificados
  para lá sem links, preservando a validação dos hashes do procedimento oficial.
- Executar a importação, instalar o kit e passar o preflight do plano oficial.
  Somente após essas três etapas e quando o stage deixou de ser necessário,
  executar `a6_release_cache_ttl.py --seal-after-import-and-preflight <stage>`.
  O selo vincula a idade e as identidades exatas dos arquivos. Nunca selar por
  idade ou nome, nem antes de confirmar o fim do uso operacional do stage.
- Sem argumentos, o script só contabiliza o que expiraria. `--apply` restringe
  a limpeza às cópias seladas com pelo menos 24 h, sem alterações. Para
  congelar um stage, criar `.pin` antes de executar a varredura. Operações
  sobre um stage já selado devem respeitar o mesmo `.lock` do cache.
- Instalar as duas units como um par somente após validar a listagem em modo
  relatório. O timer diário não toca em backups, Docker, sessões ou diretórios
  legados. Não executar `docker system prune`, não apagar volumes por idade
  e não mover arquivos antigos para a área nova só para expirá-los.
- Inventariar em separado imagens, caches de build, volumes de laboratório e
  backups. Imagem ativa, rollback atual, imagem de plano ainda elegível e
  backup verificado não expiram pelo timer. Cópias históricas sem comprovação
  de uso encerrado precisam de auditoria e decisão separada.
