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
consome nem executa. **Não existe uma entrada de produção para esse
contrato neste commit.** Conectar o driver real e inscrever um ledger
protegido exigirá uma etapa separada. Só depois disso se devem obter
nova saúde, verificar novamente a origem e gerar bytes operacionais para
revisão humana no Mac. Não usar o manifesto do #216, um desafio de teste,
um recibo ou o payload antigo como autorização de instalação.
