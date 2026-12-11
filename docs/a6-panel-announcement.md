# Anúncio da release pelo botão A6

O SHA da master, os dois digests de imagem e a prévia aprovada fazem
parte da audiência OIDC do modo com anúncio. O modo sem anúncio mantém
a audiência anterior. Uma prova não serve para o outro modo.

Antes de disponibilizar a opção de anunciar no painel:
1. Homologar e instalar a geração administrativa correspondente. A VM
   precisa ter o plano automático e a conta do App inscritos.
2. Inscrever no host a aprovação da revisão imutável, com o texto
   exato da prévia, seu digest e os destinatários verificados. A política
   privada `panel-approved-announcement.json` no diretório operacional
   de release deve ser root-owned, não gravável pelo operador e nunca
   publicada no GitHub, Site, logs ou resposta de diagnóstico. A
   identidade do grupo continua sujeita à lista de ativos e às
   preferências reavaliadas pelo Node no envio.
3. Validar a inscrição e a disponibilidade do plano sem iniciar o deploy,
   e só depois publicar o par SHA/prévia inscrito no painel. O usuário
   precisa ver a prévia exata antes de confirmar. Para uma versão que
   exige anúncio, mantenha a opção sem anúncio bloqueada.

Uma opção sem aprovação, com aprovação divergente ou sem escopo válido
não inicia a janela. Após a execução oficial, a intenção só é colocada
na fila com o recibo da versão e com a proteção restaurada. Se o
recibo ou o envio não forem confirmados, reporte anúncio pendente;
não repita a troca nem reenvie um resultado incerto.
