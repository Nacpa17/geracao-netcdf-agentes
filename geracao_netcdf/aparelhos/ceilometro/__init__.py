"""Plug-in do ceilômetro Lufft CHM 15k do ATTO-Campina: o NetCDF do próprio aparelho -> NetCDF no padrão do projeto.

O aparelho já grava um NetCDF por dia, com um registro a cada 15 s. O que muda aqui:

- o horário dele é o FIM dos 15 s (manual, tabela 13); o do projeto é o começo;
- `range` é a distância ao longo do feixe, e o aparelho está inclinado 25 graus. A base da nuvem já vem como
  altura; o perfil, não. Quem desenha os dois juntos sem corrigir erra 10%. Aqui o perfil ganha a variável `height`;
- "sem nuvem" (-1) e "não deu para avaliar" (-2 e -3) são coisas diferentes. Os dois ficam sem valor em
  `cloud_base_height`, e `number_cloud_layers` diz qual é: 0 ou sem valor;
- as horas de trabalho, as temperaturas, a janela e a palavra de estado vão junto, e o qc usa a janela.

O servidor pode ter duas cópias de um dia: a que o computador do sítio foi gravando (`AAAAMMDD_ATTO_CHM160146.nc`) e a
da memória do aparelho (`..._000.nc`), copiada depois. Uma tem registros que faltam na outra, e aqui elas se juntam.

De 11/09 a 31/10/2021 o relógio do aparelho estava 36 horas atrasado. O arquivo fica com a hora dele, como no MAAP, e diz a
diferença em `clock_offset`: somar as 36 h é decisão do grupo.
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd

from geracao_netcdf.utils import Perfis, abrir_nc

CAMADAS, CAMADAS_DE_AEROSSOL, NIVEIS = 9, 3, 1024
ZERO_C = 273.15
# coluna da tabela -> (variável do arquivo do aparelho, fator, soma)
ESCALARES = {"sky_condition": ("sci", 1, 0), "total_cloud_cover": ("tcc", 1, 0), "base_cloud_cover": ("bcc", 1, 0),
             "vertical_optical_range": ("vor", 1, 0), "vertical_optical_range_uncertainty": ("voe", 1, 0),
             "maximum_detection_height": ("mxd", 1, 0), "window_transmission": ("state_optics", 1, 0),
             "laser_quality": ("state_laser", 1, 0), "detector_quality": ("state_detector", 1, 0),
             "internal_temperature": ("temp_int", 0.1, -ZERO_C), "external_temperature": ("temp_ext", 0.1, -ZERO_C),
             "detector_temperature": ("temp_det", 0.1, -ZERO_C), "laser_module_temperature": ("temp_lom", 0.1, -ZERO_C),
             "laser_life_time": ("life_time", 1, 0), "laser_pulse_count": ("laser_pulses", 1, 0), "calibration_pulse": ("p_calc", 1e-5, 0),
             "signal_baseline": ("base", 1, 0), "signal_standard_deviation": ("stddev", 1, 0)}
# nome no projeto -> (variável do arquivo do aparelho, quantas camadas)
POR_CAMADA = {"cloud_base_height": ("cbh", CAMADAS), "cloud_base_height_uncertainty": ("cbe", CAMADAS),
              "cloud_penetration_depth": ("cdp", CAMADAS), "cloud_penetration_depth_uncertainty": ("cde", CAMADAS),
              "aerosol_layer_height": ("pbl", CAMADAS_DE_AEROSSOL), "aerosol_layer_quality": ("pbs", CAMADAS_DE_AEROSSOL)}
# nestas, um valor negativo quer dizer sem nuvem (-1), sem avaliação (-2) ou sem dado que baste (-3)
NEGATIVO_E_CODIGO = {"sky_condition", "total_cloud_cover", "base_cloud_cover", "vertical_optical_range", "vertical_optical_range_uncertainty",
                     "maximum_detection_height", "window_transmission", *POR_CAMADA}
FIXAS = ("range", "zenith", "azimuth")
BIT_DETECTOR, BIT_JANELA = 26, 17                       # da palavra de estado (manual, tabela 15)


def _um_arquivo(p: Path) -> dict:
    with abrir_nc(p) as ds:
        ds.set_auto_maskandscale(False)
        faltam = [v for v in ("time", "average_time", "error_ext", "beta_raw", *FIXAS, *(x for x, *_ in ESCALARES.values()),
                              *(x for x, _ in POR_CAMADA.values())) if v not in ds.variables]
        if faltam:
            raise ValueError(f"{p.name} não é um arquivo do CHM 15k: faltam {', '.join(faltam)}")
        m = re.match(r"seconds since (\d{4}-\d\d-\d\d)", str(getattr(ds["time"], "units", "")))
        if not m:
            raise ValueError(f"{p.name}: a unidade do tempo é {getattr(ds['time'], 'units', None)!r}")
        dura = np.asarray(ds["average_time"][:], dtype=float) / 1000
        s = np.round(np.asarray(ds["time"][:], dtype=float)) - dura
        d = {"inicio": pd.Timestamp(m[1]) + pd.to_timedelta(np.where(np.isfinite(s), s, 0), unit="s"), "dura": dura, "perfil": np.asarray(ds["beta_raw"][:], dtype=np.float32),
             "estado": np.asarray(ds["error_ext"][:]).astype(np.int64)}
        for nome, (v, fator, soma) in ESCALARES.items():
            x = np.asarray(ds[v][:], dtype=float)
            d[nome] = np.where(x < 0, np.nan, x) if nome in NEGATIVO_E_CODIGO else x * fator + soma
        for nome, (v, n) in POR_CAMADA.items():
            x = np.asarray(ds[v][:, :n], dtype=float)
            d[nome] = np.where(x < 0, np.nan, x)
        primeira = np.asarray(ds["cbh"][:, 0], dtype=float)                                # -1: olhou e não achou nuvem
        d["number_cloud_layers"] = np.where((primeira >= 0) | (primeira == -1), np.isfinite(d["cloud_base_height"]).sum(axis=1), np.nan)
        d["fixas"] = {v: np.asarray(ds[v][...], dtype=float) for v in FIXAS}
        d["texto"] = {k: str(getattr(ds, k, "")).strip() for k in ("source", "serlom", "software_version", "overlap_file")}
        if d["perfil"].shape[1:] != (NIVEIS,):
            raise ValueError(f"{p.name}: o perfil tem {d['perfil'].shape[1:]} níveis, e o esperado são {NIVEIS}")
    return d


def _do_mesmo_relogio(partes: list[dict]) -> list[dict]:
    """As cópias de um dia têm os mesmos registros. Se os horários batem e os valores não, o relógio do aparelho voltou entre um
    arquivo e outro, como em 11/09/2021: fica o que o horímetro do laser põe antes."""
    partes = sorted(partes, key=lambda x: np.nanmin(x["laser_life_time"], initial=np.inf))
    ficam = partes[:1]
    for x in partes[1:]:
        iguais = []
        for y in ficam:
            _, i, j = np.intersect1d(x["inicio"], y["inicio"], return_indices=True)
            iguais += list(x["signal_baseline"][i] == y["signal_baseline"][j])
        if len(iguais) < 10 or np.mean(iguais) > 0.5:
            ficam.append(x)
    return ficam


def ler(arquivos, const) -> pd.DataFrame:
    todos = [_um_arquivo(Path(p)) for p in arquivos if str(p).endswith(".nc")]
    if not todos:
        raise ValueError("nenhum .nc do ceilômetro entre os arquivos")
    partes = _do_mesmo_relogio(todos)
    for x in partes[1:]:
        if any(not np.array_equal(x["fixas"][k], partes[0]["fixas"][k]) for k in FIXAS):
            raise ValueError("os arquivos do dia não têm a mesma inclinação ou os mesmos níveis")
    inicio = partes[0]["inicio"].append([x["inicio"] for x in partes[1:]])
    junta = {k: np.concatenate([x[k] for x in partes]) for k in partes[0] if k not in ("inicio", "fixas", "texto")}
    ordem = np.argsort(inicio.to_numpy(), kind="stable")
    ordem = ordem[np.asarray(inicio > pd.Timestamp("2000-01-01"))[ordem]]                   # um registro sem hora não tem lugar
    # o mesmo registro nas duas cópias do dia
    igual = np.zeros(len(ordem), dtype=bool)
    for i in np.flatnonzero(inicio[ordem][1:] == inicio[ordem][:-1]) + 1:
        a, b = ordem[i - 1], ordem[i]
        igual[i] = all(np.array_equal(v[a], v[b], equal_nan=True) for v in junta.values())
    ordem = ordem[~igual]
    colunas = {"Interval": junta["dura"][ordem], "service_code": junta["estado"][ordem].astype(float), "number_cloud_layers": junta["number_cloud_layers"][ordem],
               **{k: junta[k][ordem] for k in ESCALARES}, **{f"{k}_{i + 1}": junta[k][ordem, i] for k, (_, n) in POR_CAMADA.items() for i in range(n)},
               "linha": np.arange(len(ordem), dtype=float)}
    t = pd.DataFrame(colunas, index=inicio[ordem])
    perfis = Perfis(sinal=junta["perfil"][ordem], **partes[0]["fixas"], texto=partes[-1]["texto"], de_outro_relogio=len(todos) - len(partes))
    t.attrs = {"perfis": perfis, "conferencias": contas(t, perfis)}
    return t


def contas(t: pd.DataFrame, perfis) -> list[dict]:
    """O que tem de fechar no arquivo do aparelho: a base da nuvem é uma altura, e o sinal sobe na distância base / cos(inclinação)."""
    r, cos = perfis["range"], float(np.cos(np.radians(perfis["zenith"])))
    base = t["cloud_base_height_1"].to_numpy()
    razoes = []
    for i in np.flatnonzero((base > 800) & (base < 6300))[::3]:
        z = r * cos / base[i]
        perto, baixo = (z > 0.72) & (z < 1.22), (z > 0.55) & (z < 0.72)
        x = perfis["sinal"][i, perto].astype(float)
        k = int(x.argmax())
        if x[k] < 20 * np.std(perfis["sinal"][i, baixo]):
            continue
        antes = np.flatnonzero(x[:k + 1] < x[k] / 2)
        razoes.append(z[perto][antes[-1] + 1 if len(antes) else 0])
    if len(razoes) < 20:
        return []
    # com várias camadas, o maior sinal pode ser o de outra: quem decide é a mediana. Sem a inclinação, ela sairia 10% fora
    fracao = float(np.mean(np.abs(np.array(razoes) - 1) < 0.05))
    return [{"nome": f"o sinal sobe na altura da base da nuvem, com o feixe a {perfis['zenith']:.0f} graus", "linhas": len(razoes), "fracao": fracao,
             "ok": abs(float(np.median(razoes)) - 1) < 0.04}]


def erro_do_relogio(dia: pd.Timestamp, const) -> dict | None:
    """O que se sabe do relógio do aparelho neste dia, pela hora dele mesmo."""
    return next((e for e in const["clock_errors"] if pd.Timestamp(e["from"]) <= dia < pd.Timestamp(e["to"])), None)


def estado(do_dia: pd.DataFrame, const) -> list[str]:
    """O que alguém no sítio, ou quem usa o arquivo, precisa saber."""
    fora, estado_ = [], do_dia["service_code"].dropna().astype(np.int64)
    if not len(estado_):
        return fora
    if e := erro_do_relogio(do_dia.index[-1].normalize(), const):
        fora.append(f"o relógio do aparelho estava {-e['hours']} h atrasado neste dia: o arquivo tem a hora dele, e a diferença está em clock_offset")
    if do_dia.attrs["perfis"]["de_outro_relogio"]:
        fora.append("um dos arquivos do dia tem os mesmos horários e outros valores: o relógio do aparelho voltou, e esse arquivo ficou de fora")
    det, janela = do_dia["detector_temperature"].dropna(), do_dia["window_transmission"].dropna()
    quanto = float((estado_.to_numpy() >> BIT_DETECTOR & 1).mean())
    if quanto > 0.05:
        fora.append(f"o detector está fora da temperatura em {quanto:.0%} do dia, de {det.min():.0f} a {det.max():.0f} °C, e o ajuste é {const['detector_setpoint_degc']} °C: "
                    "o resfriamento dele não funciona")
    if len(janela) and janela.median() < const["minimum_window_transmission"]:
        fora.append(f"a janela só deixa passar {janela.median():.0f}% da luz (mediana do dia): precisa de limpeza, e a condição do céu não vale")
    lento, horas = float((do_dia["laser_pulse_count"] / do_dia["Interval"] < 5500).mean()), do_dia["laser_life_time"].max()
    if lento > 0.001 and horas > const["laser_hours_to_worry"]:
        fora.append(f"o laser dá sinal de desgaste: tem {horas:.0f} h, e em {100 * lento:.1f}% do dia a frequência caiu de 6 para 5 kHz".replace(".", ","))
    return fora


def dimensoes(const) -> dict[str, np.ndarray]:
    """O tamanho de cada uma. Os níveis de verdade saem do arquivo do dia, em `calcular`."""
    return {"range": np.arange(NIVEIS, dtype=float), "layer": np.arange(1, CAMADAS + 1), "aerosol_layer": np.arange(1, CAMADAS_DE_AEROSSOL + 1)}


def globais(grade, const) -> dict:
    p, e = grade.dados.attrs["perfis"]["texto"], grade.dados["service_code"].dropna().astype(np.int64)
    det = grade.dados["detector_temperature"].dropna()
    parte = lambda bit: f"{(e.to_numpy() >> bit & 1).mean():.0%}" if len(e) else "0%"
    erro = erro_do_relogio(grade.dia, const)
    return {"serial_number": f"{p['source']} (Lufft CHM 15k ceilometer), {p['serlom']} (laser optical unit)", "firmware_version": p["software_version"], "overlap_file": p["overlap_file"],
            "clock_offset": f"{60 * erro['hours']:.1f} minutes: {erro['evidence']}" if erro else "Not known: the instrument sets its clock by NTP since November 2021.",
            "instrument_condition": f"Records of the day with a warning in service_code: detector temperature out of range {parte(BIT_DETECTOR)} (detector from {det.min():.0f} to {det.max():.0f} degC, "
                                    f"set point {const['detector_setpoint_degc']} degC), windows contaminated {parte(BIT_JANELA)}, signal quality {parte(0)}." if len(det) else "No housekeeping data."}


def _qc(x: np.ndarray, faixa) -> np.ndarray:
    with np.errstate(invalid="ignore"):
        return np.where(x < faixa[0], 2, 0) + np.where(x > faixa[1], 4, 0)


def calcular(grade, const) -> dict[str, np.ndarray]:
    d, p, tem = grade.dados, grade.dados.attrs["perfis"], grade.presente
    linha = d["linha"].to_numpy(dtype=float)
    sinal = np.full((len(grade), NIVEIS), np.nan, dtype=np.float32)
    sinal[tem] = p["sinal"][linha[tem].astype(int)]
    fora = {"time_bounds": grade.limites(d["Interval"].to_numpy(dtype=float)), "range": p["range"], "height": p["range"] * np.cos(np.radians(p["zenith"])),
            "layer": np.arange(1, CAMADAS + 1), "aerosol_layer": np.arange(1, CAMADAS_DE_AEROSSOL + 1), "zenith_angle": p["zenith"], "azimuth_angle": p["azimuth"],
            "range_corrected_signal": sinal, "service_code": d["service_code"].to_numpy(dtype=float), "number_cloud_layers": d["number_cloud_layers"].to_numpy(dtype=float),
            **{k: d[k].to_numpy(dtype=float) for k in ESCALARES}, **{k: d[[f"{k}_{i + 1}" for i in range(n)]].to_numpy(dtype=float) for k, (_, n) in POR_CAMADA.items()}}
    avaliou, ceu, janela = np.isfinite(fora["number_cloud_layers"]), fora["sky_condition"], fora["window_transmission"]
    with np.errstate(invalid="ignore"):
        suja = janela < const["minimum_window_transmission"]
    cuidado = np.where(np.nan_to_num(ceu) > 0, 8, 0) + np.where(suja, 16, 0)
    base = fora["cloud_base_height"]
    fora["qc_cloud_base_height"] = np.where(avaliou, cuidado, 1)[:, None] + _qc(base, const["cloud_base_range_m"])
    fora["qc_aerosol_layer_height"] = np.where(avaliou, cuidado, 1)[:, None] + _qc(fora["aerosol_layer_height"], const["cloud_base_range_m"])
    fora["qc_sky_condition"] = np.where(np.isfinite(ceu), np.where(suja, 2, 0), 1)
    return fora
