# Homologação isolada do socket Unix por caminho

Aprovado no [runner Linux isolado](https://github.com/caioclavico/zapbot/actions/runs/48721289027), job `149768047803`. Os quatro testes rodaram com listener AF_UNIX nomeado real: o Node abriu apenas `announcement-scope.sock` no diretório privado inscrito no ensaio (0700; socket 0600), e o cliente Python conectou pelo caminho e comparou UID e PID do peer via `SO_PEERCRED`. Duas leituras estáveis passaram antes do provisionamento fictício, sem expor identificadores de grupos. O leitor ganhou uma verificação opcional de PID inscrito, usada no ensaio; o comportamento das chamadas já existentes não mudou.

Foram recusados antes da preparação: nome/caminho fora da inscrição do ensaio, PID diferente com o mesmo UID, UID diferente, chave errada, prova vencida e escopo divergente. Nenhum desses negativos criou registro candidato. No positivo, o registro novo manteve os bytes e o inode do plano da origem e o hotfix `2a840595…` no papel de rollback; o Node de preparação `18f55620…` não virou rollback.

O plano de stage sintético emitido após as duas leituras pelo socket por caminho (artefato `16490521441`) teve SHA-256 `010f40105ccefb72680b9991aa35cde942a21872e06e1c05ebf477c8ebd7b102`, idêntico byte a byte ao fixture reproduzido para o v59 local. No Worker v59 com SQLite efêmero, stage e activate repetidos após perda de resposta mantiveram um único vínculo simulado e zero autorizações de deploy. São duas etapas isoladas com o mesmo plano verificado, não uma sessão do painel publicado.

**57 testes aprovados**: 4 por caminho no Linux, 44 Python e 9 do v59 local. A saúde/Sigstore e a identidade do painel foram modeladas. Apenas HMAC local com chave fictícia foi usado no socket; sem assinatura, segredo operacional, novo recibo ou IDs de grupos no artefato.

Não houve acesso à VM, à fila real ou ao painel publicado. Nenhum serviço foi ligado e nenhuma configuração, imagem, janela, trava de produção ou plano no host foi alterado. A homologação não instala o adaptador nem registra a candidata no host; o provisionador legado permanece inalterado.
