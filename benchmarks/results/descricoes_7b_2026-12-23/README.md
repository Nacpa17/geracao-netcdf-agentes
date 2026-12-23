# O 7B sem treino como segundo leitor da descrição (23/12/2026, versão 1.12.0)

Qwen2.5-Coder-7B-Instruct, pesos oficiais sem treino, em 4 bits ([OpenVINO/Qwen2.5-Coder-7B-Instruct-int4-ov](https://huggingface.co/OpenVINO/Qwen2.5-Coder-7B-Instruct-int4-ov)), sem sorteio, numa CPU de 2 núcleos. A análise está em [`docs/ficha.md`](../../../docs/ficha.md#o-7b-sem-treino-como-segundo-leitor-23122026-versão-1120).

- `prova_7_primeira_leitura.json`, `prova_8_primeira_leitura.json`: o modelo sozinho, na primeira vez que viu cada prova. Entre uma e outra, a conferência das respostas mudou.
- `prova_9_primeira_leitura.json`: 40 frases guardadas e lidas uma vez só. Os 4 erros do agente viraram as últimas mudanças do código.
- `prova_10_primeira_leitura.json`: 30 frases escritas com o código da versão 1.12.0 fechado. Nada mudou depois dela.
- `codigo_final_399.json`: as dez provas com o código final, com todas as respostas do modelo. A 1ª resposta de cada frase é a mesma das leituras acima, porque a pergunta não mudou; as segundas foram refeitas.
- `18_formatos/`: o agente completo com esse 7B nos formatos do benchmark (7/7), novos (6/6) e inéditos (5/5), com e sem pontos de controle, na 1ª tentativa. É o `geracao_netcdf.bench --modo ficha --agente-completo`.
- `formatos_de_campo_400.json`: 400 formatos sorteados, sem modelo: 398 certos, 1 recusado, 1 errado com aviso. `python scripts/avaliar_campo.py --n 400 --semente 141421 --minutos 480`
- `estacoes.json`: as 31 estações reais, sem modelo, iguais registro por registro. `python scripts/testar_estacoes_reais.py --grupo todas`

As regras sozinhas: `python scripts/avaliar_descricoes.py`. Com um modelo do Ollama: `python scripts/avaliar_descricoes.py --llm openai:qwen2.5-coder:7b@http://localhost:11434/v1 --saida r.json`.
