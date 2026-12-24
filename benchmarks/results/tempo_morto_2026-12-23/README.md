# A correção do tempo morto do RD-80, medida em quatro anos

De 01/12/2022 a 22/12/2026, com os mesmos NetCDFs, os mesmos eventos e as mesmas contas da [validação](../validacao_2026-12-24/README.md). Só as contagens do RD-80 mudam, e só na memória.

```bash
python scripts/avaliar_tempo_morto.py --saida netcdf_atto --de 2022-12-01 --ate 2026-12-22 --json tempo_morto.json
```

## Resultado

![Total dos eventos e espectro, antes e depois da correção](tempo_morto.png)

Nos 313 eventos em que o Parsivel² confirma o pluviômetro:

| | como gravado | corrigido |
|---|---|---|
| RD-80 / pluviômetro (95%) | 0,87 (0,86 a 0,89) | 0,97 (0,96 a 0,99) |
| chuva moderada, 111 eventos | 0,92 | 0,97 |
| chuva forte, 153 eventos | 0,87 | 0,97 |
| chuva violenta, 35 eventos | 0,85 | 0,96 |
| báscula de 0,254 mm, até 03/2025 | 0,86 | 0,96 |
| báscula de 0,203 mm, desde 06/2025 | 0,89 | 1,00 |
| eventos a menos de 15% do pluviômetro | 59% | 82% |
| erro absoluto médio, sobre o total | 14,8% | 7,1% |
| RD-80 / Parsivel² (95%) | 1,02 (1,01 a 1,03) | 1,14 (1,13 a 1,15) |

A chuva do RD-80 aumenta 11%: 2% em chuva de até 0,5 mm/h e 16% acima de 50 mm/h. As gotas de 0,5 a 1 mm, em relação às do Parsivel²:

| intensidade | como gravado | corrigido |
|---|---|---|
| 0,5 a 2,5 mm/h | 82% | 92% |
| 2,5 a 10 mm/h | 78% | 106% |
| 10 a 50 mm/h | 51% | 101% |
| 50 mm/h ou mais | 11% | 33% |

Esta tabela foi refeita em 24/12/2026. A primeira ia de 0,375 a 1 mm e misturava dois Parsivel² que não veem igual as gotas menores que 0,5 mm ([por quê](../../../docs/validacao.md#o-protocolo-e-a-primeira-execução)). Com ela, a correção parecia passar muito do ponto na chuva moderada (137%).

## Como ler

- **A diferença para o pluviômetro deixa de depender da chuva.** Sem correção, o RD-80 fica mais longe dele quanto mais forte o evento. É o que o tempo morto faz. Com ela, os três grupos ficam em 0,96 ou 0,97.
- **O RD-80 se afasta do Parsivel²**, porque o Parsivel² mede 15% menos que o pluviômetro nesses eventos. Se o pluviômetro estiver certo, a concordância entre os dois disdrômetros, sem correção, é de duas faltas do mesmo tamanho.
- **No conjunto, as gotas de 0,5 a 1 mm voltam ao lugar até 50 mm/h.** Acima disso ainda faltam: 29% das seis menores classes estão vazias, e classe vazia continua vazia.
- **Classe a classe, nem tanto.** Em chuva de 2,5 a 10 mm/h, a classe de 0,5 a 0,625 mm passa de 0,97 para 1,5 vez a do Parsivel², e a de 0,9 mm fica em 0,75. O Parsivel² também conta mal perto de 0,5 mm.
- **Abaixo de 0,5 mm não dá para dizer.** Os dois Parsivel² que já estiveram no sítio não concordam entre si nesse tamanho, e não há um terceiro instrumento para decidir.
- O pluviômetro também erra. Com vento e com chuva forte ele perde água, e por isso 0,97 dele não é 0,97 da verdade.

## De onde vem a fórmula

    N*(i) = N(i) exp[ (0,035 / T) . soma em k de N(k) ln( Dk / (0,85 (Di - 0,25)) ) ],   Dk >= 0,85 Di

É a do fabricante, atribuída a A. Waldvogel e usada desde Sheppard e Joe (1994). O artigo original não estava aberto para nós. A fórmula foi lida em dois trabalhos que a transcrevem, e o parêntese foi conferido com Maki et al. (2001), que avisam do erro de impressão em Sauvageot e Lacaux (1995). Três conferências:

1. **O tamanho bate com o publicado.** Trabalhos com o mesmo aparelho dão 11% de chuva a menos sem a correção, até 14% na taxa e quase 15% num evento intenso. Aqui, 11% no total.
2. **Uma simulação do sensor devolve a verdade.** Gotas ao acaso, com espectro de Marshall e Palmer, e cada uma só contada se o ruído da anterior já caiu (`tests/test_tempo_morto.py`):

   | chuva | contada | corrigida |
   |---|---|---|
   | 5 mm/h | 94% | 100% |
   | 15 mm/h | 91% | 99% |
   | 30 mm/h | 90% | 99% |
   | 60 mm/h | 87% | 98% |
   | 100 mm/h | 85% | 97% |

   A falta prevista para o sensor, de 6% a 15%, é a que o pluviômetro mostra nos dados.
3. **Uma dúvida que sobra.** Um rascunho de Hagen e Yuter (2003) lê o limite da soma de outro jeito: só as gotas com Di < 0,85 Dk são perdidas. Com essa leitura, a chuva aumenta 7%, e o RD-80 fica em 0,94 do pluviômetro (0,95, 0,94 e 0,93 por classe). A conclusão é a mesma, com um tamanho um pouco menor.

## O que muda no pacote

Nada, por padrão. Com o esquema da proposta (`atto-campina --proposta`), o NetCDF traz as contagens e a chuva corrigidas em duas variáveis à parte, ao lado do que o aparelho gravou. A escolha é do grupo: [decisões, Q3](../../../docs/decisoes_do_grupo.md#q3-tempo-morto).

## Referências

- Hagen, M.; Yuter, S. E. Relations between radar reflectivity, liquid-water content, and rainfall rate during the MAP SOP. *Quarterly Journal of the Royal Meteorological Society*, v. 129, p. 477–493, 2003.
- Maki, M. et al. Characteristics of the raindrop size distribution in tropical continental squall lines observed in Darwin, Australia. *Journal of Applied Meteorology*, v. 40, p. 1393–1412, 2001.
- Sauvageot, H.; Lacaux, J.-P. The shape of averaged drop size distributions. *Journal of the Atmospheric Sciences*, v. 52, p. 1070–1083, 1995.
- Sheppard, B. E.; Joe, P. I. Comparison of raindrop size distribution measurements by a Joss-Waldvogel disdrometer, a PMS 2DG spectrometer, and a POSS Doppler radar. *Journal of Atmospheric and Oceanic Technology*, v. 11, p. 874–887, 1994.
- Tokay, A. et al. Comparison of drop size distribution measurements by impact and optical disdrometers. *Journal of Applied Meteorology*, v. 40, p. 2083–2097, 2001.
