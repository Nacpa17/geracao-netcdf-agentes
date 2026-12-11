# Respostas do 7B treinado (ficha-7b)

As 17 respostas que o 7B treinado deu nos 13 formatos, no SDumont2nd em 09/12/2026, com os
pontos de controle e até 3 tentativas: `benchmark/` (7 formatos) e `novos/` (6 formatos que os
detectores não viram). Uma pasta por formato, uma resposta por tentativa, na ordem.

A rodada na GPU (H100) e a rodada só na CPU deram exatamente o mesmo texto nas 17 respostas.

Refazer sem o modelo, em qualquer máquina (dá 7/7 e 4/6):

    python -m geracao_netcdf.bench --modo ficha --conjunto novos --max-iteracoes 3 \
        --llm roteiro:benchmarks/geracao/respostas_ficha-7b/novos

O teste `tests/test_respostas_do_7b.py` faz isso nos dois conjuntos. Se ele mudar de resultado
sem mudança na ficha ou na conferência, a diferença é da máquina (sistema, versões de numpy e
pandas), não do modelo.
