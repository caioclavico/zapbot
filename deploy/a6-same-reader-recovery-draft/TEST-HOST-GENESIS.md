# Entrada de origem exclusiva de teste: candidato

O módulo orquestra uma entrada separada, sem modificar nem chamar o fluxo histórico `first_origin` para inscrever host vazio. Ele exige inventário previamente aprovado, os integrantes portáveis sem alterações, lock do backend protegido, prova de host vazio em systemd, plano e backup de teste aceitos, restauração isolada verificada e identidade Docker observada do mesmo objeto com anunciador desabilitado. Gera os três registros locais, sela seus hashes e permissões e exige releitura integral de ambas as unidades e do diário antes de autorizar o commit.

O candidato **não é um comando registrado**. O backend oficial ainda precisa implementar a observação independente do ambiente, o enrolamento de plano e backup pelo caminho oficial, o registro das unidades e a reversão. Não há fallback que aceite campos de um pacote como autoridade, instale arquivos manualmente ou reaproveite credenciais de produção. Não há alimentação a partir de inventário ou registros da produção neste commit.

Os três testes novos usam backend de teste em memória. Exercitam montagem dos registros, recusa de host de produção/inscrito, falta de restauração, cruzamento de ambiente e releitura incompleta. Não comprovam autenticação real do host, systemd, instalação, reversão, committed-kept ou recuperação. Não há parecer de portabilidade das demais guardas.
