# Picarro, MAAP, medidor de campo elétrico e GNSS

Quatro aparelhos do FTP do ATTO-Campina que não tinham NetCDF. Cada um é descrito só por fichas, sem código próprio: uma diz como o arquivo está escrito, a outra, de que coluna sai cada variável, e um terceiro bloco, onde ele fica no servidor.

```bash
atto-campina --de 2026-12-19 --ate 2026-12-20 --aparelhos picarro
atto-campina --de 2025-12-01 --ate 2025-12-31 --aparelhos gnss efm maap
```

Eles **não entram na rotina diária por padrão**: ela continua com o RD-80, o Parsivel² e a estação. O validador aprova todos no padrão ARM 1.3, sem erros: o Picarro e o campo elétrico com nota 100, o MAAP com 94 e o GNSS com 94 a 97. Os avisos são o número de série, que os arquivos do MAAP e do GNSS não trazem, a umidade saturada do GNSS e os 5 minutos do MAAP, que começam um minuto depois do passo da grade.

| Aparelho | No servidor | Passo | Dias convertidos aqui |
|---|---|---|---|
| Picarro CFGDS2402, isótopos do CO₂ | `Picarro/AAAA/MM/DD/`, um arquivo a cada 2 h, uma linha por segundo | 1 min | 19 e 20/12/2026 |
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

## O que cada um mostrou

### Picarro

- **Desde 2026 ele alterna seis entradas de ar, 5 minutos em cada.** Depois da troca, ainda mede o ar da entrada anterior por cerca de 1 minuto, e leva uns 2 para assentar. O NetCDF marca esses minutos no `qc` e diz a entrada em `inlet_position`. Em 19/12/2026 foram 865 dos 1.440 minutos; os 575 que sobram são bons.
- **Quem não marcar erra a média.** Com os minutos da troca dentro, a média horária de uma entrada muda 2,5 ppm no caso típico e até 21,6 ppm.
- **As médias de 2 e 5 minutos que o próprio aparelho grava não servem**: elas misturam duas entradas. O NetCDF usa o valor instantâneo.
- **O sinal faz sentido.** O CO₂ médio vai de 488 a 545 ppm conforme a entrada, e a reta de Keeling dá −27,7‰ (r = 0,997), o valor típico da respiração da floresta.
- **Falta:** a altura de cada entrada, que não está no arquivo, e a calibração com gases de referência. As frações são as do aparelho.

### MAAP

- **O relógio do aparelho não é o do computador.** Ele estava uns 3 minutos adiantado em outubro e uns 3 a 4 atrasado em dezembro. O arquivo traz os dois; o NetCDF usa o do aparelho e guarda a diferença do dia num atributo, com aviso.
- **O arquivo começa com lixo** da porta serial ligada no meio de uma linha, e às vezes cola o sinal de menos no número anterior. A leitura conserta a linha colada e deixa a estragada de fora.

### Medidor de campo elétrico

- **A bateria de lítio do logger precisa ser trocada.** Ela estava em 0,5 V em 2023, 0,19 V em 2024 e 2,17 V em 2026, e abaixo de 2,7 V o relógio se perde quando falta energia. O NetCDF e a conferência avisam.
- Ele perde o registro da meia-noite todos os dias, e a umidade dentro da caixa subiu de 45% para 75%.
- **Falta** levar o aparelho para a coleta automática: os arquivos estão numa pasta chamada `manual`, com 21 dias em três anos.

### GNSS

- **De 22/11 a 02/12/2022 a água precipitável está uns 14% alta**, porque o termômetro ficou travado em 99,55 °C. O arquivo não marca nada. O NetCDF marca, porque a ficha diz de que entradas cada conta depende (`depende_de`).
- A umidade satura em 110% à noite desde o fim de 2023. A água precipitável não depende dela.
- 3.819 horários aparecem repetidos no arquivo, com o mesmo valor.
- **Contra a estação, em 2024:** temperatura com diferença de 0,03 °C (r = 0,991) e pressão com 2,0 hPa (r = 0,983). Os relógios batem.
- A série do servidor parou em 04/01/2026.

## O que falta do grupo

1. A altura das seis entradas do Picarro, e a data em que ele passou a alternar.
2. A troca da bateria do logger do campo elétrico, e a coleta automática dele.
3. Por que a série do GNSS parou, e o que querem dizer os rótulos `RADIO` e `GNSSM` da coluna de meteorologia.
4. Quais desses aparelhos devem entrar na rotina diária. Basta trocar a lista de `--aparelhos` no agendamento.

O ceilômetro e o MRR continuam de fora: os dois medem perfis, e a física deles precisa ser escrita e conferida antes.
