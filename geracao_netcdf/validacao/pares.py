"""Compara dois instrumentos: por evento e por janela, com a mesma janela de tempo nos dois.

A diferença é sempre o primeiro menos o segundo, e a porcentagem é sobre o segundo, como na
convenção do manual (RD-80 menos pluviômetro, sobre o pluviômetro).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from geracao_netcdf.validacao.dados import MIN_DIA, Serie
from geracao_netcdf.validacao.eventos import Acumulado

PARES = (("rd80", "met_campina"), ("rd80", "parsivel2"), ("parsivel2", "met_campina"))


def _ic(valores: np.ndarray, nivel: float) -> list[float]:
    fora = (1 - nivel) / 2 * 100
    a, b = np.nanpercentile(valores, [fora, 100 - fora])
    return [float(a), float(b)]


def metricas(x, y, prot, grupo=None) -> dict | None:
    """`grupo`: o que é sorteado junto na reamostragem (o dia, para as janelas do mesmo dia)."""
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    n = len(x)
    if n < 2:
        return None if n == 0 else {"n": 1, "soma_x": float(x[0]), "soma_y": float(y[0])}
    d = x - y
    m = {"n": n, "soma_x": float(x.sum()), "soma_y": float(y.sum()),
         "razao": float(x.sum() / y.sum()) if y.sum() > 0 else np.nan,
         "vies": float(d.mean()), "mae": float(np.abs(d).mean()), "rmse": float(np.sqrt((d**2).mean())),
         "r": float(np.corrcoef(x, y)[0, 1]) if x.std() > 0 and y.std() > 0 else np.nan}
    m["vies_rel"] = m["razao"] - 1
    m["mae_rel"] = float(np.abs(d).sum() / y.sum()) if y.sum() > 0 else np.nan
    inc = prot["incerteza"]
    sorteio = np.random.default_rng(inc["semente"])
    g = np.arange(n) if grupo is None else np.unique(np.asarray(grupo), return_inverse=True)[1]
    k = g.max() + 1
    sx, sy, sd, sa, cont = (np.bincount(g, w, minlength=k) for w in (x, y, d, np.abs(d), np.ones(n)))
    pesos = sorteio.multinomial(k, np.full(k, 1 / k), size=inc["reamostragens"]).astype(float)
    with np.errstate(invalid="ignore", divide="ignore"):
        tx, ty, tn = pesos @ sx, pesos @ sy, pesos @ cont
        m["ic_razao"] = _ic(tx / ty, inc["intervalo"])
        m["ic_vies"] = _ic(pesos @ sd / tn, inc["intervalo"])
        m["ic_mae"] = _ic(pesos @ sa / tn, inc["intervalo"])
    return m


def por_evento(e: pd.DataFrame, a: str, b: str, prot, quais=None) -> dict | None:
    """Os totais dos eventos que os dois mediram por inteiro."""
    if not len(e) or f"ok_{a}" not in e or f"ok_{b}" not in e:
        return None
    s = e[e[f"ok_{a}"] & e[f"ok_{b}"] & (True if quais is None else quais)]
    x, y = s[f"mm_{a}"].to_numpy(), s[f"mm_{b}"].to_numpy()
    m = metricas(x, y, prot)
    if m and m["n"] > 1:
        with np.errstate(invalid="ignore", divide="ignore"):
            rel = np.abs(x - y) / y
        m["dentro_15"] = float((rel <= 0.15).mean())
        m["dentro_25"] = float((rel <= 0.25).mean())
        m["horas"] = float(s["duracao_min"].sum() / 60)
    return m


def por_bascula(e: pd.DataFrame, a: str, b: str, prot, quais, trechos: list[dict]) -> list[dict]:
    """O par com cada pluviômetro à parte. Quando ele é trocado, a referência muda, e não o instrumento comparado."""
    if len(trechos) < 2 or not len(e):
        return []
    mes = e["inicio"].dt.strftime("%Y-%m")
    return [{**t, "metricas": por_evento(e, a, b, prot, np.asarray(quais) & mes.between(t["de"], t["ate"]).to_numpy())} for t in trechos]


def por_serie(e: pd.DataFrame, a: str, b: str, prot, quais, seriais: list[dict]) -> list[dict]:
    """O par com cada Parsivel² à parte, se houve mais de um."""
    if len(seriais) < 2 or not len(e):
        return []
    dia = e["inicio"].dt.strftime("%Y-%m-%d")
    return [{"serial": x["serial"], "de": x["de"], "ate": x["ate"],
             "metricas": por_evento(e, a, b, prot, np.asarray(quais) & dia.isin(x["dias"]).to_numpy())} for x in seriais]


def janelas(series: dict[str, Serie], a: str, b: str, minutos: int, total_min_mm: float, prot,
            fora: np.ndarray | None = None, sem: np.ndarray | None = None) -> pd.DataFrame:
    """Janelas fixas de `minutos` com os dois completos e chuva em pelo menos um. `fora`: minutos a
    descontar dos dois (o recorte das marcações). `sem`: a janela que tiver um destes não entra."""
    x, y = series[a].v["mm"], series[b].v["mm"]
    n = len(x) // minutos * minutos
    tem = np.isfinite(x[:n]) & np.isfinite(y[:n])
    if fora is not None:
        tem &= ~fora[:n]
    forma = (-1, minutos)
    presentes = tem.reshape(forma).sum(axis=1)
    sx = np.where(tem, x[:n], 0).reshape(forma).sum(axis=1)
    sy = np.where(tem, y[:n], 0).reshape(forma).sum(axis=1)
    minimo = prot["evento"]["cobertura_min"] if fora is None else 0.5
    ok = (presentes >= minimo * minutos) & (np.maximum(sx, sy) >= total_min_mm)
    if sem is not None:
        ok &= ~sem[:n].reshape(forma).any(axis=1)
    i = np.nonzero(ok)[0]
    return pd.DataFrame({"i": i * minutos, "dia": i * minutos // MIN_DIA, "x": sx[i], "y": sy[i]})


def _fora_por_falta(series, a: str, b: str, minutos: int, total_min_mm: float, prot) -> int:
    """Janelas com chuva em um dos dois que não entraram porque faltava dado."""
    x, y = series[a].v["mm"], series[b].v["mm"]
    n = len(x) // minutos * minutos
    x, y = x[:n].reshape(-1, minutos), y[:n].reshape(-1, minutos)
    presentes = (np.isfinite(x) & np.isfinite(y)).sum(axis=1)
    chuva = np.maximum(np.nansum(x, axis=1), np.nansum(y, axis=1))
    return int(((presentes < prot["evento"]["cobertura_min"] * minutos) & (chuva >= total_min_mm)).sum())


def por_janela(series, a, b, minutos, prot) -> dict | None:
    minimo = prot["janelas"]["total_min_mm"][str(minutos)]
    j = janelas(series, a, b, minutos, minimo, prot)
    m = metricas(j["x"], j["y"], prot, j["dia"]) if len(j) else None
    if m:
        m["fora_por_falta_de_dado"] = _fora_por_falta(series, a, b, minutos, minimo, prot)
    return m


def disdrometros(series, prot) -> dict | None:
    """RD-80 x Parsivel² em janelas de 5 minutos, com os filtros do estudo da ARM, em mm/h."""
    d = prot["janelas"]["disdrometros"]
    if not {"rd80", "parsivel2"} <= set(series):
        return None
    minutos = d["minutos"]
    j = janelas(series, "rd80", "parsivel2", minutos, 0.0, prot)
    if not len(j):
        return None
    x, y = j["x"].to_numpy() * 60 / minutos, j["y"].to_numpy() * 60 / minutos
    gotas = [Acumulado(series[a].v["gotas"]).total(j["i"].to_numpy(), j["i"].to_numpy() + minutos)
             for a in ("rd80", "parsivel2")]
    ok = (x >= d["intensidade_min_mm_h"]) & (y >= d["intensidade_min_mm_h"]) & (np.minimum(*gotas) >= d["gotas_min"])
    if ok.sum() < 2:
        return None
    m = metricas(x[ok], y[ok], prot, j["dia"].to_numpy()[ok])
    m["unidade"] = "mm/h"
    return m


def concordam(p: float, q: float, prot) -> bool:
    c = prot["concordancia"]
    return abs(p - q) <= max(c["tolerancia_mm"], c["tolerancia_rel"] * (p + q) / 2)


def criterio_do_fabricante(e: pd.DataFrame, series, prot) -> pd.DataFrame:
    """Os eventos que servem para o teste de campo do fabricante, e a diferença de cada um."""
    f = prot["fabricante"]
    if not len(e) or not {"rd80", "met_campina"} <= set(series):
        return pd.DataFrame()
    ac = {a: Acumulado(series[a].v["mm"]) for a in ("rd80", "met_campina")}
    linhas = []
    s = e[e["ok_rd80"] & e["ok_met_campina"] & (e["duracao_min"] >= f["duracao_min_h"] * 60)
          & (e["mm_met_campina"] >= f["total_min_mm"]) & (e["vento"] <= f["vento_max_m_s"])]
    for _, x in s.iterrows():
        i = np.arange(x["p"], x["u"] + 1 - 9, 10)
        taxa = ac["rd80"].total(i, i + 10) * 6               # mm/h
        na_faixa = float(((taxa >= f["intensidade_mm_h"][0]) & (taxa <= f["intensidade_mm_h"][1])).mean())
        if na_faixa < f["fracao_das_janelas_de_10_min"]:
            continue
        dif = (x["mm_rd80"] - x["mm_met_campina"]) / x["mm_met_campina"]
        linhas.append({"id": x["id"], "inicio": x["inicio"], "horas": x["duracao_min"] / 60, "mm_rd80": x["mm_rd80"],
                       "mm_met_campina": x["mm_met_campina"], "vento": x["vento"], "diferenca": dif,
                       "passa": bool(abs(dif) <= f["tolerancia_rel"])})
    return pd.DataFrame(linhas)
