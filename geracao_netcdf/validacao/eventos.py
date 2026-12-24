"""O catálogo de eventos de chuva.

As fronteiras saem de uma regra fixa (protocolo) aplicada à união dos instrumentos: o evento que
só um deles viu também entra. O catálogo é feito antes de qualquer comparação.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from geracao_netcdf.validacao.dados import APARELHOS, Serie, tempo


def molhado(series: dict[str, Serie], prot) -> dict[str, np.ndarray]:
    """Minutos com chuva em cada instrumento. No pluviômetro, qualquer basculada."""
    limite = prot["evento"]["intensidade_min_mm_h"]
    fora = {}
    for a, s in series.items():
        x = np.nan_to_num(s.v["mm" if a == "met_campina" else "r"])
        fora[a] = x > 0 if a == "met_campina" else x >= limite
    return fora


def separar(qualquer: np.ndarray, seco_min: int) -> np.ndarray:
    """(primeiro, último) minuto molhado de cada evento, separados por `seco_min` minutos secos."""
    i = np.nonzero(qualquer)[0]
    if not i.size:
        return np.zeros((0, 2), dtype=np.int64)
    corte = np.nonzero(np.diff(i) > seco_min)[0]
    return np.c_[i[np.r_[0, corte + 1]], i[np.r_[corte, i.size - 1]]]


class Acumulado:
    """Soma e cobertura de qualquer intervalo, sem percorrer a série de novo."""

    def __init__(self, x: np.ndarray):
        tem = np.isfinite(x)
        self.soma = np.r_[0.0, np.cumsum(np.where(tem, x, 0.0), dtype=float)]
        self.n = np.r_[0, np.cumsum(tem)]

    def total(self, a, b):
        return self.soma[b] - self.soma[a]

    def cobertura(self, a, b):
        return (self.n[b] - self.n[a]) / np.maximum(np.asarray(b) - np.asarray(a), 1)


def _maior_media(ac: Acumulado, a: int, b: int, janela: int) -> float:
    """Maior intensidade média (mm/h) de `janela` minutos dentro de [a, b)."""
    if b - a <= janela:
        return ac.total(a, b) * 60 / janela
    i = np.arange(a, b - janela + 1)
    return float((ac.soma[i + janela] - ac.soma[i]).max()) * 60 / janela


def ja_visto(inicio: pd.Timestamp, prot) -> bool:
    return any(pd.Timestamp(a) <= inicio < pd.Timestamp(b) + pd.Timedelta(1, unit="D")
               for a, b in prot["ja_vistos"]["periodos"])


def catalogar(series: dict[str, Serie], prot) -> pd.DataFrame:
    """Uma linha por evento de pelo menos `total_min_mm` em algum instrumento."""
    regra = prot["evento"]
    aps = [a for a in APARELHOS if a in series]
    ini = series[aps[0]].inicio
    total = len(series[aps[0]])
    m = molhado(series, prot)
    pares = separar(np.any([m[a] for a in aps], axis=0), regra["seco_min"])
    ac = {a: Acumulado(series[a].v["mm"]) for a in aps}
    vento = Acumulado(series["met_campina"].v["vento"]) if "met_campina" in series else None
    limites, nomes = prot["classes_de_intensidade_mm_h"]["limites"], prot["classes_de_intensidade_mm_h"]["nomes"]
    linhas = []
    for p, u in pares:
        a, b = max(0, p - regra["folga_min"]), min(total, u + 1 + regra["folga_min"])
        mm = {x: float(ac[x].total(a, b)) for x in aps}
        cob = {x: float(ac[x].cobertura(a, b)) for x in aps}
        inteiros = [x for x in aps if cob[x] >= regra["cobertura_min"]]
        if max([mm[x] for x in inteiros or aps]) < regra["total_min_mm"]:
            continue
        pico = float(np.median([_maior_media(ac[x], a, b, 10) for x in inteiros or aps]))
        linha = {"a": int(a), "b": int(b), "p": int(p), "u": int(u), "inicio": tempo(ini, p), "fim": tempo(ini, u + 1),
                 "duracao_min": int(u + 1 - p), "pico_10min": pico,
                 "classe": nomes[int(np.searchsorted(limites, pico, side="right"))],
                 "ja_visto": ja_visto(tempo(ini, p), prot)}
        for x in aps:
            linha[f"mm_{x}"] = mm[x] if cob[x] > 0 else np.nan
            linha[f"cob_{x}"] = cob[x]
            linha[f"ok_{x}"] = x in inteiros
        if vento is not None:
            n = vento.n[b] - vento.n[a]
            linha["vento"] = float(vento.total(a, b) / n) if n >= 0.5 * (b - a) else np.nan
        linhas.append(linha)
    e = pd.DataFrame(linhas)
    if len(e):
        e.insert(0, "id", [f"E{i + 1:04d}" for i in range(len(e))])
    return e


def excluidos(e: pd.DataFrame, pares, prot) -> pd.DataFrame:
    """Os eventos fora de cada comparação, com o motivo."""
    linhas = []
    for a, b in pares:
        if f"ok_{a}" not in e or f"ok_{b}" not in e:
            continue
        for _, x in e[~(e[f"ok_{a}"] & e[f"ok_{b}"])].iterrows():
            faltas = [f"{prot.nome(k)} com dado em {x[f'cob_{k}']:.0%} dos minutos" if x[f"cob_{k}"] > 0
                      else f"{prot.nome(k)} sem dado" for k in (a, b) if not x[f"ok_{k}"]]
            linhas.append({"id": x["id"], "inicio": x["inicio"], "par": f"{a} x {b}", "motivo": "; ".join(faltas)})
    return pd.DataFrame(linhas, columns=["id", "inicio", "par", "motivo"])
