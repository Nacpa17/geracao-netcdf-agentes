"""O resumo da validação, em português corrido.

As frases saem de regras, com os números do resultado. Se houver um modelo de linguagem, ele recebe
esses mesmos fatos e reescreve; o texto dele só é aceito se cada número que ele escreveu estiver nos
fatos. Se não passar, vale o das regras, e fica anotado o motivo.
"""
from __future__ import annotations

import re

import numpy as np

from geracao_netcdf.validacao.investigacao import CAUSAS

ARTIGO = {"rd80": "o RD-80", "parsivel2": "o Parsivel²", "met_campina": "o pluviômetro da estação"}


def n(x, casas: int = 1) -> str:
    return "?" if x is None or not np.isfinite(x) else f"{x:.{casas}f}".replace(".", ",")


def pct(x, casas: int = 0) -> str:
    return "?" if x is None or not np.isfinite(x) else f"{100 * x:.{casas}f}%".replace(".", ",")


def _dif(razao: float) -> str:
    d = razao - 1
    return "o mesmo que" if abs(d) < 0.005 else f"{pct(abs(d))} a {'mais' if d > 0 else 'menos'} que"


def _lista(itens: list[str]) -> str:
    return itens[0] if len(itens) == 1 else ", ".join(itens[:-1]) + " e " + itens[-1]


def fatos(r: dict) -> list[str]:
    """As frases do resumo, da mais importante para a menos."""
    f = []
    cat, par, inv = r["catalogo"], r["pares"], r["investigacao"]
    f.append(f"Foram {cat['eventos']} eventos de chuva de 1 mm ou mais, {cat['tres_completos']} deles medidos por inteiro pelos três instrumentos."
             if len(r["inventario"]["instrumentos"]) == 3 else f"Foram {cat['eventos']} eventos de chuva de 1 mm ou mais.")
    m = (par.get("rd80 x parsivel2") or {}).get("todos")
    if m and m["n"] > 1:
        f.append(f"Nos {m['n']} eventos que os dois disdrômetros mediram, o RD-80 somou {_dif(m['razao'])} o Parsivel² "
                 f"(intervalo de 95% da razão: {n(m['ic_razao'][0], 2)} a {n(m['ic_razao'][1], 2)}).")
    m = (par.get("rd80 x met_campina") or {}).get("referencia_confirmada")
    if m and m["n"] > 1:
        f.append(f"Contra o pluviômetro da estação, nos {m['n']} eventos em que o Parsivel² confirma o pluviômetro, o RD-80 somou {_dif(m['razao'])} ele "
                 f"(razão de {n(m['ic_razao'][0], 2)} a {n(m['ic_razao'][1], 2)}).")
    fab = r["fabricante"]
    if fab.get("total_confirmado"):
        f.append(f"No teste de campo do fabricante, {fab['passam_confirmado']} de {fab['total_confirmado']} eventos ficaram dentro de 15%.")
    for a, causas in sorted(inv["suspeitos"].items(), key=lambda x: -sum(x[1].values())):
        total = sum(causas.values())
        if total >= 3:
            causa, vezes = max(causas.items(), key=lambda x: x[1])
            f.append(f"{ARTIGO[a][0].upper() + ARTIGO[a][1:]} foi o suspeito em {total} eventos"
                     + (f", {vezes} deles por: {CAUSAS[causa]}." if causa != "sem_explicacao" else ", a maioria sem explicação nos dados."))
    tm = (r.get("espectros") or {}).get("tempo_morto") or {}
    if tm.get("aparece"):
        x, y = tm["faixas"][0], [z for z in tm["faixas"] if z["de"] >= 10][0]
        f.append(f"O RD-80 perde gotas pequenas na chuva forte: das gotas até 1 mm que o Parsivel² conta, ele conta {pct(x['pequenas'])} "
                 f"abaixo de {n(x['ate'])} mm/h e {pct(y['pequenas'])} acima de {n(y['de'], 0)} mm/h.")
    ruins = {a: c.get("não usar", 0) for a, c in r["parecer"]["contagem"].items()}
    if any(ruins.values()):
        f.append("Meses em que o dado não deve ser usado: " + _lista([f"{ARTIGO[a][2:]}, {k}" for a, k in ruins.items() if k]) + ".")
    b = r["inventario"]["instrumentos"].get("met_campina", {}).get("bascula", [])
    for x, y in zip(b[:-1], b[1:]):
        f.append(f"A chuva por basculada do pluviômetro passou de {n(x['mm'], 3)} para {n(y['mm'], 3)} mm em {y['de'][5:]}/{y['de'][:4]}.")
    pend = [x for x in r["recomendacoes"] if not x.get("decisao")]
    if pend:
        f.append(f"Há {len(pend)} recomendaç{'ão' if len(pend) == 1 else 'ões'} esperando a decisão de uma pessoa.")
    return f


_NUM = re.compile(r"\d+(?:[.,]\d+)*")


def _numeros(texto: str) -> set[str]:
    """Os números de um texto, na mesma escrita (vírgula decimal, sem zeros à toa)."""
    fora = set()
    for x in _NUM.findall(texto.replace("²", "").replace("RD-80", "")):
        v = x.replace(",", ".")
        fora.add(f"{float(v):g}" if v.count(".") <= 1 else v)
    return fora


def conferir(texto: str, base: list[str]) -> str | None:
    """None se o texto do modelo pode ser usado; senão, o motivo."""
    if not 40 <= len(texto) <= 1500:
        return f"tamanho fora do pedido ({len(texto)} caracteres)"
    inventados = sorted(_numeros(texto) - _numeros(" ".join(base)))
    if inventados:
        return "números que não estão no resultado: " + ", ".join(inventados[:6])
    return None


PEDIDO = """Você escreve o resumo de um relatório de validação de instrumentos de chuva para um professor.
Reescreva os fatos abaixo em português corrido, em um parágrafo de até 120 palavras, na mesma ordem de importância.
Use só os números que estão nos fatos, escritos do mesmo jeito. Não acrescente causas, conselhos nem adjetivos.

Fatos:
%s

Responda só com o parágrafo."""


def resumo(r: dict, prot, llm=None, log=print) -> dict:
    base = fatos(r)
    fora = {"texto": " ".join(base), "autor": "regras"}
    if llm is None:
        return fora
    try:
        texto = llm.conversar([{"role": "user", "content": PEDIDO % "\n".join(f"- {x}" for x in base)}]).strip()
        motivo = conferir(texto, base)
    except Exception as e:                                     # modelo fora do ar não para a validação
        texto, motivo = "", f"o modelo não respondeu ({type(e).__name__})"
    if motivo:
        log(f"[validador] resumo do modelo recusado: {motivo}")
        return fora | {"modelo_recusado": motivo}
    return {"texto": texto, "autor": getattr(llm, "nome", "modelo")}
