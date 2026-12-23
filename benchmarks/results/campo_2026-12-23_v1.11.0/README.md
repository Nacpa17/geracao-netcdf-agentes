# Formatos de campo, estações reais e descrições (23/12/2026, versão 1.11.0)

Tudo sem modelo e sem pontos de controle. A análise está em [`docs/ficha.md`](../../../docs/ficha.md#a-pergunta-curta-e-o-cabeçalho-23122026-versão-1110).

- `campanha_800.json`: 800 formatos sorteados, com semente nova: 796 certos, 4 errados com aviso. `python scripts/avaliar_campo.py --n 800 --semente 316227 --minutos 480`
- `dias_secos_300.json`: 300 formatos sem chuva nenhuma, em que a física não confere as colunas: 296 certos, 4 errados com aviso. `python scripts/avaliar_campo.py --n 300 --semente 412311 --minutos 480 --secos`
- `codigo_final_400.json`: outros 400, com o código publicado (a campanha ainda levou a uma correção: a duração e o acumulado não podem ser contagem nem taxa): 398 certos, 1 recusado, 1 errado com aviso. `python scripts/avaliar_campo.py --n 400 --semente 577215`
- `estacoes.json`: as 31 estações reais, iguais registro por registro. `python scripts/testar_estacoes_reais.py --grupo todas`
- `descricoes.json`: o que as regras leem nas 232 descrições. `python scripts/avaliar_descricoes.py`

A primeira medida da versão, com a semente 236067, deu 396 de 400, com 2 erros sem aviso em dias secos. Eles viraram correções e testes antes da campanha.
