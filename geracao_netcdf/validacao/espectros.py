"""Compara os espectros de gotas dos dois disdrômetros nos diâmetros que ambos medem.

Os dois têm classes e áreas diferentes, e por isso não se comparam contagens. As do RD-80 são
repartidas entre as classes do Parsivel² em proporção à largura, o que conserva o número de gotas,
e cada uma é dividida pela área do seu instrumento, pelo tempo e pela largura da classe. A
velocidade usada em N(D) é a mesma para os dois: a diferença que sobra é das contagens.
"""
from __future__ import annotations

import numpy as np

from geracao_netcdf.validacao.dados import BORDAS_D, LARGURA_D, MEIO_D, area_efetiva_m2, velocidade_de_queda


def bordas_rd80(prot) -> np.ndarray:
    """Limites das 20 classes: o meio entre o fim de uma e o começo da seguinte."""
    c = np.array(prot["instrumentos"]["rd80"]["classes"])
    baixo, cima = c[:, 0] - c[:, 2] / 2, c[:, 0] + c[:, 2] / 2
    return np.r_[baixo[0], (cima[:-1] + baixo[1:]) / 2, cima[-1]]


def repartir(prot) -> np.ndarray:
    """Matriz (20 classes do RD-80 x 32 do Parsivel²) com a fração de cada classe que cai na outra."""
    b = bordas_rd80(prot)
    sobre = np.minimum(b[1:, None], BORDAS_D[None, 1:]) - np.maximum(b[:-1, None], BORDAS_D[None, :-1])
    return np.clip(sobre, 0, None) / np.diff(b)[:, None]


def faixa_comum(prot) -> np.ndarray:
    """Classes do Parsivel² inteiras dentro da faixa do protocolo."""
    lo, hi = prot["espectro"]["faixa_mm"]
    return np.nonzero((BORDAS_D[:-1] >= lo - 1e-9) & (BORDAS_D[1:] <= hi + 1e-9))[0]


def _momento(nd: np.ndarray, k: float, quais) -> float:
    return float((nd[quais] * MEIO_D[quais]**k * LARGURA_D[quais]).sum())


def comparar(series, prot) -> dict | None:
    """N(D) médio de cada disdrômetro por faixa de intensidade, com o intervalo de confiança da razão
    por reamostragem dos dias. A intensidade é a média dos dois, para não favorecer nenhum."""
    if not {"rd80", "parsivel2"} <= set(series):
        return None
    rd, pa = series["rd80"], series["parsivel2"]
    r = (rd.v["r"] + pa.v["r"]) / 2
    com = np.isfinite(r) & (rd.v["r"] > 0) & (pa.v["r"] > 0)
    limites = [*prot["espectro"]["intensidades_mm_h"], np.inf]
    quais = faixa_comum(prot)
    m = repartir(prot)
    v = velocidade_de_queda(MEIO_D)
    area_rd = prot["instrumentos"]["rd80"]["area_m2"]
    inc = prot["incerteza"]
    saida = {"diametro_mm": MEIO_D[quais].round(4).tolist(), "faixas": []}
    for lo, hi in zip(limites[:-1], limites[1:]):
        t = np.nonzero(com & (r >= lo) & (r < hi))[0]
        if len(t) < 30:
            continue
        dia = t // 1440
        usados, g = np.unique(dia, return_inverse=True)
        soma = {}
        for nome, s in (("rd80", rd), ("parsivel2", pa)):
            i = np.searchsorted(s.onde, t)
            ok = (i < len(s.onde)) & (s.onde[np.minimum(i, len(s.onde) - 1)] == t)
            por_dia = np.zeros((len(usados), s.n.shape[1]))
            np.add.at(por_dia, g[ok], s.n[i[ok]].astype(float))
            soma[nome] = por_dia
        nr = (soma["rd80"] @ m) / (area_rd * 60 * v * LARGURA_D)
        np_ = soma["parsivel2"] / (area_efetiva_m2(MEIO_D) * 60 * v * LARGURA_D)
        minutos = np.bincount(g, minlength=len(usados)).astype(float)
        nd_r, nd_p = nr.sum(axis=0) / minutos.sum(), np_.sum(axis=0) / minutos.sum()
        pesos = np.random.default_rng(inc["semente"]).multinomial(
            len(usados), np.full(len(usados), 1 / len(usados)), size=inc["reamostragens"]).astype(float)
        fora = (1 - inc["intervalo"]) / 2 * 100
        ic = np.full((2, 32), np.nan)
        with np.errstate(invalid="ignore", divide="ignore"):
            razao = nd_r / nd_p
            if len(usados) >= 5:
                sorteadas = ((pesos @ nr) / (pesos @ np_))[:, quais]
                sorteadas[~np.isfinite(sorteadas)] = np.nan
                tem = np.isfinite(sorteadas).mean(axis=0) > 0.9
                ic[:, quais[tem]] = np.nanpercentile(sorteadas[:, tem], [fora, 100 - fora], axis=0)
        saida["faixas"].append({
            "de": lo, "ate": None if np.isinf(hi) else hi, "minutos": int(len(t)), "dias": int(len(usados)),
            "gotas_rd80": int(soma["rd80"].sum()), "gotas_parsivel2": int(soma["parsivel2"].sum()),
            "n_rd80": nd_r[quais].tolist(), "n_parsivel2": nd_p[quais].tolist(), "razao": razao[quais].tolist(),
            "ic_razao": ic[:, quais].tolist(),
            # o que cada diferença pesa nas grandezas integradas, na faixa comum
            "momentos": {nome: _momento(nd_r, k, quais) / max(_momento(nd_p, k, quais), 1e-30)
                         for nome, k in (("gotas", 0), ("agua", 3), ("refletividade", 6))}})
    return saida


def _razao(f: dict, d: np.ndarray, quais: np.ndarray) -> float:
    w = np.interp(d, MEIO_D, LARGURA_D)[quais]
    a, b = np.array(f["n_rd80"])[quais], np.array(f["n_parsivel2"])[quais]
    return float((a * w).sum() / max((b * w).sum(), 1e-30))


def tempo_morto(r: dict | None, prot) -> dict | None:
    """Depois de cada gota o cone do RD-80 balança, e as pequenas que chegam nesse instante não são
    contadas. Aparece como uma falta de gotas pequenas que cresce com a intensidade da chuva,
    enquanto as grandes continuam na mesma proporção."""
    t = prot["espectro"]["tempo_morto"]
    if not r or not r["faixas"]:
        return None
    d = np.array(r["diametro_mm"])
    peq, gra = d < t["pequenas_ate_mm"], (d > t["grandes_mm"][0]) & (d < t["grandes_mm"][1])
    linhas = [{"de": f["de"], "ate": f["ate"], "minutos": f["minutos"], "pequenas": _razao(f, d, peq), "grandes": _razao(f, d, gra)} for f in r["faixas"]]
    fraca = [x for x in linhas if x["de"] < t["forte_acima_de_mm_h"]]
    forte = [x for x in linhas if x["de"] >= t["forte_acima_de_mm_h"]]
    if not fraca or not forte:
        return {"faixas": linhas, "aparece": None}

    def media(v, k):
        return float(np.average([x[k] for x in v], weights=[x["minutos"] for x in v]))
    queda, variam = 1 - media(forte, "pequenas") / media(fraca, "pequenas"), abs(media(forte, "grandes") / media(fraca, "grandes") - 1)
    return {"faixas": linhas, "queda_das_pequenas": queda, "variacao_das_grandes": variam,
            "aparece": bool(queda >= t["queda_min"] and variam <= t["grandes_variam_ate"])}


def escala_do_diametro(series, prot, a: int, b: int) -> dict | None:
    """Por quanto multiplicar os diâmetros do RD-80 para o espectro dele cair sobre o do Parsivel²,
    entre 1,5 e 4 mm, nos minutos [a, b) com chuva nos dois.

    O espectro cai depressa com o tamanho: 5% no diâmetro mudam a contagem de cada classe em 20% a
    30%. É o que uma diferença de calibração dos sensores faz, e a precisão que o fabricante dá para o
    diâmetro do RD-80 é justamente de 5%."""
    rd, pa = series["rd80"], series["parsivel2"]
    com = np.isfinite(rd.v["r"][a:b]) & np.isfinite(pa.v["r"][a:b])
    chove = com & (rd.v["r"][a:b] >= 0.5) & (pa.v["r"][a:b] >= 0.5)
    t = a + np.nonzero(chove)[0]
    if len(t) < 200:
        return None
    soma = {}
    for nome, s in (("rd80", rd), ("parsivel2", pa)):
        i = np.searchsorted(s.onde, t)
        ok = (i < len(s.onde)) & (s.onde[np.minimum(i, len(s.onde) - 1)] == t)
        soma[nome] = s.n[i[ok]].astype(float).sum(axis=0)
    bordas = bordas_rd80(prot)
    alvo = np.nonzero((BORDAS_D[:-1] >= 1.5) & (BORDAS_D[1:] <= 4.0))[0]
    fluxo_p = soma["parsivel2"] / area_efetiva_m2(MEIO_D)
    # o número de gotas maiores que D varia sem degraus com D: interpola nele, e não nas classes
    acumulado = np.r_[0.0, np.cumsum(soma["rd80"])] / prot["instrumentos"]["rd80"]["area_m2"]
    escalas = np.arange(0.85, 1.1501, 0.0025)
    erro = []
    for e in escalas:
        f = np.diff(np.interp(BORDAS_D, bordas * e, acumulado))
        erro.append(float(np.sum(fluxo_p[alvo] * np.log(np.maximum(f[alvo], 1e-9) / np.maximum(fluxo_p[alvo], 1e-9))**2)
                          / max(fluxo_p[alvo].sum(), 1e-9)))
    k = int(np.argmin(erro))
    return {"escala": float(escalas[k]), "erro_antes": float(np.sqrt(erro[int(np.argmin(np.abs(escalas - 1)))])),
            "erro_depois": float(np.sqrt(erro[k])), "minutos": int(len(t))}
