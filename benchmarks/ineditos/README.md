# Aparelhos que o agente nunca viu

O agente de aparelho novo (`aparelho-novo`) foi feito olhando a estação do ATTO, o Picarro, o MAAP, o medidor de campo elétrico e o GNSS. Este teste mede o que ele faz com aparelhos do mesmo servidor que ninguém tinha dado a ele.

O [`gabarito.json`](gabarito.json) foi escrito antes de rodar o agente em qualquer destes arquivos: quais são, o que uma pessoa diria de cada aparelho, o que o NetCDF deveria trazer e de onde vem essa resposta. A versão testada é a 1.19.0, sem mudar nada.

São dez casos. Em quatro, o certo é **entregar**: o arquivo é uma série no tempo, com um valor por horário. Em seis, o certo é **recusar**: perfis, espectros, sensores internos e arquivos binários, que as fichas não descrevem.

| Resultado | O que quer dizer |
|---|---|
| certo | entregou o que devia, com as colunas, as unidades, as contas e o horário certos, ou recusou o que devia e disse por quê |
| incompleto | o que entregou está certo, mas faltou alguma coisa, e o relatório diz o quê |
| recusou | não entregou o que dava para entregar |
| mensagem ruim | recusou com razão, mas a mensagem não explica, ou o programa quebrou |
| **errado em silêncio** | entregou um NetCDF aprovado com alguma coisa errada. É o pior resultado, porque ninguém desconfia |

Cada caso roda duas vezes sem modelo: uma só com os arquivos e outra com a descrição.
