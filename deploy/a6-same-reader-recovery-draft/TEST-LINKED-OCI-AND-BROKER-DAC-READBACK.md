# Leitura real na VM isolada

O build da variante Linux/amd64 usou o checkout nativo versionado, a receita
de imagem existente e as transformações de teste de protocolo e pathname.
Não copiou imagem, registro ou sessão de produção. O OCI novo foi importado
na VM e as 20 camadas e o digest de configuração foram confrontados com o
Docker daquele host. O backup aceito foi reaproveitado, sem novo ensaio.

Na VM, o processo real UID/GID 1000 sem capacidades conectou a um socket
descartável root:1000 0660 dentro do diretório root:1000 0750. Foram recusados
rename, unlink, chmod e o bind de uma entrada substituta. O socket
descartável foi fechado e retirado pelo próprio verificador. Não foi usado
o handoff.sock operacional e não houve entrega de descritor ao Node.

Foi feita a reinscrição do Node nunca iniciado e sem sessão. A conferência
releu 19 campos de configuração, 66 do host, 28 valores de ambiente e quatro
mounts, incluindo a montagem somente em leitura do diretório novo. A
manutenção persistente, seccomp, healthcheck, ausência de portas públicas e
anunciador desabilitado foram conferidos antes da retirada sem força do
objeto parado anterior. O Node novo permanece criado com PID zero.

Isso não prova pareamento ou continuidade real de dispositivo. A autoridade
do dispatcher e sua inscrição em systemd continuam pendentes. Não houve
execução de recuperação ou mudança de produção.
