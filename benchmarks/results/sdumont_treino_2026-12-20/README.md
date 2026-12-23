# 2ª rodada de treino do modelo da ficha (SDumont2nd, job 885948, 20/12/2026)

Código da versão 1.8.0, uma H100, 1h18. 3000 exemplos sintéticos, 1083 deles de correção; Qwen2.5-Coder-7B com LoRA, 713 passos.

- `comparacao.md`: todas as rodadas, formato por formato. `*/resumo.md`: cada uma em detalhe.
- `treino.log`: a perda do treino e da validação. `logs/`: o log do job e o estado dele no Slurm.
- `tentativas.tar.gz`: o pedido, as respostas do modelo, as fichas e o retorno de cada tentativa.
- `refeito.json`: as mesmas respostas refeitas sem GPU, só com o modelo (dá o resultado do SDumont) e com o agente completo da versão 1.9.0. Para refazer: `python scripts/refazer_respostas.py benchmarks/results/sdumont_treino_2026-12-20`.

A análise está em [`docs/ficha.md`](../../../docs/ficha.md#a-2ª-rodada-de-treino-sdumont2nd-20122026).
