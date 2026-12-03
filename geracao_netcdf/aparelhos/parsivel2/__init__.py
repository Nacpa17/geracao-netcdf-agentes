"""Plug-in do Parsivel² (OTT) do ATTO-Campina: telegrama do logger -> NetCDF no
modelo do ld.b1 da ARM.

- Leitura (`telegrama.py`): um registro por minuto; horário do sensor em UTC e
  no FIM do intervalo (conferido com a chuva do RD-80 do mesmo sítio).
- Física (`fisica.py`): a mesma do ingest da ARM, conferida com arquivos
  sgpldE13.b1 (densidade de gotas, momentos, conteúdo de água, refletividade,
  parâmetros da exponencial, diâmetros extremos).
- Variáveis do telegrama (intensidade, código de tempo, refletividade do
  aparelho, visibilidade, temperatura, corrente, tensão...) passam direto, com
  os qc_* da ARM: bit 1 sem valor, bit 2 abaixo de valid_min, bit 3 acima de valid_max.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import numpy as np

from . import fisica
from .telegrama import COLUNAS_ESPECTRO, N_CLASSES, ler_telegramas

PASTA = Path(__file__).resolve().parent

# variável do esquema -> coluna do `ler`, para o que vem pronto do telegrama
TELEGRAMA = {
    "precip_rate": "precip_rate",
    "weather_code": "weather_code",
    "equivalent_radar_reflectivity_ott": "radar_ott",
    "number_detected_particles": "number_detected_particles",
    "mor_visibility": "mor_visibility",
    "snow_depth_intensity": "snow_depth_intensity",
    "laserband_amplitude": "laserband_amplitude",
    "sensor_temperature": "sensor_temperature",
    "heating_current": "heating_current",
    "sensor_voltage": "sensor_voltage",
}


@lru_cache(maxsize=1)
def _limites() -> dict:
    """valid_min/valid_max do esquema do próprio aparelho, para os qc_*."""
    esquema = json.loads((PASTA / "netCDF_info.json").read_text(encoding="utf-8"))
    return {n: (v.get("valid_min"), v.get("valid_max"))
            for n, v in esquema["variables"].items()}


def ler(arquivos, const):
    marca = "fim" if str(const.get("timestamp_reference", "end")).lower() in ("end", "fim") \
        else "inicio"
    tabela, _ = ler_telegramas(arquivos, marca=marca)
    fuso = const.get("time_zone", "UTC")
    if fuso and str(fuso).upper() != "UTC" and len(tabela):
        tabela.index = tabela.index.tz_localize(fuso).tz_convert("UTC").tz_localize(None)
    return tabela


def dimensoes(const):
    return {"particle_size": np.asarray(const["particle_size"], dtype=float),
            "raw_fall_velocity": np.asarray(const["raw_fall_velocity"], dtype=float)}


def globais(grade, const) -> dict:
    """Número de série que o próprio aparelho grava no telegrama (campo 13):
    o Parsivel² do ATTO já foi trocado (390637 em 2024, 452948 em 2026)."""
    s = grade.dados["serial_number"].dropna().unique() if "serial_number" in grade.dados else []
    return {"serial_number": ", ".join(str(int(x)) for x in sorted(s))} if len(s) else {}


def qc_faixa(nome: str, valores) -> np.ndarray:
    """Bits da ARM: 1 sem valor, 2 abaixo de valid_min, 4 acima de valid_max."""
    vmin, vmax = _limites().get(nome, (None, None))
    v = np.asarray(valores, dtype=float)
    qc = np.zeros(v.shape, dtype=np.int64)
    falta = ~np.isfinite(v)
    qc[falta] |= 1
    with np.errstate(invalid="ignore"):
        if vmin is not None:
            qc[~falta & (v < vmin)] |= 2
        if vmax is not None:
            qc[~falta & (v > vmax)] |= 4
    return qc


def calcular(grade, const):
    D = np.asarray(const["particle_size"], dtype=float)
    dD = np.asarray(const["class_size_width"], dtype=float)
    V = np.asarray(const["raw_fall_velocity"], dtype=float)
    v_calc = np.asarray(const["fall_velocity_calculated"], dtype=float)
    area = float(const.get("sensor_area", fisica.AREA_NOMINAL))
    dados = grade.dados
    T = len(grade)

    # (tempo, velocidade, tamanho), como o telegrama ordena
    bruto = dados[COLUNAS_ESPECTRO].to_numpy(dtype=float).reshape(T, N_CLASSES, N_CLASSES)
    dt = dados["sample_interval"].to_numpy(dtype=float)
    dt = np.where(np.isfinite(dt) & (dt > 0), dt, np.nan)
    N = fisica.densidade_numerica(bruto, dD, v_calc, dt=dt[:, None], area=area)
    momentos = {k: fisica.momento(N, D, dD, k) for k in range(1, 7)}
    lam, n0, mvd, dm = fisica.exponencial(momentos[3], momentos[6])
    dmin, dmax = fisica.diametros_extremos(N, D)

    saida = {
        # [início, fim] reais: o início já é o horário do sensor menos o intervalo
        "time_bounds": grade.limites(dt),
        "particle_size": D,
        "class_size_width": dD,
        "raw_fall_velocity": V,
        "fall_velocity_calculated": v_calc,
        "raw_spectrum": bruto,
        "number_density_drops": N,
        "liquid_water_content": fisica.conteudo_agua(N, D, dD),
        "equivalent_radar_reflectivity": fisica.refletividade_dbz(N, D, dD),
        "slope_parameter": lam,
        "intercept_parameter": n0,
        "median_volume_diameter": mvd,
        "liquid_water_distribution_mean": dm,
        "diameter_min": dmin,
        "diameter_max": dmax,
        **{f"moment{k}": m for k, m in momentos.items()},
    }
    for var, coluna in TELEGRAMA.items():
        saida[var] = dados[coluna].to_numpy(dtype=float)
        if f"qc_{var}" in _limites():
            saida[f"qc_{var}"] = qc_faixa(var, saida[var])
    return saida
