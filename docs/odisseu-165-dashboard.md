# Issue #165: Control Center e Pokemômetro

O dashboard usa um listener dedicado no processo Node existente. Não cria outro contêiner,
sessão WhatsApp, banco de jogo ou writer Datomic. A única leitura de Pokémon é o snapshot
periódico autenticado do bridge JVM; abrir ou atualizar uma página nunca dispara consulta ao
Datomic, descoberta de grupos nem acesso ao WhatsApp.

## Endpoints

| Rota | Acesso | Fonte |
| --- | --- | --- |
| `/admin` | Página; dados exigem credencial dedicada | Node |
| `/api/admin/metrics?period=24h\|7d\|30d` | Bearer; `401` ausente, `403` incorreto | Agregados da telemetria; amostras do monitor de recursos; snapshot Pokémon |
| `/pokemometro` | Público | HTML leve, sem código/serviços de terceiros |
| `/api/public/pokemometro` | Público, somente agregados | Snapshot JVM filtrado novamente no Node |
| `/v1/pokemometro/snapshot` | Apenas ponte privada; Bearer da JVM | Leitura canônica do Datomic |

Com o serviço de métricas ativo, `!pk pokemometro` e `!pokemometro` exibem os
agregados diretamente no WhatsApp: treinadores, Pokémon registrados e capturas
confirmadas. A contagem de treinadores não é uma métrica de atividade; capturas contam
apenas os registros confirmados disponíveis. Valores indisponíveis não viram zero.
Os comandos leem o resumo em cache sem consultar a JVM a cada mensagem nem alterar o jogo.
A página pública `/pokemometro` não é necessária para usar o comando. Se
`ODISSEU_POKEMOMETRO_URL` apontar para a página pública via HTTPS, o link aparece só
no rodapé. Sem URL válida, os números continuam na mensagem. A versão inicialmente
identifica o pacote Node.

## Segurança e disponibilidade

### Operação privada, sem publicar site

No modo administrativo exclusivo, o Node atende apenas painel, assets e API
administrativa no listener existente publicado em loopback (3003 no host).
Acesse via encaminhamento local do SSH; não abra porta no firewall. O comando
no WhatsApp continua retornando os agregados sem URL, e as duas rotas públicas
web retornam 404. O token administrativo não vai em URL.

A janela manual oficial aceita `A6_PRIVATE_DASHBOARD_PROFILE` apontando apenas
para `$HOME/.odisseu-private-dashboard/config.json` (diretório 0700, arquivo
0600, sem links). O JSON comporta duas chaves de 32 bytes em hex, diferentes:
`adminToken` e `telemetryKey`. A entrada materializa apenas as configurações
permitidas em tmpfs; não altera portas, volumes ou sessão WhatsApp. Não comite
o perfil ou os tokens. A telemetria nova mantém agregados por 30 dias e não
reconstitui períodos anteriores à ativação.

- O listener é desligado por padrão. Em contêiner, bind interno só com configuração explícita
  de proxy TLS e publicação em loopback no host. Não exponha 3001, 3002 ou 18090 na Internet.
  O proxy publica **somente** as rotas da tabela, exceto a rota JVM, e assets estáticos conhecidos.
  Use o proxy TLS já existente, com HTTPS obrigatório no cliente e operações administrativas
  restritas por firewall/rede privada adicional quando disponível.
- Guarde tokens de administração, ponte e manutenção separadamente. Não passe tokens no URL,
  nem persista no navegador; o frontend mantém o token administrativo só em memória. Não
  coloque eventos, telefones, ids, nomes de grupos ou conteúdo de mensagens em logs ou labels.
- O portão do dashboard aplica limites globais em memória, sem registrar IPs. No proxy
  existente pode-se aplicar proteção adicional por IP conforme a política de privacidade.
- `null` significa ausência de cobertura, não zero. `lastUpdated` é o horário da coleta,
  `stale=true` sinaliza falha na coleta ou idade além do limite de frescor. A renovação normal
  é assíncrona, com tolerância de dois minutos após a cadência de cinco minutos. Sem amostra útil ou em
  expiração prolongada, a API pública devolve `503` com campos indisponíveis. Contagem de
  capturas reconhece somente eventos canônicos retidos; não é uma estimativa histórica.
  O WhatsApp usa o rótulo “Capturas registradas” e avisa apenas se os dados estão desatualizados.
- Snapshots não devem ser comparados a contagens de processo se a janela, as entradas do comando
  ou as flags de instrumentação forem diferentes. O uso de CPU de processo tem 100% por núcleo.

## Homologação e migração

O [modelo histórico de overlay do dashboard](../archive/docker/dashboard-staging-overlay.yml.txt) foi arquivado em formato de referência, sem alteração dos bytes. Para reproduzir o laboratório antigo, recupere o arquivo no caminho original `deploy/dashboard/compose.staging.example.yml` em um checkout isolado e autorizado; não é a receita para o novo Contabo. Use **ambiente separado** em conjunto com o processo oficial de laboratório. Antes de subir, valide nomes, imagem por digest,
volumes e mounts de staging, sem reaproveitar diretório de sessão WhatsApp live. Não
aplique este overlay na VM produtiva. Na promoção, incorpore as opções ao processo oficial
com hold, backup quiescente, restore auditado, homologação e rollback. Nunca altere o
runner de produção para expor `/diagnostics` ou a ponte JVM.

O volume de telemetria é independente do estado canônico no sentido lógico, mas permanece
no mesmo disco se o provisionamento não o separar. Para migrar, copie-o como parte de um
backup quiescente, protegendo a chave de pseudonimização fora do repositório. Sem a mesma
chave e sem o snapshot de telemetria, não declare continuidade de cobertura. O jogo deve ser
recuperado pelo procedimento de Datomic e sessão existente, nunca por esses agregados.
Consulte também [a auditoria e o plano de migração](odisseu-165-latency-migration.md).

## Verificação isolada

```sh
node --test test/odisseu-dashboard.test.cjs apps/odisseu-dashboard/dashboard.test.cjs
```

O teste de concorrência local usa respostas controladas para provar que 48 visualizações não
criam chamadas adicionais à ponte. Isso não é uma medição antes/depois do Odisseu em produção.

### Cobertura da telemetria

Usuários ativos são pessoas com identidade telefônica normalizável que acionaram uma rota
de comando reconhecida e autorizada, mesmo se um argumento foi rejeitado pelo módulo.
Identidades não resolvidas, como LIDs sem equivalente confirmado, reduzem a cobertura.
O total histórico observado é estimado e acompanha o início da coleta. Grupos conectados e
alcance são estimativas a partir do cache WhatsApp, com data e limites da cobertura; a soma
de membros pode incluir sobreposições e não é alcance único. A coleta não força sincronização.
O RPS interno conta requisições Node de saúde/ops separadamente do RPS de comandos. O tráfego
de ida ao bridge é outro contador. Os subtempos separados de leitura/transação JVM e as séries
de GC da VM não estão demonstrados por essas métricas.

`node scripts/benchmark-odisseu-telemetry.cjs 100000` mede overhead local de instrumentação
por lote. O ambiente inicial (Node 24) mediu cerca de 9,6 µs na mediana, 30,8 µs no p95 e 49,0 µs
no p99 de overhead pareado por comando sintético; os percentis são entre médias dos lotes.
Não é um benchmark do WhatsApp, do Datomic ou da VM.
