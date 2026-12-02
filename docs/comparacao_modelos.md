# Agente com modelos de verdade: rodadas de 28/11/2026

Primeiras rodadas do benchmark de geração com modelos de linguagem de verdade, e o que elas mostraram sobre o agente. Os dados estão em [`benchmarks/results/2026-11-28_colab_t4/`](../benchmarks/results/2026-11-28_colab_t4/).

## Como foi rodado

- Google Colab gratuito, GPU T4 (16 GB), notebook `comparacao_modelos.ipynb` da versão 1.1.0.
- Qwen2.5-Coder 7B e 14B Instruct, em 4 bits (NF4, cálculo em fp16), com decodificação gulosa (sem temperatura).
- Benchmark do RD-80: os mesmos 3 dias de dado sintético em 7 formatos de arquivo, com gabarito. Até 5 tentativas por formato, com os pontos de controle e só a última tentativa no histórico (o padrão).
- O 14B com exemplo foi parado depois de 4 dos 7 formatos, e o 14B do zero não rodou: a sessão gratuita estava no fim, e o tempo restante foi usado para refazer o 7B com as correções (abaixo).

## Resultado

| modelo | modo | corretas | tentativas repetidas | tempo do modelo |
|---|---|---|---|---|
| Qwen2.5-Coder-7B | com exemplo | 1/7 | 12 de 24 | 70 min |
| Qwen2.5-Coder-7B | do zero | 0/7 | 21 de 28 | 51 min |
| Qwen2.5-Coder-14B | com exemplo | 2/4 (parcial) | 8 de 11 | 82 min |

"Tentativas repetidas" conta as tentativas, da 2ª em diante, que devolveram **exatamente** o mesmo código de uma tentativa anterior (md5 dos `plugin_N.py`). A tabela completa, por formato, está em [`comparacao.md`](../benchmarks/results/2026-11-28_colab_t4/comparacao.md).

Nos formatos que os dois rodaram com exemplo, o 14B acertou 2 de 4 e o 7B, 1 de 4: os dois acertaram o `original`, só o 14B acertou o `ponto_e_virgula`, e os dois erraram `iso_utc` e `hora_local`.

## O que deu errado

### 1. O agente travava quando o modelo repetia a resposta

Com decodificação gulosa e só a última tentativa no histórico, se o modelo devolve o mesmo código, a entrada da tentativa seguinte é idêntica à anterior, e a resposta também: o laço trava. Foi o que aconteceu em 41 das 63 novas tentativas (65%). No 7B do zero, em todos os 7 formatos, as tentativas 2 a 5 trouxeram o mesmo código. No 14B, em `iso_utc` e `hora_local`, as 5 tentativas foram idênticas.

**Correção (versão 1.2.0):** o agente compara o código de cada tentativa com os anteriores. Se for repetido, o retorno avisa o modelo ("este código é igual ao da tentativa k, que já tinha falhado") e as tentativas restantes passam a amostrar com temperatura 0,7. O benchmark registra as repetições, e a opção `--sem-anti-repeticao` refaz o comportamento antigo, para comparar.

### 2. O contrato do plug-in induzia um erro no modo do zero

As 35 tentativas do 7B do zero falharam por causa das anotações do contrato mostrado ao modelo, que tinha `list[pathlib.Path]` e `-> pandas.DataFrame`. A 1ª tentativa de cada formato falhou com `NameError: name 'pathlib' is not defined`; as outras 28, com `NameError: name 'pandas' is not defined`. O modelo copiava as assinaturas e importava `pandas as pd`: no `plugin_2.py` do formato original, a linha 1 é `import pandas as pd` e a 7 é `def ler(arquivos: list[pathlib.Path], const: dict) -> pandas.DataFrame:`, que falha ao importar o módulo. Ou seja, o 0/7 do do zero mede esse defeito do prompt, não a capacidade do modelo.

**Correção (1.2.0):** o contrato traz os imports e usa `pd` e `np`. Um teste confere que o contrato, copiado ao pé da letra, importa. **O modo do zero precisa ser refeito.**

### 3. O leitor não se adaptou ao formato (modo com exemplo)

| formato | modelo | erro |
|---|---|---|
| `hora_local` | 7B e 14B | leu a hora local como UTC: no ponto de controle, a taxa de chuva esperada às 18:01 UTC (8,09 mm/h) deu 0 |
| `iso_utc` | 7B e 14B | manteve data e hora em colunas separadas, como no original (`ParserError: Too many columns specified: expected 27`) |
| `colunas_trocadas` | 7B | escreveu o mesmo código, byte a byte, que tinha escrito para o formato original: ignorou a troca de colunas |
| `cabecalho_longo` | 7B | não pulou o cabeçalho (`ValueError: time data "data hora"`) |
| `fim_do_intervalo` | 7B | usou `np.math`, que não existe no NumPy 2 |

Os pontos de controle cumpriram o papel: pegaram o fuso e as colunas trocadas, que o validador de esquema deixaria passar.

### 4. Um erro silencioso

No `ponto_e_virgula`, o 7B passou no validador e nos pontos de controle, mas 22 das 78 variáveis diferem do gabarito: em dois dos três dias, num minuto de cada (11 variáveis por dia; `rain_rate` difere em 1 valor e `num_drop` em 20, ou seja, 1 passo × 20 classes). Os dois pontos de controle caem em outros horários. Sem o gabarito, o agente teria entregue um arquivo errado como certo.

**Proposta:** usar a coluna `RI` do próprio aparelho como ponto de controle automático em todos os minutos com chuva. A documentação do RD-80 já diz que `RI` deve bater com `rain_rate`, e isso não depende de gabarito.

## Reexecução com a versão 1.2.0 (7B, parcial)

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
- Próximas melhorias do agente: (a) reconhecer também o **erro** repetido, não só o código, e mostrar ao modelo a tentativa anterior que deu o mesmo erro; (b) subir a temperatura para 1,0 na segunda repetição (com 0,7, o 7B repetiu o código mesmo amostrando); (c) dar mais tentativas aos modelos pequenos ou preferir o 14B.

## Tempo e memória numa T4

| | 7B (4 bits) | 14B (4 bits) |
|---|---|---|
| carga do modelo (1ª tentativa) | ~4 min | ~10 min (com o download) |
| por tentativa | 1,5 a 2,5 min | 4,5 a 5,5 min |
| por modo (7 formatos) | ~1 hora | 2 a 3 horas |

A sessão gratuita durou cerca de 4,5 horas: cabem os dois modos do 7B ou um modo do 14B. O 14B ocupou quase toda a memória da T4 e mostrou avisos de falta de memória (*OOM*) que a biblioteca contornou sozinha. Desde a versão 1.2.0, o notebook imprime o resumo de cada rodada assim que ela termina, para não perder resultados se a sessão cair. As rodadas de 28/11 foram recuperadas da saída de texto (`scripts/resumos_da_saida_do_notebook.py`), sem os detalhes da avaliação que só existiam no Colab.

## Próximas rodadas

1. Rodar a grade inteira com a versão 1.2.0 no SDumont2nd, do LNCC (GPUs H100, sem 4 bits), incluindo o Qwen2.5-Coder 32B: scripts e passo a passo em [`sdumont/`](../sdumont/README.md).
2. Rodar `--sem-anti-repeticao` com o contrato já corrigido, para medir o efeito da anti-repetição sozinha (já incluído na grade do SDumont2nd: `bash sdumont/submeter.sh ablacao`).
3. Incluir um modelo por API, como referência de teto.
4. Implementar o controle automático pela coluna `RI`.
