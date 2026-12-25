# Ficha do aparelho: dar o aparelho e receber o NetCDF

Versão 1.11.0, 23/12/2026 (a ideia é da 1.5.0, de 03/12).

## Por que mudar

Na abordagem anterior, o modelo escrevia o plug-in inteiro (`ler`, `dimensoes`, `calcular`) e o agente corrigia até o validador aprovar. As grades no SDumont2nd mostraram que isso não basta para o objetivo da IC, que é dar o aparelho e receber o NetCDF certo:

| Grade | Com exemplo | Do zero |
|---|---|---|
| 02/12 (v1.3.0; pandas 3) | 3/7 nos três tamanhos (7B, 14B, 32B) | 0/7 nos três |
| 03/12 (v1.4.0; pandas 2 e contrato pedindo todos os imports) | 7B 1/7; 14B 3/7; 32B 2/7 | 0/7 nos três |

Os erros não são de física nem de NetCDF: são de **leitura** (separador, decimal, data e hora, fuso, colunas) e de código (imports esquecidos, APIs que mudaram). E cada tentativa reescreve a física, que já estava validada.

## A ideia

O modelo deixa de escrever código. O que muda de um arquivo para outro do mesmo aparelho cabe numa **ficha de leitura** em JSON:

```json
{
  "aparelho": "rd80",
  "leitura": {
    "codificacao": "utf-8", "comentario": "#", "separador": ",", "decimal": ".",
    "linha_dos_nomes": 0, "linhas_depois_dos_nomes": 1,
    "tempo": {"colunas": ["data", "hora"], "formato": "%d/%m/%Y %H:%M",
              "fuso": "UTC", "marca": "inicio"},
    "colunas": {"Interval": "intervalo", "Status": "status", "contagens": "n1..n20",
                "RI": "RI", "RA": "RA", "RAT": "RAT"}
  }
}
```

Os campos estão documentados no início de [`geracao_netcdf/ficha.py`](../geracao_netcdf/ficha.py). O fluxo:

```mermaid
flowchart TD
    A["Arquivos brutos"] --> B["Detectores<br/>propõem a ficha e anotam o que supuseram"]
    D["Descrição da pessoa"] --> G["Regras<br/>fuso, início ou fim, dia e mês"]
    D --> M{{"Modelo de linguagem (opcional)<br/>as mesmas três coisas, com o trecho que as diz"}}
    M --> J["O programa confere o trecho<br/>e compara os dois leitores"]
    G --> J
    J --> F["Ficha de leitura"]
    B --> F
    R["Correção pela estrutura do arquivo,<br/>pelo relógio e pela física"] --> F
    F --> L["Leitor genérico<br/>(escrito e testado uma vez)"]
    L --> P["Prévia: passo de tempo, datas, contagens"]
    P --> Q["Coerência física<br/>RD-80: chuva das contagens × coluna RI"]
    P -->|falhou| R
    Q -->|falhou| R
    R -->|não achou| U{{"Modelo, com a ficha inteira<br/>(último recurso, só JSON)"}}
    U --> F
    Q --> N["Física validada + núcleo → NetCDF"]
    N --> V["Validador do esquema"]
    V --> C["Pontos de controle<br/>deslocamento → corrige fuso ou início/fim"]
    C -->|aprovado| E["NetCDFs + ficha.json + RELATORIO.md"]
```

1. **Detectores** ([`deteccao.py`](../geracao_netcdf/deteccao.py)): separador, decimal, cabeçalho, colunas de tempo e formato, colunas do aparelho por nome. O que o arquivo não diz (o fuso; se o horário marca o início ou o fim do intervalo) vai como nota.
2. **Descrição**, lida por dois leitores que não se combinam: as **regras** ([`descricao.py`](../geracao_netcdf/descricao.py)) e, se houver, o **modelo** ([`pergunta.py`](../geracao_netcdf/pergunta.py)). O modelo não vê os dados nem mexe na ficha: responde três perguntas (o fuso do relógio, se o horário marca o início ou o fim do intervalo, se o dia vem antes do mês) e copia o trecho que as responde. A seção "Quem lê a descrição" explica a conferência. Nenhum código escrito por modelo é executado.
3. **Leitor genérico** ([`ficha.py`](../geracao_netcdf/ficha.py)): aplica a ficha e devolve a tabela canônica do aparelho, com o tempo em UTC no início do intervalo. Uma ficha inválida volta com todos os problemas de uma vez, em português, prontos para o modelo ou para a pessoa corrigir.
4. **Conferência** ([`conferencia.py`](../geracao_netcdf/conferencia.py)), em camadas, e nada é entregue sem passar por todas as que houver:
   - prévia da tabela (passo de tempo, datas plausíveis, contagens inteiras e não negativas, intervalo de integração);
   - coerência física com o que o próprio aparelho grava. No RD-80, a taxa de chuva calculada das contagens, R = (π/6)·3,6×10⁻³/(A·Δt)·Σ nᵢ·Dᵢ³, tem de bater com a coluna RI (mediana da razão a até 5% e correlação ≥ 0,98). Isso pega coluna trocada ou contagens deslocadas sem precisar de gabarito;
   - NetCDF gerado pelo núcleo, com a física já validada, e conferido pelo validador do esquema;
   - pontos de controle. Se o valor esperado aparece deslocado de horas inteiras, a ficha ganha o fuso (ex.: `Etc/GMT+4`); se aparece deslocado de um intervalo, troca início por fim. Depois confere tudo de novo.
5. **Correção pela física** ([`reparo.py`](../geracao_netcdf/reparo.py) e [`tempo.py`](../geracao_netcdf/tempo.py)): o programa procura a ficha que o próprio arquivo sustenta, para corrigir a proposta dos detectores (seção abaixo). Só se ela não achar nenhuma, e houver modelo, a ficha inteira vai para ele, com uma amostra do arquivo ([`agente_ficha.py`](../geracao_netcdf/agente_ficha.py)).
6. **Reuso**: a ficha aprovada (`ficha.json`) serve para os próximos arquivos do mesmo aparelho, sem modelo e sem detectores, passando pela mesma conferência.

## Os campos que só aparecem quando o arquivo precisa

Nem todo arquivo cabe em "uma coluna de data e uma de hora". Estes campos descrevem os outros, e quem os preenche é o programa:

| Campo | Para quê | Exemplo |
|---|---|---|
| `tempo.colunas` com até 7 colunas | ano, mês, dia, hora e minuto separados | `["ano", "dia_do_ano", "hhmm"]`, formato `%Y %j %H%M` |
| `tempo.formato` especial | número de série de planilha ou do MATLAB, segundos ou milésimos desde 1970 | `excel`, `matlab`, `unix`, `unix_ms` |
| `tempo.faixa` | a coluna traz o início e o fim do intervalo | `00:00:000-02:00:000` |
| `tempo.base` | a linha só tem a hora; a data está no nome do arquivo ou no cabeçalho | `{"de": "cabecalho", "padrao": "\\(YYJJJHH\\): (\\d{7})", "formato": "%y%j%H"}` |
| `integracao_s` | o registro não dura o que as constantes do aparelho dizem | `120` |
| `ausentes` | os códigos de falta de medição | `["-9999"]` |
| `serie` | o número de série do logger, que sai do cabeçalho da Campbell e vai para o NetCDF do dia | `"toa5"` |
| `formato: "gotas"` | o dado cru do RD-80, um código por gota ([`gotas.py`](../geracao_netcdf/aparelhos/rd80/gotas.py)) | `10:03:21:21:00:00= 48 59 38` |

Arquivo `.gz` é lido direto.

## A correção pela física (versões 1.9.0 e 1.10.0)

O 7B treinado errava dois formatos por contar mal as colunas ou insistir na linha errada do cabeçalho, e o retorno não o ajudava. Mas a resposta certa está no próprio arquivo, e dá para achá-la sem modelo:

1. **A estrutura:** para cada separador, em que linha começam os dados (a partir dela, quase todas as linhas têm o mesmo número de campos e são números) e qual linha acima dá os nomes. Os nomes também podem estar num comentário, ter um espaço dentro ou ser um a menos que as colunas, como o R e o pandas gravam.
2. **O relógio:** a leitura certa da data e da hora é a que faz o horário andar de passo em passo em todos os arquivos, inclusive de um para o outro. O programa experimenta uma coluna, duas ou várias, o número de série, o "início-fim" e a data tirada do nome ou do cabeçalho. Daí sai também a duração do intervalo.
3. **As colunas:** o RD-80 grava as 20 contagens e também a intensidade de chuva que ele mesmo calcula (RI). A chuva calculada das contagens, R = (π/6)·3,6×10⁻³/(A·Δt)·Σ nᵢ·Dᵢ³, só bate com uma das outras colunas se as 20 estiverem na posição certa. Deslocar uma coluna já não bate. Se não choveu, ou se não há coluna de chuva, valem os nomes das colunas, e o relatório avisa.

A ficha achada passa pela mesma conferência que a do modelo, em todos os arquivos; se não passa, nada muda. O fuso e o início/fim do intervalo ficam como estavam: o arquivo não os diz. Um fuso que não se entende ("hora local") volta ao modelo, em vez de virar UTC. Se nada serve, o relatório diz o que faltou e o que mandar (por exemplo, um dia de chuva).

**Dia e mês.** 05/03 lê como 5 de março ou 3 de maio. Decidem, nesta ordem: um dia maior que 12, uma data que cairia no futuro, a virada da meia-noite ou de um arquivo para o outro (na leitura errada, o relógio salta um mês), a descrição, a ficha do modelo e o nome do arquivo. Um ponto de controle corrige qualquer uma. Se nada decide, vale o dia antes do mês, e o relatório avisa. Com o ano na frente (2024-03-05) não há dúvida.

**Dado estragado do campo.** Logger que perde a energia corta a linha ou enche o fim do arquivo de bytes nulos; o que reinicia escreve o cabeçalho de novo ou deixa um arquivo vazio; o que perde a medição grava -9999. Umas poucas linhas assim ficam de fora, com aviso; muitas são sinal de ficha errada, e reprovam. Os códigos de ausente vão no campo `ausentes` da ficha, que os detectores preenchem.

## Quem lê a descrição

O fuso, o início ou fim do intervalo e a ordem do dia e do mês não estão no arquivo: só a descrição os diz. Nas rodadas gravadas no SDumont2nd, **todos** os erros dos modelos foram na leitura do arquivo (contar colunas, pular linhas), e nenhum na descrição. A leitura do arquivo passou para o programa na versão 1.9.0; na 1.11.0 o modelo deixou de receber a ficha e ficou só com a parte que faz bem.

**As regras** ([`descricao.py`](../geracao_netcdf/descricao.py)) leem as três coisas quando a descrição as diz de um jeito só. Fazem a conta de "4 horas atrás do UTC", de "uma hora à frente de Manaus", de "some 3 horas para ter UTC" e do mesmo instante nos dois relógios ("12:00 no arquivo são 15:00 em UTC"); sabem que "quero o NetCDF em UTC" fala da saída e que o relógio do radar ao lado não é o deste arquivo. Dois fusos, uma dúvida ("acho que UTC"), a hora de um lugar que a tabela não tem ou outro horário na mesma oração não decidem nada.

**O modelo** ([`pergunta.py`](../geracao_netcdf/pergunta.py)) recebe só a descrição e responde assim:

```json
{"fuso": {"trecho": "três horas atrás do UTC", "valor": "UTC-3"}, "marca": {"trecho": "as gotas do minuto que acabou", "valor": "fim"}, "ordem": null}
```

O programa confere cada resposta antes de usá-la:

- o fuso tem de existir;
- o trecho tem de estar na descrição (uma preposição trocada ao copiar passa; uma palavra, um número ou um sinal, não) e falar do assunto;
- o trecho não pode ser de outra coisa: o relógio do radar ao lado, o fuso que se pede para a saída, o que a frase nega, o fim do dia no lugar do fim do minuto, a hora de antes de alguém somar as 4 horas;
- se as regras leem no trecho outra coisa (o sinal trocado, por exemplo), a resposta não vale.

O que não passa volta uma vez, com o motivo, e depois fica sem resposta. O que já tinha passado fica.

**Quando os dois leem**, valem as regras, e o relatório avisa se o modelo leu outra coisa. O que só o modelo leu vale, com o trecho à vista e um pedido de conferência. O que ninguém leu fica como os detectores supuseram, com o aviso. O `RELATORIO.md` traz tudo isso em "Lido na descrição e no cabeçalho", para a pessoa conferir em segundos:

```
- o fuso: America/Manaus (regras e modelo), em "o relógio ficou na hora de Manaus"
- o início/fim do intervalo: fim (só o modelo), em "a linha sai quando o minuto acaba"
```

Modelo que não responde não para o processo: segue com as regras, e o relatório avisa. Com pontos de controle, os dados conferem os dois leitores. Não é preciso treinar nada nem ter placa de vídeo: basta o Qwen2.5-Coder 7B do Ollama (`ollama pull qwen2.5-coder:7b`, 4,7 GB, e `--llm openai:qwen2.5-coder:7b@http://localhost:11434/v1`). A pergunta é feita uma vez por formato novo.

**A ficha inteira** continua a ir para o modelo quando a correção pela física não acha nenhuma leitura que passe, e no benchmark que mede o modelo sozinho. Nessa conversa, uma ficha igual à de uma tentativa que falhou volta com o aviso, e o modelo passa a sortear a resposta (temperatura 0,7 e depois 1,0).

## Uso

```bash
python -m geracao_netcdf.novo --aparelho rd80 --entrada dados/ --saida netcdf/ \
    --descricao "Arquivos do datalogger da torre; relógio em hora de Manaus; horário no fim do minuto" \
    --controle pontos.csv --llm hf:Qwen/Qwen2.5-Coder-32B-Instruct

# próximos arquivos do mesmo aparelho, com a ficha aprovada (sem modelo)
python -m geracao_netcdf.novo --aparelho rd80 --entrada dados_janeiro/ --saida netcdf_janeiro/ \
    --ficha netcdf/ficha.json --controle pontos_janeiro.csv
```

Sem `--llm`, só as regras leem a descrição; o resto é igual. `--sem-reparo` desliga a correção. Os pontos de controle vão num CSV (vírgula ou ponto e vírgula) ou num YAML:

```
tempo;variavel;valor
2024-12-16 06:59:00;rain_rate;45,689
2024-12-17 02:18:00;rain_rate;84,9788
```

(São dois dos pontos de controle do benchmark.) O tempo é em UTC, no início do intervalo; `variavel` é o nome no NetCDF; `tolerancia` e `tolerancia_rel` são opcionais. Dois ou três minutos de chuva forte bastam. **Sem pontos de controle, o fuso e o início/fim do intervalo não são conferidos nos dados**: vêm da descrição ou da ficha, e o relatório avisa.

Na saída ficam os NetCDFs, a `ficha.json`, o `RELATORIO.md` (o que foi suposto, ajustado, conferido e avisado) e a pasta `conferencia/`, com a ficha proposta, as notas dos detectores e, se houve modelo, o pedido, as respostas e os retornos. Reprovado, nenhum NetCDF é entregue, e o relatório diz como corrigir. Códigos de saída: 0 aprovado, 1 reprovado, 2 problema na chamada.

## Resultados

Os 7 formatos do benchmark serviram para escrever os detectores. Para medir se a ideia generaliza, 6 formatos novos foram escritos depois ([`sintetico_novos.py`](../geracao_netcdf/sintetico_novos.py)), com os mesmos dados e o mesmo gabarito, e os detectores foram congelados antes de rodá-los: TOA5 do Campbell (4 linhas de cabeçalho, horário no fim do minuto), colunas alinhadas por espaços sem cabeçalho, época Unix, Latin-1 com nomes acentuados, hora local de Manaus no fim do intervalo e um arquivo em inglês com data americana na hora de Brasília.

| Ficha feita por | Pontos de controle | 7 formatos do benchmark | 6 formatos novos |
|---|---|---|---|
| Só os detectores | sim | **7/7** | **3/6**; os outros 3 reprovados, nenhum errado aprovado |
| Só os detectores | não | 6/7 | 1/6; 2 aprovados errados (fuso), com o aviso de que o fuso não foi conferido |
| A ficha certa (o que um modelo teria de responder) | sim ou não | 7/7 | 6/6 |

O que isso mostra:

- **A ficha basta**: os 13 formatos cabem nela, e o leitor genérico os lê exatamente como o gabarito.
- **A conferência segura**: com pontos de controle, o que ela aprova está certo, inclusive nos formatos novos (há teste para isso). O que os detectores não entendem é reprovado, não entregue errado.
- **O papel do modelo é estreito e claro**: nos formatos novos, falta ler estruturas que os detectores não conhecem (o cabeçalho do TOA5, a ausência de cabeçalho, a época Unix) e, sem pontos de controle, tirar o fuso da descrição. É exatamente o que a ficha pede ao modelo, em JSON, sem código.
- **Sem pontos de controle, o tempo fica sem conferência**: dois formatos novos saem com o fuso errado e aprovados (com aviso). Por isso o comando pede os pontos de controle, e o relatório diz quando eles faltam.

### Com modelos de verdade (SDumont2nd, 03/12/2026)

Qwen2.5-Coder 7B, 14B e 32B, até 3 tentativas por formato, na mesma tarde da última grade do agente do plug-in. Dados em [`benchmarks/results/sdumont_ficha_2026-12-03/`](../benchmarks/results/sdumont_ficha_2026-12-03/) (resumos, comparação, logs e, em `tentativas.tar.gz`, cada pedido, resposta, ficha e retorno). Script: [`sdumont/ficha.srm`](../sdumont/ficha.srm) (`bash sdumont/preparar.sh ficha`, ou o atalho `5-rodar-ficha.cmd` no Windows).

| Ficha feita por | 7 formatos do benchmark, com / sem pontos de controle | 6 formatos novos, com / sem pontos de controle | Tempo do modelo por rodada |
|---|---|---|---|
| Qwen2.5-Coder-32B | **7/7 · 7/7** | **5/6 · 5/6** | 1,6 a 2,6 min |
| Qwen2.5-Coder-14B | **7/7 · 7/7** | 4/6 · 4/6 | 0,8 a 2,1 min |
| Qwen2.5-Coder-7B | 6/7 · 6/7 | 3/6 · 2/6 | 0,8 a 1,6 min |
| Só os detectores | 7/7 · 6/7 | 3/6 · 1/6 | — |
| Agente do plug-in, mesmos modelos (03/12, manhã) | melhor caso 3/7 com exemplo; 0/7 do zero | — | 9 a 38 min |

- O 14B e o 32B acertam os 7 formatos do benchmark na 1ª tentativa, com ou sem pontos de controle: tiram da descrição o fuso de Manaus (`hora_local`) e o fim do intervalo. Escrevendo o plug-in, os mesmos modelos chegaram no máximo a 3/7, e só com exemplo.
- Nos formatos novos, o modelo resolve o que os detectores não sabiam: a época Unix (14B e 32B) e o cabeçalho do TOA5 (32B, na 3ª tentativa, guiado pelo retorno da conferência).
- Em 12 rodadas, um único NetCDF errado foi aprovado: o do 7B, sem pontos de controle, no `fim_hora_local` (acertou o fuso, mas deixou o horário no início do intervalo). Com pontos de controle, a conferência corrigiu o mesmo erro sozinha. Tudo o mais que os modelos erraram foi reprovado, sem entregar nada.
- O 7B às vezes atrapalha: no `cabecalho_longo`, que os detectores acertam sozinhos, a correção dele quebrou a leitura (reprovada).
- Nenhum modelo acertou as colunas por espaços sem cabeçalho: a ficha precisa da lista dos nomes na ordem, e o retorno da conferência ainda não mostra ao modelo como a linha foi dividida. É o próximo ponto a melhorar.

Para reproduzir:

```bash
python -m geracao_netcdf.bench --modo ficha_sem_modelo                       # 7/7
python -m geracao_netcdf.bench --modo ficha_sem_modelo --conjunto novos      # 3/6
python -m geracao_netcdf.bench --modo ficha --conjunto novos \
    --llm roteiro:benchmarks/geracao/fichas_novos --sem-controle             # 6/6
python -m geracao_netcdf.bench --modo ficha --conjunto novos --llm hf:Qwen/Qwen2.5-Coder-7B-Instruct
```

### O 7B treinado (SDumont2nd, 09/12/2026)

O Qwen2.5-Coder-7B ajustado com LoRA em 2000 formatos aleatórios de arquivo do RD-80, cada um com a ficha certa por construção ([`geracao_netcdf/treino.py`](../geracao_netcdf/treino.py), [`scripts/treinar_lora.py`](../scripts/treinar_lora.py), [`sdumont/treino.srm`](../sdumont/treino.srm), `bash sdumont/preparar.sh treino` ou o atalho `6-rodar-treino.cmd`). Os 13 formatos da avaliação ficam fora do treino. Dados em [`benchmarks/results/sdumont_treino_2026-12-09/`](../benchmarks/results/sdumont_treino_2026-12-09/): resumos, a comparação com os modelos sem treino, a perda passo a passo (`treino.log`), logs e tentativas.

| Ficha feita por | 7 formatos do benchmark, com / sem pontos de controle | 6 formatos novos, com / sem pontos de controle | NetCDF errado entregue | Tempo do modelo por rodada |
|---|---|---|---|---|
| Qwen2.5-Coder-32B | 7/7 · 7/7 | **5/6 · 5/6** | nenhum | 1,6 a 2,6 min |
| Qwen2.5-Coder-14B | 7/7 · 7/7 | 4/6 · 4/6 | nenhum | 0,8 a 2,1 min |
| **7B treinado** | **7/7 · 7/7** | 4/6 · 4/6 | **nenhum** | **0,6 a 0,9 min** |
| Qwen2.5-Coder-7B, sem treino | 6/7 · 6/7 | 3/6 · 2/6 | 1, sem pontos de controle | 0,8 a 1,6 min |

- **O treino levou o 7B ao nível do 14B**, com metade do tamanho. Tudo o que acerta, acerta na 1ª tentativa, e ele não entregou nenhum NetCDF errado, com ou sem pontos de controle. Passou a acertar o `cabecalho_longo`, a época Unix e, sem pontos de controle, o `fim_hora_local`, que o 7B sem treino errava.
- **Os dois formatos que ele erra são os que o gerador de treino não tem:** o TOA5, com os nomes na 2ª linha, e as colunas separadas por espaços sem cabeçalho. No gerador, os nomes ficam sempre na 1ª linha depois dos comentários (`linha_dos_nomes` 0, às vezes seguida de uma linha de traços), e o separador é sempre vírgula, ponto e vírgula, tab ou barra. Nos dois formatos, a conferência reprovou e nada foi entregue.
- **Ele quase não aproveita o retorno da conferência.** No TOA5, o retorno dizia que o cabeçalho tinha 8 colunas e os dados 26 e pedia para conferir a `linha_dos_nomes`; ele respondeu com `linha_dos_nomes` 0 nas 3 tentativas, o único valor que viu no treino. O 32B leu esse cabeçalho certo já na 1ª tentativa. O treino só tinha exemplos de 1ª tentativa.
- **Custo:** 475 passos (2 épocas de 1900 exemplos) em 37 minutos numa H100; o job inteiro, com a geração dos dados e as 4 rodadas de avaliação, em 45 minutos. A perda de validação já estava no mínimo (0,0012) no passo 100, então uma época, ou menos exemplos, bastaria.
- **Sem GPU, o resultado é o mesmo.** Em 09/12, o 7B treinado rodou só na CPU (`sdumont/cpu.srm`, 16 threads de um Xeon CPU Max 9468, em bf16): 7/7 e 4/6, com os mesmos formatos certos e errados da GPU e nenhum NetCDF errado entregue. Cada arquivo leva cerca de 1 minuto de modelo (55 a 74 s, contra 3 a 4 s na H100); os dois formatos que ele erra levam de 4 a 8 minutos, por causa das 3 tentativas. Esse processador tem AMX, unidades de matriz em bf16 que um PC comum não tem; o teste num PC comum, com o modelo comprimido, está na seção seguinte. Dados em [`benchmarks/results/sdumont_cpu_2026-12-09/`](../benchmarks/results/sdumont_cpu_2026-12-09/).
- **Próximos passos:** pôr no treino exemplos de correção (ficha errada e retorno da conferência, seguidos da ficha certa) e mais variedade no gerador (espaços, nomes fora da 1ª linha, cabeçalho de várias linhas). Com isso o TOA5 e os espaços deixam de ser formatos nunca vistos, e a avaliação precisa de formatos novos para continuar honesta.

As três primeiras tentativas do treino (jobs 844474, 844851 e 864714) caíram em segundos, antes de treinar: o job herdava o ambiente conda ativado no nó de login e rodava com o Python do anaconda ([`sdumont/README.md`](../sdumont/README.md)).

### O 7B treinado comprimido, num PC com o Ollama (16/12/2026)

O mesmo 7B treinado, convertido para GGUF em Q8_0 (8,1 GB) com o llama.cpp no SDumont2nd e servido pelo Ollama 0.40.22 num PC com Windows 11 (i5-12400F, 32 GB de RAM, RTX 4070 de 12 GB), pelos atalhos `10-testar-no-pc.cmd` e `11-testar-na-placa-de-video.cmd` ([`sdumont/README.md`](../sdumont/README.md)). A decodificação é a do SDumont: sem sorteio e com a penalidade de repetição 1.1 sobre a conversa inteira. Dados em [`benchmarks/results/pc_ollama_2026-12-16/`](../benchmarks/results/pc_ollama_2026-12-16/): resumos, a comparação com as rodadas do SDumont, logs e tentativas.

| Onde | Modelo | 7 formatos do benchmark | 6 formatos novos | Modelo por formato certo na 1ª tentativa | Respostas idênticas às do SDumont (H100) |
|---|---|---|---|---|---|
| SDumont2nd, H100 | bf16 (transformers) | 7/7 | 4/6 | 3 a 4 s | — |
| SDumont2nd, só CPU (Xeon CPU Max 9468, 16 threads) | bf16 (transformers) | 7/7 | 4/6 | 59 s | 17/17 |
| PC, RTX 4070 | Q8_0 (Ollama) | 7/7 | 4/6 | 10 s | 13/17 |
| PC, só CPU (i5-12400F) | Q8_0 (Ollama) | 7/7 | 4/6 | 226 s | 14/17 |

- **Comprimido, o modelo acerta o mesmo:** nas duas rodadas do PC, os mesmos formatos certos e errados do SDumont, tudo o que acerta na 1ª tentativa, e nenhum NetCDF errado entregue.
- **O que a compressão mudou:** no `espacos_sem_cabecalho`, as 3 respostas contam as colunas de outro jeito (o intervalo na coluna 21, e não na 1), e a ficha continua reprovada na leitura. É o formato em que o modelo já errava a contagem das colunas. Na placa de vídeo, a ficha do `fim_hora_local` declarou utf-8 em vez de latin-1, sem efeito: o arquivo só tem caracteres ASCII e o NetCDF saiu certo. As outras respostas são idênticas, letra por letra.
- **Tempo:** só no processador, uns 4 minutos de modelo por formato; os dois formatos que ele erra, com 3 tentativas, levam 9 a 10 minutos, e a rodada dos 13 formatos levou 61 minutos. Na RTX 4070, uns 10 s por formato e 3 minutos a rodada inteira, depois de 81 s para carregar o modelo na placa. A ficha é feita uma vez por formato novo; a conversão dos arquivos não passa pelo modelo. Então uma máquina sem placa de vídeo dá conta do 7B treinado.
- O pacote rodou no Windows, com Python 3.14 e pandas 3. O CI passou a testar essa combinação, inclusive refazendo sem o modelo as 17 respostas gravadas no SDumont ([`tests/test_respostas_do_7b.py`](../tests/test_respostas_do_7b.py)).

### A 2ª rodada de treino (SDumont2nd, 20/12/2026)

O 7B treinado errou dois formatos novos, e os dois pelo mesmo motivo: não sabia corrigir a leitura com o retorno que recebia. No TOA5, repetiu `linha_dos_nomes` 0 nas três tentativas; no arquivo por espaços, contou as colunas com uma a menos. A 2ª rodada ataca isso por três lados:

- **O retorno mostra o arquivo:** quando a leitura falha porque o cabeçalho e os dados não têm o mesmo número de colunas, o retorno lista as primeiras linhas, numeradas como na `linha_dos_nomes`, com o número de campos de cada uma, e a 1ª linha de dados dividida campo a campo (`[0] '2024/12/15' [1] '13:53:00' [2] '60' ...`). Quando falta uma coluna, mostra o valor de cada coluna na 1ª linha de dados (`'c2'='60'`). No TOA5, por exemplo, dá para ver que os nomes estão na linha 1, a única além dos dados com 26 campos.
- **Mais variedade no gerador** (`geracao_netcdf/treino.py`): colunas alinhadas com espaços, arquivo sem linha de nomes (com os nomes `c0`, `c1`, ... que os detectores dão), linhas de identificação antes dos nomes (de logger, de texto ou de chave e valor), uma ou duas linhas depois deles (unidades e processamento), aspas, colunas a mais e segundos desde 1970.
- **Exemplos de correção:** 35% dos exemplos têm, antes da resposta certa, uma ficha com um erro comum e o retorno que a conferência daria a ela, como na 2ª tentativa do agente. A perda do treino fica só na ficha certa. Na maior parte das vezes, o erro é o do próprio formato: a linha dos nomes depois das linhas de identificação, as colunas de um arquivo sem nomes.

Com isso o TOA5 e o arquivo por espaços deixam de ser formatos nunca vistos. Para a avaliação continuar honesta, entram cinco **formatos inéditos** (`geracao_netcdf/sintetico_ineditos.py`, `--conjunto ineditos`), cada um com algo que o gerador nunca faz:

| Formato | O que é novo |
|---|---|
| `dia_do_ano` | data como ano e dia do ano (`2024350`) e hora como `1353` |
| `matlab_mes_abreviado` | comentários com `%` e data como o datestr do MATLAB (`15-Dec-2024 13:54:00`), no fim do minuto |
| `diametros_nas_colunas` | as 20 contagens com o diâmetro médio no nome (`D_0.359` ... `D_5.373`), que não formam um intervalo |
| `hora_antes_da_data` | a coluna da hora antes da coluna da data, separador ` \| `, hora de Brasília |
| `ano_2_digitos_am_pm` | data americana com ano de 2 dígitos e hora de 12 horas com AM/PM |

As fichas certas (`benchmarks/geracao/fichas_ineditos/`) dão o gabarito nos cinco. Só com os detectores, sem modelo, sai certo apenas o `hora_antes_da_data`; nos outros quatro, o modelo precisa escrever o formato da data ou a lista das contagens. Os testes (`tests/test_treino.py`) conferem que o gerador nunca faz o que os inéditos têm.

O job (`sdumont/treino.srm`, 1h18 numa H100) treinou com 3000 exemplos, 1083 deles de correção, e avaliou o modelo novo, o da 1ª rodada e o 7B base nos três conjuntos, com o mesmo retorno. **A 2ª rodada não superou a 1ª:**

| Modelo sozinho, com pontos de controle | Benchmark (7) | Novos (6) | Inéditos (5) | Total | Corrigiu depois de errar a 1ª |
|---|---|---|---|---|---|
| 7B base | 6 | 3 | 4 | 13/18 | 3 de 8 |
| **7B da 1ª rodada (`ficha-7b`)** | **7** | 4 | 4 | **15/18** | 0 de 3 |
| 7B da 2ª rodada (`ficha-7b-r2`) | 6 | 6 | 2 | 14/18 | 0 de 4 |
| 14B base | — | — | 4 | — | 1 de 2 |

- **Aprendeu o que foi ensinado, e só isso.** Os dois formatos novos que a 1ª rodada errava saem certos, mas eles deixaram de ser novidade no treino. Nos inéditos, a medida honesta, o modelo novo acerta 2 de 5; o 7B sem treino nenhum acerta 4.
- **Não aprendeu a corrigir.** Mesmo com 35% de exemplos de correção, nenhum dos dois modelos treinados consertou uma ficha com o retorno. O 7B base consertou 3 de 8. O ajuste deixou o modelo rígido: em 4 dos 7 formatos que os treinados erraram, a resposta foi a mesma nas três tentativas.
- **Os 4 erros da 2ª rodada são todos de leitura:** a linha dos nomes contada com os comentários (duas vezes, onde os detectores já tinham acertado), o espaço que faltou no formato da data e um intervalo de colunas que não existe. É o que a correção pela física resolve.
- Com pontos de controle, nenhum modelo aprovou um NetCDF errado. O da 2ª rodada acertou e errou os mesmos formatos com e sem eles, e as fichas erradas pararam na leitura: nenhum NetCDF errado saiu.

São só 18 formatos, e 14 contra 15 é quase um empate; mas, para valer a troca, a 2ª rodada precisava ser claramente melhor, e nos inéditos foi pior. O modelo em uso continua o `ficha-7b`, da 1ª rodada. Os resumos, o log e as respostas estão em [`benchmarks/results/sdumont_treino_2026-12-20/`](../benchmarks/results/sdumont_treino_2026-12-20/).

### Com a correção pela física e a descrição (22/12/2026, versão 1.9.0)

| Ficha feita por | 7 formatos do benchmark, com / sem pontos de controle | 6 formatos novos, com / sem | 5 inéditos, com / sem |
|---|---|---|---|
| Só os detectores | 7/7 · 6/7 | 3/6 · 1/6 | 1/5 · 0/5 |
| **Detectores + correção + descrição, sem modelo** | **7/7 · 7/7** | **6/6 · 6/6** | **5/5 · 5/5** |
| 7B base + agente completo | 7/7 · 7/7 | 6/6 · 6/6 (na 1.9.0, 5/6) | 5/5 · 5/5 |
| 7B da 1ª rodada + agente completo | 7/7 · 7/7 | 6/6 · 6/6 | 5/5 · 5/5 |
| 7B da 2ª rodada + agente completo | 7/7 · 7/7 | 6/6 · 6/6 | 5/5 · 5/5 |

As três últimas linhas são as respostas que cada modelo deu no SDumont em 20/12, refeitas com o agente de hoje ([`scripts/refazer_respostas.py`](../scripts/refazer_respostas.py)); sem a correção, elas dão exatamente o resultado do SDumont. Os acertos são todos na 1ª tentativa. Na versão 1.9.0 restava um erro, do 7B base sem pontos de controle: ele leu "fim do minuto" como início. As regras liam o contrário na descrição, mas o relatório só avisava. Desde a 1.10.0, vale a descrição, com o aviso. Nas 58 fichas certas, regra e modelo concordam.

**Como ler isto.** A correção e as regras da descrição foram escritas depois desses 18 formatos e com eles à vista, então o 18/18 mostra que ela cobre o que se conhecia, não o que vai aparecer. A medida mais honesta são formatos aleatórios do gerador de treino, com sementes nunca usadas no desenvolvimento ([`scripts/avaliar_reparo.py`](../scripts/avaliar_reparo.py), dados em [`benchmarks/results/reparo_2026-12-22/`](../benchmarks/results/reparo_2026-12-22/)); aqui a descrição não entra, e o fuso e a marca são dados certos:

| 300 formatos aleatórios, sem modelo | Certos | Reprovados | Errados com aviso | Errados sem aviso |
|---|---|---|---|---|
| Só os detectores | 80 (27%) | 215 | 5 | 0 |
| Com a correção | **284 (95%)** | 0 | 16 | **0** |
| Só os detectores, arquivos estragados (235 de 300) | 86 (29%) | 209 | 5 | 0 |
| Com a correção, arquivos estragados | **286 (95%)** | 0 | 14 | **0** |

Os 30 errados são todos a mesma dúvida: data americana (mm/dd) em que nenhum dia passa de 12. Os dados não decidem, o relatório avisa, e a descrição, um modelo ou um ponto de controle resolvem. Mesmo assim, os arquivos são sintéticos e o gerador é nosso: o teste que falta é com arquivos reais de outra estação.

**O papel do modelo encolheu.** Com o agente completo, o 7B sem treino, o da 1ª rodada, o da 2ª e o agente sem modelo dão o mesmo resultado, 18/18 (na versão 1.10.0, também sem pontos de controle). O ganho veio do programa, não de mais treino. Para o RD-80, o modelo agora só faz falta quando a descrição diz o horário de um jeito que as regras não pegam, e é só isso que se pede a ele desde a versão 1.11.0 (abaixo). Num aparelho sem uma grandeza calculada por ele mesmo (sem RI), a correção não existe, e o modelo continua necessário. O benchmark continua medindo o modelo sozinho, para as rodadas do SDumont2nd serem comparáveis; `--agente-completo` mede o agente como ele roda no `novo`.


### Arquivos reais de outras estações (23/12/2026, versão 1.10.0)

O 18/18 acima é com formatos que nós mesmos escrevemos. O teste que faltava era com arquivos reais de outros lugares, e ele mudou a conversa. Os servidores públicos do CPTEC/INPE (projetos CHUVA, GoAmazon, SOS-CHUVA e RELAMPAGO) e da NOAA/PSL guardam o dado bruto de RD-80 de vários lugares do Brasil, dos Estados Unidos e do México, de 2003 até hoje. O [`scripts/testar_estacoes_reais.py`](../scripts/testar_estacoes_reais.py) entrega esses arquivos ao agente com uma descrição em texto livre, sem modelo e sem pontos de controle, e compara o NetCDF, registro por registro, com uma leitura independente escrita à mão.

| Sem modelo, sem pontos de controle | Versão 1.9.0 | Versão 1.10.0 |
|---|---|---|
| 11 estações, usadas para corrigir o agente | 3 certas, 8 recusadas | **11 certas** |
| 18 da prova, escolhidas depois e rodadas uma vez só | 3 certas, 15 recusadas | **18 certas** |
| 2 com o dado cru, um código por gota | 2 recusadas | **2 certas** |
| 300 formatos de campo sorteados (semente guardada desde antes das correções) | 86 certos, 202 recusados, 9 errados com aviso, 2 errados sem aviso, 1 queda | 299 certos, 1 errado sem aviso (corrigido em seguida) |
| 400 outros, semente nova, com o código final | — | **399 certos**, 1 errado com aviso |
| 232 descrições escritas de muitos jeitos (284 informações) | 153 lidas, 21 lidas errado, o resto não lido | **241 lidas**, 43 não lidas, nenhuma errada |

As 31 estações somam 220 mil registros. O que a versão 1.9.0 não lia:

- **Arquivo compactado** (`.gz`), que é como o CPTEC publica.
- **Registro que começa fora do minuto cheio.** O programa do fabricante começa quando a pessoa o liga: 13:32:10, 13:33:10. O validador reprovava o NetCDF inteiro porque o minuto nominal ficava até 30 s fora do intervalo observado. Até meio passo é o arredondamento da grade, e agora vira aviso.
- **A hora na 1ª linha do arquivo** (`Time (YYJJJHH): 0536523 UTC`), com o começo e o fim do intervalo em cada linha e registros de 2 minutos. É o formato da NOAA desde 2005.
- **O dado cru**, um código hexadecimal por gota a cada 10 s (Alcântara, 2010; costa da Virgínia, 2004). A tabela que leva os 127 canais às 20 classes é a do guia do fabricante. Conferida com o dia 21/03/2010 de Alcântara, que o CPTEC publica já convertido: 317 de 317 minutos iguais nas 20 classes, 119.105 gotas.

**Os formatos de campo** ([`sintetico_campo.py`](../geracao_netcdf/sintetico_campo.py)) foram escritos antes do código que os lê, com as manias que aparecem nesses arquivos e nas ferramentas que as pessoas usam. Eles pegaram o que as estações não pegaram, inclusive erros calados: `-Inf` virava contagem, e "é preciso somar 4 horas para ter UTC" era lido como UTC.

**As descrições** ([`descricoes.json`](../benchmarks/geracao/descricoes.json)) eram então seis provas, cada uma escrita antes de ajustar as regras com ela, e o número da tabela é depois dos ajustes. A medida limpa é a primeira leitura das três últimas:

| Primeira leitura | Lidas certo | Não lidas | Lidas errado |
|---|---|---|---|
| 4ª prova: e-mails de colegas (49 informações) | 35 | 14 | 0 |
| 5ª prova: outras 30 frases (40 informações) | 24 | 14 | 3 |
| 6ª prova: 28 frases feitas para derrubar as regras (24 informações) | 12 | 10 | 5 |

Os oito erros têm duas causas, e as duas foram corrigidas pela estrutura da frase, não caso a caso: outro horário na mesma oração ("às 08:15 do arquivo correspondem 12:15 do UTC") e o início ou o fim de outra coisa ("no fim do minuto o aparelho zera os contadores"). O gerador de descrições ([`descricoes_treino.py`](../geracao_netcdf/descricoes_treino.py)) tem armadilhas desse tipo (o relógio do radar ao lado, a saída pedida em UTC, uma dúvida), e em 40 mil descrições sorteadas não sai nenhuma leitura errada. Ainda assim, **regra de palavras não basta sozinha**: uma frase nova pode enganá-la. Por isso o relatório sempre diz o que foi lido da descrição, e, quando há um modelo, avisa se ele leu outra coisa.

**O que este teste não prova:**

- **O fuso e o início/fim do intervalo.** O arquivo não os diz. Aqui, UTC e início do intervalo foram supostos dos dois lados da comparação. Num aparelho de verdade, eles continuam vindo da descrição ou dos pontos de controle.
- **Data como 03/05 num arquivo só**, sem virada de meia-noite e sem descrição: vale o dia antes do mês, com aviso.
- **Sem chuva e sem nomes de coluna**, o agente recusa e pede um dia de chuva.
- **Outros aparelhos.** A prova pela física existe para o RD-80, que grava a chuva que ele mesmo calcula.

Os resultados estão em [`benchmarks/results/campo_2026-12-23/`](../benchmarks/results/campo_2026-12-23/). Os dados das estações não vão para o repositório: o script os baixa, e o resultado guarda o SHA-256 de cada arquivo.

### A pergunta curta e o cabeçalho (23/12/2026, versão 1.11.0)

O que mudou no papel do modelo está em [Quem lê a descrição](#quem-lê-a-descrição). O que os testes mostraram:

- **Modelos pequenos inventam para não dizer "não sei".** Testados com a pergunta curta, o Qwen2.5-Coder de 0,5B e o de 1,5B respondiam "início do intervalo" e citavam como prova "formato americano de data". Por isso a conferência exige que o trecho fale do assunto e recusa a resposta se a própria descrição está em dúvida.
- **O cabeçalho do arquivo também era lido sem cuidado.** Qualquer "UTC" num comentário valia como relógio em UTC, mesmo em `# time zone: UTC-4`: quatro horas de erro, sem aviso. Agora valem as mesmas regras da descrição.
- **Mais formatos, mais casos raros.** Uma semente nova de 400 formatos mostrou dois erros sem aviso que as anteriores não tinham, os dois em dias sem chuva, quando a física não tem o que conferir: o número da linha e o do registro "batiam" entre si como se fossem taxa e gotas, e um arquivo com as classes em ordem inversa era lido sem olhar os nomes. Outro caso só aparece em janeiro: "mês 1, dia 9" e "dia 9 do ano" dão a mesma data, e a leitura certa sumia. Corrigidos, uma campanha de 800 formatos inéditos deu **796 certos e 4 errados com aviso**, e outra de 300, só de dias secos, 296 e 4. Nenhum erro calado e nenhum recusado. Os que restam são indecidíveis: dia e mês trocados, ou colunas sem nome num dia seco.

### O 7B sem treino como segundo leitor (23/12/2026, versão 1.12.0)

Faltava saber se o modelo precisa de mais treino para ler a descrição. Os pesos oficiais do Qwen2.5-Coder-7B-Instruct, sem treino nenhum e em 4 bits (4,5 GB), responderam à pergunta curta em 399 descrições, numa máquina de 2 núcleos, sem placa de vídeo, em uns 15 s cada.

A medida limpa é a primeira leitura de cada prova nova, feita uma vez só, com frases que o código daquele momento não tinha visto. A 8ª tem 13 frases tiradas da documentação de outras redes (NOAA, NASA, AmeriFlux, SIAR...; a fonte está em [`descricoes.json`](../benchmarks/geracao/descricoes.json)) e descrições compridas, como um e-mail; a 9ª imita um colega descrevendo o arquivo; a 10ª foi escrita com o código já fechado.

| Primeira leitura: certas, não lidas, erradas | Regras | 7B sozinho | Agente (regras e, onde elas não leem, o 7B) |
|---|---|---|---|
| 7ª prova: 60 frases, 89 informações | 51, 37, 2 | 72, 12, 6 | |
| 8ª prova: 37 frases, 51 informações | 25, 24, 2 | 42, 4, 6 | |
| 9ª prova: 40 frases, 62 informações | 50, 12, 0 | 52, 5, 5 | 57, 1, 4 |
| 10ª prova: 30 frases, 36 informações | 15, 21, 0 | 21, 13, 2 | 22, 12, 2 |

O modelo lê muito do que as regras não leem, e erra parte disso. Daí as três decisões da versão 1.12.0:

1. **As regras continuam na frente.** Na 9ª e na 10ª provas elas deixaram 33 informações sem ler, mas não erraram nenhuma.
2. **O que só o modelo lê sai sempre com um pedido de conferência**, com o trecho ao lado. Um erro dele não passa calado.
3. **Cada erro dele virou uma conferência nova, e não mais treino.** O trecho citado existia, mas falava de outra coisa: o relógio do radar ao lado, o programa antigo, o cabeçalho, o fim do dia, o início da chuva, o horário de verão, a hora de Brasília de antes de alguém somar 3 horas. Quando a conta está no trecho, quem a faz é o programa: "uma hora à frente de Manaus" é UTC-3.

Com o código final, nas 399 descrições das dez provas (522 informações; ler o que a frase não diz também conta como erro):

| | Lidas certo | Não lidas | Lidas errado |
|---|---|---|---|
| Regras | 416 | 106 | 0 |
| 7B sozinho | 457 | 58 | 8 |
| **Agente** | **487** | 32 | 4, todas com aviso |

Esta tabela é depois dos ajustes, com quase todas as frases à vista: vale como teste de que nada quebrou, não como previsão. A previsão é a tabela de cima.

**Os 18 formatos, com esse 7B respondendo de verdade:** 7/7 no benchmark, 6/6 nos novos e 5/5 nos inéditos, com e sem pontos de controle, tudo na 1ª tentativa. O resto continua igual: as 31 estações reais, registro por registro, e 398 de 400 formatos de campo com uma semente nova (1 recusado e 1 com aviso; nenhum erro calado).

O que mais se testou:

- **Copiar antes de responder** (o trecho antes do valor) ajudou pouco: em 33 descrições sorteadas, os erros da resposta crua foram de 12 para 8. A conferência fez o resto.
- **Uma segunda pergunta, com um exemplo concreto** ("o registro das 10:00 guarda a chuva de que minuto?"), não serviu: o 7B escolhe quase sempre a primeira opção e contradisse 30 de 40 leituras certas. Ficou de fora.

**O que isto não prova.** As frases são nossas, fora as 13 de documentação. E os pesos em 4 bits usados aqui não são o mesmo arquivo que o Ollama baixa (`ollama pull qwen2.5-coder:7b`): o atalho [`12-ler-descricoes-no-pc.cmd`](../sdumont/windows/12-ler-descricoes-no-pc.cmd) mede o do Ollama. Os resultados estão em [`benchmarks/results/descricoes_7b_2026-12-23/`](../benchmarks/results/descricoes_7b_2026-12-23/).

### A 3ª rodada de treino (pronta, e deixou de ser necessária)

As duas primeiras rodadas ensinaram a ler o arquivo, que hoje é trabalho do programa. A 3ª ensinaria o que sobrou: ler a descrição. Com o 7B sem treino no papel de segundo leitor, e com aviso em tudo o que só ele lê, ela não muda o resultado dos 18 formatos nem das 31 estações. O job ([`sdumont/treino.srm`](../sdumont/treino.srm)) continua pronto, e mede antes de gastar a placa:

1. **Antes de treinar**, o 7B sem treino e o `ficha-7b` respondem à pergunta curta nas descrições da prova. Se as regras e o 7B sem treino já leem quase tudo sem errar, o job pula o treino (`TREINAR=sim` treina assim mesmo).
2. **Os dados** ([`treino.py`](../geracao_netcdf/treino.py)): 2000 perguntas curtas sobre descrições sorteadas, com armadilhas (o relógio do radar ao lado, a saída pedida em UTC, uma dúvida); 500 fichas inteiras dos formatos simples; e 500 dos formatos de campo, com o gabarito que a física achou e que lê exatamente a tabela que gerou o arquivo. As frases da prova ficam de fora.
3. **Onde parar**: na 2ª rodada, a perda já era 0,004 no passo 60 de 713, e o resto foi decorar. Agora a validação usa frases e formatos de data que o treino não vê, a cada 25 passos; fica o melhor ponto, e o treino acaba quando ela deixa de cair.
4. **Depois**, o modelo novo passa pelas descrições e pelos 18 formatos, sozinho e com o agente completo, ao lado do 7B base e do `ficha-7b`; o 14B, só pelas descrições.

O script de treino foi ensaiado de ponta a ponta com o modelo de 0,5B, na CPU, em poucos exemplos. Num ensaio maior, de 560 perguntas, a perda nas frases que o treino não vê caiu de 0,272 para 0,061 em 60 passos, sem subir. Ele parou no passo 80, por falta de memória na máquina do ensaio, e o modelo não chegou a ser medido; por isso o script agora grava no disco o melhor ponto de cada validação.

## Limites

- **Só o RD-80 entra pelo `novo`.** Um tipo de aparelho novo precisa das dimensões e dos cálculos escritos e conferidos contra o manual antes. Os que são uma série no tempo (estação, pluviômetro, gás, aerossol) entram pelo [`aparelho-novo`](atto.md#aparelho-novo-pelo-agente), e o Parsivel² tem leitor próprio ([`docs/atto.md`](atto.md)). O comando recusa um aparelho sem física, com uma mensagem clara.
- Os detectores cobrem arquivos de texto em tabela. Formatos binários ou com vários registros por linha (como o telegrama do Parsivel²) precisam de um leitor próprio.
- A coerência física e a correção existem para o RD-80 (coluna RI). Num aparelho sem uma grandeza calculada pelo próprio instrumento, essas camadas não existem e os pontos de controle pesam mais.
- O que nenhum arquivo prova é o fuso e o início ou fim do intervalo: vêm da descrição ou dos pontos de controle. Regras e modelo erram em frases que nunca viram; dois ou três pontos de controle fecham a questão.
- Num dia sem chuva a física não confere as colunas: valem os nomes, com aviso. Sem chuva e sem nomes, não há como saber se as classes vão da menor para a maior.
