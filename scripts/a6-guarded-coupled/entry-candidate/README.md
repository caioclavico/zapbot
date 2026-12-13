Estes quatro módulos são fontes do candidato compatível, para revisão e testes isolados.
Não constituem entrada operacional da VM, não aceitam novos digests por si e não têm a autoridade
de instalar, provisionar, assinar ou suspender o anunciador. O entrypoint check-only publicado
fica em host_guard.py e o perfil separado é montado, testado e vinculado pelo CI.
