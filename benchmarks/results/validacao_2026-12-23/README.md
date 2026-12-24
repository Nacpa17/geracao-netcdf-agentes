# Validação do ATTO-Campina, dezembro de 2022 a dezembro de 2026 (23/12/2026, versão 1.13.0)

O resultado do agente validador sobre todos os dias que os três instrumentos têm no servidor: 1.431 do RD-80, 780 do Parsivel² e 1.434 da estação. A análise está em [`docs/validacao.md`](../../../docs/validacao.md).

- `validacao.pdf` e `VALIDACAO.md`: o relatório. A última página tem o espaço para a assinatura de quem revisar.
- `recomendacoes.json`: as 16 recomendações, ainda sem decisão.
- `validacao.json`: todos os números.
- `conferencia_com_o_bruto.json`: o NetCDF contra o arquivo bruto, em todos os dias e com os leitores do validador. 2.018.028 minutos do RD-80, 1.079.283 do Parsivel² e 2.029.698 da estação, todos iguais.
- `defeitos.json`: os defeitos postos de propósito nos 10 meses bons.
- `primeira_execucao.json`: a primeira execução com os dados novos, com o protocolo 1.4 (commit `50c1725`), antes das mudanças da versão 1.5.

O catálogo dos 927 eventos (`eventos.csv`, `excluidos.csv`, `casos.jsonl`) não está aqui: como os brutos e os NetCDFs, ele é dado do grupo, e fica na pasta de saída de quem roda.

Para refazer, com os brutos do FTP do LFA em `dados_atto`:

```bash
atto-campina --de 2022-12-01 --ate 2026-12-22 --sem-figuras
atto-campina-validar --de 2022-12-01 --ate 2026-12-22 --amostra 20
python -m geracao_netcdf.validacao.defeitos --de 2022-12-01 --ate 2026-12-22 --gravar defeitos.json
```
