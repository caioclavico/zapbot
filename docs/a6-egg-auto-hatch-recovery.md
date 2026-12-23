# Recuperação automática de ovos (issue #260)

O nascimento automático continua condicionado a `ADVENTURE_AUTO_HATCH=true` na JVM e à meta de PI persistida no ovo. Tempo decorrido, sozinho, não concede PI nem cria Pokémon.

- Na mesma transação que concede PI, a passagem para pronto já enfileira `egg-auto-hatch:<eggId>`.
- O sweeper existente do gameplay, protegido pelo gate de manutenção, recupera em lotes de até 32 ovos prontos sem evento ou com ACK legado sem nascimento. Não altera PI, incubadoras, save nem coleção. A chave do evento é estável e as revisões do ovo/fence são verificadas.
- O endpoint privado de eventos preserva o save carimbado e deixa eventos de ovos prontos para outro save ou grupo bloqueado pendentes sem ocupar o lote de entrega. Ao voltar ao save de origem ou desbloquear o grupo, a entrega pode prosseguir.
- O Node revalida o save/fence e as autorizações antes de agir. Uma falha de ovo não bloqueia ovos independentes; os demais eventos de sistema preservam a ordem do respectivo grupo. O ACK é feito após aceitar a entrega; ovos já chocados recebem ACK silencioso, sem outro Pokémon.
- Coleção cheia mantém o resultado fixado em `delivery-pending`, com o fluxo existente de liberar espaço e usar `!pk chocar`. Não há concessão duplicada nem novos sorteios.

Na próxima homologação, confirmar a flag efetiva no container JVM e reproduzir o fluxo com PI atingindo a meta. Testes locais usam Datomic descartável, o timer real da bridge, HTTP autenticado e WhatsApp simulado; não enviam mensagens reais.
