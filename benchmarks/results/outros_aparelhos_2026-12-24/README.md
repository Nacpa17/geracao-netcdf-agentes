# O segundo agente no Picarro, no MAAP, no campo elétrico e no GNSS (24/12/2026, versão 1.17.0)

Todos os dias destes aparelhos que estavam na cópia do servidor foram gerados e auditados: 1.124 arquivos, 192.274 passos com dado. Todos conferem com o bruto, em todas as variáveis. `auditoria.json` traz a conta por aparelho.

O que apareceu até chegar aí, e o que cada aparelho mostrou, está em [`docs/outros_aparelhos.md`](../../../docs/outros_aparelhos.md).

**Erros postos de propósito.** `tests/test_auditor_outros.py` põe 25 tipos de erro no arquivo e 4 no programa que gera. Os mesmos 25 foram postos em arquivos de verdade, em dois dias de cada aparelho; onde eles mudavam alguma coisa (46 casos), o auditor achou todos.

**Para refazer**, com os brutos em `dados_atto`:

```bash
atto-campina --aparelhos maap --de 2026-10-08 --ate 2026-12-17
atto-campina-validar --auditar --aparelhos maap --de 2026-10-08 --ate 2026-12-17
```

Os dados são do grupo do ATTO-Campina e não estão neste repositório.
