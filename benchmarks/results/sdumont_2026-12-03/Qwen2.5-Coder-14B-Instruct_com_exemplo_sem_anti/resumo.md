# Benchmark de geração — hf:Qwen/Qwen2.5-Coder-14B-Instruct (com_exemplo)

Corretas: **3/7** (43%), 3 na 1ª tentativa; média de 3.29 tentativa(s) (máx. 5). Pontos de controle: sim. Anti-repetição: não.

| formato | correto | tentativas | etapa final | variáveis iguais | dias | tempo do modelo (s) | respostas repetidas |
|---|---|---|---|---|---|---|---|
| original | sim | 1 | ok | 78/78 | 3/3 | 68.6 | 0 |
| ponto_e_virgula | sim | 1 | ok | 78/78 | 3/3 | 33.5 | 0 |
| iso_utc | não | 5 | execucao | 0/0 | 0/3 | 138.3 | 4 |
| hora_local | sim | 1 | ok | 78/78 | 3/3 | 35.2 | 0 |
| fim_do_intervalo | não | 5 | controle | 27/78 | 3/3 | 180.3 | 3 |
| colunas_trocadas | não | 5 | controle | 33/78 | 3/3 | 180.1 | 3 |
| cabecalho_longo | não | 5 | execucao | 0/0 | 0/3 | 162.1 | 4 |
