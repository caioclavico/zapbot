# v0.23.0 publicada em produção

- Janela oficial: `odisseu-v0230-ec0c73e-20261211`, concluída em 11/12/2026 UTC.
- Revisão da `master`: `ec0c73ed3d3ca0045322d37bc89b7b05160ea2da`. [CI da master](https://github.com/caioclavico/zapbot/actions/runs/48743788884) aprovado. O gatilho legado pulou a troca com hold ativo; a publicação usou a janela oficial supervisionada.
- Plano oficial validado: `216c11c9c3e632a914e78665c0aa48eadb3e5ccaf7ae88c33d0939bea3275335`.
- Node e JVM na revisão da candidata, saudáveis e em fase `open`. WhatsApp `READY`; o runner concluiu `validate_game`, sem bloqueios.
- Backup frio novo validado e restaurado em isolamento. Manifesto do backup coincide com o restore: `a9c3f71d807ae474999777498bb35c1884b143e6cb8abaa1c48eeeb81a63da23`. Não houve restauração no Datomic live.
- Node e JVM do hotfix `13dc135` preservados como rollback parado e verificado. Hold confirmado como `true` depois do deploy.
- A janela não disparou anúncio. A publicação não dependeu do novo botão, que ainda não é o gatilho em produção.
