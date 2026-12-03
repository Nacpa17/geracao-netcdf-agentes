# ATTO-Campina: buscar, processar e auditar sozinho

Versão 1.6.0, 03/12/2026.

## O que o orientador pediu (reunião de 03/12/2026)

Hoje um computador no sítio coleta os dados e os manda para uma máquina central, que os envia ao FTP do LFA/USP; dali saem os relatórios semanais com as figuras (`Relatorio/` no FTP). A proposta é um **agente autônomo** que:

- busque o dado bruto, processe e gere o NetCDF completo;
- mantenha os dados **rastreáveis**;
- **audite** o resultado e **avise o professor** quando houver problema;
- cuide também de **aparelhos novos**, criando o código, não só o NetCDF;
- tenha um **painel com chat**;
- rode num **Linux**, instalado com `pip`, **sem GPU**; a GPU fica só para treinar o modelo.

Este documento descreve a primeira etapa, que já funciona, e o que falta.

## O que já funciona

```bash
pip install git+https://github.com/Nacpa17/geracao-netcdf-agentes
atto-campina --de 2024-01-01 --ate 2024-01-31      # um período
atto-campina --ontem                                # todo dia: o dia anterior + o dado está chegando?
```

(`atto-campina` é o mesmo que `python -m geracao_netcdf.atto`.) Para cada aparelho e dia:

1. **Coleta** ([`coleta.py`](../geracao_netcdf/coleta.py)): baixa do FTP do LFA/USP só o que ainda não tem, num espelho das pastas do servidor (`dados_atto/`), e anota no `manifesto.jsonl` a URL, a data no servidor, o tamanho e o SHA-256 de cada arquivo bruto.
2. **NetCDF diário** no padrão ARM ([`gerar.py`](../geracao_netcdf/gerar.py)), com o SHA-256 dos brutos no atributo `input_sha256`. Do NetCDF se chega ao arquivo bruto e, pelo manifesto, à URL de origem.
3. **Auditoria** ([`auditoria.py`](../geracao_netcdf/auditoria.py)), sem modelo de linguagem:

| Conferência | Como | Nível quando falha |
|---|---|---|
| Cobertura do dia | minutos com dado | alerta sem nenhum dado; aviso abaixo de 90% |
| Coerência do Parsivel² | intensidade e refletividade calculadas do espectro bruto contra as que o próprio aparelho calculou; soma do espectro contra o número de partículas | alerta se não bate na maioria dos minutos (leitura errada); aviso para minutos isolados (partícula que o aparelho descartou) |
| Coerência do RD-80 | chuva das contagens contra a coluna RI do aparelho | alerta |
| Relógios | chuva do Parsivel² contra a do RD-80, minuto a minuto: o mesmo evento tem de cair no mesmo minuto | alerta, dizendo a defasagem |
| Estado do Parsivel² | status do sensor (laser sujo ou danificado), tensão de alimentação, número de série | alerta (aparelho trocado, laser danificado) ou aviso |
| NetCDF | validador do esquema e do padrão ARM 1.3 | alerta se reprovado |
| Dado chegando (`--ontem`) | data do último arquivo no FTP | alerta com mais de 6 h sem arquivo novo |

A saída fica em `netcdf_atto/`: os NetCDFs por aparelho, `auditoria.json` e `AUDITORIA.md` (alertas primeiro, depois avisos e o que foi conferido e está certo). O código de saída é 1 quando há alerta, para o agendador avisar alguém.

### Parsivel²: aparelho novo, lido do telegrama

O logger do ATTO grava o telegrama do Parsivel² com um campo por linha (`01:0000.597`, `07:25.939`, ...; o espectro bruto no campo 93, com 1024 valores). O leitor está em [`aparelhos/parsivel2/telegrama.py`](../geracao_netcdf/aparelhos/parsivel2/telegrama.py), e a física é a mesma do ingest da ARM, já conferida antes com arquivos `sgpldE13.b1`. O que foi conferido no dado real:

- **Ordem do espectro:** os 1024 valores vêm como [velocidade][tamanho]. Nessa ordem, a velocidade média de cada classe de tamanho segue a curva de queda das gotas (1,4 m/s a 0,3 mm; 7,9 m/s a 3,75 mm); na ordem trocada, gotas de 1 mm cairiam a 0,3 m/s. E a soma do espectro é o número de partículas que o aparelho contou, em todos os minutos.
- **Relógio:** a chuva de 20/01/2024 aparece no Parsivel² exatamente 1 minuto depois do RD-80 (correlação 0,999). O relógio está em UTC, como o do RD-80, e o horário do telegrama marca o **fim** do minuto. A ferramenta guarda o início, como o RD-80.
- **Coerência:** a intensidade calculada do espectro dá 0,976 vez a do aparelho, e a refletividade fica 0,56 dB abaixo, com correlação acima de 0,999 nos minutos de chuva.
- **NetCDF:** 46 variáveis no modelo do `ld.b1` da ARM, aprovado com nota 100 no esquema e no padrão ARM 1.3.
- **Aparelho trocado:** o número de série no telegrama é 390637 em janeiro de 2024 e 452948 em agosto de 2026. O NetCDF grava o número de série do dia, e a auditoria avisa quando ele muda.

### Resultado: janeiro de 2024 inteiro

`atto-campina --de 2024-01-01 --ate 2024-01-31`: 264 MB de brutos baixados, 62 NetCDFs (9,9 MB), cerca de 10 minutos numa máquina Linux sem GPU, contando o download.

- Todos os 62 NetCDFs aprovados: o Parsivel² com nota 100; o RD-80 com os 11 avisos do padrão ARM que dependem de decisões do grupo (ver [`decisoes_do_grupo.md`](decisoes_do_grupo.md)).
- Dado em 100% dos minutos, nos dois aparelhos, em todos os dias.
- Coerência com o próprio aparelho em todos os 23 dias com chuva suficiente, nos dois.
- Relógios do Parsivel² e do RD-80 batem no mês inteiro (correlação 0,993 da chuva minuto a minuto).
- 5 avisos: minutos em que o espectro tem partículas que o próprio Parsivel² deixou fora da intensidade. Duas delas eram de 19 mm, grande demais para ser gota (inseto, folha ou respingo). O NetCDF guarda o espectro como veio, como faz a ARM.

### Rodando todo dia (Linux, sem GPU)

```cron
# todo dia à 01:30 UTC: o dia anterior; com alerta, manda o relatório por e-mail
30 1 * * *  atto-campina --ontem --dados /dados/atto --saida /dados/netcdf_atto || mail -s "ATTO-Campina: alerta" professor@exemplo < /dados/netcdf_atto/AUDITORIA.md
```

Em 03/12/2026, `atto-campina --ontem` deu um alerta de verdade: o último arquivo do RD-80 no FTP era das 08:00 UTC, havia 13 horas.

## O que falta

1. **Aviso automático:** o comando já devolve o código de alerta e o relatório; falta escolher o canal (e-mail, Telegram ou WhatsApp) e a máquina Linux que vai rodar.
2. **Figuras e painel com chat:** as figuras semanais (como as de `Relatorio/` no FTP) a partir dos NetCDFs, o estado de cada aparelho, os alertas e um chat que responde sobre os dados. O chat pode usar um modelo por API ou um modelo pequeno em CPU.
3. **Outros aparelhos do FTP:** a estação meteorológica (arquivos diários do Campbell), o pluviômetro, o ceilômetro, o GNSS, o MRR...
4. **Aparelho novo pelo agente:** para a leitura, a [ficha](ficha.md) já funciona. Para a física, a ideia é uma "ficha da física": o modelo preenche os parâmetros do manual (classes, área, velocidade de queda, tempo de integração), e a ferramenta só aprova se os números baterem com valores de referência (exemplos do manual, arquivos da ARM ou uma grandeza que o próprio aparelho calcula).
5. **Treino:** ajustar um modelo pequeno no SDumont2nd com as fichas e as conferências aprovadas, para rodar sem GPU. Ainda não se sabe se dá certo; é uma pergunta da IC.
