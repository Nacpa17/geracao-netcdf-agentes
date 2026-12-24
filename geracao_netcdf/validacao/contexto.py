"""O que o manual pede para olhar em volta dos números: o vento e as marcações de qualidade."""
from __future__ import annotations

import numpy as np

from geracao_netcdf.validacao.dados import Serie
from geracao_netcdf.validacao.eventos import Acumulado, molhado
from geracao_netcdf.validacao.pares import janelas, metricas


def _nomes_das_classes(limites) -> list[str]:
    return [f"até {limites[0]:g}", *[f"{a:g} a {b:g}" for a, b in zip(limites[:-1], limites[1:])], f"acima de {limites[-1]:g}"]


def por_vento(series: dict[str, Serie], prot) -> list[dict]:
    """A diferença em janelas de 10 minutos e a parcela de gotas pequenas, por classe de vento."""
    if "met_campina" not in series:
        return []
    limites = prot["vento"]["limites_m_s"]
    v = Acumulado(series["met_campina"].v["vento"])
    saida = []
    for a, b in (("rd80", "met_campina"), ("rd80", "parsivel2")):
        if not {a, b} <= set(series):
            continue
        j = janelas(series, a, b, 10, prot["janelas"]["total_min_mm"]["10"], prot)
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


def recortes(series: dict[str, Serie], falsas: dict[str, np.ndarray], prot) -> list[dict]:
    """O mesmo resultado com todos os minutos e sem os que cada marcação aponta: quantos minutos e
    quanta chuva saem da conta, e se a conclusão muda."""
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
                            fora[nome] if nome != "todos" else None)
                m = metricas(j["x"], j["y"], prot, j["dia"]) if len(j) >= 2 else None
                linha[b] = {k: m[k] for k in ("n", "razao", "vies", "mae", "r")} if m else None
        saida.append(linha)
    return saida
