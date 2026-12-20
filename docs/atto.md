# ATTO-Campina: o agente que busca, processa, audita e avisa

Versão 1.8.0, 20/12/2026.

## O que o orientador pediu (reunião de 03/12/2026)

Hoje um computador no sítio coleta os dados e os manda para uma máquina central, que os envia ao FTP do LFA/USP; dali saem os relatórios semanais com as figuras (`Relatorio/` no FTP). A proposta é um **agente autônomo** que:

- busque o dado bruto, processe e gere o NetCDF completo;
- mantenha os dados **rastreáveis**;
- **audite** o resultado e **avise o professor por e-mail** quando houver problema;
- cuide também de **aparelhos novos**, criando o código, e não só o NetCDF;
- tenha um **painel com chat**;
- rode num **Linux**, instalado com `pip`, **sem GPU**; a GPU fica só para treinar o modelo.

| Pedido | Onde está | Situação |
|---|---|---|
| Buscar o bruto, gerar o NetCDF, rastrear | `atto-campina` ([`atto.py`](../geracao_netcdf/atto.py), [`coleta.py`](../geracao_netcdf/coleta.py)) | pronto: RD-80, Parsivel² e estação meteorológica |
| Auditar | [`auditoria.py`](../geracao_netcdf/auditoria.py) | pronto |
| Avisar por e-mail | [`aviso.py`](../geracao_netcdf/aviso.py), `atto-campina --avisar` | pronto; falta a conta de e-mail e a máquina que vai rodar |
| Figuras | [`figuras.py`](../geracao_netcdf/figuras.py) | pronto |
| Painel com chat | `atto-campina-painel` ([`painel_atto.py`](../geracao_netcdf/painel_atto.py), [`chat_dados.py`](../geracao_netcdf/chat_dados.py)) | pronto; chat sem modelo ou com modelo em CPU ou por API |
| Aparelho novo, criando o código | `aparelho-novo` ([`aparelho_novo.py`](../geracao_netcdf/aparelho_novo.py), [`fisica_ficha.py`](../geracao_netcdf/fisica_ficha.py)) | pronto para aparelhos de física simples (estação, pluviômetro...); a estação meteorológica do ATTO foi criada assim |
| Modelo treinado | [`treino.py`](../geracao_netcdf/treino.py), [`scripts/treinar_lora.py`](../scripts/treinar_lora.py), [`sdumont/treino.srm`](../sdumont/treino.srm) | treinado no SDumont2nd em 09/12/2026: o 7B chegou ao nível do 14B; comprimido (Q8_0) e servido pelo Ollama, dá o mesmo resultado num PC sem placa de vídeo (16/12/2026) |

## Instalar e rodar

```bash
pip install "geracao-netcdf[painel] @ git+https://github.com/Nacpa17/geracao-netcdf-agentes"
atto-campina --de 2024-01-01 --ate 2024-01-31        # um período
atto-campina --ontem --avisar                         # todo dia: o dia anterior, e e-mail se houver alerta
atto-campina-painel --saida netcdf_atto               # painel no navegador
```

Para cada aparelho e dia, o `atto-campina`:

1. **Coleta:** baixa do FTP do LFA/USP só o que ainda não tem, num espelho das pastas do servidor (`dados_atto/`). Anota no `manifesto.jsonl` a URL, a data no servidor, o tamanho e o SHA-256 de cada arquivo bruto.
2. **Gera o NetCDF diário** no padrão ARM, com o SHA-256 dos brutos no atributo `input_sha256`. Do NetCDF se chega ao arquivo bruto e, pelo manifesto, à URL de origem.
3. **Audita** (tabela abaixo), sem modelo de linguagem.
4. **Faz as figuras** do dia e do período.
5. **Avisa por e-mail** os alertas novos, com `--avisar`.

A saída fica em `netcdf_atto/`: os NetCDFs por aparelho, as figuras, `auditoria.json` e `AUDITORIA.md` (alertas primeiro). O código de saída é 1 quando há alerta.

| Conferência | Como | Nível quando falha |
|---|---|---|
| Cobertura do dia | minutos com dado | alerta sem nenhum dado; aviso abaixo de 90% |
| Coerência do Parsivel² | intensidade e refletividade calculadas do espectro bruto contra as do próprio aparelho; soma do espectro contra o número de partículas | alerta se não bate na maioria dos minutos (leitura errada); aviso para minutos isolados (partícula que o aparelho descartou) |
| Coerência do RD-80 | chuva das contagens contra a coluna RI do aparelho | alerta |
| Faixas válidas (estação) | valores fora de [valid_min, valid_max]; o mesmo valor o dia inteiro | alerta acima de 5% (unidade ou coluna trocada); aviso para picos e sensor travado |
| Relógios | a chuva de cada aparelho contra a do RD-80, minuto a minuto (o pluviômetro de báscula pode atrasar até 2 min) | alerta, dizendo a defasagem |
| Chuva do dia | um aparelho com menos de 30% da chuva que os outros viram | aviso (entupido, parado?) |
| Estado do Parsivel² | status do sensor, tensão, número de série | alerta (aparelho trocado, laser danificado) ou aviso |
| NetCDF | validador do esquema e do padrão ARM 1.3 | alerta se reprovado |
| Dado chegando (`--ontem`) | data do último arquivo no FTP | alerta com mais de 6 h sem arquivo novo |

## Aviso por e-mail

A configuração fica fora do repositório, em `~/.config/atto-campina/email.json`:

```json
{
  "servidor": "smtp.gmail.com", "porta": 587, "seguranca": "starttls",
  "usuario": "conta.do.robo@gmail.com",
  "de": "ATTO-Campina <conta.do.robo@gmail.com>",
  "para": ["professor@exemplo.br"],
  "senha_env": "ATTO_SMTP_SENHA"
}
```

A senha vem da variável de ambiente `ATTO_SMTP_SENHA` (no Gmail, uma "senha de app"); o programa recusa um arquivo com a senha dentro. `atto-campina --testar-email` manda um e-mail de teste. O mesmo alerta (aparelho, conferência e dia) não é mandado de novo dentro de 24 h.

Para rodar todo dia com o cron, com `ATTO_SMTP_SENHA` num arquivo legível só pelo dono:

```cron
30 1 * * *  . $HOME/.config/atto-campina/senha.env && atto-campina --ontem --avisar --dados /dados/atto --saida /dados/netcdf_atto
```

## Aparelhos

### RD-80 (JOSS)

O mesmo plug-in da comparação com o RD80-Processing do grupo. No FTP chega um arquivo a cada 24 minutos.

### Parsivel²: lido do telegrama

O logger grava o telegrama do Parsivel² com um campo por linha (`01:0000.597`, `07:25.939`...; o espectro bruto vem no campo 93, com 1024 valores). O leitor está em [`aparelhos/parsivel2/telegrama.py`](../geracao_netcdf/aparelhos/parsivel2/telegrama.py), e a física é a do ingest da ARM, conferida antes com arquivos `sgpldE13.b1`. O que foi conferido no dado real:

- **Ordem do espectro:** os valores vêm como [velocidade][tamanho]. Nessa ordem, a velocidade média de cada classe de tamanho segue a curva de queda; e a soma do espectro é o número de partículas que o aparelho contou.
- **Relógio:** a chuva de 20/01/2024 aparece no Parsivel² exatamente 1 minuto depois do RD-80 (correlação 0,999). O relógio está em UTC, e o horário do telegrama marca o **fim** do minuto.
- **Coerência:** a intensidade calculada do espectro dá 0,976 vez a do aparelho; a refletividade fica 0,56 dB abaixo.
- **NetCDF:** 46 variáveis no modelo do `ld.b1` da ARM, nota 100 no esquema e no padrão ARM 1.3.
- **Aparelho trocado:** o número de série é 390637 em janeiro de 2024 e 452948 em agosto de 2026. O NetCDF grava o do dia, e a auditoria avisa quando muda.

### Estação meteorológica: criada por fichas

Arquivos TOA5 diários do logger Campbell CR800 (`EstacaoMet/` no FTP): temperatura, umidade, pressão, vento e chuva do pluviômetro de báscula, a cada minuto. O aparelho [`aparelhos/met_campina/`](../geracao_netcdf/aparelhos/met_campina/) não tem código próprio, só duas fichas:

- `ficha_leitura.json`: como o arquivo está escrito (TOA5; `TIMESTAMP` marca o fim do minuto, em UTC);
- `ficha_fisica.json`: de que coluna sai cada variável no padrão ARM, com a unidade de origem e a de destino (por exemplo, pressão em mbar → kPa), a operação ("valor" ou "taxa": mm por minuto → mm/h) e a faixa válida.

O esquema do NetCDF é gerado da ficha da física (`fisica_ficha.esquema`), com tempo, posição e `qc_*` no padrão ARM 1.3: nota 100. O relógio foi conferido pela chuva: o pluviômetro registra 1 minuto depois do RD-80, o tempo de encher a báscula, e não 4 horas, como seria em hora local.

## Aparelho novo pelo agente

```bash
aparelho-novo --nome met_x --entrada DADOS_*.dat --saida novo_met \
    --descricao "estação Campbell; relógio em UTC" --referencia-chuva netcdf_atto/rd80 \
    [--llm openai:qwen2.5:7b@http://localhost:11434/v1]
```

1. **Leitura:** o TOA5 da Campbell é reconhecido pelo cabeçalho (nomes, unidades, processamento, série do logger); os outros arquivos passam pelos detectores da ficha de leitura.
2. **Física:** cada coluna vira uma variável no padrão ARM pelo nome e pela unidade (temperatura, umidade, pressão, vento, chuva, radiação, bateria). Coluna que não se reconhece fica de fora, e o relatório diz quais.
3. **Modelo (opcional):** ele confere as duas fichas contra a descrição e responde só JSON; nada que ele escreve é executado.
4. **Conferência:** lê, calcula, confere as faixas (unidade trocada aparece aqui), o validador ARM e, com uma referência de chuva do sítio, o relógio. Reprovou: volta ao modelo com o que corrigir.
5. **Aprovado:** o aparelho fica em `<saida>/aparelho/<nome>/`, com fichas, esquema, constantes e `__init__.py`. Copiado para `geracao_netcdf/aparelhos/`, ele vira um aparelho registrado.

Sem modelo, os arquivos da estação do ATTO passam na 1ª tentativa e dão as mesmas variáveis do `met_campina`. Nos testes, uma pressão declarada em kPa (1002 kPa, fora da faixa) é reprovada, e o modelo a corrige para mbar na 2ª tentativa, guiado pelo retorno da conferência.

O limite: a ficha da física cobre a física de conversão e conta simples. Um aparelho com física própria, como um disdrômetro novo, ainda precisa da física escrita e conferida contra valores de referência (exemplos do manual, arquivos da ARM), como foi feito com o RD-80 e o Parsivel².

## Figuras

- **Por dia** (`figuras/dia_AAAAMMDD.png`): a intensidade de chuva dos três aparelhos, a distribuição das gotas no tempo do Parsivel² e do RD-80, temperatura e umidade, pressão e vento.
- **Do período** (`figuras/periodo_*.png`): chuva por dia em cada aparelho, chuva acumulada e o diagrama de velocidade × tamanho das gotas do Parsivel², com a curva de Atlas et al. (1973).

## Painel com chat

`atto-campina-painel --saida netcdf_atto` abre no navegador:

- **Situação:** o último dia de cada aparelho, os alertas e os avisos.
- **Abas:** as figuras, a tabela diária com os NetCDFs para baixar, a auditoria e o chat.

O chat responde a partir da tabela diária e da auditoria, e diz quando a resposta não está nos dados:

- **Sem modelo:** chuva ou temperatura num dia, alertas e o dia mais recente.
- **Com modelo:** qualquer pergunta. Sem GPU, use um modelo pequeno pelo Ollama (`--llm openai:qwen2.5:3b@http://localhost:11434/v1`) ou um modelo por API.

## Treino do modelo (SDumont2nd)

1. **Dados:** `python -m geracao_netcdf.treino --n 3000 --correcoes 0.35` gera formatos **aleatórios** de arquivo do RD-80 (separador, inclusive espaços, decimal, aspas, linhas antes e depois dos nomes, arquivo sem nomes, data e hora, fuso, início ou fim do minuto, codificação), cada um com a ficha certa, sabida por construção. Cada exemplo é o mesmo pedido que o agente faz ao modelo; 35% deles trazem antes uma ficha errada e o retorno da conferência, como na 2ª tentativa. A ficha certa só entra se, aplicada pelo leitor, devolver exatamente a tabela que gerou o arquivo. Os formatos da avaliação ficam fora: os 7 do benchmark, os 6 novos e os 5 inéditos.
2. **Ajuste:** [`scripts/treinar_lora.py`](../scripts/treinar_lora.py) ajusta um Qwen2.5-Coder com LoRA, com a perda só na última resposta (a ficha certa), e grava o modelo fundido. Foi testado de ponta a ponta num modelo minúsculo e aleatório, em CPU. O de verdade precisa de GPU.
3. **No SDumont2nd:** `bash sdumont/preparar.sh ambiente` (agora com o `peft`) e depois `bash sdumont/preparar.sh treino`. O job gera os dados, ajusta o 7B (ou o modelo de `MODELO=...`) e roda o benchmark da ficha com o modelo ajustado nos 18 formatos, com e sem pontos de controle, ao lado do modelo base e do da rodada anterior.
4. **Sem GPU depois:** converta o modelo fundido para GGUF com o llama.cpp (`convert_hf_to_gguf.py --outtype q8_0`, passos em [`sdumont/windows/COMPRIMIR.txt`](../sdumont/windows/COMPRIMIR.txt)) e sirva pelo Ollama com o `Modelfile` de [`sdumont/windows`](../sdumont/windows/). O agente o usa como `openai:<nome>@http://localhost:11434/v1`.

Resultado de 09/12/2026: o 7B treinado acertou 7/7 no benchmark e 4/6 nos formatos novos, tudo na 1ª tentativa e sem entregar NetCDF errado, com ou sem pontos de controle. É o nível do 14B, com metade do tamanho; o 32B segue melhor nos formatos novos (5/6). O job inteiro levou 45 minutos numa H100. Só na CPU, sem GPU, o resultado foi o mesmo, com cerca de 1 minuto por arquivo (16 threads de um processador de servidor). Comprimido em Q8_0 (8,1 GB) e servido pelo Ollama num PC com Windows, também (16/12/2026): uns 4 minutos por formato só no processador (i5-12400F) e 10 s numa RTX 4070. A ficha é feita uma vez por formato novo, e a conversão dos arquivos não passa pelo modelo. Detalhes e próximos passos em [`docs/ficha.md`](ficha.md).

## Resultados

- **Janeiro de 2024**, RD-80 e Parsivel²: 62 NetCDFs aprovados; coerência com o próprio aparelho nos 23 dias de chuva; os relógios batem (correlação 0,993).
- **19 a 21/01/2024**, com a estação: 9 NetCDFs aprovados; os três relógios batem; o pluviômetro da estação não registrou os 2 mm de chuva que os dois disdrômetros viram em 19/01 (aviso).
- **Em 03/12/2026**, o `--ontem` deu um alerta de verdade: o último arquivo do RD-80 no FTP era das 08:00 UTC, havia 13 horas.

## O que ainda depende do grupo

- **E-mail:** a conta que vai mandar os e-mails e o endereço do professor.
- **Máquina:** o computador Linux que vai rodar o `atto-campina --ontem --avisar` todo dia e o painel.
- **Modelo treinado na máquina:** levar o `ficha-7b-q8_0.gguf` (8,1 GB) e o `Modelfile` para o computador Linux, quando ele existir.
- **Outros aparelhos do FTP:** o pluviômetro isolado, o ceilômetro, o GNSS, o MRR. Os de física simples entram pelo `aparelho-novo`; os outros precisam da física conferida antes.
