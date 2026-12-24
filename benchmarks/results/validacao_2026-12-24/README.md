# Validação do ATTO-Campina, dezembro de 2022 a dezembro de 2026 (24/12/2026, versão 1.14.0)

O resultado do agente validador, com o protocolo 1.6, sobre todos os dias que os três instrumentos têm no servidor: 1.431 do RD-80, 780 do Parsivel² e 1.434 da estação. A análise está em [`docs/validacao.md`](../../../docs/validacao.md).

- `validacao.pdf` e `VALIDACAO.md`: o relatório. A última página tem o espaço para a assinatura de quem revisar.
- `recomendacoes.json`: as 16 recomendações, ainda sem decisão. A [folha de decisões](../../../docs/folha_de_decisoes.md) é o jeito de responder.
- `validacao.json`: todos os números.
- `conferencia_com_o_bruto.json`: o NetCDF contra o arquivo bruto, em todos os dias e com os leitores do validador. 2.018.028 minutos do RD-80, 1.079.283 do Parsivel² e 2.029.698 da estação, todos iguais.
- `defeitos.json`: os defeitos postos de propósito nos 10 meses bons, com o protocolo 1.6. O instrumento certo sai em 94% de 2.471 eventos, e a causa, em 91%.
- `defeitos_protocolo_1.5.json`: o mesmo teste com o protocolo anterior, 84% e 80%.
- `defeitos_ineditos.json`: nove defeitos que não foram usados para ajustar o protocolo 1.6, com as duas versões. De 82% para 93%, e de 79% para 91%, em 1.116 eventos.
- `primeira_execucao.json`: a primeira execução com os dados novos, com o protocolo 1.4 (commit `50c1725`), antes das mudanças das versões 1.5 e 1.6.

Com o protocolo 1.6, nenhum dos 927 eventos, dos pareceres e das recomendações mudou em relação ao 1.5: a versão nova acha melhor os defeitos postos de propósito, e nestes dados não achou nada além do que a anterior já tinha achado.

O catálogo dos 927 eventos (`eventos.csv`, `excluidos.csv`, `casos.jsonl`) não está aqui: como os brutos e os NetCDFs, ele é dado do grupo, e fica na pasta de saída de quem roda.

Para refazer, com os brutos do FTP do LFA em `dados_atto`:

```bash
atto-campina --de 2022-12-01 --ate 2026-12-22 --sem-figuras
atto-campina-validar --de 2022-12-01 --ate 2026-12-22 --amostra 20
python -m geracao_netcdf.validacao.defeitos --de 2022-12-01 --ate 2026-12-22 --gravar defeitos.json
```
