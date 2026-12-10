# Recibo de prontidão do executor de vínculo: v0.23.0

O recibo `odisseu-link-executor-readiness-v1` é independente da prova de
saúde. A entrada de observação do executor consulta a janela de origem pelo
plano selado, confirma as dependências canônicas de vínculo, valida os
artefatos da revisão exata e verifica por inspeção os IDs Docker imutáveis
de Node e JVM. Não executa importação, não consulta a fila e não inicia
outra janela. Ausência de qualquer evidência, divergência ou mudança de
origem invalida o recibo. A emissão não altera a trava, o diário, o plano ou
os contêineres em produção.

O transporte autentica via Ed25519 o corpo e a rota exatos, a identidade
inscrita, o timestamp e o nonce. A chave é própria do executor, distinta das
identidades do observador e do deploy. O recibo contém o SHA completo, a
versão, a janela/hash de origem e, para cada serviço, seu ID Docker e digest
da imagem; não tem digest de ZIP de artefato. No formato de imagens A6, o
digest do config Docker é o ID imutável. A validade é de 35 segundos. As
travas/autorizações operacionais continuam separadas.

O painel privado só libera a ação com os dois recibos frescos e
correspondentes: saúde das imagens da candidata e prontidão do executor.
O envio do pedido revalida ambas as evidências atomicamente. Recibos
assinados pelo observador de saúde não valem como prontidão, e o hotfix
não substitui a candidata. Os testes usam chaves e dados isolados.

A integração do ponto de entrada e do transporte do executor fica no
projeto privado do painel. Antes de ativação separada, é necessário
inscrever a chave pública do executor no painel e fornecer ao processo,
já autorizado, a chave privada correspondente e os adaptadores canônicos;
uma falha nesse provisionamento mantém a ação bloqueada. Nunca gere ou
publique evidência positiva a partir de fixtures ou resultados anteriores.
