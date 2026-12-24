# O teste de 2027

Escrito em 24/12/2026, antes da chuva de que ele fala.

O validador foi ajustado olhando os dados de dezembro de 2022 a dezembro de 2026. Num ajuste assim, sempre sobra a dúvida: os critérios servem para o sítio, ou só para aqueles quatro anos? A resposta só pode vir de chuva que ninguém viu. Por isso, o que se espera de janeiro a maio de 2027 fica escrito aqui, com os números, e nada disto muda até junho.

## O que está congelado

| | |
|---|---|
| Período | 01/01/2027 a 31/05/2027, em UTC |
| Critérios | protocolo 1.8, SHA-256 `583696484185e9ff8bf7762f175d5e4eddb386f6ce4c5ef83d608d931969f7a4` |
| Previsões | [`previsoes.json`](../geracao_netcdf/validacao/teste_2027/previsoes.json), SHA-256 `44d66f8af84dd8f34be8fec5a1e2ecb9306534db58f1481187822e8ebc9f6958` |
| Programa | versão 1.16.0, commit [`1da26b0`](https://github.com/Nacpa17/geracao-netcdf-agentes/commit/1da26b03fe8a8f44a4e1d7c7ebd38581fd205ba0) |

As duas assinaturas são do conteúdo, e não da formatação do arquivo. Um teste do pacote (`tests/test_teste_de_2027.py`) falha se alguém mudar as previsões ou o protocolo congelado.

Se o protocolo do pacote mudar no caminho, o teste continua com o congelado e mostra os dois resultados. O que vale é o do congelado.

Para rodar o teste com o programa exatamente como estava, mesmo que ele mude depois:

```bash
pip install https://github.com/Nacpa17/geracao-netcdf-agentes/archive/1da26b03fe8a8f44a4e1d7c7ebd38581fd205ba0.zip
```

## As previsões

Com os aparelhos que estão no sítio hoje: o Parsivel² de série 452948, desde abril de 2026, e a báscula de 0,203 mm, desde junho de 2025.

| | O que se mede | Previsto | Até hoje | Mínimo para valer |
|---|---|---|---|---|
| P1 | RD-80 / Parsivel², nos eventos em que o pluviômetro confirma o Parsivel² | 0,95 a 1,06 | 1,00 | 30 eventos |
| P2 | RD-80 / pluviômetro, nos eventos em que o Parsivel² confirma o pluviômetro | 0,82 a 0,97 | 0,89 | 30 eventos |
| P3 | Parsivel² / pluviômetro, nos eventos em que o RD-80 confirma o pluviômetro | 0,83 a 0,95 | 0,89 | 30 eventos |
| P4 | RD-80 / pluviômetro, nos eventos em que o agente não culpa nenhum dos dois (vale também sem o Parsivel²) | 0,84 a 0,97 | 0,90 | 30 eventos |
| P5 | Das gotas de 0,5 a 1 mm que o Parsivel² conta, quantas o RD-80 conta, em chuva de 0,5 a 2,5 mm/h | 79% a 96% | 87% | 300 minutos |
| P6 | A mesma parcela, de 2,5 a 10 mm/h | 76% a 85% | 81% | 300 minutos |
| P7 | A mesma parcela, de 10 a 50 mm/h | 42% a 52% | 47% | 300 minutos |
| P8 | A mesma parcela, acima de 50 mm/h | 5% a 13% | 8% | 60 minutos |
| P9 | Quanto a parcela das gotas de 1,5 a 4 mm muda da chuva fraca para a forte | até 15% | 5% | 300 minutos |
| P10 | RD-80 com a correção do tempo morto / pluviômetro, nos eventos de P2 | 0,92 a 1,08 | 1,00 | 30 eventos |
| P11 | Erro absoluto do RD-80 contra o pluviômetro com a correção, dividido pelo erro sem ela | até 0,72 | 0,44 | 30 eventos |
| P12 | A parcela de P6, depois da correção do tempo morto | 102% a 113% | 107% | 300 minutos |
| P13 | A parcela de P7, depois da correção do tempo morto | 82% a 104% | 92% | 300 minutos |
| P14 | Por quanto multiplicar os diâmetros do RD-80 para o espectro dele cair sobre o do Parsivel² | 0,943 a 0,967 | 0,955 | 1000 minutos |
| P15 | Dos minutos com o padrão eletrônico, em quantos o Parsivel² não vê nenhuma gota | 99% ou mais | 100% | 5 minutos |
| P16 | Defasagem mediana entre o RD-80 e o Parsivel², em minutos | até 1 | 0 | 30 eventos |
| P17 | Arquivos iguais ao bruto do servidor, em todas as variáveis | todos | todos | 60 arquivos |

Com menos dado que o mínimo, o resultado é "sem dado bastante", e não conta nem a favor nem contra. Se o Parsivel² ficar fora do ar, sobram P4 e P17.

**Quantas devem falhar por acaso.** Treze das faixas (P1 a P8 e P10 a P14) saem do passado e são de 90%. Uma ou duas podem cair fora sem que nada tenha mudado. Quatro ou mais seria difícil de pôr na conta do acaso: 3% de chance, se fossem independentes.

### Como ler uma falha

| Fora da faixa | O que mudou, provavelmente |
|---|---|
| P1 e P2, com P3 dentro | o RD-80 |
| P1 e P3, com P2 dentro | o Parsivel² |
| P2 e P3, com P1 dentro | o pluviômetro |
| P5 a P8 | o que se diz do tempo morto não vale para outra chuva, ou um dos disdrômetros mudou (ver P14) |
| P10 a P13 | a correção do fabricante não se sustenta aqui, e o item Q3 da [proposta](decisoes_do_grupo.md) tem de ser revisto |
| P15 | o padrão eletrônico aparece junto com chuva, e a regra que o marca está errada |
| P17 | o gerador ou o auditor tem um erro |

### De onde vêm as faixas

O centro é o que se mediu com os aparelhos de hoje. A folga sai de quanto um mês inteiro já se afastou da média do seu conjunto de aparelhos, nos quatro anos, como se os cinco meses pudessem se afastar todos juntos. É mais larga que a de uma média de cinco meses, de propósito. A conta está em [`scripts/previsoes_2027.py`](../scripts/previsoes_2027.py).

O método foi ensaiado no passado: cada trecho de cinco meses previsto só com os outros meses. Ficaram dentro **46 de 50** previsões, o que se espera de faixas de 90%.

**O que pode dar errado com elas.** Com os aparelhos de hoje há nove meses de dado, quase todos da estação seca. De janeiro a março, este Parsivel² nunca foi visto.

## O caderno de campo

As previsões acima dizem se os aparelhos continuam como estavam. Falta a pergunta mais difícil: quando algo acontece no sítio, o agente percebe? Até agora ele só foi testado com defeitos inventados. O único jeito de testar com os de verdade é alguém anotar, sem contar a ele.

**O que se pede ao grupo, de 01/01 a 31/05/2027:** anotar toda visita, limpeza, teste, defeito e queda de energia, e **só mostrar o caderno em junho**. Quem opera o agente não deve saber antes, para não ajustar nada por causa disso. Pelo mesmo motivo, as notas semanais que o grupo põe no servidor (`Relatorio/2027/`) também só serão lidas em junho.

O modelo é [`caderno_de_campo_2027.csv`](caderno_de_campo_2027.csv), que abre no Excel:

| Coluna | O que pôr |
|---|---|
| `inicio_utc`, `fim_utc` | data e hora em UTC (Manaus + 4 h), como `2027-02-10 14:30`. Sem a hora certa, a melhor estimativa |
| `aparelho` | `RD-80`, `Parsivel`, `pluviômetro`, `estação` ou `sítio` |
| `o_que` | `limpeza`, `teste`, `defeito`, `energia`, `troca` ou `outro` |
| `observacao` | o que se viu, ou o que se fez |
| `quem` | quem estava lá |

Em junho, o comando compara as duas listas. Uma anotação e uma acusação do agente são a mesma coisa se falam do mesmo aparelho a até dois dias uma da outra; uma queda de energia também explica o padrão eletrônico e os zeros do RD-80.

| Pergunta | Meta | Mínimo para valer |
|---|---|---|
| Dos defeitos e testes anotados, quantos o agente apontou? | 80% | 5 anotações |
| Das acusações do agente, quantas o caderno explica? | 80% | 5 acusações |

A meta vem do teste com defeitos inventados que não serviram para ajustar o protocolo: 93% dos eventos com o instrumento certo. Limpezas e quedas de energia não entram na primeira pergunta, porque muitas não deixam rastro no dado.

## Se um aparelho for trocado

A previsão que depende dele perde o sentido a partir da troca. O comando percebe pelo número de série do Parsivel² e pelo tamanho da basculada, e escreve "aparelho trocado" ao lado do resultado. A troca ou a recalibração do RD-80 ele não vê: precisa estar no caderno.

## Como rodar

```bash
atto-campina-validar --teste-2027                                   # antes de junho, um resultado parcial
atto-campina-validar --teste-2027 --caderno caderno_de_campo_2027.csv
```

O resultado fica em `validacao/TESTE_2027.md` e `validacao/teste_2027.json`. O parcial serve para ver se há dado chegando. Como nada pode mudar, olhar antes não estraga o teste.
