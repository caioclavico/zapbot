# Trava de escrita para o socket próprio do broker

O detector inicial recusa remover handoff.sock de um diretório que ainda
pode ser alterado pelo UID 1000. O candidato separado oferece uma etapa de
restrição temporária com a mesma identidade de diretório e modo 0700, mas
dono root enquanto a remoção é conferida. Isso tira permissão de escrita,
não concede acesso a mais processos; não muda a definição Docker.

Para admitir essa variante, a autoridade oficial de teste precisa confirmar a
saída voluntária do broker, a identidade dos descritores, a ausência de
escritores privilegiados não autorizados e a revisão do ciclo completo. A
operação escreve intenção durável antes de tocar no diretório, confere
novamente o endpoint e o kernel sob a trava e registra a restauração
observada. Se um resultado ficar incerto, não repete unlink nem restaura às
cegas. Os dois sockets residuais continuam no caminho anterior.

O teste novo prova a recusa sem autoridade revisada, antes de abrir ou
remover o socket. Nenhuma alteração no diretório da VM foi feita. Não há
autoridade instalada que observe esse ciclo do início ao fim.
