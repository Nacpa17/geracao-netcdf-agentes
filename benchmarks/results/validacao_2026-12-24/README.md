# Validação do ATTO-Campina, dezembro de 2022 a dezembro de 2026 (24/12/2026, versão 1.16.0)

O resultado do segundo agente, com o protocolo 1.8, sobre todos os dias que os três instrumentos têm no servidor: 1.431 do RD-80, 781 do Parsivel² e 1.434 da estação. A análise está em [`docs/validacao.md`](../../../docs/validacao.md).

- `validacao.pdf` e `VALIDACAO.md`: o relatório. A última página tem o espaço para a assinatura de quem revisar.
- `recomendacoes.json`: as 18 recomendações, com os minutos de cada uma, ainda sem decisão. A [folha de decisões](../../../docs/folha_de_decisoes.md) é o jeito de responder.
- `validacao.json`: todos os números.
- `auditoria.json`: a auditoria de cada arquivo contra o bruto, com código próprio e em todas as variáveis. São 3.646 arquivos e 5.127.580 minutos, todos iguais. Traz também a chuva que o Parsivel² mediu sem comunicação e que não está em arquivo nenhum.
- `defeitos.json`: os defeitos postos de propósito nos 10 meses bons, com os protocolos 1.6 e 1.8, que dão o mesmo. O instrumento certo sai em 94% de 2.471 eventos, e a causa, em 91%.
- `defeitos_protocolo_1.5.json`: o mesmo teste com o protocolo anterior, 84% e 80%.
- `defeitos_ineditos.json`: nove defeitos que não foram usados para ajustar o protocolo 1.6, com as duas versões. De 82% para 93%, e de 79% para 91%, em 1.116 eventos. Com o protocolo 1.8, os mesmos números da 1.6.
- `primeira_execucao.json`: a primeira execução com os dados novos, com o protocolo 1.4 (commit `50c1725`), antes das mudanças das versões 1.5 a 1.8.

Os 927 eventos e as razões são os mesmos dos protocolos 1.5 a 1.7. O que mudou desde a 1.5: entrou o dia 16/07/2024 do Parsivel², que tinha ficado de fora (469 eventos medidos pelos três, e não 467); o protocolo 1.7 acrescentou os zeros do RD-80 que não são seca, com duas recomendações; e o 1.8 compara os espectros de 0,5 mm para cima, porque o segundo Parsivel² quase não vê gotas menores. As parcelas de gotas pequenas passaram de 93%, 90%, 50% e 8% para 82%, 78%, 51% e 11%.

O catálogo dos 927 eventos (`eventos.csv`, `excluidos.csv`, `casos.jsonl`) não está aqui: como os brutos e os NetCDFs, ele é dado do grupo, e fica na pasta de saída de quem roda.

Para refazer, com os brutos do FTP do LFA em `dados_atto`:

```bash
atto-campina --de 2022-12-01 --ate 2026-12-22 --sem-figuras
atto-campina-validar --auditar --de 2022-12-01 --ate 2026-12-22
atto-campina-validar --de 2022-12-01 --ate 2026-12-22 --amostra 20
python -m geracao_netcdf.validacao.defeitos --de 2022-12-01 --ate 2026-12-22 --gravar defeitos.json
```
