# Fonte e OCI nativos de teste

O leitor nativo espera um descritor herdado. A configuração anterior
excluía o leitor quando o pareamento por QR era permitido. A variante
separada habilita ambos somente no bootstrap da conta de teste, recusa
produção, bloqueia sendMessage, não executa descoberta que mostre IDs
e não reutiliza perfil de navegador. Os auxiliares nativos vêm do código
versionado. O parser local leu a fonte derivada; isso não é pareamento,
execução no systemd ou atestação da VM.

As três receitas adicionais registram contrato de fonte, identidade de
imagem e par OCI de teste. Elas exigem bytes OCI já observados, configuração
pelo digest verificado e recibo de fonte assinado pelo emissor do laboratório.
Não substituem fatos da VM nem herdam valores de produção. A conversão
offline para o Docker mais antigo mantém o digest da configuração e verifica
os diff IDs antes de escrever o arquivo de importação. O OCI original continua
sendo a entrada da procedência.

25 das 35 receitas estão implementadas no candidato. As dez restantes ainda
bloqueiam registro antes de unidades. O executor ainda não pode chamar o
dispatcher sem a autoridade de atuação registrada; nem o build local nem
o código publicado admitem produção.
