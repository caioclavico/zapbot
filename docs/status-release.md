# Versão e novidades no `!status`

A versão exibida representa o pacote Node instalado, não a revisão mais recente
do GitHub. O comando lê o `package.json` e o `CHANGELOG.md` distribuídos com
a imagem. A seção numerada deve coincidir exatamente com a versão do pacote.
Cabeçalhos de próximas versões, tabelas de deploy, outras versões e tags
históricas não formam as novidades atuais. Em caso de rollback, a imagem anterior
traz a própria versão e suas notas. Se o histórico da versão não existir ou
for ambíguo, o status continua a mostrar as métricas e avisa que as novidades
estão indisponíveis. Não há acesso à rede nem credenciais usadas pelo comando.

## Ao preparar uma nova versão

1. Atualizar a versão em `package.json` e `package-lock.json`.
2. Adicionar a primeira seção numerada no `CHANGELOG.md` com essa mesma versão,
   uma só vez, e bullets em português descrevendo as mudanças para os usuários.
   O histórico de produção e os detalhes operacionais permanecem separados;
   não colocar dados pessoais, credenciais ou segredos nas notas.
3. Executar `npm run verify:release`. O teste recusa versão divergente ou notas
   ausentes/ambíguas; `npm run build` executa a verificação automaticamente
   inclusive no build da imagem Docker.
4. Confirmar as notas no `!status` de homologação antes de publicar. Notas longas
   têm resumo limitado e apontam para `!pk novidades v<versão>`.

A validação verifica a correspondência estrutural; a lista de mudanças precisa
ser mantida no changelog ao preparar a release.
