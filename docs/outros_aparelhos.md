# Picarro, MAAP, medidor de campo elétrico e GNSS

Quatro aparelhos do FTP do ATTO-Campina que não tinham NetCDF. Cada um é descrito só por fichas, sem código próprio: uma diz como o arquivo está escrito, a outra, de que coluna sai cada variável, e um terceiro bloco, onde ele fica no servidor.

```bash
atto-campina --de 2026-12-19 --ate 2026-12-20 --aparelhos picarro
atto-campina --de 2025-12-01 --ate 2025-12-31 --aparelhos gnss efm maap
```

Eles **não entram na rotina diária por padrão**: ela continua com o RD-80, o Parsivel² e a estação. O validador aprova todos no padrão ARM 1.3, sem erros: o Picarro e o campo elétrico com nota 100, o MAAP com 94 e o GNSS com 94 a 97. Os avisos são o número de série, que os arquivos do MAAP e do GNSS não trazem, a umidade saturada do GNSS e os 5 minutos do MAAP, que começam um minuto depois do passo da grade.

| Aparelho | No servidor | Passo | Dias convertidos aqui |
|---|---|---|---|
| Picarro CFGDS2402, isótopos do CO₂ | `Picarro/AAAA/MM/DD/`, um arquivo por hora, uma linha por segundo | 1 min | 15 e 16/06/2024, 18 a 20/12/2026 |
| MAAP, carbono negro | `MAAP/MAAP_Campina/`, um arquivo por período | 5 min | 37, de 08/10 a 17/12/2026 |
| Campbell CS110, campo elétrico | `FieldMill/manual/`, copiado à mão | 1 min | 21, entre 10/09/2023 e 11/05/2026 |
| GNSS, vapor d'água da coluna | `GNSS/timeSeries.ATTO.txt`, a série inteira | 10 min | 1.061, de 24/10/2022 a 04/01/2026 |

## Como saber que a leitura está certa

Nenhum desses arquivos tem gabarito, e dois deles nem trazem os nomes das colunas. O que confirma a leitura são as contas que têm de fechar entre as próprias colunas. Elas ficam na ficha (`conferencias`) e são refeitas em todo dia gerado; se deixam de fechar, a conferência avisa.

| Aparelho | Conta | Fecha em |
|---|---|---|
| Picarro | CO₂ seco = CO₂ úmido / (1 − 0,0183 × vapor); razão isotópica = ¹³CO₂ / ¹²CO₂; relógio em segundos = data | todas as linhas |
| MAAP | aumento da massa no filtro = concentração × vazão × tempo | 98,5% de 9.011 linhas |
| Campo elétrico | o contador do logger anda um por minuto | todos os dias |
| GNSS | atraso total = hidrostático + úmido; hidrostático = 0,0022829 × pressão; água precipitável = úmido × constante da temperatura média; segundos desde 01/01/2000 às 12 h | 100% de 152.724 registros |

A conta do MAAP decide três coisas de uma vez: qual coluna é qual, em que unidade está cada uma, e que o horário é o do **fim** dos 5 minutos.

O agente de aparelho novo (`aparelho-novo`) agora procura essas contas sozinho: somas, produtos, colunas proporcionais, acumulados e relógios escondidos entre as colunas.

## A auditoria do segundo agente

Desde a versão 1.17.0, o segundo agente audita também estes quatro, do jeito que audita os três da rotina: baixa o bruto por conta própria, lê com um leitor escrito à parte, refaz todas as variáveis e só depois abre as anotações do gerador.

```bash
atto-campina-validar --auditar --aparelhos picarro --de 2026-12-19 --ate 2026-12-20
```

| Aparelho | Arquivos | Passos com dado | Variáveis refeitas |
|---|---|---|---|
| Picarro | 5 | 4.411 | 33 |
| MAAP | 37 | 9.053 | 14 |
| Campo elétrico | 21 | 29.905 | 19 |
| GNSS | 1.061 | 148.905 | 24 |

**Os 1.124 arquivos conferem com o bruto.** Isso depois das correções, porque a primeira rodada e a leitura dos resultados acharam seis erros do gerador e dois deste documento:

- **O MAAP dizia que o ar estava limpo com a bomba parada.** Sem vazão, ele continua gravando, com zero de carbono negro. São 310 registros, 26 horas, quase todas em 30/11 e 01/12/2026, e o arquivo os trazia como bons. Agora eles ganham uma marca: sem vazão não há medida. Pela mesma regra, os gases do Picarro dependem da pressão e da temperatura da cavidade, e o campo elétrico, da corrente de fuga; nos dias daqui, os dois estavam sempre em ordem.
- **Dois dias do MAAP se perdiam.** Em 01/12/2026, a serial ligada no meio de uma linha deixou no servidor um arquivo com uma linha estragada e mais nada. Lido junto com os vizinhos, ele reprovava o dia inteiro: 253 registros, 21 horas. Agora um arquivo só com lixo fica de fora, com aviso.
- **Quatro dias do campo elétrico nunca seriam gerados pela rotina.** O arquivo de 13/09/2023 vai até o dia 18, e o gerador só olhava as primeiras 24 horas dele.
- **O número de série do logger do campo elétrico estava errado nos arquivos de 2023 e 2024.** Era um valor fixo na ficha, e o logger foi trocado entre janeiro de 2024 e maio de 2026. Agora ele sai do cabeçalho de cada arquivo bruto, inclusive na estação, que manteve o mesmo logger nos quatro anos.
- **O arquivo do MAAP e o do GNSS diziam que o aparelho mede a cada minuto.** O texto veio do molde do Parsivel². São 5 e 10 minutos. O do Picarro passou a dizer que é a média de 1 minuto de medidas de 1 segundo.
- **A diferença entre os relógios do MAAP não estava no arquivo**, ao contrário do que este documento dizia. Agora está, no atributo `clock_offset`.
- **Os horários repetidos do GNSS não têm o mesmo valor**, ao contrário do que este documento dizia. Veja abaixo.

As contas entre as colunas são refeitas com os valores que estão no NetCDF. É a proteção contra um engano que os dois agentes tivessem em comum: se os dois trocassem a mesma coluna do GNSS, refazer daria igual, e a conta não fecharia. Se ela falha em poucos passos, a leitura está certa e quem não estava bem era o aparelho: vira aviso. Foi o caso do MAAP em 11/10 e 16/12/2026.

Os testes põem 25 tipos de erro nos arquivos destes quatro aparelhos e 4 no programa que gera, e o auditor acha os 29. Os mesmos erros foram postos em arquivos de verdade, em dois dias de cada aparelho, e ele achou todos.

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

## O que falta do grupo

1. O que houve com o MAAP em 30/11, 01/12 e desde 16/12/2026.
2. A altura das seis entradas do Picarro, e a data em que ele passou a alternar.
3. A troca da bateria do logger do campo elétrico, e a coleta automática dele.
4. Por que a série do GNSS parou, o que querem dizer os rótulos `RADIO` e `GNSSM` da coluna de meteorologia, e se vale mesmo o primeiro dos dois valores de 18/09 a 17/10/2023.
5. Quais desses aparelhos devem entrar na rotina diária. Basta trocar a lista de `--aparelhos` no agendamento.

O ceilômetro e o MRR continuam de fora: os dois medem perfis, e a física deles precisa ser escrita e conferida antes.
