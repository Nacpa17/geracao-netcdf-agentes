"""O que o manual pede para olhar em volta dos números: o vento e as marcações de qualidade."""
from __future__ import annotations

import numpy as np
import pandas as pd

from geracao_netcdf.validacao.dados import Serie
from geracao_netcdf.validacao.eventos import Acumulado, molhado
from geracao_netcdf.validacao.pares import janelas, metricas


def _nomes_das_classes(limites) -> list[str]:
    return [f"até {limites[0]:g}", *[f"{a:g} a {b:g}" for a, b in zip(limites[:-1], limites[1:])], f"acima de {limites[-1]:g}"]


def com_defeito(e, casos, n: int, *aparelhos: str) -> np.ndarray:
    """Minutos dos eventos em que um destes instrumentos tinha um defeito. A pergunta sobre o vento ou
    sobre as marcações não pode ser respondida com um pluviômetro entupido."""
    m = np.zeros(n, dtype=bool)
    for x, c in zip(e.itertuples(), casos):
        if c.suspeito in aparelhos and c.causa not in ("escala", "vento"):
            m[x.a:x.b] = True
    return m


def por_vento(series: dict[str, Serie], e, casos, prot) -> list[dict]:
    """A diferença em janelas de 10 minutos por classe de vento, sem os eventos em que um dos dois
    tinha outro defeito."""
    if "met_campina" not in series:
        return []
    limites = prot["vento"]["limites_m_s"]
    v = Acumulado(series["met_campina"].v["vento"])
    saida = []
    for a, b in (("rd80", "met_campina"), ("rd80", "parsivel2")):
        if not {a, b} <= set(series):
            continue
        j = janelas(series, a, b, 10, prot["janelas"]["total_min_mm"]["10"], prot, sem=com_defeito(e, casos, len(series[a]), a, b))
        i = j["i"].to_numpy()
        n = v.n[i + 10] - v.n[i]
        with np.errstate(invalid="ignore", divide="ignore"):
            vento = np.where(n >= 5, (v.soma[i + 10] - v.soma[i]) / n, np.nan)
        classe = np.searchsorted(limites, vento, side="right")
        for k, nome in enumerate(_nomes_das_classes(limites)):
            quais = np.isfinite(vento) & (classe == k)
            m = metricas(j["x"][quais], j["y"][quais], prot, j["dia"][quais]) if quais.sum() >= 2 else None
            saida.append({"par": [a, b], "vento": nome, "janelas": int(quais.sum()), "metricas": m})
    return saida


def tempo_seco(series: dict[str, Serie], falsas: dict[str, np.ndarray], prot) -> dict | None:
    """O que o RD-80 conta quando não chove: minutos longe de qualquer chuva, com o Parsivel² sem
    nenhuma partícula. São toques, vento, insetos e ruído, e dizem quanto disso vira chuva."""
    if not {"rd80", "parsivel2"} <= set(series):
        return None
    rd, pa = series["rd80"], series["parsivel2"]
    chuva_dos_outros = np.any([x for a, x in molhado(series, prot).items() if a != "rd80"], axis=0)
    soma = np.r_[0, np.cumsum(chuva_dos_outros | (np.nan_to_num(pa.v["gotas"]) > 0))]
    i = np.arange(len(rd))
    folga = prot["falsa_chuva"]["pluviometro_seco_min"]
    longe = soma[np.minimum(i + folga + 1, len(rd))] == soma[np.maximum(i - folga, 0)]
    seco = longe & rd.tem() & pa.tem()
    n = int(seco.sum())
    if not n:
        return None
    gotas = np.nan_to_num(rd.v["gotas"])
    com = seco & (gotas > 0)
    dentro = seco[rd.onde]
    por_classe = rd.n[dentro].sum(axis=0) if rd.n is not None else np.zeros(20)
    m = np.concatenate(list(falsas.values())) if falsas else np.zeros(0, dtype=np.int64)
    d = {"minutos": n, "com_gotas": int(com.sum()), "fracao": float(com.sum() / n),
         "gotas_por_hora": float(gotas[seco].sum() / n * 60), "parcela_na_menor_classe": float(por_classe[0] / max(por_classe.sum(), 1)),
         "mm": float(np.nansum(rd.v["mm"][seco])), "mm_total": float(np.nansum(rd.v["mm"])),
         "falsa_chuva_min": {k: int(len(x)) for k, x in falsas.items()}, "falsa_chuva_mm": float(np.nansum(rd.v["mm"][m]))}
    if "met_campina" in series:
        limites = prot["vento"]["limites_m_s"]
        vento = series["met_campina"].v["vento"]
        classe = np.searchsorted(limites, np.nan_to_num(vento), side="right")
        d["por_vento"] = [{"vento": nome, "minutos": int(q.sum()), "fracao": float((com & q).sum() / max(q.sum(), 1))}
                          for k, nome in enumerate(_nomes_das_classes(limites))
                          for q in [seco & np.isfinite(vento) & (classe == k)]]
    return d


def recortes(series: dict[str, Serie], falsas: dict[str, np.ndarray], e, casos, prot) -> list[dict]:
    """O mesmo resultado com todos os minutos e sem os que cada marcação aponta: quantos minutos e
    quanta chuva saem da conta, e se a conclusão muda. Os eventos em que o outro instrumento tinha um
    defeito ficam fora de todos os recortes."""
    if "rd80" not in series:
        return []
    rd = series["rd80"]
    r = np.nan_to_num(rd.v["r"])
    poucas = (np.nan_to_num(rd.v["gotas"]) > 0) & (np.nan_to_num(rd.v["gotas"]) < prot["marcacoes"]["poucas_gotas"])
    falsa = np.zeros(len(rd), dtype=bool)
    if falsas:
        falsa[np.concatenate(list(falsas.values()))] = True
    fora = {"todos": np.zeros(len(rd), dtype=bool), "sem_poucas_gotas": poucas,
            "sem_marca_de_tempo": np.nan_to_num(rd.v["marca_tempo"]) != 0, "sem_falsa_chuva": falsa}
    saida = []
    for nome in prot["marcacoes"]["subconjuntos"]:
        linha = {"recorte": nome, "minutos_fora": int((fora[nome] & rd.tem()).sum()),
                 "minutos_de_chuva_fora": int((fora[nome] & (r > 0)).sum()), "mm_fora": float(np.nansum(rd.v["mm"][fora[nome]]))}
        for b in ("met_campina", "parsivel2"):
            if b in series:
                j = janelas(series, "rd80", b, 60, prot["janelas"]["total_min_mm"]["60"], prot,
                            fora[nome] if nome != "todos" else None, sem=com_defeito(e, casos, len(rd), b))
                m = metricas(j["x"], j["y"], prot, j["dia"]) if len(j) >= 2 else None
                linha[b] = {k: m[k] for k in ("n", "razao", "vies", "mae", "r")} if m else None
        saida.append(linha)
    return saida


def _queda(t: np.ndarray, i: int, j: int, c: dict) -> float:
    """Quanto a temperatura caiu: a média de antes menos a mínima durante e logo depois."""
    antes, durante = t[max(0, i - c["antes_min"]): i], t[i: min(j + c["depois_min"], i + c["janela_max_min"])]
    if np.isfinite(antes).sum() < c["antes_min"] / 2 or not np.isfinite(durante).any():
        return np.nan
    return float(np.nanmean(antes) - np.nanmin(durante))


def testemunha(series: dict[str, Serie], e, casos, prot) -> dict | None:
    """Quando só o RD-80 viu a chuva, e o pluviômetro não, choveu mesmo? A temperatura da estação não
    depende da báscula. Compara a queda dela nesses eventos com a dos eventos que os dois disdrômetros
    confirmam e com a de horas secas, e estima que parcela dos eventos em dúvida foi chuva."""
    if "met_campina" not in series or "rd80" not in series or not len(e):
        return None
    c = prot["testemunha"]
    t = series["met_campina"].v.get("temp")
    if t is None:
        return None
    de_dia = e["inicio"].dt.hour.between(c["horas_utc"][0], c["horas_utc"][1] - 1).to_numpy()
    p, u = e["p"].to_numpy(), e["u"].to_numpy() + 1
    queda = np.array([_queda(t, i, j, c) for i, j in zip(p, u)])
    tem = de_dia & np.isfinite(queda)
    ok = {a: e.get(f"ok_{a}", False) for a in ("rd80", "parsivel2")}
    chuva = tem & np.array([x.situacao == "concordam" for x in casos]) & np.asarray(ok["rd80"], bool) & np.asarray(ok["parsivel2"], bool)
    duvida = tem & np.array([x.suspeito in (None, "met_campina") and x.situacao == "divergem" and set(x.mm) == {"rd80", "met_campina"}
                             and x.mm["met_campina"] < 0.5 * x.mm["rd80"] for x in casos])
    if chuva.sum() < 20 or duvida.sum() < 10:
        return None
    # horas secas: a mesma hora do dia e a mesma duração dos eventos em dúvida, noutro dia
    molha = np.any(list(molhado(series, prot).values()), axis=0) | ~np.isfinite(series["rd80"].v["mm"])
    soma = np.r_[0, np.cumsum(molha)]
    sorteio = np.random.default_rng(prot["incerteza"]["semente"])
    quais, dias, secos = np.nonzero(duvida)[0], len(t) // 1440, []
    for _ in range(50 * c["secos"]):
        if len(secos) >= c["secos"]:
            break
        k = sorteio.choice(quais)
        i = int(sorteio.integers(1, dias - 1)) * 1440 + int(p[k] % 1440)
        j = i + int(u[k] - p[k])
        if j + 60 < len(t) and soma[j + 60] == soma[i - 60]:
            q = _queda(t, i, j, c)
            if np.isfinite(q):
                secos.append(q)
    grupos = {"chuva_confirmada": queda[chuva], "so_o_rd80_viu": queda[duvida], "horas_secas": np.array(secos)}

    def fracao(v):
        return float((v >= c["queda_c"]).mean())

    def parcela(a, b, s):
        return (fracao(b) - fracao(s)) / max(fracao(a) - fracao(s), 1e-9)
    a, b, s = grupos.values()
    sorteadas = [parcela(sorteio.choice(a, len(a)), sorteio.choice(b, len(b)), sorteio.choice(s, len(s))) for _ in range(1000)]
    return {"queda_c": c["queda_c"], "grupos": {k: {"n": len(v), "mediana_c": float(np.median(v)), "fracao_que_esfriou": fracao(v)} for k, v in grupos.items()},
            "parcela_de_chuva": parcela(a, b, s), "ic": [float(x) for x in np.percentile(sorteadas, [2.5, 97.5])]}


def longos(series: dict[str, Serie], surtos: np.ndarray) -> list[dict]:
    """A chuva das horas em que o Parsivel² não mandou dado, pelo primeiro telegrama depois delas, contra a
    dos outros no mesmo intervalo."""
    if "parsivel2" not in series:
        return []
    pa, n = series["parsivel2"], len(next(iter(series.values())))
    saida = []
    for dia, meta in sorted(pa.dias.items()):
        for x in meta.get("longos", []):
            a = int((pd.Timestamp(dia) - pa.inicio).days) * 1440 + x["minuto"]
            b = min(n, a + x["minutos"])
            linha = {"inicio": f"{pa.inicio + pd.Timedelta(a, unit='min'):%Y-%m-%d %H:%M}", "horas": x["minutos"] / 60, "mm_parsivel2": x["mm"]}
            for k, s in series.items():
                if k != "parsivel2" and b > a:
                    v = s.v["mm"][a:b].astype(float)
                    if k == "rd80" and len(surtos):
                        v[surtos[(surtos >= a) & (surtos < b)] - a] = 0.0
                    linha |= {f"mm_{k}": float(np.nansum(v)), f"cob_{k}": float(np.isfinite(v).mean())}
            saida.append(linha)
    return saida


def energia(series: dict[str, Serie], surtos: np.ndarray, prot, perto_min: int = 5) -> dict | None:
    """O padrão eletrônico do RD-80 acontece na hora em que os outros aparelhos perdem ou voltam a ter
    dado? Conta por episódio (minutos separados por mais de uma hora) e compara com o acaso."""
    if not len(surtos):
        return None
    n = len(next(iter(series.values())))
    bordas = np.zeros(n, dtype=bool)
    for a, s in series.items():
        if a != "rd80":
            muda = np.nonzero(np.diff(s.tem().astype(np.int8)))[0]
            bordas[muda] = bordas[muda + 1] = True
    soma = np.r_[0, np.cumsum(bordas)]
    i = np.arange(n)
    perto = soma[np.minimum(i + perto_min + 1, n)] > soma[np.maximum(i - perto_min, 0)]
    episodios = np.split(surtos, np.nonzero(np.diff(surtos) > 60)[0] + 1)
    inicio = next(iter(series.values())).inicio
    mm = series["rd80"].v["mm"]
    por_mes: dict[str, list] = {}
    for m in surtos:
        x = por_mes.setdefault(f"{inicio + pd.Timedelta(int(m), unit='min'):%Y-%m}", [0, 0.0])
        x[0] += 1
        x[1] += float(np.nan_to_num(mm[m]))
    return {"minutos": len(surtos), "mm": float(np.nansum(mm[surtos])), "episodios": len(episodios), "perto_min": perto_min,
            "com_falha_nos_outros": int(sum(perto[m].any() for m in episodios)), "minutos_com_falha": float(perto[surtos].mean()),
            "ao_acaso": float(perto.mean()), "por_mes": {k: {"minutos": v[0], "mm": round(v[1], 1)} for k, v in por_mes.items()}}
