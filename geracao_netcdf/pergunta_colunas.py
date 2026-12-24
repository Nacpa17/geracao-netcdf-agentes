"""A outra pergunta curta ao modelo: os nomes das colunas de um arquivo que não os traz.

O nome e a unidade de cada coluna saem do arquivo. Quando ele não tem linha de nomes, só a descrição de quem conhece o
aparelho os diz, em prosa: "carbono negro em 370, 470 e 520 nm (ng/m3), vazão (L/min) e, para cada comprimento de onda,
fração e atenuação". Pôr isso em lista é o que um modelo pequeno faz bem, e é o que se pede a ele.

Ele não escreve ficha nem escolhe conta. O programa confere a lista: um nome para cada coluna do arquivo; só palavras,
números e unidades que estão na descrição; os números na ordem em que ela os cita; e a data e a hora no lugar em que os
valores mostram que elas estão. O que não passa volta com o motivo, e o que não passa de novo fica sem resposta.
"""
from __future__ import annotations

import re

from geracao_netcdf import descricao as DE, pergunta as PE, reconhecer as R
from geracao_netcdf.llm import ClienteLLM, extrair_json

PERGUNTA = """\
Um arquivo de medidas tem %(n)d colunas e não traz os nomes delas. Quem conhece o aparelho escreveu:

\"\"\"
%(descricao)s
\"\"\"

Escreva os nomes das %(n)d colunas, na ordem em que a descrição as cita, copiando as palavras dela.

- "X em 10, 20 e 30 nm" são três colunas: "X 10 nm", "X 20 nm", "X 30 nm".
- "para cada um deles, a e b" são duas colunas para cada um: "a 10 nm", "b 10 nm", "a 20 nm", "b 20 nm", "a 30 nm", "b 30 nm".
- A unidade vai entre parênteses, e só se a descrição a diz: "X 10 nm (mg/m3)".

A lista tem de ter %(n)d nomes. A primeira linha do arquivo, para conferir:
%(linha)s

Responda só com o JSON, ou com {"nomes": null} se a descrição não diz quais são as colunas:
```json
{"nomes": ["data", "hora", "X 10 nm (mg/m3)", "..."]}
```"""


def montar(descricao: str, linha: list[str]) -> str:
    return PERGUNTA % {"n": len(linha), "descricao": descricao.strip().replace('"""', '"'),
                       "linha": " | ".join(f"{k + 1}: {str(x).strip()}" for k, x in enumerate(linha))}


def conferir(nomes, descricao: str, n: int, do_tempo: list[int]) -> list[str]:
    """O que está errado na lista, uma frase por problema. Vazia: serve."""
    if not isinstance(nomes, list) or not all(isinstance(x, str) and x.strip() for x in nomes):
        return ['"nomes" tem de ser uma lista de textos']
    p = []
    if len(nomes) != n:
        p.append(f"a lista tem {len(nomes)} nomes, e o arquivo tem {n} colunas: {'faltam' if len(nomes) < n else 'sobram'} {abs(n - len(nomes))}")
    da_descricao = [x for x, *_ in PE._palavras(DE._simples(descricao))]
    estranhas = {}
    for nome in nomes:
        fora = [x for x, *_ in PE._palavras(DE._simples(nome)) if not any(PE._mesma(x, y) for y in da_descricao)]
        if fora:
            estranhas[nome] = fora
    if estranhas:
        p.append("estes nomes usam palavras que a descrição não tem: " + "; ".join(f"{k!r} ({', '.join(v)})" for k, v in list(estranhas.items())[:4]))
    repetidos = sorted({x for x in nomes if nomes.count(x) > 1})
    if repetidos:
        p.append(f"nomes repetidos: {', '.join(map(repr, repetidos[:4]))}")
    # os canais na ordem da descrição: 370, 470, 520...
    ordem = {x: k for k, x in reversed(list(enumerate(x for x in da_descricao if x.isdigit())))}
    series: dict[str, list[int]] = {}
    for nome in nomes:
        s = DE._simples(re.sub(r"\([^()]*\)", " ", nome))
        numero = re.search(r"\d+", s)
        if numero and numero[0] in ordem:
            series.setdefault(re.sub(r"\d+", "#", s).strip(), []).append(ordem[numero[0]])
    if trocadas := [k for k, v in series.items() if v != sorted(v)]:
        p.append(f"os números de {trocadas[0].replace('#', '...')!r} não estão na ordem da descrição")
    if len(nomes) == n and (fora := R.tempo_fora_do_lugar(nomes, do_tempo)):
        p.append(fora)
    return p


def perguntar(cliente: ClienteLLM, descricao: str, linha: list[str], do_tempo: list[int], max_tentativas: int = 3) -> tuple[list[str] | None, list[str], list[str]]:
    """(os nomes, se algum passou; os problemas da última resposta; as respostas)."""
    mensagens, respostas, problemas = [{"role": "user", "content": montar(descricao, linha)}], [], []
    for _ in range(max_tentativas):
        resposta = cliente.conversar(mensagens)
        respostas.append(resposta)
        obj = extrair_json(resposta)
        if isinstance(obj, dict) and "nomes" in obj and obj["nomes"] is None:
            return None, ["a descrição não diz quais são as colunas"], respostas
        problemas = conferir(obj.get("nomes"), descricao, len(linha), do_tempo) if isinstance(obj, dict) else ["não achei o JSON na resposta"]
        if not problemas:
            return [str(x).strip() for x in obj["nomes"]], [], respostas
        mensagens += [{"role": "assistant", "content": resposta},
                      {"role": "user", "content": "\n".join(["A lista não passou na conferência:", *[f"- {x}" for x in problemas], "Responda de novo, só com o JSON completo."])}]
    return None, problemas, respostas
