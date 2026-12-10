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

### Bloqueio do artefato atual antes da importação

No overlay imutável `7c19c90`, o módulo do socket aceita somente
`8be1b91`. Uma consulta para `ec0c73e` é recusada pelo próprio Node.
O executor registra essa incompatibilidade a partir do código da
revisão exata e para antes de consumir a autorização ou importar
qualquer imagem. O cenário positivo de laboratório fornece uma
compatibilidade simulada, não uma confirmação sobre o ZIP atual.

Para uma etapa posterior: homologar um overlay oficial que aceite
`ec0c73e`, com novos pins de código e artefato, sem tocar na JVM;
inscrever somente os diretórios/montagens autorizados; e então
renovar a saúde, validar a origem e gerar bytes novos para revisão
humana no Mac. Não assinar o manifesto, um desafio, um recibo,
o payload antigo, ou um payload que nomeie o ZIP incompatível.
A verificação da assinatura de prontidão continua exclusivamente na
fase de vínculo, depois de a interface oficial estar funcional.
