# Autorização independente de instalação do Node de preparação

O domínio Ed25519 `odisseu-preparation-node-install-only-v1` autoriza
unicamente `install-preparation-node-only`. Não é um recibo nem uma
autorização de vínculo, deploy ou anúncio. O schema do vínculo v2
continua rejeitando esse domínio e continua exigindo saúde e prontidão
autênticas separadamente. Nenhuma parte do painel é modificada por este PR.

## O que fica vinculado

- SHA, versão, IDs/digests Docker de Node/JVM da **candidata** ec0c73e,
  hash do manifesto do #216 e digest dos bytes da prova Sigstore fresca.
- Identidades operacionais separadas: imagem do **Node de preparação**
  7c19c90, ZIP/overlay exatos e JVM preservada 13dc135 com o digest atual.
- Janela, plano e diário selados, HOLD, Datomic, inventário original,
  os dois rollbacks, configuração exata das duas montagens privadas
  e identificador único da tentativa.
- A autorização do operador vale por no máximo 120 segundos e não pode
  sobreviver à expiração da prova de saúde.

Prontidão não é um campo desse contrato. Aceitar uma autorização de
instalação não prova que a consulta de escopo funciona, e não permite
usar a assinatura do operador como se fosse a assinatura do executor.
O recibo real é emitido pelo executor do vínculo **depois** de verificar
a interface de leitura do escopo no Node preparado.

## O que a homologação cobre

O ensaio chama as mesmas validações de origem compartilhadas com o
executor. Substitui apenas o Node no modelo em memória, confere a
imutabilidade da origem protegida e usa, em diretório temporário,
o escritor append-once com fsync. A reserva ocorre antes do modelo;
uma falha posterior não devolve a autorização. O teste concorre duas
vezes pelo mesmo identificador e somente uma tentativa chega ao modelo.
Os verificadores criptográficos são representados por respostas de
teste; nenhuma chave ou assinatura real é criada.

`verify_with_enrolled_trust` liga o contrato à raiz Sigstore aprovada
e à verificação Ed25519 do operador inscrito, em modo destacado. Não
consome nem executa. Há agora uma função de host separada, `execute_install_on_host`, em
`scripts/a6_preparation_install_executor.py`. Ela usa o driver Docker
estreito, a trava oficial, o registrador de backup e diretórios
protegidos do host (não cria diretórios). Não foi instalada ou invocada
na VM. Nenhum CLI, timer, fila, rota web ou deploy legado a chama.

O ensaio de integração usa o controlador e o driver reais contra uma
API Docker inerte. A reserva durável acontece antes de `docker load`;
falha depois da reserva não devolve a autorização. A observação de
instalação tem outro domínio, não concede ações e não é um recibo.

### Perfil inscrito exclusivamente para o executor de instalação

O perfil `a6_preparation_artifact_ec0c73e.py` aponta somente para o
ZIP do [build oficial isolado](https://github.com/caioclavico/zapbot/actions/runs/48667121556),
artefato 16465915692, sobre o Node em produção `13dc135`. O executor
confere tamanho e SHA-256 do ZIP, SHA-256 do TAR interno, ID OCI,
digest da configuração OCI, revisão do overlay e os dois hashes de
código. O hash do artefato assinado na autorização cobre todas essas
identidades, não só o hash do ZIP.

O driver de preparação usa a revisão nova; a entrada v1 mantém os
pins e o driver originais. O ZIP antigo `7c19c90` é recusado pela
entrada nova antes de consumir autorização ou chegar ao Docker.
Nenhum desses pins muda a revisão candidata nem a JVM preservada.

A inscrição no **código** não provisiona a VM. O próximo passo exige
rever a origem, renovar a saúde, confirmar o provisionamento autorizado
do host e só depois gerar os bytes para revisão humana no Mac. O botão
continua exigindo os dois recibos reais; a autorização de instalação
não substitui nenhum deles.
