# Odisseu A6 — kit de execução homologado exclusivamente para laboratório

**Não instalar na VM.** A entrada exata de produção continua negando execução
antes de chamar qualquer engine. Não há fallback para o driver legado, socket Docker
no backend ou seleção de driver pelo payload. Neste pacote a entrada isolada liga
o backend nativo a um engine Docker inerte. O estado de controle, saúde, recibos e
IDs internos do Docker nesse ensaio são simulados. As imagens OCI oficiais, seus
digests e a comparação de inodes no bind do runner são reais. O verificador
Ed25519 usa vetor público pré-assinado; o fluxo usa assinatura-fixture, sem criar
ou assinar uma autorização de produção.

O backend fixa os cinco perfis, preserva o contêiner legado intocado e verifica a
guarda de novo antes e depois de cada chamada de estado. Recuperação conhecida
só pode partir para a variante de rollback corrigida, previamente selada no
recibo, e nunca para o contêiner real legado. Operação incerta só deixa estado
consultável com marcador persistente; não repete nem limpa. Não executa anúncio.
O manifesto da topologia reserva a origem persistente da guarda, alvo readonly
do runtime e dois binds privados readonly distintos para socket e chave.

Programa fora de produção: testes de instalação em raiz descartável, recuperação
com SIGKILL, verificação real de sudoers, admissão, e 48 casos de leitura e contenção
nos quatro runtimes. As autorizações de instalação, assinatura e manutenção
não são concedidas por este kit. Não há conexão real com Docker ou a VM.
