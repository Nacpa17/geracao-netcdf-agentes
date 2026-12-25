# Picarro, MAAP, campo elétrico, GNSS, ceilômetro e radar de chuva

Seis aparelhos do FTP do ATTO-Campina que não tinham NetCDF no padrão do projeto. Os quatro primeiros são descritos só por fichas, sem código próprio: uma diz como o arquivo está escrito, a outra, de que coluna sai cada variável, e um terceiro bloco, onde ele fica no servidor. Os dois últimos medem perfis, um valor por altura, e têm código próprio ([`ceilometro`](../geracao_netcdf/aparelhos/ceilometro/__init__.py) e [`mrr`](../geracao_netcdf/aparelhos/mrr/__init__.py), desde a versão 1.18.0).

```bash
atto-campina --de 2026-12-19 --ate 2026-12-20 --aparelhos picarro
atto-campina --de 2025-12-01 --ate 2025-12-31 --aparelhos gnss efm maap
atto-campina --de 2026-12-19 --ate 2026-12-20 --aparelhos ceilometro
atto-campina --de 2020-10-04 --ate 2020-10-07 --aparelhos mrr
```

Eles **não entram na rotina diária por padrão**: ela continua com o RD-80, o Parsivel² e a estação. O validador aprova todos no padrão ARM 1.3, sem erros: o Picarro e o campo elétrico com nota 100, o ceilômetro com 97 a 100, o MAAP com 94, o GNSS com 94 a 97 e o radar de chuva com 91 a 100. Os avisos são o número de série, que os arquivos do MAAP e do GNSS não trazem, a umidade saturada do GNSS e a hora de aparelhos que não começam no passo da grade: o ceilômetro começa uns 4 segundos depois, e o MAAP, um minuto.

| Aparelho | No servidor | Passo | Dias convertidos aqui |
|---|---|---|---|
| Picarro CFGDS2402, isótopos do CO₂ | `Picarro/AAAA/MM/DD/`, um arquivo por hora, uma linha por segundo | 1 min | 15 e 16/06/2024, 18 a 20/12/2026 |
| MAAP, carbono negro | `MAAP/MAAP_Campina/`, um arquivo por período | 5 min | 37, de 08/10 a 17/12/2026 |
| Campbell CS110, campo elétrico | `FieldMill/manual/`, copiado à mão | 1 min | 21, entre 10/09/2023 e 11/05/2026 |
| GNSS, vapor d'água da coluna | `GNSS/timeSeries.ATTO.txt`, a série inteira | 10 min | 1.061, de 24/10/2022 a 04/01/2026 |
| Ceilômetro Lufft CHM 15k, base das nuvens | `Ceilometer/AAAA/MM/`, um NetCDF do próprio aparelho por dia e um telegrama em texto | 15 s | 17, entre 09/09/2021 e 20/12/2026 |
| Radar de chuva METEK MRR-2, perfil da chuva | `MRR/AveData/AAAAMM/`, um texto por dia, até junho de 2021 | 1 min | 20, entre 13/09/2018 e 24/05/2021 |

## Como saber que a leitura está certa

Nenhum desses arquivos tem gabarito, e dois deles nem trazem os nomes das colunas. O que confirma a leitura são as contas que têm de fechar entre as próprias colunas. Elas ficam na ficha (`conferencias`) e são refeitas em todo dia gerado; se deixam de fechar, a conferência avisa.

| Aparelho | Conta | Fecha em |
|---|---|---|
| Picarro | CO₂ seco = CO₂ úmido / (1 − 0,0183 × vapor); razão isotópica = ¹³CO₂ / ¹²CO₂; relógio em segundos = data | todas as linhas |
| MAAP | aumento da massa no filtro = concentração × vazão × tempo | 98,5% de 9.011 linhas |
| Campo elétrico | o contador do logger anda um por minuto | todos os dias |
| GNSS | atraso total = hidrostático + úmido; hidrostático = 0,0022829 × pressão; água precipitável = úmido × constante da temperatura média; segundos desde 01/01/2000 às 12 h | 100% de 152.724 registros |
| Ceilômetro | o telegrama em texto, que sai do aparelho por outro caminho, diz o mesmo que o NetCDF dele em 54 campos; o sinal sobe na altura da base da nuvem | todos os registros; todos os dias com nuvens |
| Radar de chuva | chuva, água e refletividade saem do número de gotas; a diferença entre as duas refletividades é a atenuação; o diâmetro de cada linha do espectro é o da velocidade de queda | 84 a 100% dos minutos com chuva |

No radar de chuva a conta não fecha em todos os minutos porque cada bloco é a média de blocos de 10 s: o aparelho não deixa a chuva de 10 s ser negativa, e o número de gotas, sim. Uma coluna trocada ou uma unidade errada estragaria todos.

A conta do MAAP decide três coisas de uma vez: qual coluna é qual, em que unidade está cada uma, e que o horário é o do **fim** dos 5 minutos.

O agente de aparelho novo (`aparelho-novo`) procura essas contas sozinho: somas, produtos, colunas proporcionais, acumulados e relógios escondidos entre as colunas. No etalômetro AE31 do sítio, foi assim que ele viu que o horário é o do fim dos 2 minutos. Quanto ele acerta em aparelhos que nunca viu está em [`benchmarks/ineditos/`](../benchmarks/ineditos/README.md).

## A auditoria do segundo agente

O segundo agente audita também estes seis (o ceilômetro e o radar de chuva, desde a versão 1.18.0), do jeito que audita os três da rotina: baixa o bruto por conta própria, lê com um leitor escrito à parte, refaz todas as variáveis e só depois abre as anotações do gerador.

```bash
atto-campina-validar --auditar --aparelhos picarro --de 2026-12-19 --ate 2026-12-20
```

| Aparelho | Arquivos | Passos com dado | Variáveis refeitas |
|---|---|---|---|
| Picarro | 5 | 4.411 | 33 |
| MAAP | 37 | 9.053 | 14 |
| Campo elétrico | 21 | 29.905 | 19 |
| GNSS | 1.061 | 148.905 | 24 |
| Ceilômetro | 17 | 84.343 | 43 |
| Radar de chuva | 20 | 25.607 | 23 |

**Os 1.161 arquivos conferem com o bruto.** Nos quatro primeiros aparelhos, isso só depois das correções, porque a primeira rodada e a leitura dos resultados acharam seis erros do gerador e dois deste documento:

- **O MAAP dizia que o ar estava limpo com a bomba parada.** Sem vazão, ele continua gravando, com zero de carbono negro. São 310 registros, 26 horas, quase todas em 30/11 e 01/12/2026, e o arquivo os trazia como bons. Agora eles ganham uma marca: sem vazão não há medida. Pela mesma regra, os gases do Picarro dependem da pressão e da temperatura da cavidade, e o campo elétrico, da corrente de fuga; nos dias daqui, os dois estavam sempre em ordem.
- **Dois dias do MAAP se perdiam.** Em 01/12/2026, a serial ligada no meio de uma linha deixou no servidor um arquivo com uma linha estragada e mais nada. Lido junto com os vizinhos, ele reprovava o dia inteiro: 253 registros, 21 horas. Agora um arquivo só com lixo fica de fora, com aviso.
- **Quatro dias do campo elétrico nunca seriam gerados pela rotina.** O arquivo de 13/09/2023 vai até o dia 18, e o gerador só olhava as primeiras 24 horas dele.
- **O número de série do logger do campo elétrico estava errado nos arquivos de 2023 e 2024.** Era um valor fixo na ficha, e o logger foi trocado entre janeiro de 2024 e maio de 2026. Agora ele sai do cabeçalho de cada arquivo bruto, inclusive na estação, que manteve o mesmo logger nos quatro anos.
- **O arquivo do MAAP e o do GNSS diziam que o aparelho mede a cada minuto.** O texto veio do molde do Parsivel². São 5 e 10 minutos. O do Picarro passou a dizer que é a média de 1 minuto de medidas de 1 segundo.
- **A diferença entre os relógios do MAAP não estava no arquivo**, ao contrário do que este documento dizia. Agora está, no atributo `clock_offset`.
- **Os horários repetidos do GNSS não têm o mesmo valor**, ao contrário do que este documento dizia. Veja abaixo.

As contas entre as colunas são refeitas com os valores que estão no NetCDF. É a proteção contra um engano que os dois agentes tivessem em comum: se os dois trocassem a mesma coluna do GNSS, refazer daria igual, e a conta não fecharia. Se ela falha em poucos passos, a leitura está certa e quem não estava bem era o aparelho: vira aviso. Foi o caso do MAAP em 11/10 e 16/12/2026.

O ceilômetro dá uma proteção a mais. O auditor lê o NetCDF do aparelho byte a byte, sem a biblioteca que o gerador usa, e compara tudo com o telegrama, cuja soma de conferência ele também refaz. Num teste, duas temperaturas são trocadas no arquivo que os dois agentes leem: os dois erram igual, e é o telegrama que acusa.

Os testes põem 47 tipos de erro nos arquivos destes seis aparelhos e 8 no programa que gera, e o auditor acha os 55. Os mesmos erros foram postos em arquivos de verdade, em dois dias de cada aparelho, e ele achou todos os que mudavam alguma coisa: 46 nos quatro primeiros aparelhos e 43 nos dois últimos.

## O que cada um mostrou

### Picarro

- **Desde 2026 ele alterna seis entradas de ar, 5 minutos em cada.** Depois da troca, ainda mede o ar da entrada anterior por cerca de 1 minuto, e leva uns 2 para assentar. O NetCDF marca esses minutos no `qc` e diz a entrada em `inlet_position`. Em 19/12/2026 foram 865 dos 1.440 minutos; os 575 que sobram são bons.
- **Quem não marcar erra a média.** Com os minutos da troca dentro, a média horária de uma entrada muda 2,5 ppm no caso típico e até 21,6 ppm.
- **As médias de 2 e 5 minutos que o próprio aparelho grava não servem**: elas misturam duas entradas. O NetCDF usa o valor instantâneo.
- **O sinal faz sentido.** O CO₂ médio vai de 488 a 545 ppm conforme a entrada, e a reta de Keeling dá −27,7‰ (r = 0,997), o valor típico da respiração da floresta.
- **Falta:** a altura de cada entrada, que não está no arquivo, e a calibração com gases de referência. As frações são as do aparelho.

### MAAP

- **O relógio do aparelho não é o do computador.** Ele estava uns 3 minutos adiantado em outubro e uns 3 a 4 atrasado em dezembro. O arquivo traz os dois; o NetCDF usa o do aparelho e guarda a diferença do dia no atributo `clock_offset`, com aviso.
- **A vazão oscilou de 10 a 15/10/2026**, entre 321 e 605 L/h, quando o normal é 500. A palavra de estado saiu de zero, e em 11/10 a massa no filtro não acompanhou a concentração em 10% dos registros.
- **Desde que foi religado, em 16/12/2026 às 14h**, a concentração muda de 1 a 2 µg/m³ de um registro para o seguinte, e passa por valores negativos (até −1,7). Na manhã do mesmo dia mudava 0,06. A vazão estava normal, e a palavra de estado, em zero. A média ainda serve, porque concorda com a massa no filtro; cada valor de 5 minutos, não. Em 17/12 a bomba parou de novo, e até 24/12 não havia dado novo no servidor.
- **O arquivo começa com lixo** da porta serial ligada no meio de uma linha, e às vezes cola o sinal de menos no número anterior. A leitura conserta a linha colada e deixa a estragada de fora.

### Medidor de campo elétrico

- **A bateria de lítio do logger precisa ser trocada.** Ela está em 2,17 V, e abaixo de 2,7 V o relógio se perde quando falta energia. O NetCDF e a conferência avisam. No logger anterior (39525, até janeiro de 2024) ela já estava em 0,19 V; o de agora é o 75467.
- Ele perde o registro da meia-noite todos os dias, e a umidade dentro da caixa está em 75% (era 45% em 2023).
- **Falta** levar o aparelho para a coleta automática: os arquivos estão numa pasta chamada `manual`, com 21 dias em três anos.

### GNSS

- **De 22/11 a 02/12/2022 a água precipitável está uns 14% alta**, porque o termômetro ficou travado em 99,55 °C. O arquivo não marca nada. O NetCDF marca, porque a ficha diz de que entradas cada conta depende (`depende_de`).
- A umidade satura em 110% à noite desde o fim de 2023. A água precipitável não depende dela.
- **De 18/09 a 17/10/2023, o arquivo do servidor traz dois valores para 3.819 horários.** A pressão e a temperatura são as mesmas, mas o atraso úmido muda, e a água precipitável difere em 0,75 mm no caso típico e em até 7,2 mm. O NetCDF usa o primeiro, e três coisas indicam que é o certo: é o único que está no arquivo de 2023 que o servidor guarda à parte (`timeSeries.ATTO_2023.txt`), igual nos 3.819; varia de um horário para o outro como o resto da série (0,19 mm em 10 minutos, contra 0,18 fora desse trecho e 0,24 no segundo); e salta menos na virada do dia (0,9 mm, contra 2,4). Falta o grupo confirmar.
- **Contra a estação, em 2024:** temperatura com diferença de 0,03 °C (r = 0,991) e pressão com 2,0 hPa (r = 0,983). Os relógios batem.
- A série do servidor parou em 04/01/2026.

### Ceilômetro

- **A base da nuvem é uma altura, e o perfil não.** O aparelho está inclinado 25 graus, e corrige a base, mas não o perfil: o `range` do arquivo dele é a distância ao longo do feixe. Quem desenha um sobre o outro erra 10%, 600 m numa nuvem a 6 km. O NetCDF daqui traz também `height`, a altura de cada nível.
- **O detector está sem resfriamento desde 11/09/2021**, três dias depois da instalação. Ele devia ficar em 25 °C, e acompanha o ar uns 10 °C acima, de 34 a 47 °C. O próprio aparelho avisa: em 62 dias olhados, um por mês de novembro de 2021 a dezembro de 2026, o aviso está em todos os registros. O manual diz que ele trabalha bem a até 3 °C do ajuste. Quente, tem mais ruído, e é de esperar que perca nuvens altas e finas, mais à tarde do que de noite. Isso ainda não foi medido aqui.
- **De dezembro de 2021 a junho de 2023, a janela estava suja**: só deixava passar de 20 a 46% da luz. Nesse tempo, em 19 dias olhados, um por mês, o aparelho disse que havia chuva, neblina ou partículas na janela em todos os registros que avaliou. Nos sete desses dias em que há RD-80, choveu em 1 a 12% dos minutos. Com a janela limpa, em 16/10/2023, o mesmo índice viu 99% dos minutos de chuva do RD-80, sem atraso (r = 0,81). O qc marca a base da nuvem e a condição do céu quando passam menos de 50% da luz. Esse limite é uma escolha daqui: o manual não dá um.
- **O relógio esteve 36 horas atrasado de 11/09 a 31/10/2021.** O horímetro do laser andou 60 h entre dois arquivos separados por 24 h, e em 01/11/2021 a hora saltou 36 h. A temperatura do aparelho acompanha a da estação Lufft do sítio com r = 0,99 se forem somadas 36,0 h, e r = −0,65 sem somar. O NetCDF fica com a hora do aparelho, como no MAAP, e diz a diferença em `clock_offset`.
- **Em outubro de 2021 quase não há medida.** O detector estava sem alta tensão no começo dos dias 5 e 7 e de todos de 10 a 31. No dia 16, nenhum dos 5.142 registros foi avaliado.
- **O laser dá sinais de desgaste desde junho de 2026.** Ele tem 46.400 horas, e às vezes a frequência cai de 6 para 5 kHz, o que o manual aponta como sinal de laser gasto. Isso não aparece em 21 dias de abril e maio; em novembro foram 2,4% dos registros, com até 9% num dia.
- **Há duas cópias de alguns dias, e elas se completam.** Uma é a que o computador do sítio grava, e a outra vem da memória do aparelho. Em 01/12/2026, uma tem 31 registros que faltam na outra, que tem 281 que faltam na primeira. O NetCDF junta as duas.
- **Ele está configurado com a posição das torres do ATTO, a 4 km dali.** Os 2,1483° S, 59,0033° O e 120 m do arquivo dele são os que a [página do ATTO](https://www.attoproject.org/about-atto/location/) dá para as torres. O sítio fica em 2° 10,894' S, 59° 01,313' O, a 59 m, segundo o artigo do grupo ([Cecchini et al., 2025](https://doi.org/10.1175/BAMS-D-24-0092.1)), e é isso que o NetCDF traz. A base da nuvem é contada do chão e não muda, mas quem somar a altitude do arquivo do aparelho erra 61 m.
- "Sem nuvem" e "sem avaliação" são coisas diferentes, e o arquivo separa: `number_cloud_layers` é zero num caso e fica sem valor no outro.
- O perfil não tem calibração absoluta: serve para ver camadas, e não para medir retroespalhamento.

### Radar de chuva

- **Só serve até 07/10/2020.** De 09/10/2020 a 03/06/2021, nos 74 arquivos que há, o receptor não mostra nem o próprio ruído, que existe em qualquer radar ligado, e a chuva sai zero. Em 08/11/2020 o RD-80 mediu 20,5 mm, e o radar, nada. O qc marca esses dias inteiros. No dia 08/10, antes de parar, ele gravou 4,6 mm em três minutos secos.
- **Enquanto funcionou, viu toda a chuva, mas mediu pouca.** Em cinco dias em comum com o RD-80, de 12/08 a 07/10/2020, viu os 229 minutos com 0,5 mm/h ou mais, na mesma hora (r de 0,91 a 0,97), sem inventar chuva a 105 m de altura. Mas mediu só de 22 a 29% da quantidade. A calibração precisa ser revista antes de usar os valores. Para 2018 e 2019 não há no servidor outro aparelho com que comparar.
- **O arquivo do fabricante tem chuva que não existe.** O ruído do receptor vira chuva fraca nas alturas de cima, e em 2018 havia um sinal parado, de interferência, em muitas delas (24 das 31 em 18/11), com valores de até 995 mm/h. O qc marca o que não passa do ruído do dia em cada altura. Sem olhar o qc, há chuva o dia inteiro.
- **A altitude configurada nele também está errada, e entra no tamanho das gotas.** Ela foi 123 m nos dois primeiros dias, 100 m até 10/01/2020, 730 m daí a 16/01, 27 m em março e zero desde agosto de 2020; a do sítio é 59 m. O aparelho a soma à altura para saber a densidade do ar e passar da velocidade de queda ao diâmetro: a tabela dele só fecha com essa soma, e aí fecha em 0,003 m/s em todos os dias. Com 730 m, a chuva sai de 8 a 19% maior, conforme o tamanho das gotas. Nos outros períodos o erro fica abaixo de 2%. O NetCDF traz os valores do aparelho e diz a altitude em `configured_altitude`.
- O passo entre as alturas mudou ao longo dos anos: 35, 200 e 300 m. Em março de 2020 os arquivos não trazem a chuva nem a água, só a refletividade e as gotas. Entre 27/08 e 20/09/2020, 18 arquivos estão em branco.
- As pastas marcadas pelo grupo como defeituosas (fevereiro e agosto de 2021) não foram convertidas: nelas também não há sinal.

## O que falta do grupo

1. O que houve com o MAAP em 30/11, 01/12 e desde 16/12/2026.
2. A altura das seis entradas do Picarro, e a data em que ele passou a alternar.
3. A troca da bateria do logger do campo elétrico, e a coleta automática dele.
4. Por que a série do GNSS parou, o que querem dizer os rótulos `RADIO` e `GNSSM` da coluna de meteorologia, e se vale mesmo o primeiro dos dois valores de 18/09 a 17/10/2023.
5. Quais desses aparelhos devem entrar na rotina diária. Basta trocar a lista de `--aparelhos` no agendamento. O ceilômetro baixa 24 MB por dia, e o NetCDF dele tem 20.
6. O conserto do resfriamento do detector do ceilômetro e a troca do laser, antes que ele pare.
7. Se as 36 horas devem ser somadas à hora do ceilômetro de 11/09 a 31/10/2021. O arquivo diz a diferença, e não muda a hora.
8. Acertar a posição e a altitude na configuração do ceilômetro.
9. A calibração do radar de chuva, se alguém for usar os dados de 2018 a 2020.
