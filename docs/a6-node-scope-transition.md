# Ensaio: transição exclusiva do Node para a leitura de escopo

Status: preparação isolada. O artefato não é uma imagem oficial da
v0.23.0 e não está apto a ser importado por um executor de deploy.
Não abrir outra janela, não publicar plano, não trocar contêineres e
não acionar envio.

## Construção candidata

A base é o commit exato que já executa na VM,
`13dc135ad76feba54673ad77c4dd57b08cc653c6`. O preparo injeta apenas
o ponto de entrada da interface e o módulo do socket; verifica que o
leitor oficial de grupos tem os mesmos bytes nas duas revisões. O build
isolado produz só a imagem amd64 do Node, com a revisão do overlay
explicitada separadamente da base. O teste da imagem não inicia WhatsApp.
Registre o ID imutável, os hashes da origem e o checksum do artefato.

## Condições antes de qualquer execução

1. Adotar um procedimento oficial, testado e autorizado separadamente,
   que separe a identidade do Node da identidade da JVM e ligue as
   montagens privadas e o Node novo a uma nova prova de origem assinada.
   O formato atual usa um único `imageSha` para ambos, inclusive no
   registrador oficial; mudar só o digest não basta. Não reetiquetar a
   JVM nem editar o diário terminal para fazê-lo passar.
2. Ensaiar fora de produção o ciclo exato do Node, com sessão descartável
   ou fixture e rede de produção isolada. Usar apenas a manutenção do Node;
   nunca rodar dois Node sobre a mesma sessão, substituir o rollback
   retido, usar `AutoRemove` ou parar JVM/Datomic.
3. Comparar linha de base e plano de recuperação: identidade, saúde e
   montagens da JVM; os dois contêineres de rollback; sessão WhatsApp;
   lock e hold oficiais; fila e diário terminal. Montar só o diretório
   privado do socket e a chave exclusiva de consulta em leitura.
   Materializar apenas após autorização para a transição real e se
   houver uma forma validada de recuperar o serviço.
4. Em eventual janela autorizada, exigir saúde real do Node e duas
   leituras autorizadas iguais, sem anúncio e sem tocar na fila.
   Só então inscrever a origem nova e renovar a prova da v0.23.0,
   separadamente. O botão e as permissões do painel têm gates próprios.

O build isolado e o ensaio não criam uma nova origem, não são autorização
para produção e não contornam os gates atuais.
