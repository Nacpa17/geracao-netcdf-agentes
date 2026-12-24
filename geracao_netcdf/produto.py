"""Lê os NetCDFs que a rotina do ATTO-Campina já gerou: a chuva do dia de cada aparelho e o
resumo diário. As figuras, a conferência do gerador, o painel e o relatório semanal partem daqui; não
depende do matplotlib.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from geracao_netcdf.utils import abrir_nc

ROTULO = {"rd80": "RD-80", "parsivel2": "Parsivel²", "met_campina": "pluviômetro da estação"}
# azul, laranja e verde-água: distinguíveis também para quem não separa vermelho de verde
CORES = {"rd80": "#257de0", "parsivel2": "#f47230", "met_campina": "#00b894"}
# a variável de intensidade de chuva (mm/h) de cada aparelho
CHUVA = {"rd80": "rain_rate", "parsivel2": "precip_rate", "met_campina": "tbrg_precip_rate"}


def arquivo_do_dia(saida: str | Path, aparelho: str, dia: pd.Timestamp) -> Path | None:
    achados = sorted((Path(saida) / aparelho).glob(f"*.{dia:%Y%m%d}.000000.nc"))
    return achados[0] if achados else None


def ler(nc: Path, nomes) -> dict:
    """As variáveis pedidas que o arquivo tem (ausente = NaN) e o tempo, em UTC."""
    out = {}
    with abrir_nc(nc) as ds:
        base = pd.Timestamp(int(ds["base_time"][...]), unit="s")
        out["tempo"] = base + pd.to_timedelta(np.asarray(ds["time"][:], dtype=float), unit="s")
        for n in nomes:
            if n in ds.variables:
                v = ds[n]
                v.set_auto_mask(True)
                out[n] = np.ma.filled(v[:].astype(float), np.nan)
    return out


def chuva_do_dia(saida: str | Path, aparelho: str, dia: pd.Timestamp) -> pd.Series | None:
    """Intensidade de chuva (mm/h) minuto a minuto, do NetCDF do dia; só os minutos com dado."""
    nc = arquivo_do_dia(saida, aparelho, dia)
    if nc is None or aparelho not in CHUVA:
        return None
    d = ler(nc, [CHUVA[aparelho]])
    if CHUVA[aparelho] not in d:
        return None
    s = pd.Series(d[CHUVA[aparelho]], index=d["tempo"]).dropna()
    return s if len(s) else None


def chuva_falsa_do_dia(nc: Path) -> float:
    """Chuva (mm) dos minutos em que o RD-80 gravou o padrão eletrônico. Ela está no total do dia,
    porque o arquivo guarda o que o aparelho contou."""
    from geracao_netcdf.aparelhos.rd80.qualidade import padrao_eletronico
    with abrir_nc(nc) as ds:
        if "num_drop" not in ds.variables:
            return 0.0
        n = np.ma.filled(ds["num_drop"][:].astype(float), np.nan)
        r = np.ma.filled(ds[CHUVA["rd80"]][:].astype(float), np.nan)
    return float(np.nansum(r[padrao_eletronico(n)])) / 60.0


def resumo_do_dia(saida: str | Path, aparelho: str, dia: pd.Timestamp) -> dict | None:
    """Chuva total, intensidade máxima e cobertura do dia; do RD-80, quanto dela é do padrão
    eletrônico; e, da estação, temperatura média, mínima e máxima, umidade e pressão médias."""
    nc = arquivo_do_dia(saida, aparelho, dia)
    if nc is None:
        return None
    v = ler(nc, [CHUVA.get(aparelho, ""), "temp_mean", "rh_mean", "atmos_pressure"])
    linha: dict = {}
    if CHUVA.get(aparelho) in v:
        r = v[CHUVA[aparelho]]
        linha.update(chuva_mm=round(float(np.nansum(r)) / 60.0, 2),
                     intensidade_max_mm_h=round(float(np.nanmax(r)), 2) if np.isfinite(r).any() else None,
                     cobertura=round(float(np.isfinite(r).mean()), 3))
        falsa = chuva_falsa_do_dia(nc) if aparelho == "rd80" and linha["chuva_mm"] else 0.0
        if falsa:
            linha["chuva_falsa_mm"] = round(falsa, 2)
    if "temp_mean" in v and np.isfinite(v["temp_mean"]).any():
        t = v["temp_mean"]
        linha.update(temp_media=round(float(np.nanmean(t)), 2), temp_min=round(float(np.nanmin(t)), 2),
                     temp_max=round(float(np.nanmax(t)), 2),
                     umidade_media=round(float(np.nanmean(v["rh_mean"])), 1),
                     pressao_media_hpa=round(float(np.nanmean(v["atmos_pressure"])) * 10, 1))
    return linha


def resumo_diario(saida: str | Path, dias, aparelhos) -> pd.DataFrame:
    """Uma linha por dia e aparelho com NetCDF."""
    linhas = []
    for d in dias:
        d = pd.Timestamp(d).normalize()
        for a in aparelhos:
            r = resumo_do_dia(saida, a, d)
            if r is not None:
                linhas.append({"dia": f"{d:%Y-%m-%d}", "aparelho": a, **r})
    return pd.DataFrame(linhas)
