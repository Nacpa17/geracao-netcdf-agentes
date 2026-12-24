# Decisões para o grupo: padrão ARM, trilha `observation_*` e qualidade do RD-80

Situação em 28/11/2026, com a parte de qualidade atualizada em 23/12/2026 · para o Alan e o grupo do ATTO-Campina

O gerador reproduz o RD80-Processing 3.1 (25 das 26 variáveis em comum idênticas) e passa no validador com o padrão ARM 1.3 sem erros, mas com 11 avisos. Esses avisos, a trilha `observation_*` do 3.1, três cuidados de qualidade do manual e um padrão achado na validação dependem de decisões do grupo. Para cada ponto, este documento traz o que o padrão ou o manual diz, a proposta e o que muda para quem já usa os arquivos do 3.1. O esquema padrão do pacote não mudou: a proposta é um esquema à parte, para o grupo ver o resultado antes de decidir.

**Como ver a proposta funcionando**

```bash
python -m geracao_netcdf.gerar --aparelho rd80 --entrada dados_rd80 --saida saida/proposta \
    --esquema geracao_netcdf/aparelhos/rd80/netCDF_info_proposta_arm.json
python -m geracao_netcdf.validador saida/proposta/*.nc --padrao arm \
    --esquema geracao_netcdf/aparelhos/rd80/netCDF_info_proposta_arm.json
```

Com os dados de 15 a 18/12/2024: nota 100, 0 erros e 0 avisos nos 4 dias, e nenhum valor muda em relação ao esquema atual (`tests/test_geracao_proposta_arm.py`). O esquema da proposta é gerado por `scripts/esquema_rd80_proposta_arm.py`, que dá para editar para aplicar só os itens aprovados.

## Resumo

| # | Ponto | Proposta | O que muda no arquivo | Avisos que somem |
|---|---|---|---|---|
| A1 | `data_level` | `"b1"` | um atributo | 2 |
| A2 | `doi` | só o número, com a URL em `doi_url` | dois atributos | 2 |
| A3 | `title` | incluir | um atributo novo | 1 |
| A4 | QC em 64 bits | `int32` (e `base_time` também) | tipo de 5 variáveis | 3 |
| A5 | `qc_number_detected_particles` | manter o nome; `long_name = "Quality check results"` | um atributo | 1 |
| A6 | `qc_calibration` | renomear para `calibration_period` | nome de 1 variável | 1 |
| A7 | formato | `NETCDF4_CLASSIC` com compressão | formato | 1 |
| A8 | `Conventions` | `"ARM-1.3 CF-1.8"` | um atributo | — |
| O | trilha `observation_*` | arquivo a0 à parte, ou nada | — | — |
| Q1 | botão TEST (classe 7) | novo bit de QC, "Bad" | um bit | — |
| Q2 | ruído de vento (classe 1) | novo bit de QC, "Indeterminate" | um bit | — |
| Q3 | tempo morto | não corrigir e dizer isso no arquivo | um `comment` | — |
| Q4 | padrão eletrônico (falha de energia) | novo bit de QC, "Bad" | um bit | — |

## Padrão ARM

As seções citadas são do *ARM Data File Standards 1.3* (DOE/SC-ARM-15-004, 2020).

### A1. `data_level`

- **Hoje:** `data_level = "ARM b1"`.
- **Padrão (5.1.3 e 6.7.1):** o nível é uma letra minúscula seguida de um número (ex.: `"a1"`), e `datastream` = `site_id` + `platform_id` + `facility_id` + "." + `data_level`.
- **Proposta:** `"b1"`. O datastream calculado passa a ser `attrd80CA.b1`, igual ao que já está no arquivo e no nome dele. O produto cumpre o requisito do b1: tem QC de pelo menos uma medida numa variável própria (`qc_number_detected_particles` e `qc_sample_interval`).
- **Impacto:** só o valor do atributo.

### A2. `doi` e `doi_url`

- **Hoje:** `doi = "https://doi.org/10.60748/4c5q-t550"`, sem `doi_url`.
- **Padrão (6.7.1):** `doi` guarda só o número, como texto (ex.: `"10.5439/1039926"`); a URL completa vai em `doi_url`.
- **Proposta:** `doi = "10.60748/4c5q-t550"` e `doi_url = "https://doi.org/10.60748/4c5q-t550"`.
- **Impacto:** só atributos; quem lia a URL em `doi` passa a ler em `doi_url`.

### A3. `title`

- **Hoje:** ausente.
- **Padrão (6.7.1, recomendado):** descrição curta, em inglês, como um título de publicação.
- **Proposta** (o texto final é do grupo): *ATTO-Campina Joss-Waldvogel impact disdrometer (RD-80): 1-minute raindrop size distribution and derived rain parameters*.
- **Impacto:** um atributo novo.

### A4. QC em 32 bits

- **Hoje:** `qc_time`, `qc_number_detected_particles`, `qc_sample_interval` e `qc_calibration` em `int64`, assim como `base_time`.
- **Padrão (6.8.2):** QC em inteiro, de preferência de 32 bits; mais que isso só se os testes não couberem. O maior bit usado hoje é o 6 (valor 32, em `qc_sample_interval`).
- **Proposta:** `int32` nas quatro e em `base_time` (a ARM usa `int`; os segundos desde 1970 cabem em 32 bits até 2038). É o que permite o modelo clássico do A7: o netCDF-3 e o NETCDF4_CLASSIC não têm `int64`.
- **Impacto:** só o tipo; os valores são os mesmos.

### A5. `qc_number_detected_particles`

- **Hoje:** o nome sugere o QC de `number_detected_particles`, que não existe (a variável de dado é `number_detected_drops`). Mas esse QC vale para 12 variáveis, todas as que dependem das contagens (`num_drop`, `number_detected_drops`, `rain_rate`, `radar_reflectivity` etc.), e todas o citam em `ancillary_variables`.
- **Padrão:** o 6.8.2 cobre o QC de uma variável (nome `qc_<variável>`); o 6.8.9, o QC resumido de várias variáveis (nome com `qc_` que não coincide com nenhuma variável de dado e `long_name = "Quality check results"`).
- **Proposta:** é o caso do 6.8.9: manter o nome e trocar só o `long_name`. Renomear para `qc_number_detected_drops` também tiraria o aviso, mas diria que o QC é só dessa variável e quebraria quem já lê o nome atual.
- **Impacto:** um atributo.

### A6. `qc_calibration`

- **Hoje:** liga o bit *i* a partir da *i*-ésima data de calibração. Não é resultado de teste, é indicador de estado (já está no formato do 6.5.2, com `flag_masks` e `flag_meanings`).
- **Padrão (6.5 e 6.8.2):** estado é informação separada do QC, e o prefixo `qc_` é dos resultados de testes.
- **Proposta:** renomear para `calibration_period`, sem mudar os valores. Na proposta, o plug-in não muda: o esquema diz que a variável vem do plug-in com o nome antigo (`plugin_name`). Opcional: como cada minuto está em um só período, o formato do 6.5.1 (`flag_values` 0, 1, 2 e 3) seria mais simples que bits acumulados, mas mudaria os valores.
- **Impacto:** o nome de uma variável; scripts que leem `qc_calibration` precisam trocar o nome.

### A7. Formato

- **Hoje:** NETCDF4.
- **Padrão (4.0):** o formato preferido é o netCDF-3; o NETCDF4 clássico é aceito para usar compressão, se ela reduzir o volume em pelo menos 50% ou facilitar o uso.
- **Medido nos 4 dias:** em netCDF-3, 362 KB por dia; em NETCDF4_CLASSIC comprimido, de 105 a 153 KB, uma redução de 58 a 71%. Os arquivos do 3.1, com a trilha, têm de 592 a 714 KB.
- **Achado:** com o bloco (*chunk*) padrão da biblioteca para a dimensão ilimitada `time`, o arquivo comprimido saía **maior** que o netCDF-3 (372 a 425 KB). Desde a versão 1.1.0, o gerador grava um bloco por dia em qualquer formato com compressão, e os arquivos ficaram cerca de 3 vezes menores.
- **Proposta:** NETCDF4_CLASSIC, que passa no critério dos 50%. Quem preferir o netCDF-3 pode usar `--formato NETCDF3_64BIT_OFFSET` com o mesmo esquema, que também passa sem avisos.
- **Impacto:** netCDF4-python, xarray, MATLAB e ncdump abrem os três formatos. O modelo clássico não aceita `int64` nem texto de tamanho variável; por isso depende do A4.

### A8. `Conventions`

- **Hoje:** `"CF-1.8, ARM-1.2"`.
- **Padrão (6.7.1):** "ARM-" mais a versão do padrão, de preferência primeiro, separado por espaço (ex.: `"ARM-1.0 CF/Radial-1.6 ..."`).
- **Proposta:** `"ARM-1.3 CF-1.8"`, já que a validação usa a versão 1.3. Se o grupo seguiu a 1.2 de propósito, fica `"ARM-1.2 CF-1.8"`.
- **Impacto:** um atributo. O validador não cobra este ponto.

## Trilha `observation_*`

- **Hoje:** o 3.1 grava, além da grade de 1 minuto, as observações originais: a dimensão `observation` com 13 variáveis `observation_*` (horário original e nominal, limites, seleção, contagens, intervalo, taxa e acumulados do aparelho, arquivo e linha de origem, `qc_time` da observação e o *status* do aparelho como texto), mais `time_observed`, `integration_source_time`, `integration_source_interval`, `source_record_count` e 13 `qc_*_summary`: 58 variáveis no total. O gerador grava 26 e registra a origem nos atributos globais `input_source` e `input_sha256` e nos bits de `qc_time`.
- **Padrão (5.1.3):** o b1 é o produto com QC; o dado bruto convertido para netCDF é o nível a0, "usado como entrada de produtos de nível mais alto". O padrão não proíbe dimensões extras no b1, mas a trilha é, por natureza, dado de nível a0. Além disso, `observation_status` é texto de tamanho variável, que só o NETCDF4 completo aceita (conflita com o A7).
- **Opções:**
  1. deixar fora do b1, como hoje, com a origem nos globais e em `qc_time`;
  2. variáveis opcionais no b1, ligadas por uma opção do gerador: auditoria no mesmo arquivo, que fica maior (os do 3.1, com a trilha, têm de 592 a 714 KB) e precisa de NETCDF4 completo (ou do *status* como vetor de caracteres);
  3. um arquivo a0 por dia (`attrd80CA.a0.AAAAMMDD.000000.nc`) com as observações originais, e o b1 só com a grade. É como a ARM separa o dado convertido (a0) do produto (b1).
- **Recomendação:** a opção 3, se o grupo quiser manter a auditoria; senão, a 1. Quanto aos `qc_*_summary`: cada variável já aponta os seus QCs em `ancillary_variables`; se o grupo quiser um QC por variável, o padrão (6.8.2) o chama de `qc_<variável>` (ex.: `qc_rain_rate`).

## Qualidade

### Q1. Botão TEST do processador

- **O que acontece:** com o TEST apertado, o processador manda ao sensor um trem de pulsos de 1000 Hz, com o circuito de reconhecimento de sinal desligado (manual do RD-80, seções 8 e 9). O manual da ARM (TR-111, seção 8.0) diz que o teste semanal gera algumas centenas de gotas na classe 7 (1 mm), com pouca ou nenhuma gota nas outras classes, e que esses minutos devem ser ignorados. Trezentas gotas de 1,1 mm num minuto equivalem a uma chuva falsa de cerca de 2,6 mm/h.
- **Nos dados de 15 a 18/12/2024:** nenhum minuto com 100 ou mais gotas na classe 7 e 90% ou mais das gotas nela. Os máximos da classe 7 (até 249 gotas) aparecem em chuva de verdade, espalhada pelas classes.
- **Proposta:** um teste novo em `qc_number_detected_particles` (bit 5, avaliação "Bad"): minuto com N ou mais gotas na classe 7 e quase nenhuma nas outras. O N sai das datas reais de teste no ATTO-Campina.
- **De dezembro de 2022 a dezembro de 2026** ([validação](validacao.md)): nenhum minuto com a assinatura do TEST longe de chuva.
- **Pedido ao grupo:** as datas (ou o dia da semana e o horário) em que o TEST é apertado, e se preferem marcar esses minutos ou apagá-los.

### Q2. Vento e ruído

- **O que acontece:** o vento faz o sensor vibrar e gera gotas pequenas falsas, em geral na classe de 0,3 mm, a primeira (TR-111, seção 8.0). O manual do RD-80 (seção 5) recomenda instalar o sensor no nível do chão, longe de prédios, com material amortecedor, porque ruído acústico alto prejudica as gotas pequenas.
- **Nos dados de 15 a 18/12/2024:** um critério simples (5 ou mais gotas, com 90% ou mais na classe 1) marca 3 minutos, todos no fim de eventos de chuva (ex.: 285, 156, 38, 10 e 1 gotas em minutos seguidos), o que parece garoa de verdade. Por isso o teste não pode olhar só o minuto.
- **Proposta:** um teste novo (bit 6, avaliação "Indeterminate"): gotas só na classe 1, sem chuva nos minutos vizinhos. Se houver anemômetro no sítio, dá para usar o vento diretamente.
- **Com o anemômetro da estação** ([validação](validacao.md)): longe de qualquer chuva, com o Parsivel² sem nenhuma partícula, o RD-80 contou alguma gota em 6% dos minutos com vento até 1 m/s e em 12% com 1 a 2 m/s, 80% delas na menor classe. No acumulado isso quase não pesa.

### Q3. Tempo morto

- **O que acontece:** depois de cada gota, o cone do sensor ainda vibra, e o aparelho perde gotas pequenas na chuva forte. O fabricante fornece uma matriz de correção (Sheppard e Joe, 1994), mas ela não acrescenta gotas em classes vazias e aumenta muito os momentos altos, como a taxa de chuva; por isso muitos usuários não a aplicam (Tokay et al., 2001). O relatório TR-275 da ARM (2021) põe o tempo morto entre as limitações conhecidas do Joss-Waldvogel.
- **Hoje:** nem o 3.1 nem o gerador corrigem, e o guia do DISDRODATA 2.0 não descreve correção.
- **Proposta:** não corrigir e dizer isso no arquivo, num `comment` de `num_drop` (ex.: *No dead-time correction applied*). Para avaliar o efeito, a comparação com um pluviômetro que o manual do RD-80 sugere (seção 6.3: até cerca de 15% de diferença em chuva contínua de 1 a 10 mm/h) serve também para isso.
- **O tamanho do efeito aqui** ([validação](validacao.md)): das gotas até 1 mm que o Parsivel² conta, o RD-80 conta 93% em chuva de 0,5 a 2,5 mm/h, 50% de 10 a 50 mm/h e 8% acima de 50 mm/h. As de 1,5 a 4 mm não mudam. No acumulado o efeito é pequeno; em N(D) abaixo de 1 mm, não.
- **Pedido ao grupo:** confirmar que não querem a correção, ou mandar a matriz do fabricante, se tiverem.

### Q4. Padrão eletrônico, de falha de energia

- **O que acontece:** o RD-80 às vezes grava um minuto com sempre as mesmas contagens: 28 a 31 gotas na classe 20, 13 na classe 6, 2 na 5, 1 na 4 e uma ou nenhuma nas outras. Cada um vale cerca de 0,47 mm de chuva que não caiu. Em 136 dos minutos, o padrão aparece duas vezes ou mais.
- **Por que não é chuva:** nenhuma chuva repete as 20 contagens, nem enche a última classe e deixa vazias as duas anteriores. Nos 313 minutos com o padrão em que o Parsivel² tinha dado, ele marcou zero.
- **Por que parece energia:** em 30 dos 57 episódios, a estação ou o Parsivel² perdeu ou voltou a ter dado a até 5 minutos. Por acaso seriam 0,3% dos minutos.
- **Quanto pesa:** 794 minutos e 458,5 mm de dezembro de 2022 a dezembro de 2026, 5,8% da chuva do RD-80. Em setembro de 2023, 366,6 dos 441 mm do mês. De março de 2020 a novembro de 2022, outros 100 minutos e 57 mm, 54 deles em 01/05/2021.
- **Hoje:** a auditoria diária avisa, e o NetCDF guarda as contagens como vieram.
- **Proposta:** um teste novo em `qc_number_detected_particles` (bit 7, avaliação "Bad"): 25 ou mais gotas na classe 20, pelo menos 5 vezes a soma das classes 18 e 19, e 11 ou mais na classe 6 por repetição.
- **Pedido ao grupo:** aprovar o bit, e conferir no caderno de campo as quedas de energia de setembro de 2023.

## O que preciso do grupo

1. Aprovar ou ajustar A1 a A8; o texto do `title` é de vocês.
2. Trilha `observation_*`: opção 1, 2 ou 3.
3. Q1: datas dos testes com o botão TEST, e marcar ou apagar esses minutos.
4. Q2: aprovar o bit do ruído de vento.
5. Q3: confirmar que fica sem correção de tempo morto.
6. Q4: aprovar o bit do padrão eletrônico.

Com as respostas, a mudança no gerador é pequena: o esquema aprovado passa a ser o `netCDF_info.json` do RD-80, e os testes Q1, Q2 e Q4 entram no plug-in, com os bits descritos no esquema.

## Fontes

- ARM Standards Committee. *ARM Data File Standards*, versão 1.3. DOE/SC-ARM-15-004, 2020: seções 4.0, 5.1.3, 6.5, 6.7.1, 6.8.2 e 6.8.9.
- Bartholomew, M. J. *Impact Disdrometer Instrument Handbook*. DOE/SC-ARM-TR-111, 2016: seções 8.0 e 19.4.2.
- Distromet. *Disdrometer RD-80 Operating Instructions*, 2015: seções 5, 6.3, 8 e 9.
- Tokay, A.; Kruger, A.; Krajewski, W. F. Comparison of drop size distribution measurements by impact and optical disdrometers. *Journal of Applied Meteorology*, v. 40, p. 2083–2097, 2001.
- Wang, D.; Bartholomew, M. J.; Giangrande, S. E.; Hardin, J. C. *Analysis of Three Types of Collocated Disdrometer Measurements at the ARM Southern Great Plains Observatory*. DOE/SC-ARM-TR-275, 2021.
