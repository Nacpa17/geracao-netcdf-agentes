# A folha de decisões

O agente recomenda, e quem decide é uma pessoa. A folha é o jeito de decidir sem abrir o terminal: uma planilha com uma linha por recomendação, para o orientador e o grupo preencherem.

```bash
atto-campina-validar --saida netcdf_atto --folha decisoes.xlsx            # grava a planilha
atto-campina-validar --saida netcdf_atto --importar-folha decisoes.xlsx   # registra o que foi respondido
```

No painel, os dois botões estão na aba **Validação**.

## Como preencher

**Aba 1, recomendações da validação.** O agente preenche o número, o instrumento, o período, o que ele viu e o que propõe. Uma pessoa preenche três colunas:

| Coluna | O que pôr |
|---|---|
| Resposta | `aceita` ou `recusada` |
| Quem decidiu | o nome de quem decidiu |
| Por quê, ou o que diz o caderno de campo | a data da limpeza, a queda de energia, o motivo da recusa |

**Aba 2, arquivo NetCDF.** Os 14 pontos de [`decisoes_do_grupo.md`](decisoes_do_grupo.md), em uma linha cada. A resposta é `aprovado`, `recusado` ou `conversar`.

## O que a importação faz

- Só entra no registro (`decisoes.jsonl`) a linha com **resposta e nome**. O resto continua esperando.
- Um número que não existe na rodada, ou uma resposta que não é uma das duas, é recusado com o motivo.
- Importar a mesma folha de novo não repete nada. Mudar de ideia registra a resposta nova, e a antiga fica no histórico.
- As decisões voltam no relatório seguinte e aparecem ao lado do número no chat, no painel e no relatório da semana.
- **O que foi aceito vira marca no NetCDF**, só nos minutos de que a recomendação fala e sem mudar nenhum valor. A rotina do dia seguinte faz isso sozinha, também nos arquivos antigos; `atto-campina --aplicar-decisoes` faz na hora. No RD-80, só com o item Q5 aprovado. Detalhes em [`validacao.md`](validacao.md#o-que-foi-aceito-entra-no-arquivo).
- Se o problema continua depois da resposta, a recomendação volta para a folha com a parte nova, dizendo o que já foi respondido e até quando.
- Da segunda aba, a importação só diz o comando que gera o esquema com os itens aprovados. Ela não muda o esquema da rotina.

A folha pode ser aberta no Excel, no Google Planilhas ou no LibreOffice, e volta em `.xlsx` ou `.csv`. A ordem das colunas pode mudar; os nomes, não.
