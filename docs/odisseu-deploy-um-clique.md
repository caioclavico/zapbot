# Publicar Odisseu pelo botão do Mac

O aplicativo **Deploy Odisseu** é uma interface para a janela oficial A6. Ele não faz merge, não aceita um SHA arbitrário vindo da internet e não instala permissões de produção no GitHub. Ainda é necessário preparar o release (CI, entrega, rollback, plano da janela e espaço) antes de disponibilizar o botão.

## Uma vez por Mac

A partir de uma cópia de código revisada, execute `bash scripts/a6-install-mac-deploy-button.sh`. O aplicativo fica em `~/Applications/Deploy Odisseu.app`. Pode ficar no Dock. O ícone mistura uma Pokébola com uma rosa dos ventos, e o painel usa vermelho, azul-marinho, creme e amarelo para indicar estado sem depender só de cor. A instalação requer macOS 12 ou superior e as ferramentas de linha de comando do Xcode (Swift). Use a mesma conta do Mac que já opera a janela A6.

## Preparar o botão de um release

Após a preparação oficial, o operador (não o usuário que clicará) registra o lançador da janela validada:

```sh
python3 -B scripts/a6_mac_deploy_button.py prepare \
  --launcher /tmp/<lancador-da-janela>.command \
  --sha <sha-completo> --window <id-da-janela> --label '<escopo>'
```

O código copia o lançador para uma pasta privada e fixa o hash. O menu de deploy mostra a revisão e o escopo. Clicar **Fazer deploy** é a confirmação explícita que substitui a digitação; Cancelar, fechar o diálogo ou deixar o prazo vencer não abre janela. Não preparar um release anterior por cima do próximo sem confirmar o plano/estado da VM.

## O que não muda

- A preparação e a janela continuam verificando HOLD, CI, as duas imagens, espaço, backup, restauração isolada, saúde e rollback. O aplicativo não muda HOLD, não acessa o Datomic diretamente e não remove backups.
- O aplicativo só passa a confirmação para o prompt exato do lançador oficial fixado. Sem essa autorização local ou com a saída inesperada, falha sem confirmação. Não chama `expect`, não usa senha, não roda no GitHub Actions e não tenta de novo sozinho.
- O painel acompanha as etapas observadas no diário oficial da janela por SSH somente leitura. Não inventa porcentagem nem declara sucesso sem recibo. A janela não é interrompida ao minimizar o painel. O resultado aparece no final e o botão Abrir log localiza o arquivo privado. Uma falha depois da confirmação não deve ser repetida sem verificar o recibo e a saúde da VM.
- Se macOS não conseguir abrir o diálogo ou se a rede do Mac estiver indisponível, a janela não é confirmada. O fluxo não promete deploy pelo iPhone.

## Validar antes do primeiro uso real

`python3 -B scripts/test-a6-mac-deploy-button.py`: ensaio de PTY sem credenciais ou VM; testa autorização exata, cancelamento, arquivos adulterados e prompt incorreto. No Mac, instalar e abrir o binário do app com o argumento `--demo` para visualizar as etapas simuladas, sem acessar a VM. Depois testar o diálogo e o lançador com uma janela simulada. Testar o primeiro release real somente com a sua autorização explícita pelo botão e acompanhar o recibo A6 e WhatsApp após a janela.
