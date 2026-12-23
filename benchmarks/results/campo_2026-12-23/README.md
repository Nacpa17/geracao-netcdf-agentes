# Arquivos reais de outras estações e formatos de campo (23/12/2026, versão 1.10.0)

Tudo sem modelo e sem pontos de controle. A análise está em [`docs/ficha.md`](../../../docs/ficha.md#arquivos-reais-de-outras-estações-23122026-versão-1100).

- `estacoes.json` e `estacoes_versao_1.9.0.json`: as 31 estações reais, com os registros iguais aos da leitura independente, os avisos e o SHA-256 de cada arquivo. `python scripts/testar_estacoes_reais.py --grupo todas` (baixa uns 40 MB do CPTEC e da NOAA)
- `formatos_de_campo.json`: 400 formatos sorteados, com o código final e uma semente nova. `python scripts/avaliar_campo.py --n 400 --semente 173205`
- `formatos_de_campo_versao_1.9.0.json`: 300 formatos com a versão anterior, que recebeu a duração do intervalo de graça (`--passo-dado`). Com a mesma semente (31415), a versão nova acertou 299 na primeira medida; o erro que faltava foi corrigido depois.
- `aleatorios.json` e `aleatorios_com_estragos.json`: a medida da versão 1.9.0, com sementes novas. `python scripts/avaliar_reparo.py --n 300 --semente 23122026` e `--semente 23122027 --estragos`
- `descricoes.json`: o que as regras leem em 232 descrições, em seis provas. `python scripts/avaliar_descricoes.py`. Cada prova foi escrita antes de ajustar as regras com ela; na primeira leitura, a 4ª deu 35 certas, 14 não lidas e 0 erradas; a 5ª, 24, 14 e 3; a 6ª, feita para derrubar as regras, 12, 10 e 5 (duas respostas certas da 4ª foram corrigidas depois: eram "não se decide").

Durante o desenvolvimento foram usadas as sementes 101 a 103, 16180, 27182 e 141421; as falhas delas viraram correções e testes.
