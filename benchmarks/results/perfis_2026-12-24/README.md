# O ceilômetro e o radar de chuva, pelos dois agentes (24/12/2026, versões 1.18.0 e 1.18.1)

Uma amostra dos dois aparelhos que medem perfis, escolhida para passar por todas as épocas e por todos os jeitos em que o arquivo muda. Cada dia foi gerado, e o segundo agente baixou o bruto de novo e refez tudo. `auditoria.json` traz a conta por dia.

| Aparelho | Dias | Registros | Variáveis | Conferem |
|---|---|---|---|---|
| Ceilômetro Lufft CHM 15k | 17, de 09/09/2021 a 20/12/2026 | 84.343 | 43 | 17 |
| Radar de chuva METEK MRR-2 | 20, de 13/09/2018 a 24/05/2021 | 25.607 | 23 | 20 |

O radar foi refeito na versão 1.18.1. Antes, uma conta do gerador acusava coluna trocada em 8 dos 19 dias, os que tinham no aparelho uma altitude de 100 m ou mais: ele soma a altitude à altura para achar o diâmetro da gota, e a conta não somava. Agora ela fecha em 100% das linhas nos 20 dias.

**Quanto a altitude errada muda a chuva do radar**, com a potência medida em três dias de 2020 a 105 m e em 11/01/2020 a 600 m, contra os 59 m do sítio (cálculo de Rayleigh, em que o número de gotas vai com 1/D⁶):

| Altitude configurada | 0 m | 27 m | 100 m | 123 m | 730 m |
|---|---|---|---|---|---|
| Quando | desde ago/2020 | mar/2020 | set/2018 a jan/2020 | 13 e 14/09/2018 | 10 a 16/01/2020 |
| Erro na chuva | −1,6 a −0,6% | −0,9 a −0,3% | 0,4 a 1,1% | 0,7 a 1,7% | 8 a 19% |

**Erros postos de propósito.** `tests/test_perfis.py` põe 22 tipos de erro no arquivo e 4 no programa que gera. Os mesmos 22 foram postos em arquivos de verdade, em dois dias de cada aparelho; onde eles mudavam alguma coisa (43 casos), o auditor achou todos.

**Ceilômetro ao longo dos anos.** Além dos 17 dias, foi lido o telegrama de um dia por mês, de novembro de 2021 a dezembro de 2026 (62 dias). O aviso de temperatura do detector está em todos os registros. A janela, e o que o aparelho diz do céu:

| Período | Dias | Luz que passa pela janela (mediana do dia) | Registros em que o aparelho diz "nada" (sem chuva nem neblina) |
|---|---|---|---|
| nov/2021 | 1 | 60% | 16% |
| dez/2021 a jun/2023 | 19 | 20 a 46% | nenhum |
| jul/2023 a dez/2024 | 18 | 58 a 82% | 18 a 97% |
| jan/2025 a jul/2026 | 19 | 46 a 70% | 15 a 88% |
| ago/2026 a dez/2026 | 5 | 70 a 87% | 65 a 100% |

**Radar de chuva contra o RD-80**, a 105 m, nos dias em comum em que ele ainda media, só com o que o `qc` não marca como ruído:

| Dia | RD-80 (mm) | Radar (mm) | Razão | Correlação minuto a minuto | Minutos com 0,5 mm/h ou mais | Vistos |
|---|---|---|---|---|---|---|
| 12/08/2020 | 0,20 | 0,06 | 0,28 | 0,95 | 5 | 5 |
| 25/08/2020 | 2,55 | 0,74 | 0,29 | 0,91 | 41 | 41 |
| 04/10/2020 | 1,69 | 0,37 | 0,22 | 0,97 | 21 | 21 |
| 06/10/2020 | 6,51 | 1,89 | 0,29 | 0,95 | 134 | 134 |
| 07/10/2020 | 1,78 | 0,49 | 0,28 | 0,91 | 28 | 28 |

O que isso quer dizer está em [`docs/outros_aparelhos.md`](../../../docs/outros_aparelhos.md#ceilômetro).

**Para refazer:**

```bash
atto-campina --aparelhos ceilometro --de 2026-12-19 --ate 2026-12-20
atto-campina-validar --auditar --aparelhos ceilometro --de 2026-12-19 --ate 2026-12-20
```

Os dados são do grupo do ATTO-Campina e não estão neste repositório.
