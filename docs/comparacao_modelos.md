# Agente com modelos de verdade

Rodadas do benchmark de geração com modelos de linguagem de verdade e o que elas mostraram sobre o agente, da mais recente para a mais antiga:

- [Ficha de leitura com os mesmos modelos (03/12/2026, tarde)](ficha.md#com-modelos-de-verdade-sdumont2nd-03122026): a abordagem nova, em outro documento
- [Grade com o pandas 2 e o contrato corrigido (03/12/2026, manhã)](#grade-com-o-pandas-2-e-o-contrato-corrigido-03122026)
- [Grade completa no SDumont2nd (02 e 03/12/2026)](#grade-completa-no-sdumont2nd-02-e-03122026)
- [Primeiras rodadas no Colab (28/11/2026)](#primeiras-rodadas-no-colab-28112026)

## Grade com o pandas 2 e o contrato corrigido (03/12/2026)

A mesma grade, com a versão 1.4.0: pandas 2.3 no ambiente e o contrato pedindo que o módulo importe tudo o que usa, os dois defeitos que a grade de 02/12 mostrou. Dados em [`benchmarks/results/sdumont_2026-12-03/`](../benchmarks/results/sdumont_2026-12-03/), no mesmo formato da grade anterior.

| Modelo | Com exemplo | Do zero | Tempo do modelo por rodada |
|---|---|---|---|
| Qwen2.5-Coder-7B | 1/7 | 0/7 | 9 a 10 min |
| Qwen2.5-Coder-14B | 3/7 | 0/7 | 13 a 19 min |
| Qwen2.5-Coder-32B | 2/7 | 0/7 | 37 min |

Sem anti-repetição, os números foram os mesmos (a ablação não rodou o 32B). Corrigidos os dois defeitos, nada melhorou:

- **Do zero (174 tentativas que falharam):** quase tudo é leitura. Nome de coluna adivinhado (`KeyError: 'Date'`, 27 vezes; `'Interval'`, 14), `parse_dates` com uma coluna que não existe (20), número de colunas errado (`Length mismatch`, 25+). As APIs removidas no pandas 3 sumiram como causa.
- **Com exemplo (125):** a data no formato errado (14), número de colunas errado (14) e, mesmo com o aviso no contrato, `pi` e `factorial` sem import (18).

Conclusão: o gargalo não era a versão do pandas nem o contrato. Escrever o leitor inteiro em código é o que falha, e cada tentativa reescreve a física que já estava validada. Isso levou à [ficha de leitura](ficha.md), em que o modelo só confere um JSON e a física fica fixa. Com os mesmos modelos, na mesma tarde, a ficha fez 7/7 no benchmark com o 14B e o 32B.

## Grade completa no SDumont2nd (02 e 03/12/2026)

Os dados estão em [`benchmarks/results/sdumont_2026-12-02/`](../benchmarks/results/sdumont_2026-12-02/): resumos, comparação, logs, todas as tentativas do agente (pedido, resposta do modelo, plug-in gerado e erro devolvido) em `tentativas.tar.gz` e a classificação dos erros em `erros.csv`.

### Como foi rodado

- SDumont2nd (LNCC), GPUs H100 de 80 GB, fila `lncc-h100_shared`, versão 1.3.0 do agente (com a anti-repetição e o contrato corrigido).
- Qwen2.5-Coder 7B e 14B (1 GPU) e 32B (2 GPUs) Instruct, em bf16, sem 4 bits. Decodificação gulosa; temperatura 0,7 só depois de uma resposta repetida.
- O mesmo benchmark do RD-80: 7 formatos, até 5 tentativas, pontos de controle, só a última tentativa no histórico.
- Ablação: 7B e 14B sem anti-repetição.
- Ambiente: Python 3.12, PyTorch 2.14.1 (CUDA 12.6), transformers 5.20.2 e o pandas mais novo na criação do ambiente, que já é o **pandas 3** (veja abaixo).
- Tempo por modo: 9 a 13 min no 7B, 17 a 19 min no 14B, 31 a 35 min no 32B. As oito rodadas de 1 GPU foram das 21h58 às 23h28 de 02/12; o 32B esperou na fila até 2h45 e terminou às 3h52.

### Resultado

| modelo | com exemplo | do zero | média de tentativas com exemplo | respostas repetidas (com exemplo / do zero) |
|---|---|---|---|---|
| 7B | 3/7 | 0/7 | 4,29 | 6 / 6 |
| 14B | 3/7 | 0/7 | 3,86 | 8 / 10 |
| 32B | 3/7 | 0/7 | 3,71 | 4 / 7 |
| 7B sem anti-repetição | 3/7 | 0/7 | 4,29 | 7 / 12 |
| 14B sem anti-repetição | 3/7 | 0/7 | 3,71 | 13 / 10 |

Com exemplo, por formato (entre parênteses, a tentativa em que acertou):

| formato | 7B | 14B | 32B |
|---|---|---|---|
| `original` | sim (3) | sim (2) | sim (2) |
| `ponto_e_virgula` | sim (3) | sim (2) | sim (2) |
| `iso_utc` | não | não | não |
| `hora_local` | não | sim (3) | não |
| `fim_do_intervalo` | não | não | não |
| `colunas_trocadas` | não | não | não |
| `cabecalho_longo` | sim (4) | não | sim (2) |

Nenhuma rodada acertou na 1ª tentativa. A tabela completa está em [`comparacao.md`](../benchmarks/results/sdumont_2026-12-02/comparacao.md).

### O que os erros mostram

As 297 tentativas que falharam foram classificadas pelo erro devolvido ao modelo (`scripts/classificar_erros.py`, resultado em `erros.csv`).

**1. O pandas 3 derrubou boa parte do modo do zero.** O pandas 3 removeu o jeito clássico de juntar data e hora na leitura, `parse_dates={'datetime': ['Date', 'Time']}` ou `parse_dates=[['Date', 'Time']]`, e os argumentos `date_parser` e `infer_datetime_format`. É o idioma que os modelos aprenderam. No modo do zero, 78 das 173 tentativas que falharam (45%) quebraram por isso: 74% no 14B, 58% no 32B e 11% no 7B, que erra antes, na contagem de colunas. Mesmo vendo o erro, os modelos trocavam uma forma removida pela outra (`TypeError: Only booleans and lists are accepted for the 'parse_dates' parameter`, 46 vezes; `list indices must be integers or slices, not list`, 27). Com exemplo, nenhuma falha veio daí, porque o exemplo mostra uma leitura que funciona. No Colab de 28/11 (pandas 2), o mesmo idioma rodava. Portanto, o 0/7 do zero no 14B e no 32B mede em boa parte a versão do pandas, não só o modelo.

**2. Na 1ª tentativa com exemplo, os modelos esquecem o `math`.** O exemplo calcula `factorial(6) / pi` e importa os dois de `math`; o contrato mostra só os imports de `Path`, `numpy` e `pandas`. Os três modelos montam o cabeçalho pelo contrato e copiam as fórmulas do exemplo: 17 das 35 primeiras tentativas com exemplo quebraram com `NameError` (`pi` ou `factorial`), e na 2ª eles corrigem. Isso explica parte do zero acerto na 1ª tentativa, e pode ser efeito da correção do contrato na versão 1.2.0, que pôs os imports no contrato.

**3. Os formatos que ninguém acerta continuam os mesmos.** `iso_utc` (data e hora numa coluna só: `ParserError: Too many columns specified: expected 27 and found 26`, 16 vezes), `fim_do_intervalo` (o horário é o do fim do minuto) e `colunas_trocadas`. Como no Colab, o leitor não se adapta ao formato descrito.

**4. Tamanho do modelo.** O 32B não acertou mais que o 7B: usou menos tentativas e repetiu menos, com 2,5 vezes o tempo. Com os itens 1 e 2 distorcendo a medida, a comparação de tamanho ainda não é conclusiva.

**5. Anti-repetição.** Não mudou nenhum acerto. Reduziu as respostas repetidas no 14B com exemplo (8 contra 13) e no 7B do zero (6 contra 12); no 14B do zero, ficou igual (10 e 10).

### Próximas rodadas

1. Refazer a grade com o pandas 2.2 fixado no ambiente, para medir o modelo e não a mudança de API. Uma segunda opção é manter o pandas 3 e avisar no prompt que versão está instalada.
2. Mudar o contrato para pedir que o módulo importe tudo o que usar, ou acusar nomes não definidos antes de executar o plug-in.
3. Depois disso, a ablação da anti-repetição e a comparação de tamanhos voltam a fazer sentido.

## Primeiras rodadas no Colab (28/11/2026)

Primeiras rodadas do benchmark de geração com modelos de linguagem de verdade, e o que elas mostraram sobre o agente. Os dados estão em [`benchmarks/results/2026-11-28_colab_t4/`](../benchmarks/results/2026-11-28_colab_t4/).

### Como foi rodado

- Google Colab gratuito, GPU T4 (16 GB), notebook `comparacao_modelos.ipynb` da versão 1.1.0.
- Qwen2.5-Coder 7B e 14B Instruct, em 4 bits (NF4, cálculo em fp16), com decodificação gulosa (sem temperatura).
- Benchmark do RD-80: os mesmos 3 dias de dado sintético em 7 formatos de arquivo, com gabarito. Até 5 tentativas por formato, com os pontos de controle e só a última tentativa no histórico (o padrão).
- O 14B com exemplo foi parado depois de 4 dos 7 formatos, e o 14B do zero não rodou: a sessão gratuita estava no fim, e o tempo restante foi usado para refazer o 7B com as correções (abaixo).

### Resultado

| modelo | modo | corretas | tentativas repetidas | tempo do modelo |
|---|---|---|---|---|
| Qwen2.5-Coder-7B | com exemplo | 1/7 | 12 de 24 | 70 min |
| Qwen2.5-Coder-7B | do zero | 0/7 | 21 de 28 | 51 min |
| Qwen2.5-Coder-14B | com exemplo | 2/4 (parcial) | 8 de 11 | 82 min |

"Tentativas repetidas" conta as tentativas, da 2ª em diante, que devolveram **exatamente** o mesmo código de uma tentativa anterior (md5 dos `plugin_N.py`). A tabela completa, por formato, está em [`comparacao.md`](../benchmarks/results/2026-11-28_colab_t4/comparacao.md).

Nos formatos que os dois rodaram com exemplo, o 14B acertou 2 de 4 e o 7B, 1 de 4: os dois acertaram o `original`, só o 14B acertou o `ponto_e_virgula`, e os dois erraram `iso_utc` e `hora_local`.

### O que deu errado

#### 1. O agente travava quando o modelo repetia a resposta

Com decodificação gulosa e só a última tentativa no histórico, se o modelo devolve o mesmo código, a entrada da tentativa seguinte é idêntica à anterior, e a resposta também: o laço trava. Foi o que aconteceu em 41 das 63 novas tentativas (65%). No 7B do zero, em todos os 7 formatos, as tentativas 2 a 5 trouxeram o mesmo código. No 14B, em `iso_utc` e `hora_local`, as 5 tentativas foram idênticas.

**Correção (versão 1.2.0):** o agente compara o código de cada tentativa com os anteriores. Se for repetido, o retorno avisa o modelo ("este código é igual ao da tentativa k, que já tinha falhado") e as tentativas restantes passam a amostrar com temperatura 0,7. O benchmark registra as repetições, e a opção `--sem-anti-repeticao` refaz o comportamento antigo, para comparar.

#### 2. O contrato do plug-in induzia um erro no modo do zero

As 35 tentativas do 7B do zero falharam por causa das anotações do contrato mostrado ao modelo, que tinha `list[pathlib.Path]` e `-> pandas.DataFrame`. A 1ª tentativa de cada formato falhou com `NameError: name 'pathlib' is not defined`; as outras 28, com `NameError: name 'pandas' is not defined`. O modelo copiava as assinaturas e importava `pandas as pd`: no `plugin_2.py` do formato original, a linha 1 é `import pandas as pd` e a 7 é `def ler(arquivos: list[pathlib.Path], const: dict) -> pandas.DataFrame:`, que falha ao importar o módulo. Ou seja, o 0/7 do do zero mede esse defeito do prompt, não a capacidade do modelo.

**Correção (1.2.0):** o contrato traz os imports e usa `pd` e `np`. Um teste confere que o contrato, copiado ao pé da letra, importa. **O modo do zero precisa ser refeito.**

#### 3. O leitor não se adaptou ao formato (modo com exemplo)

| formato | modelo | erro |
|---|---|---|
| `hora_local` | 7B e 14B | leu a hora local como UTC: no ponto de controle, a taxa de chuva esperada às 18:01 UTC (8,09 mm/h) deu 0 |
| `iso_utc` | 7B e 14B | manteve data e hora em colunas separadas, como no original (`ParserError: Too many columns specified: expected 27`) |
| `colunas_trocadas` | 7B | escreveu o mesmo código, byte a byte, que tinha escrito para o formato original: ignorou a troca de colunas |
| `cabecalho_longo` | 7B | não pulou o cabeçalho (`ValueError: time data "data hora"`) |
| `fim_do_intervalo` | 7B | usou `np.math`, que não existe no NumPy 2 |

Os pontos de controle cumpriram o papel: pegaram o fuso e as colunas trocadas, que o validador de esquema deixaria passar.

#### 4. Um erro silencioso

No `ponto_e_virgula`, o 7B passou no validador e nos pontos de controle, mas 22 das 78 variáveis diferem do gabarito: em dois dos três dias, num minuto de cada (11 variáveis por dia; `rain_rate` difere em 1 valor e `num_drop` em 20, ou seja, 1 passo × 20 classes). Os dois pontos de controle caem em outros horários. Sem o gabarito, o agente teria entregue um arquivo errado como certo.

**Proposta:** usar a coluna `RI` do próprio aparelho como ponto de controle automático em todos os minutos com chuva. A documentação do RD-80 já diz que `RI` deve bater com `rain_rate`, e isso não depende de gabarito.

### Reexecução com a versão 1.2.0 (7B, parcial)

Com as duas correções publicadas, o 14B antigo foi parado (rodava o agente com os defeitos, e a sessão gratuita estava no fim) e o 7B voltou a rodar até a sessão acabar. Linhas copiadas do terminal do Colab em [`v120_7B_parcial.txt`](../benchmarks/results/2026-11-28_colab_t4/v120_7B_parcial.txt).

| modo | formato | versão 1.1.0 | versão 1.2.0 |
|---|---|---|---|
| do zero | `original` | errado: `NameError` em todas, tentativas 2 a 5 idênticas | errado: erros de leitura de verdade (`parse_dates` com colunas `Date, Time` que não existem); 2 repetições |
| com exemplo | `iso_utc` | errado: tentativas 2 a 5 idênticas | errado: nenhuma repetição exata, mas alternou entre dois erros (`KeyError: 'timestamp'` e data lida como `"2024-12-15T13:53:00Z 60"`) |
| com exemplo | `fim_do_intervalo` | errado: parou na execução (`np.math`), tentativas 4 e 5 idênticas à 3 | errado, mas foi mais longe: corrigiu a leitura e os imports, gerou os arquivos na 4ª tentativa e parou no ponto de controle (horário de fim não convertido para o início; 27 de 78 variáveis iguais) |
| com exemplo | `cabecalho_longo` | errado: tentativas 3 a 5 idênticas à 2 | ainda errado na 3ª tentativa (não pulou as linhas de comentário do cabeçalho), quando a sessão acabou |

**Leitura:**

- A correção do contrato funcionou: o modo do zero agora mede a leitura do arquivo, não um erro de import.
- A anti-repetição acabou com o laço travado, mas sozinha não transforma erro em acerto no 7B: ele passa a alternar entre dois erros, e a primeira repetição ainda gasta uma tentativa, porque a amostragem só começa depois dela.
- Próximas melhorias do agente: (a) reconhecer também o **erro** repetido, não só o código, e mostrar ao modelo a tentativa anterior que deu o mesmo erro; (b) subir a temperatura para 1,0 na segunda repetição (com 0,7, o 7B repetiu o código mesmo amostrando); (c) dar mais tentativas aos modelos pequenos ou preferir o 14B. Os itens (a) e (b) entraram na versão 1.9.0; o efeito deles com modelos de verdade ainda não foi medido, porque o caminho da IC passou a ser a [ficha](ficha.md).

### Tempo e memória numa T4

| | 7B (4 bits) | 14B (4 bits) |
|---|---|---|
| carga do modelo (1ª tentativa) | ~4 min | ~10 min (com o download) |
| por tentativa | 1,5 a 2,5 min | 4,5 a 5,5 min |
| por modo (7 formatos) | ~1 hora | 2 a 3 horas |

A sessão gratuita durou cerca de 4,5 horas: cabem os dois modos do 7B ou um modo do 14B. O 14B ocupou quase toda a memória da T4 e mostrou avisos de falta de memória (*OOM*) que a biblioteca contornou sozinha. Desde a versão 1.2.0, o notebook imprime o resumo de cada rodada assim que ela termina, para não perder resultados se a sessão cair. As rodadas de 28/11 foram recuperadas da saída de texto (`scripts/resumos_da_saida_do_notebook.py`), sem os detalhes da avaliação que só existiam no Colab.

### Próximas rodadas (escritas em 28/11)

1. Rodar a grade inteira com a versão 1.2.0 no SDumont2nd, do LNCC (GPUs H100, sem 4 bits), incluindo o Qwen2.5-Coder 32B: scripts e passo a passo em [`sdumont/`](../sdumont/README.md).
2. Rodar `--sem-anti-repeticao` com o contrato já corrigido, para medir o efeito da anti-repetição sozinha (já incluído na grade do SDumont2nd: `bash sdumont/submeter.sh ablacao`).
3. Incluir um modelo por API, como referência de teto.
4. Implementar o controle automático pela coluna `RI`.
