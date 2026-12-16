| modelo | modo | corretas | na 1ª tentativa | média de tentativas | respostas repetidas | tempo do modelo (min) | original | ponto_e_virgula | iso_utc | hora_local | fim_do_intervalo | colunas_trocadas | cabecalho_longo | toa5_campbell | espacos_sem_cabecalho | epoca_unix | latin1_acentos | fim_hora_local | brasilia_ingles |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| PC, RTX 4070: 7B treinado comprimido (Q8_0), Ollama | ficha (benchmark) | 7/7 | 7 | 1.0 | 0 | 1.1 | sim (1) | sim (1) | sim (1) | sim (1) | sim (1) | sim (1) | sim (1) | — | — | — | — | — | — |
| PC, RTX 4070: 7B treinado comprimido (Q8_0), Ollama | ficha (novos) | 4/6 | 4 | 1.67 | 0 | 1.9 | — | — | — | — | — | — | — | não (3) | não (3) | sim (1) | sim (1) | sim (1) | sim (1) |
| PC, só CPU (i5-12400F): 7B treinado comprimido (Q8_0), Ollama | ficha (benchmark) | 7/7 | 7 | 1.0 | 0 | 26.0 | sim (1) | sim (1) | sim (1) | sim (1) | sim (1) | sim (1) | sim (1) | — | — | — | — | — | — |
| PC, só CPU (i5-12400F): 7B treinado comprimido (Q8_0), Ollama | ficha (novos) | 4/6 | 4 | 1.67 | 0 | 34.4 | — | — | — | — | — | — | — | não (3) | não (3) | sim (1) | sim (1) | sim (1) | sim (1) |
| SDumont, H100: 7B treinado (bf16) | ficha (benchmark) | 7/7 | 7 | 1.0 | 0 | 0.7 | sim (1) | sim (1) | sim (1) | sim (1) | sim (1) | sim (1) | sim (1) | — | — | — | — | — | — |
| SDumont, H100: 7B treinado (bf16) | ficha (novos) | 4/6 | 4 | 1.67 | 0 | 0.9 | — | — | — | — | — | — | — | não (3) | não (3) | sim (1) | sim (1) | sim (1) | sim (1) |
| SDumont, só CPU (Xeon Max 9468): 7B treinado (bf16) | ficha (benchmark) | 7/7 | 7 | 1.0 | 0 | 6.9 | sim (1) | sim (1) | sim (1) | sim (1) | sim (1) | sim (1) | sim (1) | — | — | — | — | — | — |
| SDumont, só CPU (Xeon Max 9468): 7B treinado (bf16) | ficha (novos) | 4/6 | 4 | 1.67 | 0 | 16.6 | — | — | — | — | — | — | — | não (3) | não (3) | sim (1) | sim (1) | sim (1) | sim (1) |

Em cada formato: se o NetCDF saiu igual ao gabarito e, entre parênteses, quantas tentativas o agente usou.
