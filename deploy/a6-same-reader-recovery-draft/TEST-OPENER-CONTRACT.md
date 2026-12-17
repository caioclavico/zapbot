# Opener do ambiente de teste: contrato de geração imutável

A unidade de teste é renderizada de maneira canônica para o caminho imutável da própria geração inscrita. O caminho é derivado de ambiente, inscrição, catálogo de bytes portáveis, implementação e hash do diário; a unidade por sua vez é selada no manifesto assinado. O executável selado do opener não foi alterado. Antes de qualquer escrita de unidade, o registrador confere catálogo completo e esta unidade byte a byte, ambiente, geração, hash do executável, diário e sessão, além do aceite de teste e do Node observado. Um hash assinado não permite trocar caminho, acrescentar comandos systemd ou usar o caminho legado.

Os ganchos de teste exigem geração instalada, vínculo ao diário exato, reserva assinada de sessão, `InvocationID` do systemd, boot e ausência de contêiner dependente; na partida recusam endpoints residuais. Na saída exigem reserva da parada da mesma tentativa, PID observado que já saiu e resultado normal ou SIGTERM, sem registrar SIGKILL. A unidade não reinicia ou força parada. Esses testes de código não substituem a execução em systemd e o despacho protegido da recuperação.

## Impedimento medido no pacote de origem

A leitura do catálogo e do painel de produção confirmou, sem divulgar valores, dois vínculos além dos três registros de ambiente já separados:

- `guarded/operational-baseline-approved-text.txt` é byte a byte igual ao texto de anúncio aprovado no painel de produção. Não é portável sob a regra de não copiar estado de produção.
- O mesmo identificador da mensagem de aprovação do painel está embutido em `guarded/official_operational_baseline.py`. O hash do conteúdo aprovado é fixado por esse módulo e por `guarded/enrollment_profile.py`, `guarded/first_origin_scope_stage.py` e `guarded/promoted_scope.py`.

O launcher e os três executores foram verificados à parte; não foram alterados. Entre as 69 guardas pretendidas, a conferência local encontrou 64 equivalências exatas, sem declarar portáveis os arquivos com vínculo acima; cinco ainda não tinham correspondência local exata. Exportar o texto ou o identificador da aprovação não é admissível; removê-los ou reemitir qualquer uma das 69 viola o selo solicitado. Nenhum pacote, registro de unidades, ativação ou reversão em systemd foi executado. A VM de teste segue desligada e isolada, e o aceite real anterior do backup de teste foi preservado. O fluxo antigo, o opener e o vínculo de produção ficaram intocados.

O sandbox de rede permanece fechado para o opener. O hook verifica um fato local raiz atado ao boot, emitido pelo registrador após a consulta real de metadados; verifica também DMI, machine-id, hostname e a inscrição assinada. Não consulta metadados pela rede no namespace do opener nem aceita outro boot sem nova observação oficial. Este predicado passou em fixture. A execução dos ganchos sob systemd e o sandbox real ainda não foram homologados.
