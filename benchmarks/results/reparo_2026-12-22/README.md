# Correção da ficha pela física, sem modelo (22/12/2026, versão 1.9.0)

- `formatos.json`: os 18 formatos conhecidos (7 do benchmark, 6 novos, 5 inéditos), só com os detectores e com o agente completo (`--agente-completo`: correção pela física, descrição lida por regras, anti-repetição), com e sem pontos de controle; e as respostas do 7B treinado de 09/12, refeitas dos dois jeitos.
- `aleatorios.json`: 300 formatos aleatórios do gerador de treino. `python scripts/avaliar_reparo.py --n 300 --semente 22122026`
- `aleatorios_com_estragos.json`: outros 300, 235 deles com código de ausente, última linha cortada, cabeçalho repetido no meio ou um arquivo vazio junto. `python scripts/avaliar_reparo.py --n 300 --semente 22122027 --estragos`

As sementes 22122026 e 22122027 não foram usadas no desenvolvimento. A análise está em [`docs/ficha.md`](../../../docs/ficha.md#com-a-correção-pela-física-e-a-descrição-22122026-versão-190).
