"""O resumo da validação, em português corrido.

As frases saem de regras, com os números do resultado. Se houver um modelo de linguagem, ele recebe
esses mesmos fatos e reescreve; o texto dele só é aceito se cada número que ele escreveu estiver nos
fatos. Se não passar, vale o das regras, e fica anotado o motivo.
"""
from __future__ import annotations

import re

import numpy as np

from geracao_netcdf.validacao.investigacao import CAUSAS

PORQUE = {"entupido": "por estar entupido", "escala": "por medir sempre a mesma fração dos outros", "laser_fraco": "com o sinal do laser baixo",
          "relogio": "com o relógio fora do lugar", "falsa_chuva": "com chuva que só ele marcou", "basculadas_sem_chuva": "com basculadas sem chuva",
          "perdeu_chuva": "por perder a chuva só naquele evento", "incoerencia_interna": "com uma chuva que não bate com o próprio espectro",
          "tempo_morto": "por perder gotas pequenas na chuva forte"}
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
    tres = len(r["inventario"]["instrumentos"]) == 3
    f.append(f"Foram {cat['eventos']} eventos de chuva de 1 mm ou mais" + (f", {cat['tres_completos']} deles medidos por inteiro pelos três instrumentos." if tres else "."))
    p, m = ((par.get(k) or {}).get("referencia_confirmada") for k in ("rd80 x parsivel2", "rd80 x met_campina"))
    if p and m and p["n"] > 1 and p["razao"] and m["razao"]:
        f.append(f"Nos {p['n']} em que o Parsivel² e o pluviômetro concordam, o RD-80 somou {_dif(p['razao'])} o Parsivel² (95%: razão de {n(p['ic_razao'][0], 2)} a "
                 f"{n(p['ic_razao'][1], 2)}) e {_dif(m['razao'])} o pluviômetro (de {n(m['ic_razao'][0], 2)} a {n(m['ic_razao'][1], 2)}).")
    else:
        m = (par.get("rd80 x parsivel2") or {}).get("todos") or (par.get("rd80 x met_campina") or {}).get("todos")
        if m and m["n"] > 1 and m["razao"]:
            outro = "o Parsivel²" if (par.get("rd80 x parsivel2") or {}).get("todos") else "o pluviômetro da estação"
            f.append(f"Nos {m['n']} eventos que os dois mediram, o RD-80 somou {_dif(m['razao'])} {outro} (95%: razão de {n(m['ic_razao'][0], 2)} a {n(m['ic_razao'][1], 2)}).")
    g = r.get("energia")
    if g and g["mm"] >= 1:
        pior = max(g["por_mes"].items(), key=lambda x: x[1]["mm"])
        f.append(f"O RD-80 marcou {n(g['mm'])} mm que não caíram, em {g['minutos']} minutos com um padrão eletrônico que acompanha falhas de energia"
                 + (f"; {n(pior[1]['mm'])} mm foram em {pior[0][5:]}/{pior[0][:4]}." if len(g["por_mes"]) > 1 else "."))
    mu = (r.get("mudo") or {}).get("trechos") or []
    if mu:
        quais = _lista([f"de {x['de'][8:10]}/{x['de'][5:7]} a {x['ate'][8:10]}/{x['ate'][5:7]}/{x['ate'][:4]}" for x in mu])
        f.append(f"O RD-80 também gravou {n(sum(x['horas'] for x in mu), 0)} h de zeros com o sensor, ao que tudo indica, parado, {quais}: é falta de dado, e não seca.")
    for a, causas in sorted(inv["suspeitos"].items(), key=lambda x: -sum(x[1].values())):
        total = sum(causas.values())
        causa, vezes = max(causas.items(), key=lambda x: x[1])
        if total >= 3 and causa != "surto":
            quem = ARTIGO[a][0].upper() + ARTIGO[a][1:]
            trechos = [x for x in r["recomendacoes"] if x["aparelho"] == a and x["causa"] == causa]
            quando = f", entre {trechos[0]['de'][8:10]}/{trechos[0]['de'][5:7]}/{trechos[0]['de'][:4]} e {trechos[-1]['ate'][8:10]}/{trechos[-1]['ate'][5:7]}/{trechos[-1]['ate'][:4]}" if trechos else ""
            f.append(f"{quem} foi o suspeito em {total} eventos" + (f", em {vezes} deles {PORQUE.get(causa, 'por: ' + CAUSAS[causa])}{quando}." if causa != "sem_explicacao" else ", a maioria sem explicação nos dados."))
    tm = (r.get("espectros") or {}).get("tempo_morto") or {}
    if tm.get("aparece"):
        x, y = tm["faixas"][0], [z for z in tm["faixas"] if z["de"] >= 10][0]
        f.append(f"O RD-80 perde gotas pequenas na chuva forte: das gotas de 0,5 a 1 mm que o Parsivel² conta, ele conta {pct(x['pequenas'])} "
                 f"abaixo de {n(x['ate'])} mm/h e {pct(y['pequenas'])} acima de {n(y['de'], 0)} mm/h.")
    medidas = [x for x in (r.get("espectros") or {}).get("por_serie") or [] if x["menores"]]
    for x in medidas:
        if x["menores"]["nao_ve"]:
            bons = [y for y in medidas if not y["menores"]["nao_ve"]]
            f.append(f"O Parsivel² de série {x['serial']}, com dado desde {x['de'][8:10]}/{x['de'][5:7]}/{x['de'][:4]}, quase não vê as gotas menores que 0,5 mm: "
                     f"conta {pct(x['menores']['razao'])} das que o RD-80 indica" + (f", e o de série {bons[-1]['serial']} contava {pct(bons[-1]['menores']['razao'])}" if bons else "") + ".")
    fab = r["fabricante"]
    if fab.get("total_confirmado"):
        f.append(f"No teste de campo do fabricante, {fab['passam_confirmado']} de {fab['total_confirmado']} eventos ficaram dentro de 15%.")
    ruins = {a: c.get("não usar", 0) for a, c in r["parecer"]["contagem"].items()}
    if any(ruins.values()):
        f.append("Meses em que o dado não deve ser usado como está: " + _lista([f"{k} do {ARTIGO[a][2:]}" for a, k in ruins.items() if k]) + ".")
    b = r["inventario"]["instrumentos"].get("met_campina", {}).get("bascula", [])
    k = [x["metricas"] or {} for x in (r["pares"].get("rd80 x met_campina") or {}).get("confirmada_por_bascula") or []]
    for i, (x, y) in enumerate(zip(b[:-1], b[1:])):
        p, q = (k[i].get("ic_razao"), k[i + 1].get("ic_razao")) if len(k) == len(b) else (None, None)
        mudou = p and q and (p[1] < q[0] or q[1] < p[0])                      # os intervalos de 95% nem se tocam
        f.append(f"A chuva por basculada do pluviômetro passou de {n(x['mm'], 3)} para {n(y['mm'], 3)} mm em {y['de'][5:]}/{y['de'][:4]}"
                 + (f", e a razão do RD-80 com ele, de {n(k[i]['razao'], 2)} para {n(k[i + 1]['razao'], 2)}: a referência também mudou." if mudou else "."))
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
