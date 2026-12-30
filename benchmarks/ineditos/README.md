# Aparelhos que o agente nunca viu

O agente de aparelho novo (`aparelho-novo`) foi feito olhando a estação do ATTO, o Picarro, o MAAP, o medidor de campo elétrico e o GNSS. Este teste mede o que ele faz com arquivos que ninguém tinha dado a ele.

A regra é uma só: **a resposta certa é escrita e gravada no repositório antes de rodar o agente**. O histórico do git mostra a ordem.

| Resultado | O que quer dizer |
|---|---|
| certo | entregou o que devia, com as colunas, as unidades, as contas e o horário certos, ou recusou o que devia e disse por quê |
| incompleto | o que entregou está certo, mas faltou alguma coisa, e o relatório diz o quê |
| recusou | não entregou o que dava para entregar |
| mensagem ruim | recusou com razão, mas a mensagem não explica, ou o programa quebrou |
| **errado em silêncio** | entregou um NetCDF aprovado com alguma coisa errada. É o pior resultado, porque ninguém desconfia |

Cada caso roda duas vezes sem modelo: uma só com os arquivos e outra com a descrição que a pessoa escreveria. Um caso só é certo se as duas estão certas.

## 1ª medida: dez aparelhos do servidor do grupo

[`gabarito.json`](gabarito.json), com a versão 1.19.0, sem mudar nada. Em quatro casos o certo é entregar (estação Lufft, etalômetro AE31 e o pluviômetro HOBO em dois formatos) e em seis é recusar (perfis, espectros, sensores internos e arquivos binários, que as fichas não descrevem).

**0 de 10.** Um erro em silêncio: o SMPS, um espectro de aerossol, saiu como se fosse uma estação. Em `benchmarks/results/ineditos_2026-12-24/primeira_medida_1.19.0.json`.

O agente foi então quase todo refeito. A regra que saiu daí: o programa acha no arquivo e nos números tudo o que dá para achar, o que supõe vem escrito no alto do relatório e no NetCDF, e o que não é uma série no tempo é recusado com o motivo.

## 2ª medida: treze arquivos de outras marcas

[`segunda_medida.json`](segunda_medida.json) é o sorteio, feito **antes** de corrigir o agente, e [`gabarito_2.json`](gabarito_2.json) é a resposta, escrita com o agente já congelado (commit `acfa3c6`).

**6 de 13 certos, 3 não entregues e 4 com alguma coisa errada.** Em `benchmarks/results/ineditos_2026-12-24/segunda_medida_acfa3c6.json`.

O que precisa ser dito sobre esta medida: as marcas foram escolhidas por nome (HOBO, Davis, Campbell, INMET...), e quem corrigiu o agente sabia quais eram e as palavras da busca. Os arquivos não foram abertos antes de congelar. O erro do INMET foi só o começo ou o fim do intervalo, que o relatório dizia ser suposto; pelo protocolo, conta como errado.

## 3ª medida: sorteio de verdade

Regras escritas antes do sorteio:

1. O agente é corrigido com o que as duas primeiras medidas mostraram e com cerca de sessenta arquivos inventados, no jeito de escrever de formatos públicos conhecidos. Os principais viraram testes (`tests/test_reconhecer.py`).
2. O agente é congelado num commit.
3. Só então [`scripts/sortear_ineditos.py`](../../scripts/sortear_ineditos.py) tira quinze arquivos do GitHub. As palavras da busca, a extensão e o arquivo entre os resultados saem por sorteio, com a semente 20261224. Um arquivo só é descartado pelas contas de `serve` (tamanho, linhas, algarismos, horas, e se o começo fala de alguma medida), que não olham como ele está escrito.
4. O gabarito é escrito olhando os arquivos, e gravado no repositório antes de rodar.
5. O agente roda uma vez. O que der é o resultado, e as correções que vierem depois não mudam o número.

A busca foi refeita duas vezes, sempre com o agente congelado (commit `e63ecd2`) e antes de rodá-lo: a primeira quase só achava textos, porque faltava um horário na consulta, e a segunda trouxe uma lista de livros, porque misturava palavras de línguas diferentes. O que saiu na terceira está em [`terceira_medida.json`](terceira_medida.json), e as respostas, em [`gabarito_3.json`](gabarito_3.json): em oito casos o certo é entregar, e em sete, recusar.

**4 de 15 certos.** Em `benchmarks/results/ineditos_2026-12-24/terceira_medida_e63ecd2.json`, com a leitura de cada mensagem.

| Resultado | Casos |
|---|---|
| certo | 4: a estação de Darwin entregue, e o navio, a lista de palavras e a classificação recusados |
| mensagem ruim | 3: recusou com razão, mas dando o motivo errado |
| incompleto | 2: faltou a vazão do rio, em `cms`, e a temperatura do ar de um Arduino saiu sem o nome da ARM |
| recusou | 3: a estação do MIT, a de uma estrada e o mastro alemão, cada uma por uma coisa à parte da medida (a tensão da bateria, o estado da pista, linhas vazias no fim) |
| **errado em silêncio** | 3: a temperatura da água como a do ar (faltava o italiano), um medidor de mão que andou 2 km, e uma radiação de até 2,3 em W/m² |

Nos arquivos escolhidos por marca ele acertou metade, e nos tirados por sorteio, um quarto. O número que vale para um aparelho qualquer é o do sorteio.

## 4ª medida: o mesmo sorteio, com outra semente

A terceira mostrou o que faltava: uma coluna ruim derrubava o arquivo inteiro, e o agente acreditava demais nos nomes. As correções são regras gerais, testadas em arquivos inventados: uma medida impossível sai sozinha, com o motivo no alto do relatório; as outras colunas dizem se o sensor está no ar, no solo, na água ou num carro; a posição diz se ele anda; e o que não tem unidade não sai com uma suposta, se o número não pode ser dela.

As regras são as da terceira, com o agente congelado num commit antes do sorteio e a semente 20261225. É a última medida desta versão, e o número dela é o que vale para um aparelho qualquer.

O sorteio está em [`quarta_medida.json`](quarta_medida.json), e as respostas, em [`gabarito_4.json`](gabarito_4.json), gravadas antes de rodar: em onze casos o certo é entregar, e em quatro, recusar. Ele foi começado três vezes, sempre com o agente congelado (commit `d145340`): da primeira, um arquivo da terceira medida saiu de novo, porque a lista dos já usados era comparada com os nomes trocados; da segunda, o programa caiu com a rede, depois de cinco arquivos. O que saiu nessas duas não foi aberto.

Para este gabarito a conferência ganhou três coisas, também antes de rodar: o ponto em UTC, quando o arquivo diz o instante; o código de falta que não pode sair como medida; e a medida que pode faltar quando não há descrição, porque o arquivo não diz a unidade. Um caso aceita dois resultados, e está escrito nele: a sonda descida num lago pode ser entregue, com a profundidade, ou recusada por ser um perfil.

**3 de 15 certos.** Em `benchmarks/results/ineditos_2026-12-24/quarta_medida_d145340.json`, com a leitura de cada mensagem.

| Resultado | Casos |
|---|---|
| certo | 3: o monitor de qualidade do ar entregue, e o estacionamento e as mensagens de rede social recusados pelo motivo certo |
| mensagem ruim | 2: recusou com razão a pesquisa de opinião e a lista de parâmetros, mas dando o motivo errado |
| incompleto | 3: nada errado, mas faltaram medidas ou o nome da ARM |
| recusou | 2: o HOBO em alemão e uma estação canadense, porque não leu o formato da hora |
| errado, com a suposição escrita | 2: o vento em mph como m/s, e uma umidade em g/m³ como % |
| **errado em silêncio** | 3: a sonda de um lago lida como estação, um código de falta de -17,8 °C que passou, e uma estação inteira com as datas em 2020 |

As correções da terceira medida não mudaram o número: 4 de 15 antes, 3 de 15 depois. Cada arquivo sorteado traz um jeito novo de escrever, e consertar um de cada vez não faz o seguinte dar certo. Um vocabulário não chega: é a conclusão das quatro medidas.

## 5ª medida: outra ideia, e não outro remendo

A quarta medida mudou o agente no princípio, e não nos casos. Antes ele entregava tudo o que parecia dar, e supunha o que faltava. Agora, na dúvida, ele não entrega aquela medida, e pergunta:

1. Uma palavra que ele não conhece no nome de uma coluna não é mais ignorada. A coluna sai com o nome e a unidade do arquivo, e o relatório pergunta o que ela é.
2. Uma unidade que o arquivo não diz, e que os números não provam, não é mais suposta. A medida fica de fora, com a pergunta. Ficam duas exceções, escritas no alto do relatório: °C, para uma temperatura que pode ser °C, e % para a umidade.
3. A data e a hora lidas são conferidas contra a própria linha, algarismo por algarismo, e uma coluna de hora que ele não soube ler não é esquecida.
4. Nas linhas em que um sensor dá um valor impossível, o valor dos outros que só aparece ali também é tirado.

As regras são as da terceira e da quarta, escritas antes do sorteio: agente congelado num commit, semente 20261230, quinze arquivos, gabarito gravado antes de rodar, uma rodada só. Muda o que se olha primeiro: quantos saem com alguma coisa errada. Um arquivo incompleto com a pergunta certa se resolve respondendo; um valor errado, não.

Por isso há uma segunda conta. Depois da rodada, cada pergunta do relatório é respondida uma vez, na descrição, com o que está no gabarito, como faria quem usa o aparelho, e o caso roda de novo. O que o gabarito não sabe fica sem resposta. As duas contas saem separadas.

O sorteio está em [`quinta_medida.json`](quinta_medida.json), e as respostas, em [`gabarito_5.json`](gabarito_5.json), gravadas antes de rodar: em oito casos o certo é entregar, e em sete, recusar. Agente congelado no commit `b1c10ad`, e um sorteio só, sem interrupção. Dois arquivos são do mesmo serviço (HelioClim-3), em lugares, passos e colunas diferentes. Em quatro casos o arquivo não diz unidade nenhuma de alguma medida, e está escrito no gabarito o que vale sem a descrição.

A conferência ganhou uma coisa, também antes de rodar: num arquivo com uma leitura a cada poucos segundos, o NetCDF sai em médias de 1 minuto, e o ponto traz a média do minuto, feita à parte.

**4 de 15 certos.** Em `benchmarks/results/ineditos_2026-12-24/quinta_medida_b1c10ad.json`, com a leitura de cada mensagem.

| Resultado | Casos |
|---|---|
| certo | 4: a telemetria de um cultivo entregue, e recusados pelo motivo certo o medidor de mão, a sonda do navio e as cidades |
| mensagem ruim | 3: recusou com razão, mas dando o motivo errado |
| recusou | 4: em dois, sem a descrição ele pediu as unidades, como devia, e com ela não soube ligá-la às colunas; nos outros dois não leu a hora ou os nomes |
| errado, com a suposição escrita | 2: os dois do HelioClim-3, em que supôs o lugar e o começo do intervalo, que o cabeçalho diz |
| **errado em silêncio** | 2: a média de 24 horas no lugar da temperatura, e um navio tomado por uma estação |

Depois de uma resposta a cada pergunta ([`respostas_5.json`](respostas_5.json)), são 6 de 15 certos, e 3 com alguma coisa errada.

## O que as cinco medidas dizem

| Medida | Arquivos | Certos | Com alguma coisa errada |
|---|---|---|---|
| 1ª, aparelhos do servidor do grupo, sem mudar nada | 10 | 0 | 1 |
| 2ª, marcas conhecidas | 13 | 6 | 4 |
| 3ª, sorteio | 15 | 4 | 3 |
| 4ª, sorteio, depois de corrigir o que a 3ª mostrou | 15 | 3 | 5 |
| 5ª, sorteio, perguntando em vez de supor | 15 | 4 | 4 |

Num arquivo qualquer, o agente acerta sozinho cerca de um em cada quatro (11 de 45 nos três sorteios), e em outro tanto (12 de 45) sai alguma coisa errada. Duas correções seguidas, uma de casos e outra de princípio, não mudaram esse número. Nos aparelhos em que foi desenvolvido ele acerta quase todos, e isso não diz nada sobre o próximo.

A conta que se tira: quem entrega o arquivo tem de conferir o alto do relatório e as primeiras linhas do NetCDF contra o arquivo, sempre. E o que falta não é mais uma regra. As falhas são de leitura: um cabeçalho escrito de outro jeito, uma palavra, uma linha com um campo a mais, coisas que uma pessoa entende de relance. Quem pode ler assim é um modelo de linguagem, com o programa conferindo cada resposta nos números, e essa é a próxima coisa a medir.

## O que mudou depois da quinta (versão 1.20.0)

O que era geral foi corrigido, com testes em arquivos inventados: a legenda que traz a unidade ao lado do nome, o relógio e o lugar escritos no cabeçalho em inglês, 24h e 1h no nome de uma coluna, cabeçalhos de muitas linhas, uma linha de nomes com um campo a mais, a descrição em português para colunas em inglês. Rodados de novo, os 15 arquivos da quinta saem todos no lugar certo, com a descrição. Isso só mostra que os consertos fazem o que deviam: esses arquivos já não são novidade, e a medida que vale continua a de cima. A versão 1.20.0 não foi medida às cegas.
