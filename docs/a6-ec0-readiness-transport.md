# Entrega privada de prontidão da candidata ec0c73e

**Somente código e ensaio**, sem janela de assinatura, publicação do Site,
registro ativo, alteração da VM, solicitação de vínculo ou deploy.

- `publish_after_install` é explícito e não tem entrada CLI, timer ou acesso
  à fila. O leitor oficial reconcilia o registro e o inventário, lê o escopo
  duas vezes e verifica a imagem local de cada serviço por tag e ID imutável,
  incluindo arquitetura e revisão exata. Não baixa, carrega ou inicia imagem.
- O publicador relê a prova Sigstore e exige prontidão válida por 35 s que não
  ultrapasse a prova. Envia somente o envelope de prontidão, o hash da prova e
  os bytes públicos de verificação ao destino fixo. O verificador local valida
  o resultado do assinador explicitamente fornecido contra o DER inscrito
  antes da entrega HTTPS; o transporte recusa redirecionamentos. O código não
  lê chave privada e não foi inscrito ou executado em produção.
- O painel rascunho recompilado verifica o bundle com raízes públicas TUF,
  cadeia Fulcio/OIDC, workflow/ref/commit hospedado, Rekor, timestamp e
  bytes da prova. Persiste o digest e o prazo verificado na mesma linha do
  recibo e repete a comparação com o ponteiro no SQL de inclusão da fila.
  Linha antiga sem digest, status do observador sozinho, ou saúde vencida
  não habilitam. O portão da janela e os controles preexistentes são mantidos.
- O caminho operacional das flags continua sendo a configuração protegida
  do Site, não o publicador; cada controle desligado foi testado em banco
  in-memory. Nenhum controle foi ligado em produção.

## Evidências e limites

72 testes direcionados de contrato v2, registro, adaptadores, imagens e
publicador. 10 verificações direcionadas no painel com transporte/escopo
simulados, incluindo a chamada do Worker com pacote gerado pelo fixture
Python e bandeiras testadas uma por vez. A prova histórica genuína
[da tentativa 4](https://github.com/caioclavico/zapbot/actions/runs/48657373196/attempts/4)
foi conferida criptograficamente no Node e no workerd local com
`nodejs_compat`: relógio histórico exclusivamente no teste, não em produção.
A origem, o corpo, workflow/ref/commit, imagens, validade das evidências e a
identidade simulada incorreta foram recusados. Nenhum recibo ou autorização
operacional foi assinado nem enviado.

O artefato do painel foi guardado separadamente para revisão privada, sem
incluir dados de ambiente, bundle histórico ou assinatura de operação.
SHA-256 do pacote de revisão:
`ef272457e92d15f2f65f9db62c905a1c9810224bdf0c9d4962019e0215a3011b`.

Ainda não abrir os dois minutos. Em etapa autorizada separada: confirmar
compatibilidade do Site, migrar seu D1 e publicar o painel privadamente;
verificar presença local das imagens candidatas exatas na VM; inscrever
explicitamente a entrega com a identidade real do executor e validar a
configuração oficial. O estado anterior da VM não tinha as duas imagens.
Nenhuma presença real é inferida dos fixtures Docker.
