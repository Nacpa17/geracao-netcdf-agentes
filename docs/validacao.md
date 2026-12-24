# O agente validador

O primeiro agente busca o dado do ATTO-Campina, gera os NetCDFs e confere cada aparelho com ele mesmo. O segundo compara os três instrumentos entre si, descobre qual errou quando eles discordam e diz em que meses cada um serve. Ele segue a seção *Planned validation at ATTO Campina* do manual de gestão de dados do RD-80 do grupo (versão 5, de 05/11/2026).

```bash
atto-campina-validar                                   # tudo o que há em netcdf_atto
atto-campina-validar --de 2024-01-01 --ate 2024-01-31
atto-campina-validar --evento E0004                    # como ele chegou à conclusão de um evento, com a figura
atto-campina-validar --decidir R91BCC3 --resposta aceita --por "Nome" --nota "queda de energia"
```

Não usa placa de vídeo nem modelo de linguagem, e leva cerca de 1 minuto para quatro anos de dados. Com `--llm`, um modelo escreve o resumo, e o texto só entra se todos os números dele estiverem no resultado.

## Princípios

- **Independente do gerador.** Se o gerador errar, o validador não pode errar junto. Ele lê os NetCDFs prontos com código próprio, refaz a chuva com fórmulas e tabelas digitadas à parte e compara com o arquivo bruto por outro leitor. Um teste (`test_o_validador_nao_usa_o_codigo_que_gera_o_dado`) impede qualquer importação do código de leitura e de física.
- **Critérios antes dos resultados.** Todo limite está em [`protocolo.json`](../geracao_netcdf/validacao/protocolo.json), com o porquê. O arquivo foi para o repositório antes da primeira execução com dados novos, e cada mudança fica registrada com a versão, o motivo e se foi antes ou depois dessa execução.
- **Nenhum dado é apagado ou corrigido.** O resultado sai com todos os minutos e com cada recorte.
- **O agente recomenda, e uma pessoa decide.** Cada recomendação tem um código. A decisão, com nome, data e motivo, fica em `decisoes.jsonl`, volta em todo relatório seguinte e aparece ao lado do número no chat, no painel e no relatório da semana. A Portaria CNPq nº 3.004/2026 pede que a validação final seja de uma pessoa, e a última página do relatório tem o espaço para a assinatura.

## O que ele pergunta, em ordem

1. Que produtos existem, e quando cada instrumento funcionou?
2. O NetCDF diz o mesmo que o bruto? Sorteia dias e compara minuto a minuto, com as assinaturas SHA-256.
3. Que eventos de chuva houve? Um evento acaba depois de 15 minutos secos em todos, e entra se somar 1 mm em algum (Tokay et al., 2001).
4. Os relógios batem?
5. Os instrumentos concordam? Por evento e em janelas de 5, 10 e 60 minutos, com viés, erro médio, REQM, correlação e intervalo de 95%.
6. O RD-80 passa no teste de campo do fabricante?
7. Os espectros de gotas concordam?
8. Quem errou, e por quê?
9. O RD-80 marcou chuva sozinho?
10. Choveu mesmo quando só o RD-80 viu?
11. O vento explica a diferença? O que muda sem os minutos marcados?
12. Alguém está perdendo a calibração?
13. Em que meses cada um serve?

Cada pergunta fica no relatório com a resposta e o tempo que levou.

## Como ele aponta o culpado

Dois instrumentos concordam num evento se a diferença for de até 25% ou 1 mm.

- **Com três**, o que ficou sozinho é o suspeito.
- **Com dois**, só aponta quem traz a prova no próprio dado: o padrão eletrônico do RD-80, o espectro que não bate com a chuva informada pelo Parsivel², o pluviômetro que bascula com os disdrômetros secos. Se são o RD-80 e o pluviômetro, o espectro decide se choveu: chuva enche classes de tamanho seguidas, e um defeito não.

Depois ele testa as causas que existem para aquele instrumento, da mais específica para a mais geral, e guarda cada tentativa:

| Instrumento | Causas testadas |
|---|---|
| RD-80 | falta de dado, padrão eletrônico, relógio, botão de teste, toque no cone, calibração, gotas pequenas perdidas |
| Parsivel² | falta de dado, relógio, chuva que não bate com o espectro, laser fraco, calibração, respingo |
| Pluviômetro | falta de dado, relógio, basculadas sem chuva, entupido, calibração, chuva perdida |

## Resultados de dezembro de 2022 a dezembro de 2026

Rodada de 23/12/2026, com 1.431 dias de RD-80, 780 de Parsivel² e 1.434 da estação. O relatório está em [`benchmarks/results/validacao_2026-12-23/`](../benchmarks/results/validacao_2026-12-23/).

| Pergunta | Resposta |
|---|---|
| O produto diz o mesmo que o bruto? | Sim, em todos os dias e minutos: 2.018.028 do RD-80, 1.079.283 do Parsivel² e 2.029.698 da estação |
| Eventos | 927 de 1 mm ou mais, 467 medidos por inteiro pelos três |
| RD-80 e Parsivel² | razão de 1,02 (95%: 1,01 a 1,03) nos 313 eventos em que o Parsivel² e o pluviômetro concordam; correlação de 0,997 |
| RD-80 e pluviômetro | razão de 0,87 (0,86 a 0,89) nos mesmos eventos. O Parsivel² também fica abaixo do pluviômetro: 0,84 |
| Teste do fabricante | 6 de 9 eventos dentro de 15%, com diferença mediana de −15% |
| Relógios | nenhum evento com um relógio errado |
| Parecer do RD-80 | 41 meses apto, 1 com ressalva, 1 a não usar como está, 6 sem chuva bastante para dizer |

O que ele achou:

- **Chuva que não caiu no RD-80.** Em 794 minutos o aparelho gravou sempre as mesmas contagens (cerca de 29 gotas na classe 20, 13 na classe 6, 2 na 5 e 1 na 4), e isso soma 458,5 mm. Em setembro de 2023 foram 366,6 mm: o mês tem 441 mm no arquivo e 75 mm sem o padrão, contra 67 mm do pluviômetro, que mediu em 83% do mês. Em 30 dos 57 episódios, a estação ou o Parsivel² perdeu ou voltou a ter dado a até 5 minutos, o que por acaso aconteceria em 0,3% dos minutos: tudo indica falha de energia. O padrão existe desde 2020 (outros 100 minutos e 57 mm até novembro de 2022).
- **O pluviômetro da estação ficou entupido de 22/12/2023 a 17/06/2025**, e só mediu um ou dois eventos depois de cada limpeza. Os primeiros sinais são de 11/12/2023. As limpezas aparecem no dado como basculadas sem chuva, em 12/11/2024, 11/02, 11/03 e 17/06/2025, sempre numa terça-feira de manhã. Na última, a báscula passou de 0,254 para 0,203 mm, o que parece ser a troca do aparelho, e ele não falhou mais. A referência mudou um pouco com isso: nos eventos confirmados, a razão do RD-80 com o pluviômetro foi de 0,86 (0,85 a 0,88) com o antigo e é de 0,89 (0,88 a 0,91) com o novo.
- **Choveu mesmo.** Nos eventos de dia que só o RD-80 viu contra o pluviômetro, o ar esfriou 1 °C ou mais em 84% dos casos, perto dos 88% da chuva que os dois disdrômetros confirmam e longe dos 36% das horas secas.
- **O RD-80 perde gotas pequenas na chuva forte.** Das gotas até 1 mm que o Parsivel² conta, ele conta 93% abaixo de 2,5 mm/h, 50% entre 10 e 50 mm/h e 8% acima de 50 mm/h. Das de 1,5 a 4 mm, conta entre 105% e 127%, sem essa queda. É o tempo morto, item Q3 de [`decisoes_do_grupo.md`](decisoes_do_grupo.md).
- **O Parsivel² mede mesmo quando não manda dado.** Depois de horas sem comunicação, o primeiro telegrama traz a média do intervalo todo, e o NetCDF o guarda com esse intervalo em `time_bounds`. Nas três vezes em que choveu, o total bate com o do RD-80: 30,4 contra 30,0 mm (15/10/2023, 21 h), 33,9 contra 33,4 mm (06/11/2023, 21 h) e 59,0 contra 61,6 mm (07/12/2026, 15 h). Quem lê o arquivo como se fosse um registro por minuto perde essa chuva.
- **Diferença de 5% no diâmetro.** O espectro do RD-80 cai sobre o do Parsivel² se os diâmetros dele forem multiplicados por 0,948, dentro da precisão que o fabricante dá para o aparelho. Os dados não dizem qual dos dois está certo.

## O que ele ensinou ao primeiro agente

Rodar quatro anos de dados mostrou quatro erros do gerador, todos corrigidos na versão 1.13.0:

- os 22 dias de Parsivel² com chuva acima de 100 mm/h ficavam sem NetCDF, porque o limite de 99,999 mm/h vinha do arquivo da ARM usado como modelo (o fabricante dá 1200);
- valores impossíveis do anemômetro, já marcados no `qc`, reprovavam o dia inteiro da estação (69 dias);
- quando o Parsivel² gravava um intervalo curto, ao acertar o relógio, o minuto seguinte se perdia (14 dias);
- o centro da última classe do Parsivel² era 24,0 mm, e é 24,5.

E a auditoria diária agora procura o padrão eletrônico do RD-80 (um minuto é aviso, três ou mais no dia são alerta) e avisa quando um registro do Parsivel² cobre horas, com a chuva desse intervalo.

## Quanto dá para confiar nele

`python -m geracao_netcdf.validacao.defeitos` põe defeitos conhecidos em dado real e roda o validador sem avisar. Nos 10 meses em que os três instrumentos estavam aptos:

| Defeito | Eventos | Instrumento certo | Causa certa | Culpou outro |
|---|---|---|---|---|
| RD-80: botão de teste | 50 | 100% | 100% | 0% |
| RD-80: pancada no cone | 50 | 100% | 100% | 0% |
| RD-80: colunas trocadas para cima | 160 | 71% | 61% | 4% |
| RD-80: colunas trocadas para baixo | 136 | 85% | 81% | 1% |
| RD-80: calibração 12% para cima | 147 | 29% | 23% | 5% |
| RD-80: relógio 20 min atrasado | 194 | 91% | 90% | 0% |
| RD-80: hora local em vez de UTC | 331 | 96% | 95% | 0% |
| Parsivel²: janela suja | 78 | 99% | 83% | 0% |
| Parsivel²: chuva informada errada | 155 | 43% | 43% | 1% |
| Parsivel²: perde 35% das gotas | 133 | 98% | 93% | 1% |
| Parsivel²: relógio 20 min atrasado | 192 | 86% | 86% | 2% |
| Pluviômetro entupido | 185 | 97% | 97% | 0% |
| Pluviômetro entupido que solta depois | 38 | 82% | 47% | 0% |
| Pluviômetro que trava no pico | 146 | 82% | 78% | 0% |
| Pluviômetro: constante da báscula errada | 149 | 81% | 78% | 1% |
| Pluviômetro: limpeza ou calibração | 50 | 100% | 100% | 0% |
| Pluviômetro: relógio 1 h atrasado | 277 | 94% | 93% | 1% |
| **Todos** | 2.471 | **84%** | **80%** | **1%** |

Contam só os eventos em que o defeito mudou o total além da tolerância. Sem defeito nenhum, ele acusou alguém em 3 de 217 eventos, e os três são casos reais: dois do padrão eletrônico e um de chuva forte. Todo defeito que dura o mês deixou o mês marcado para o instrumento certo, menos um dos 10 da janela suja.

O que ele acha menos:

- **Erro de calibração perto do limite.** Com o RD-80 12% maior no diâmetro, só 29% dos eventos apontam para ele, porque a chuva dele passa a concordar com a do pluviômetro. O mês fica marcado, mas em parte deles outro instrumento também fica com ressalva.
- **Gotas pequenas perdidas** quase não mudam o total. Aparecem na página dos espectros, e não como caso.

## O protocolo e a primeira execução

Os limites foram ajustados só com janeiro de 2024, novembro e dezembro de 2026, períodos já vistos, e com instrumentos simulados (versões 1.0 a 1.4). A primeira execução com os dados novos usou a versão 1.4, e o resultado dela está guardado em `primeira_execucao.json`. A versão 1.5 veio depois, por causa do que essa execução mostrou:

- a falsa chuva do RD-80 era quase toda o mesmo padrão, e a regra perdia os minutos sem Parsivel² (188 mm achados, dos 458,5);
- 193 divergências entre o RD-80 e o pluviômetro ficavam sem dono, embora o espectro mostrasse que choveu;
- a razão do parecer usava o pluviômetro como referência justamente nos eventos em dúvida;
- alguns registros do Parsivel² cobrem horas, e não um minuto.

Nenhum critério de concordância mudou. As razões dos eventos confirmados são as mesmas nas duas execuções: 1,02 entre o RD-80 e o Parsivel², 0,87 entre o RD-80 e o pluviômetro e 0,84 entre o Parsivel² e o pluviômetro, com um evento a mais agora.

## Limites

- Concordância entre instrumentos mostra consistência, e não exatidão. Os três estão no mesmo sítio e podem errar juntos.
- A distância entre eles, a altura e o que há em volta não estão registrados.
- A causa apontada é a que os dados sustentam. Que o padrão eletrônico vem de falha de energia, e que as basculadas sem chuva são limpezas, só o caderno de campo confirma.
- O Parsivel² não tem dado no FTP de 16/07/2024 a 13/04/2026. Nesse trecho só há dois instrumentos.

## O que depende do grupo

- Decidir sobre as 16 recomendações da rodada.
- As datas de limpeza e de troca do pluviômetro, e as quedas de energia de setembro de 2023.
- Se o NetCDF deve ganhar um bit de qualidade para o padrão eletrônico: item Q4 de [`decisoes_do_grupo.md`](decisoes_do_grupo.md).
- O que o grupo já tinha feito na etapa de validação, para comparar.

## Arquivos de uma rodada

Em `<saida>/validacao/`:

| Arquivo | O que tem |
|---|---|
| `validacao.pdf`, `VALIDACAO.md` | o relatório |
| `validacao.json` | todos os números |
| `eventos.csv` | o catálogo de eventos, com o total e a cobertura de cada instrumento, o suspeito e a causa |
| `excluidos.csv` | os eventos fora de cada par, com o motivo |
| `entradas.csv` | os NetCDFs lidos, com a assinatura e a versão que os gerou |
| `casos.jsonl` | o raciocínio de cada evento |
| `recomendacoes.json`, `decisoes.jsonl` | o que ele recomenda e o que as pessoas decidiram |
| `eventos/` | as figuras pedidas com `--evento` |
