# Perfil de pré-checagem do leitor da 0.23.0

O perfil fixa a imagem e o arquivo exatos do ensaio Linux do PR #240.
Confere a revisão de base, o manifesto, o índice OCI, a plataforma, o ID
da configuração e o usuário. Uma tag ou um build de outro SHA não
substitui o artefato. O ensaio anterior recuperou o Node original sem
sessão real, envio, JVM, Datomic ou fila.

A pré-checagem exige HOLD, JVM como único gravador ativo, o Node e a JVM
originais saudáveis, dois rollbacks distintos e retidos e preservação
das montagens atuais. Os únicos acréscimos previstos são um diretório
de socket novo e uma chave de consulta em montagem somente de leitura.
Não cria diretórios, chaves, autorizações, inscrições ou planos.
O modelo não alega ter homologado a montagem efetiva do socket.

O artefato é marcado como laboratório. Este perfil é leitura somente e
tem decisão de produção falsa explícita. Nem o executor histórico nem o
painel devem interpretá-lo como autorização de troca. Antes de avançar,
homologar a admissão no executor com o perfil exato (incluindo retomada),
verificar as duas montagens reais e preparar a autorização operacional
separada no procedimento oficial. Não reetiquetar a imagem para fazê-la
passar na regra antiga.

## Admissão da transação

O verificador novo é separado da autorização histórica e só retorna uma
decisão ao executor. A assinatura Ed25519 cobre a imagem, arquivo, origem,
backup, montagens e configuração, com validade máxima de 120 segundos.
Com a trava oficial mantida, exige duas medições iguais da origem e
recusa reuso conhecido, outra finalidade, troca de identidade e prova
vencida, mesmo se o artefato for o original. Não guarda chave privada.
Os testes do Linux usam uma chave descartável.

A interface não mede o host sozinha e não instala ou ativa a configuração.
Para produção, o adaptador oficial ainda precisa fornecer a medição real,
reservar atomicamente a transação antes de qualquer ação e inscrever a
observação após a troca. O teste e a cópia da imagem não substituem a
autorização operacional do operador.
