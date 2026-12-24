"""O auditor: o que o segundo agente faz todo dia, depois que o primeiro gera os arquivos.

    atto-campina-validar --ontem --avisar

São dois agentes, para um não influenciar o outro: um faz, e o outro audita. Para cada NetCDF novo ou
refeito, o auditor

1. baixa o bruto do servidor por conta própria (`fonte.py`), em vez de usar a cópia do gerador;
2. lê o bruto com um leitor escrito à parte, e refaz TODAS as variáveis do arquivo com fórmulas e tabelas
   digitadas à parte, das contagens e do telegrama até os bits de qualidade;
3. compara minuto a minuto. Uma variável que ele não sabe conferir é apontada, e não ignorada;
4. compara com o que o próprio aparelho calculou (a intensidade e a chuva do RD-80, o total de partículas
   do Parsivel², a massa no filtro do MAAP), que não passou por nenhum dos dois agentes;
5. confere as marcas do que as pessoas aceitaram (`decisoes.jsonl`): se estão nos minutos certos, em todas
   as variáveis que deviam, e em mais nenhum;
6. fecha o parecer e grava. Só então abre as anotações do gerador, e mostra onde os dois discordam.

`conferir` só recebe o NetCDF, o bruto e as decisões das pessoas. O que o gerador concluiu nunca chega a ela:
um teste troca as anotações dele por mentiras e exige o mesmo parecer, letra por letra. O auditor só escreve em
<saida>/validacao/: auditoria.json (um registro por aparelho e dia) e AUDITORIA.md. Ele não corrige nem
apaga arquivo nenhum.

São nove aparelhos: os três da rotina, com os leitores daqui, o Picarro, o MAAP, o campo elétrico e o GNSS, em
`outros.py`, e o ceilômetro e o radar de chuva, em `perfis.py`. Esses seis ficam fora da rotina por padrão. Por isso,
neles, um dia sem NetCDF só é cobrado se houver arquivo antes e depois dele, ou se alguém pedir o aparelho com --aparelhos.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import re
from collections.abc import Iterable, Iterator
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from geracao_netcdf import VERSAO
from geracao_netcdf.estado import gravar_json
from geracao_netcdf.validacao import fonte as FO, outros as OU, parecer as PC
from geracao_netcdf.validacao.dados import APARELHOS, LARGURA_D, MEIO_D, MEIO_V, MIN_DIA, _var, arquivos_do_periodo
from geracao_netcdf.validacao.espectros import sem_tempo_morto
from geracao_netcdf.validacao.investigacao import tem_padrao_eletronico
from geracao_netcdf.validacao.registros import DIA_S, Registros, hora as _hora, na_grade as _na_grade, num as _num, pt as _pt, qc_da_faixa as _qc_da_faixa, texto as _texto

CERTO, ERRADO, SEM_NETCDF, SEM_DADO, SEM_CONFERIR = "confere", "não confere", "sem NetCDF", "sem dado", "não deu para conferir"
JANELA_DIAS = 10
AUDITADOS = (*APARELHOS, *OU.APARELHOS)
NOME = {"rd80": "RD-80", "parsivel2": "Parsivel²", "met_campina": "estação", **OU.NOME}       # aqui é a estação inteira, e não só o pluviômetro
LUGAR = {"lat": -2.1815896, "lon": -59.0218639, "alt": 59.0}
MEIA_NOITE = pd.Timestamp("1970-01-01")


# --------------------------------------------------------------------------
# os leitores do bruto, escritos só com o manual de cada aparelho
# --------------------------------------------------------------------------

def ler_rd80(textos: dict[str, bytes], dia: pd.Timestamp, citados: set[str] | None = None) -> Registros:
    """DISDRODATA: data, hora do COMEÇO do intervalo, status, intervalo, 20 contagens, RI, RA e RAT.

    O qc do tempo compara cada registro com o anterior, dentro dos arquivos que o NetCDF diz que usou
    (`citados`): se o anterior está num arquivo mais velho, não há com o que comparar."""
    t, linhas, de = [], [], []
    for nome, b in textos.items():
        for linha in _texto(b).splitlines()[1:]:
            c = linha.split("\t")
            if len(c) < 24:
                continue
            try:
                t.append(datetime.strptime(f"{c[0].strip()} {c[1].strip()}", "%Y-%m-%d %H:%M:%S"))
            except ValueError:
                continue
            linhas.append([_num(x) for x in (c[3:27] + [""] * 3)[:24]])
            de.append(citados is None or nome in citados)
    if not t:
        return Registros(np.zeros(0), np.zeros(0), {"n": np.zeros((0, 20)), "RI": np.zeros(0), "RA": np.zeros(0), "RAT": np.zeros(0)}, np.zeros(0))
    s = np.array([(x - dia.to_pydatetime()).total_seconds() for x in t])
    m = np.array(linhas)
    ordem = np.argsort(s, kind="stable")
    s, m = s[ordem], m[ordem]
    antes = np.r_[np.nan, np.where(np.array(de)[ordem][:-1], np.diff(s), np.nan)]
    fica = (s >= 0) & (s < 86400)
    return Registros(s[fica], m[fica, 0], {"n": m[fica, 1:21], "RI": m[fica, 21], "RA": m[fica, 22], "RAT": m[fica, 23]}, antes[fica])


def ler_estacao(textos: dict[str, bytes], dia: pd.Timestamp, citados: set[str] | None = None) -> Registros:
    """TOA5 da Campbell: quatro linhas de cabeçalho, a primeira com o número do logger, e o horário marca o FIM do minuto."""
    colunas = ("Temperatura", "Umidade", "Pressao", "Wind_Speed", "Wind_Direction", "Chuva_Tot")
    s, linhas, serial = [], [], set()
    for b in textos.values():
        nomes: list[str] = []
        logger = ""
        for linha in _texto(b).splitlines():
            c = [x.strip().strip('"') for x in linha.split(",")]
            if c[0] == "TOA5" and len(c) > 3:
                logger = c[3]
            elif c[0] == "TIMESTAMP":
                nomes = c
            elif len(c) == len(nomes) and c[0][:1].isdigit():
                try:
                    fim = datetime.fromisoformat(c[0])
                except ValueError:
                    continue
                s.append((fim - dia.to_pydatetime()).total_seconds() - 60)
                linhas.append([_num(c[nomes.index(k)]) if k in nomes else np.nan for k in colunas])
                if logger and -30 < s[-1] < 86400 - 30:
                    serial.add(logger)
    s, m = np.array(s, dtype=float), np.array(linhas, dtype=float).reshape(len(s), len(colunas))
    fica = (s > -30) & (s < 86400 - 30)
    return Registros(s[fica], np.full(int(fica.sum()), 60.0), {k: m[fica, i] for i, k in enumerate(colunas)}, serial=serial)


# campo do telegrama da OTT -> nome curto. 09 é o intervalo, 20 e 21 são a hora e a data do FIM dele
TELEGRAMA = {"01": "chuva", "03": "codigo", "07": "dbz", "08": "visibilidade", "10": "laser", "11": "particulas", "12": "temperatura",
             "13": "serial", "16": "corrente", "17": "tensao", "35": "neve"}


def _linhas_do_bloco(b: bytes) -> Iterator[bytes]:
    """Linha a linha, sem abrir tudo na memória: um bloco aberto passa de 900 MB."""
    f = io.BufferedReader(io.BytesIO(b))
    while f.peek(2)[:2] == b"\x1f\x8b":
        f = io.BufferedReader(gzip.GzipFile(fileobj=f), 1 << 20)
    return iter(f)


def ler_parsivel2(blocos: Iterable[bytes], dias: set[pd.Timestamp]) -> Iterator[tuple[pd.Timestamp, Registros]]:
    """Os `dias` pedidos, na ordem em que aparecem, sem guardar o bloco inteiro na memória."""
    abertos: dict[pd.Timestamp, dict[str, list]] = {}
    reg: dict[str, bytes] = {}
    hoje: pd.Timestamp | None = None
    anterior: float = np.nan                                  # quando acabou o telegrama de antes, em s desde 1970
    por_data: dict[str, pd.Timestamp] = {}

    def guardar() -> None:
        nonlocal hoje, anterior
        try:
            dura = int(reg["09"])
            data = reg["21"].decode("ascii")
            dia = por_data.setdefault(data, pd.to_datetime(data, format="%d.%m.%Y"))
            h, m, s = (int(x) for x in reg["20"][:8].split(b":"))
        except (KeyError, ValueError):                       # telegrama cortado
            return
        hoje = dia
        fim = h * 3600 + m * 60 + s
        inicio = fim - dura
        agora = (dia - MEIA_NOITE).total_seconds() + fim
        espera, anterior = agora - anterior, agora
        while inicio < -30:                                  # o começo é da véspera; 23:59:59 já é o minuto 00:00
            inicio, dia = inicio + 86400, dia - FO.UM_DIA
        if dia not in dias or dura <= 0 or "93" not in reg:  # 0 s: acabou de ligar, e não mediu nada
            return
        try:
            e = np.array(reg["93"].strip(b"; ").split(b";"), dtype=np.float32)
        except ValueError:
            e = np.array([_num(x.decode("latin-1")) for x in reg["93"].strip(b"; ").split(b";")], dtype=np.float32)
        a = abertos.setdefault(dia, {"inicio": [], "dura": [], "espectro": [], "espera": [], **{k: [] for k in TELEGRAMA.values()}})
        a["espera"].append(espera)
        a["inicio"].append(inicio)
        a["dura"].append(dura)
        a["espectro"].append(e.reshape(32, 32) if e.size == 1024 else np.full((32, 32), np.nan, dtype=np.float32))
        for campo, nome in TELEGRAMA.items():
            a[nome].append(_num(reg.get(campo, b"").decode("latin-1")))

    def fechar(dia: pd.Timestamp) -> tuple[pd.Timestamp, Registros]:
        a = abertos.pop(dia)
        v = {k: np.array(x, dtype=float) for k, x in a.items() if k not in ("inicio", "dura", "espectro")}
        v["espectro"] = np.stack(a["espectro"])
        v["dbz"][v["dbz"] <= -9.999] = np.nan                # -9.999 quer dizer sem valor
        serial = {str(int(x)) for x in v["serial"] if np.isfinite(x)}
        return dia, Registros(np.array(a["inicio"], dtype=float), np.array(a["dura"], dtype=float), v, v.pop("espera"), serial)

    for b in blocos:
        for linha in _linhas_do_bloco(b):
            if linha[2:3] != b":" or not linha[:2].isdigit():
                continue
            campo = linha[:2].decode("ascii")
            if campo == "01":
                guardar()
                reg.clear()
                if hoje is not None:
                    for d in sorted(x for x in abertos if x < hoje - FO.UM_DIA):
                        yield fechar(d)
            reg[campo] = linha[3:].strip()
        guardar()
        reg.clear()
    for d in sorted(abertos):
        yield fechar(d)


# --------------------------------------------------------------------------
# o arquivo inteiro refeito a partir do bruto
# --------------------------------------------------------------------------

def _extremos(tem_gota: np.ndarray, diametros: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(menor, maior) diâmetro com gota em cada minuto; NaN sem gotas."""
    d = np.where(tem_gota, diametros, np.nan)
    algum = tem_gota.any(axis=1)
    menor, maior = np.full(len(d), np.nan), np.full(len(d), np.nan)
    menor[algum], maior[algum] = np.nanmin(d[algum], axis=1), np.nanmax(d[algum], axis=1)
    return menor, maior


def _longe_de_chuva(chove: np.ndarray, minutos: int = 5) -> np.ndarray:
    perto = chove.copy()
    for k in range(1, minutos + 1):
        perto[k:] |= chove[:-k]
        perto[:-k] |= chove[k:]
    return ~perto


def refazer_rd80(r: Registros, sel: np.ndarray, prot, ds) -> dict[str, np.ndarray]:
    """Guia do DISDRODATA 2.0, seção 4.3, com a área de 50 cm² e a tabela de classes do protocolo."""
    inst = prot["instrumentos"]["rd80"]
    d, v, dd = np.array(inst["classes"], dtype=float).T
    n, t = _na_grade(r.v["n"], sel), _na_grade(r.dura, sel)
    com = sel >= 0
    boas = np.isfinite(n).all(axis=1) & (n >= 0).all(axis=1)
    c = np.where(boas[:, None], n, np.nan)
    seg = np.where(t > 0, t, np.nan)
    volume = inst["area_m2"] * seg                           # m² s; dividido pela queda, dá o volume de ar por m/s
    m3, m6 = (c / v * d**3).sum(axis=1) / volume, (c / v * d**6).sum(axis=1) / volume
    chuva = 0.6e-3 * np.pi * (c * d**3).sum(axis=1) / volume
    choveu = m6 > 0
    agua = np.pi / 6 * m3                                    # mm³ de água por m³ de ar
    with np.errstate(divide="ignore", invalid="ignore"):
        razao = np.where(choveu, agua / m6, np.nan) * (720 / np.pi)
        dbz = np.where(choveu, 10 * np.log10(m6), np.nan)
    gotas = c.sum(axis=1)
    menor, maior = _extremos(np.nan_to_num(c) > 0, d)
    qc = np.where(gotas == 0, 1, 0) + np.where((gotas > 0) & (gotas < 10), 2, 0) + np.where(boas, 0, 4) + np.where(t > 0, 0, 8)
    fora = {
        "drop_avg_class": d, "fall_velocity": v, "delta_diam": dd,
        "num_drop": n, "number_detected_drops": gotas, "diam_max": maior, "diam_min": menor,
        "num_drop_density": c / (volume[:, None] * v * dd), "rain_rate": chuva, "radar_reflectivity": dbz, "liq_water": agua / 1000,
        "energy_flux": np.pi / 12 * 3.6e-3 * (c * d**3 * v**2).sum(axis=1) / volume,
        "slope_parameter": np.cbrt(razao), "distribution_intercept": agua / np.pi * np.cbrt(razao) ** 4, "sample_interval": t,
        "qc_sample_interval": np.where(com, np.where(t > 0, np.where(t < 60, 2, 0) + np.where(t > 60, 4, 0), 1), 32),
    }
    # o esquema com as marcas espera a decisão do grupo, que pode aprovar só uma parte delas
    q = ds.variables.get("qc_number_detected_particles")
    usado = [b for b in (5, 6, 7) if str(getattr(q, f"bit_{b}_description", "Not used.")) != "Not used."]
    k = np.nan_to_num(c)
    total = k.sum(axis=1)
    teste = (total >= 100) & (k[:, 6] >= 0.5 * total) & (k[:, 5] + k[:, 6] >= 0.9 * total)
    chove = np.nan_to_num(chuva) >= 0.1
    if 5 in usado:
        qc = qc + np.where(teste & _longe_de_chuva(chove & ~teste), 16, 0)
    if 6 in usado:
        qc = qc + np.where((total > 0) & (k[:, 0] == total) & _longe_de_chuva(chove), 32, 0)
    if 7 in usado:
        qc = qc + np.where(tem_padrao_eletronico(k, prot["falsa_chuva"]["surto"]), 64, 0)
    if "num_drop_dead_time_corrected" in str(getattr(ds["num_drop"], "comment", "")):        # o arquivo diz que traz as corrigidas
        cheias = sem_tempo_morto(c, d, seg)
        fora |= {"num_drop_dead_time_corrected": cheias, "rain_rate_dead_time_corrected": 0.6e-3 * np.pi * (cheias * d**3).sum(axis=1) / volume}
    fora["qc_number_detected_particles"] = qc
    nome = "calibration_period" if "calibration_period" in ds.variables else "qc_calibration"
    datas = [pd.Timestamp(x.strip()) for x in str(getattr(ds, "calib_date", "")).replace(";", ",").split(",") if x.strip()[:1].isdigit()]
    dia = MEIA_NOITE + pd.Timedelta(int(np.asarray(ds["base_time"][...])), unit="s")
    quando = _na_grade(r.inicio, sel)
    fora[nome] = sum((np.where(com & (quando >= (x - dia).total_seconds()), 1 << i, 0) for i, x in enumerate(sorted(datas))), np.zeros(MIN_DIA, dtype=int))
    if r.desde_o_anterior is not None:
        a = _na_grade(r.desde_o_anterior, sel)
        fora["qc_time"] = np.where(com, np.where(a == 0, 1, 0) + np.where((a > 0) & (a < 60), 2, 0) + np.where(a > 60, 4, 0), 8)
    return fora


# valores possíveis, do manual da OTT e das faixas do sensor da estação. Fora deles, o valor fica e o qc avisa
LIMITES = {
    "parsivel2": {"precip_rate": (0, 1200), "weather_code": (0, 90), "equivalent_radar_reflectivity_ott": (-60, 250),
                  "number_detected_particles": (0, 99999), "mor_visibility": (0, 20000), "snow_depth_intensity": (0, 99.999),
                  "laserband_amplitude": (0, 99999), "heating_current": (0, 9.9), "sensor_voltage": (0, 99.9)},
    "met_campina": {"temp_mean": (-40, 50), "rh_mean": (0, 104), "atmos_pressure": (80, 110), "wspd_mean": (0, 50), "wdir_mean": (0, 360),
                    "tbrg_precip_total": (0, 30), "tbrg_precip_rate": (0, 1800)}, **OU.LIMITES}


def queda_de_lhermitte(d_mm: np.ndarray) -> np.ndarray:
    """Velocidade de queda no nível do mar (Lhermitte, 1988), em m/s, com o limite de 9,2 m/s que a ARM usa."""
    cm = np.asarray(d_mm, dtype=float) / 10
    return 9.2 * (1 - np.exp(-(6.8 * cm**2 + 4.88 * cm)))


def refazer_parsivel2(r: Registros, sel: np.ndarray, prot, ds) -> dict[str, np.ndarray]:
    """As contas do ingest da ARM (ld.b1): N(D) com a área de 54 cm² e a queda de Lhermitte por tamanho; o
    resto sai dos momentos. A tabela de queda do arquivo é a da ARM, conferida antes com a fórmula."""
    d, queda = _var(ds, "particle_size"), _var(ds, "fall_velocity_calculated")
    e, t = _na_grade(r.v["espectro"], sel), _na_grade(r.dura, sel)
    inteiro = np.isfinite(e).all(axis=(1, 2)) & (e >= 0).all(axis=(1, 2))
    por_tamanho = np.where(inteiro[:, None], np.nan_to_num(e).sum(axis=1), np.nan)
    nd = por_tamanho / (prot["instrumentos"]["parsivel2"]["area_m2"] * t[:, None] * queda * LARGURA_D)
    m = {k: (nd * LARGURA_D) @ d**k for k in range(1, 7)}
    choveu = (m[3] > 0) & (m[6] > 0)
    with np.errstate(divide="ignore", invalid="ignore"):
        lam = np.where(choveu, np.cbrt(120 * m[3] / m[6]), np.nan)
        dbz = np.where(m[6] > 0, 10 * np.log10(m[6]), np.nan)
    menor, maior = _extremos(np.nan_to_num(nd) > 0, d)
    campos = {"precip_rate": "chuva", "weather_code": "codigo", "equivalent_radar_reflectivity_ott": "dbz", "number_detected_particles": "particulas",
              "mor_visibility": "visibilidade", "snow_depth_intensity": "neve", "laserband_amplitude": "laser", "sensor_temperature": "temperatura",
              "heating_current": "corrente", "sensor_voltage": "tensao"}
    fora = {k: _na_grade(r.v[x], sel) for k, x in campos.items()}
    fora |= {f"qc_{k}": _qc_da_faixa(fora[k], faixa) for k, faixa in LIMITES["parsivel2"].items()}
    return fora | {
        "particle_size": MEIO_D, "class_size_width": LARGURA_D, "fall_velocity_calculated": queda_de_lhermitte(d),
        "raw_fall_velocity": MEIO_V, "raw_spectrum": e, "number_density_drops": nd, **{f"moment{k}": x for k, x in m.items()},
        "liquid_water_content": np.pi / 6 * m[3], "equivalent_radar_reflectivity": dbz, "slope_parameter": lam,
        "intercept_parameter": m[3] * lam**4 / 6, "median_volume_diameter": 3.67 / lam, "liquid_water_distribution_mean": 4 / lam,
        "diameter_min": menor, "diameter_max": maior}


def refazer_estacao(r: Registros, sel: np.ndarray, prot, ds) -> dict[str, np.ndarray]:
    g = {k: _na_grade(x, sel) for k, x in r.v.items()}
    fora = {"temp_mean": g["Temperatura"], "rh_mean": g["Umidade"], "atmos_pressure": g["Pressao"] / 10, "wspd_mean": g["Wind_Speed"],
            "wdir_mean": g["Wind_Direction"], "tbrg_precip_total": g["Chuva_Tot"], "tbrg_precip_rate": 60 * g["Chuva_Tot"]}
    return fora | {f"qc_{k}": _qc_da_faixa(fora[k], faixa) for k, faixa in LIMITES["met_campina"].items()}


REFAZER = {"rd80": refazer_rd80, "parsivel2": refazer_parsivel2, "met_campina": refazer_estacao, **OU.REFAZER}
# o campo que decide se há registro no minuto, e o que desempata dois registros iguais no horário
PRINCIPAL = {"rd80": ("sample_interval", "num_drop", "n"), "parsivel2": ("precip_rate", "raw_spectrum", "espectro"), "met_campina": ("temp_mean", "temp_mean", "Temperatura"),
             **OU.PRINCIPAL}
UNIDADES = {
    "rd80": {"rain_rate": "mm/h", "radar_reflectivity": "dBZ", "liq_water": "g/m^3", "energy_flux": "J/(m^2 h)", "slope_parameter": "1/mm",
             "distribution_intercept": "1/(m^3 mm)", "num_drop_density": "1/(m^3 mm)", "diam_max": "mm", "diam_min": "mm", "drop_avg_class": "mm",
             "delta_diam": "mm", "fall_velocity": "m/s", "sample_interval": "s", "rain_rate_dead_time_corrected": "mm/h"},
    "parsivel2": {"precip_rate": "mm/hr", "equivalent_radar_reflectivity_ott": "dBZ", "equivalent_radar_reflectivity": "dBZ", "mor_visibility": "m",
                  "sensor_temperature": "degC", "heating_current": "A", "sensor_voltage": "V", "particle_size": "mm", "class_size_width": "mm",
                  "raw_fall_velocity": "m/s", "fall_velocity_calculated": "m/s", "number_density_drops": "1/(m^3 mm)", "liquid_water_content": "mm^3/m^3",
                  "median_volume_diameter": "mm", "slope_parameter": "1/mm", "intercept_parameter": "1/(m^3 mm)", "snow_depth_intensity": "mm/hr"},
    "met_campina": {"temp_mean": "degC", "rh_mean": "%", "atmos_pressure": "kPa", "wspd_mean": "m/s", "wdir_mean": "degree",
                    "tbrg_precip_total": "mm", "tbrg_precip_rate": "mm/hr"}, **OU.UNIDADES}
DE_OUTRO = {"rd80": ("Parsivel",), "parsivel2": ("DISDRODATA", "Joss"), "met_campina": ("Parsivel", "DISDRODATA", "telegram"), **OU.DE_OUTRO}
# quando o relógio destes salta, dois registros disputam um passo da grade, e o primeiro fica no passo em que começou
PELO_COMECO = ("parsivel2", "ceilometro")
# quanto a tabela do arquivo pode se afastar da do auditor: o arredondamento de três casas
FOLGA_DA_TABELA = {"particle_size": 2e-3, "raw_fall_velocity": 1e-3, "fall_velocity_calculated": 2e-3, "range": 2e-3, "height": 2e-3}


# --------------------------------------------------------------------------
# as marcas do que as pessoas aceitaram
# --------------------------------------------------------------------------

# as causas em que o dado não serve; nas outras, ele pede cuidado
NAO_SERVE = {"surto", "falsa_chuva", "botao_de_teste", "mudo", "entupido", "basculadas_sem_chuva"}
# em que variáveis a marca tem de estar: as que dependem do que falhou. Relógio errado pega todas
DO_LASER = ["qc_precip_rate", "qc_weather_code", "qc_equivalent_radar_reflectivity_ott", "qc_number_detected_particles", "qc_mor_visibility",
            "qc_snow_depth_intensity"]
MARCADAS = {"rd80": {"": ["qc_number_detected_particles"]},
            "parsivel2": {"": DO_LASER, "relogio": [f"qc_{k}" for k in LIMITES["parsivel2"]], "incoerencia_interna": ["qc_precip_rate"]},
            "met_campina": {"": ["qc_tbrg_precip_total", "qc_tbrg_precip_rate"], "relogio": [f"qc_{k}" for k in LIMITES["met_campina"]]}}
PRAZO = pd.Timedelta(48, unit="h")                           # a rotina do gerador roda uma vez por dia


def dias_decididos(historico: list[dict], ap: str) -> dict[str, list[dict]]:
    """{AAAA-MM-DD: as respostas que contam para este dia}, na ordem. Uma resposta nova à mesma recomendação conta
    também nos dias de que só a antiga falava: ela a substitui inteira."""
    fora: dict[str, list[dict]] = {}
    falou: dict[str, set[str]] = {}
    for d in historico:
        if d["recomendacao"]["aparelho"] == ap:
            dias = falou.setdefault(d["id"], set())
            dias |= {f"{x:%Y-%m-%d}" for a, b in PC.trechos_da(d["recomendacao"])
                     for x in pd.date_range(pd.Timestamp(a).normalize(), pd.Timestamp(b) - pd.Timedelta(1, unit="min"), freq="D")}
            for x in dias:
                fora.setdefault(x, []).append(d)
    return fora


def _valem(respostas: list[dict], dia: pd.Timestamp) -> dict[str, tuple[dict, np.ndarray]]:
    """{número: (decisão aceita, os minutos dela no dia)}, minuto a minuto: cada resposta pinta por cima das de antes."""
    ultima = {d["id"]: i for i, d in enumerate(respostas)}
    agora: dict[str, tuple[dict, np.ndarray]] = {}
    t = dia + pd.to_timedelta(np.arange(MIN_DIA), unit="min")
    for i, d in enumerate(respostas):
        if ultima[d["id"]] != i:
            continue
        m = np.zeros(MIN_DIA, dtype=bool)
        for a, b in PC.trechos_da(d["recomendacao"]):
            if a[:10] <= f"{dia:%Y-%m-%d}" <= b[:10]:
                m |= np.asarray((t >= pd.Timestamp(a)) & (t < pd.Timestamp(b)))
        if d["resposta"] == "aceita":
            agora[d["id"]] = (d, m)
        else:
            agora = {k: (x, q & ~m) if x["recomendacao"]["causa"] == d["recomendacao"]["causa"] else (x, q) for k, (x, q) in agora.items()}
    return {k: v for k, v in agora.items() if v[1].any()}


def _bit_da_decisao(q, avaliacao: str) -> int:
    """O valor do bit que o próprio arquivo reserva para isso (0: não reserva)."""
    for n in range(1, 32):
        if "quality_decisions" in str(getattr(q, f"bit_{n}_description", "")) and getattr(q, f"bit_{n}_assessment", "") == avaliacao:
            return 1 << (n - 1)
    return 0


def _com_as_marcas(ap: str, ds, meu: dict[str, np.ndarray], valem: dict) -> dict[str, np.ndarray]:
    """Os qc que o arquivo devia ter, com estas decisões."""
    fora = {}
    for d, m in valem.values():
        causa = d["recomendacao"]["causa"]
        for nome in MARCADAS[ap].get(causa, MARCADAS[ap][""]):
            bit = _bit_da_decisao(ds[nome], "Bad" if causa in NAO_SERVE else "Indeterminate") if nome in ds.variables else 0
            fora[nome] = np.where(m, np.asarray(fora.get(nome, meu[nome])).astype(np.int64) | bit, fora.get(nome, meu[nome]))
    return fora


def _diz_de_quem(linha: str, d: dict) -> bool:
    return d["por"] in linha and d["quando_utc"][:10] in linha


def conferir_marcas(ap: str, dia: pd.Timestamp, ds, meu: dict[str, np.ndarray], respostas: list[dict], agora: pd.Timestamp) -> tuple[list[str], dict]:
    """Troca em `meu` os qc pelos que o arquivo devia ter depois do que as pessoas responderam. Devolve (problemas,
    o que anotar). Uma resposta de menos de dois dias pode não ter chegado ao arquivo: a rotina do gerador roda uma
    vez por dia. Aí o arquivo tem de estar como estava antes dela."""
    citadas = {x.split(":")[0]: x for x in str(getattr(ds, "quality_decisions", "")).splitlines() if re.match(r"R[0-9A-F]{6}: ", x)}
    todas = _valem(respostas, dia)
    onde = sorted({n for lista in MARCADAS[ap].values() for n in lista if n in ds.variables})
    sem_bit = [n for n in onde if not all(_bit_da_decisao(ds[n], x) for x in ("Bad", "Indeterminate"))]
    if not hasattr(ds, "quality_decisions") and len(sem_bit) == len(onde):
        return [], {"sem_onde_marcar": sorted(todas)} if todas else {}
    if sem_bit or not hasattr(ds, "quality_decisions"):
        return [f"falta {' e '.join([*(['o atributo quality_decisions'] if not hasattr(ds, 'quality_decisions') else []), *([f'o bit das decisões em {chr(44).join(sem_bit)}'] if sem_bit else [])])}"], {}
    for k in range(len(respostas), -1, -1):                  # como o arquivo estaria com as k primeiras respostas
        valem = _valem(respostas[:k], dia)
        certos = _com_as_marcas(ap, ds, meu, valem)
        base = {n: meu[n] for n in onde if n not in certos}
        if set(valem) == set(citadas) and all(_diz_de_quem(citadas[i], d) for i, (d, _) in valem.items()) \
                and not any(_diferem(_var(ds, n), x).any() for n, x in (base | certos).items()):
            meu |= certos
            faltam = respostas[k:]
            if not faltam:
                return [], {"marcas": sorted(valem)} if valem else {}
            velhas = [d for d in faltam if agora - pd.Timestamp(d["quando_utc"]) > PRAZO]
            if velhas:
                d = velhas[0]
                return [f"o arquivo ainda está como antes da decisão {d['id']} ({d['resposta']} por {d['por']} em {pd.Timestamp(d['quando_utc']):%d/%m/%Y})"], {}
            return [], {"marcas": sorted(valem), "a_caminho": sorted({d["id"] for d in faltam})}
    meu |= _com_as_marcas(ap, ds, meu, todas)
    if set(todas) == set(citadas):                           # a comparação das variáveis diz em que minutos a marca está errada
        return [f"o texto de quality_decisions sobre {i} não diz que foi {d['por']}, em {d['quando_utc'][:10]}" for i, (d, _) in sorted(todas.items())
                if not _diz_de_quem(citadas[i], d)], {}
    sobra, falta = sorted(set(citadas) - set(todas)), sorted(set(todas) - set(citadas))
    return ["o arquivo " + " e ".join([*([f"cita {', '.join(sobra)}, que ninguém aceitou para este dia"] if sobra else []),
                                       *([f"não cita {', '.join(falta)}, que foi aceita"] if falta else [])])], {}


# --------------------------------------------------------------------------
# o parecer de um arquivo
# --------------------------------------------------------------------------

def _diferem(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Quais minutos não são iguais. O NetCDF guarda reais de 32 bits: sete algarismos."""
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    vazio_a, vazio_b = np.isnan(a), np.isnan(b)
    with np.errstate(invalid="ignore"):
        longe = np.abs(a - b) > 2e-6 + 1e-6 * np.abs(b)
    d = (vazio_a != vazio_b) | (longe & ~vazio_a & ~vazio_b)
    return d.reshape(len(d), -1).any(axis=1) if d.ndim else d


def _escolher(ap: str, r: Registros, ds) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """O registro do bruto de cada minuto do arquivo (-1: nenhum), os registros que ficaram de fora e os
    minutos em que o arquivo tem dado e o bruto não. Dois registros podem cair no mesmo minuto (acerto do
    relógio): o arquivo diz qual entrou, por `time_bounds`, e aqui se confere se ele existe."""
    campo, tabela, meu = PRINCIPAL[ap]
    passo = OU.PASSO.get(ap, 60)
    principal = _var(ds, campo)
    tem = np.isfinite(principal.reshape(len(principal), -1)).any(axis=1)
    if ap == "rd80":                                         # um intervalo ilegível ainda é um registro
        tem |= np.isfinite(_var(ds, "num_drop")).any(axis=1)
    if ap == "met_campina" or ap in OU.APARELHOS:
        medidas = (campo,) if ap in FO.POR_MES else OU.LIMITES[ap] if ap in OU.APARELHOS else ("temp_mean", "rh_mean", "atmos_pressure", "wspd_mean", "tbrg_precip_total")
        tem = np.any([np.isfinite(_var(ds, k)) for k in medidas if k in ds.variables], axis=0)
    limites = _var(ds, "time_bounds")
    dele = _var(ds, tabela)
    sel = np.full(DIA_S // passo, -1)
    minuto = np.floor((r.inicio + passo / 2) / passo).astype(int)
    if ap in PELO_COMECO:
        minuto = np.floor(r.inicio / passo + 1e-9).astype(int)
    candidatos: dict[int, list[int]] = {}
    for i, k in enumerate(minuto):
        for q in (k, k + 1) if ap in PELO_COMECO else (k,):
            candidatos.setdefault(int(q), []).append(i)
    usados = np.zeros(len(r), dtype=bool)
    for k in np.nonzero(tem)[0]:
        c = candidatos.get(int(k), [])
        mesmos = [i for i in c if abs(r.inicio[i] - limites[k, 0]) < 0.5]
        if len(mesmos) > 1:                                  # linhas repetidas no bruto: a que tem o mesmo conteúdo
            iguais = [i for i in mesmos if not _diferem(np.ravel(dele[k])[None], np.ravel(r.v[meu][i])[None])[0]]
            mesmos = iguais or mesmos
        if mesmos:
            sel[k] = mesmos[0]
            usados[mesmos] = True
        elif c:                                              # o bruto tem o minuto, mas não com esse começo
            sel[k] = c[0]
            usados[c[0]] = True
    return sel, ~usados, tem & (sel < 0)


LONGO_S = 600


def _longos_de_fora(ap: str, dia: pd.Timestamp, r: Registros, fora: np.ndarray) -> list[dict]:
    """O Parsivel² que perde a comunicação continua medindo, e o primeiro telegrama depois traz a média da falha
    toda. O campo da duração para em 99.999 s (28 h); numa falha maior, o tempo certo é o que passou desde o
    telegrama anterior. Conferido em 2024 e 2026: a média vezes a falha inteira dá a chuva que o RD-80 mediu nela."""
    if ap != "parsivel2":
        return []
    achados = []
    for i in np.nonzero(fora & (r.dura > LONGO_S))[0]:
        fim = dia + pd.Timedelta(float(r.inicio[i] + r.dura[i]), unit="s")
        dura = float(r.dura[i])
        if dura >= 99999 and r.desde_o_anterior is not None and r.desde_o_anterior[i] > dura:
            dura = float(r.desde_o_anterior[i])
        achados.append({"de": f"{fim - pd.Timedelta(dura, unit='s'):%Y-%m-%d %H:%M}", "ate": f"{fim:%Y-%m-%d %H:%M}", "horas": round(dura / 3600, 1),
                        "mm": round(float(r.v["chuva"][i]) * dura / 3600, 1)})
    return achados


def _chuva_entre(saida: Path, ap: str, de: pd.Timestamp, ate: pd.Timestamp) -> tuple[float, float]:
    """(mm, fração do tempo com dado) do que está nos NetCDFs do aparelho entre dois momentos."""
    mm, com, total = 0.0, 0, max(1, int((ate - de).total_seconds() // 60))
    for dia, arq in arquivos_do_periodo(saida, ap, de.normalize(), ate.normalize()):
        with FO.abrir(arq) as ds:
            x = _var(ds, "rain_rate" if ap == "rd80" else "tbrg_precip_rate")
        i, j = (int(np.clip((t - dia).total_seconds() // 60, 0, MIN_DIA)) for t in (de, ate))
        mm, com = mm + float(np.nansum(x[i:j])) / 60, com + int(np.isfinite(x[i:j]).sum())
    return mm, com / total


def _dizer_os_longos(saida: Path, p: dict) -> None:
    """Junta ao parecer a chuva que ficou fora de qualquer arquivo e o que os vizinhos mediram no mesmo tempo."""
    for x in p.get("fora_dos_arquivos", []):
        if x["mm"] < 0.5:                                    # zero não prova seca: se faltou energia, ele recomeça do zero
            continue
        de, ate = pd.Timestamp(x["de"]), pd.Timestamp(x["ate"])
        partes = []
        for ap, nome in (("rd80", "o RD-80"), ("met_campina", "o pluviômetro")):
            mm, com = _chuva_entre(saida, ap, de, ate)
            x[ap] = {"mm": round(mm, 1), "com_dado": round(com, 2)}
            partes.append(f"{nome} marcou {_pt(round(mm, 1))} mm" + ("" if com > 0.9 else f", com dado em {com:.0%} do tempo") if com > 0.05 else f"{nome} estava sem dado")
        p["avisos"].append(f"o Parsivel² ficou {x['horas']:.0f} h sem mandar dado, até {ate:%d/%m %H:%M}, e o registro que fecha a falha diz {_pt(x['mm'])} mm. "
                           f"Essa chuva não está em nenhum arquivo dele; no mesmo tempo, {' e '.join(partes)}")


def conferir(ap: str, dia: pd.Timestamp, arquivo: Path, r: Registros, prot, respostas: list[dict] | None = None, agora: pd.Timestamp | None = None) -> dict:
    """O parecer de um NetCDF contra o bruto e contra o que as pessoas decidiram (`respostas`, as que falam deste
    dia). Não recebe nada do que o gerador concluiu."""
    problemas: list[str] = []
    avisos: list[str] = []
    passo = OU.PASSO.get(ap, 60)
    n_passos = DIA_S // passo
    with FO.abrir(arquivo) as ds:
        esperado = REFAZER[ap]
        nomes = set(ds.variables)
        base = pd.Timestamp(int(np.asarray(ds["base_time"][...])), unit="s")
        if f"{dia:%Y%m%d}" not in arquivo.name or base != dia:
            problemas.append(f"o arquivo se chama {arquivo.name} e diz que começa em {base:%d/%m/%Y %H:%M}")
        t = np.asarray(ds["time"][:], dtype=float)
        if len(t) != n_passos or not np.array_equal(t, float(passo) * np.arange(n_passos)):
            certa = "de um registro por minuto das 00:00 às 23:59" if passo == 60 else f"de um registro a cada {passo // 60} minutos"
            return _fecha(ap, dia, arquivo, [*problemas, f"a grade não é {certa} ({len(t)} passos)"], avisos)
        sel, sobra, inventado = _escolher(ap, r, ds)
        meu = esperado(r, sel, prot, ds)
        com = sel >= 0
        inicio, dura = _na_grade(r.inicio, sel), _na_grade(r.dura, sel)
        valida = com & (dura > 0)
        meu["time_offset"] = t
        meu["time_bounds"] = np.where(valida[:, None], np.c_[inicio, inicio + dura], np.c_[t, t + passo])
        agora = agora if agora is not None else pd.Timestamp(datetime.now(timezone.utc)).tz_localize(None)
        das_marcas, marcas = conferir_marcas(ap, dia, ds, meu, respostas or [], agora) if ap in MARCADAS else ([], {})
        problemas += das_marcas
        # 1. os minutos
        if inventado.any():
            problemas.append(f"{int(inventado.sum())} {_passos(ap)} têm dado no arquivo e não no bruto (o primeiro às {_hora(int(np.nonzero(inventado)[0][0]), passo)})")
        faltou = sobra & (r.dura == passo)
        minuto = np.floor((r.inicio + (0 if ap == "parsivel2" else passo / 2)) / passo).astype(int)
        cheio = {int(k) for k in np.nonzero(com)[0]}
        perdidos = sorted({int(k) for k in minuto[faltou] if 0 <= k < n_passos and int(k) not in cheio})
        if perdidos:
            problemas.append(f"{len(perdidos)} {_passos(ap)} do bruto não estão no arquivo (o primeiro às {_hora(perdidos[0], passo)})")
        longos = _longos_de_fora(ap, dia, r, sobra)
        mesma_hora = sobra & (r.dura <= LONGO_S) & np.isin(r.inicio, r.inicio[~sobra])
        if mesma_hora.any():
            k = int(minuto[np.flatnonzero(mesma_hora)[0]])
            n = int(mesma_hora.sum())
            avisos.append(f"{n} horário{'s vêm' if n > 1 else ' vem'} mais de uma vez no bruto, com valores diferentes (às {_hora(k, passo)}), e o arquivo guarda um deles")
        repetidos = int(sum(int(k) in cheio for k in minuto[sobra & ~mesma_hora & (r.dura <= LONGO_S)]))
        if repetidos:
            avisos.append(f"{repetidos} registro{'s' if repetidos > 1 else ''} do bruto {'caíram' if repetidos > 1 else 'caiu'} num "
                          f"{'minuto' if passo == 60 else 'passo'} que já tinha outro, e a grade guarda um")
        # 2. cada variável
        conferidas, diferentes = 0, {}
        for nome in sorted(nomes & set(meu)):
            a, b = _var(ds, nome), np.asarray(meu[nome], dtype=float)
            if a.shape != b.shape:
                problemas.append(f"{nome} tem o formato {a.shape}, e devia ter {b.shape}")
                continue
            conferidas += 1
            if a.ndim == 0 or len(a) != n_passos:            # tabela de classes, alturas ou um valor só
                longe = np.where(np.isnan(a) != np.isnan(b), np.inf, np.nan_to_num(np.abs(a - b)))
                if longe.max() > FOLGA_DA_TABELA.get(nome, 1e-5):
                    problemas.append(f"a tabela {nome} não é a do {'manual' if ap in APARELHOS else 'bruto'} (diferença de até {_pt(float(longe.max()))})")
                continue
            d = _diferem(a, b) & ~inventado
            if d.any():
                k = int(np.nonzero(d)[0][0])
                x, y = np.ravel(a[k]), np.ravel(b[k])
                j = int(np.nonzero(_diferem(x, y))[0][0])
                diferentes[nome] = {"minutos": int(d.sum()), "primeiro": _hora(k, passo), "no_arquivo": float(x[j]), "refeito": float(y[j])}
        for nome, x in diferentes.items():
            problemas.append(f"{nome} difere em {x['minutos']} {_passos(ap)} (às {x['primeiro']}: {_pt(x['no_arquivo'])} no arquivo e {_pt(x['refeito'])} refeito)")
        for nome, x in LUGAR.items():
            if nome in nomes:
                conferidas += 1
                if abs(float(np.asarray(ds[nome][...])) - x) > 1e-5 * max(1, abs(x)):
                    problemas.append(f"{nome} é {_pt(float(np.asarray(ds[nome][...])))}, e o sítio fica em {_pt(x)}")
        conferidas += 2                                      # base_time e time, já vistos
        faltam = sorted(set(meu) - nomes)
        if faltam:
            problemas.append(f"faltam no arquivo: {', '.join(faltam)}")
        estranhas = sorted(nomes - set(meu) - set(LUGAR) - {"base_time", "time"})
        if estranhas:
            avisos.append(f"variáveis que o auditor não sabe conferir: {', '.join(estranhas)}")
        for nome, u in UNIDADES[ap].items():
            if nome in nomes and str(getattr(ds[nome], "units", "")) != u:
                problemas.append(f"a unidade de {nome} é {getattr(ds[nome], 'units', '(nenhuma)')}, e devia ser {u}")
        for nome, faixa in LIMITES.get(ap, {}).items():
            if nome in nomes and hasattr(ds[nome], "valid_max") and not np.allclose([float(ds[nome].valid_min), float(ds[nome].valid_max)], faixa, rtol=1e-6):
                avisos.append(f"o arquivo diz que {nome} vai de {_pt(float(ds[nome].valid_min))} a {_pt(float(ds[nome].valid_max))}, e o manual, de {_pt(faixa[0])} a {_pt(faixa[1])}")
        # o texto também: um arquivo não pode explicar o tempo ou uma medida pelo aparelho do lado
        for nome, v in ds.variables.items():
            if any(x in str(v.getncattr(k)) for k in v.ncattrs() for x in DE_OUTRO[ap]):
                avisos.append(f"o texto de {nome} fala de outro aparelho")
        # 3. o que o próprio aparelho calculou, que não passou por nenhum dos dois agentes
        if ap == "rd80" and com.any():
            ri, ra = _na_grade(r.v["RI"], sel), _na_grade(r.v["RA"], sel)
            chuva = _var(ds, "rain_rate")
            with np.errstate(invalid="ignore"):              # impresso com quatro casas
                longe = np.abs(chuva - ri) > np.maximum(2e-4, 0.002 * ri)
            if longe.any():
                problemas.append(f"a chuva difere da que o aparelho calculou em {int(longe.sum())} minutos (a primeira às {_hora(int(np.nonzero(longe)[0][0]))})")
            meu_total, total = float(np.nansum(chuva * dura / 3600)), float(np.nansum(ra))
            if abs(meu_total - total) > 0.02 + 0.005 * total:
                problemas.append(f"o dia soma {_pt(meu_total)} mm no arquivo e {_pt(total)} mm no aparelho")
        if ap == "parsivel2" and com.any():
            soma, dele = np.nansum(_na_grade(r.v["espectro"], sel), axis=(1, 2)), _na_grade(r.v["particulas"], sel)
            if (n := int((com & np.isfinite(dele) & (soma != dele)).sum())):
                avisos.append(f"em {n} minutos o espectro do telegrama não soma o número de partículas que o aparelho diz")
            serial = set(str(getattr(ds, "serial_number", "")).replace(" ", "").split(",")) - {""}
            if r.serial and serial != r.serial:
                problemas.append(f"o número de série é {', '.join(sorted(serial)) or '(nenhum)'} no arquivo e {', '.join(sorted(r.serial))} no telegrama")
        if ap != "parsivel2" and r.serial:                   # aqui o atributo traz também o modelo: 16840 (Campbell CR800 logger)
            diz = str(getattr(ds, "serial_number", ""))
            if set(re.findall(r"(?:CFGDS)?\d{3,}(?= \(|,|$)", diz)) != r.serial:
                problemas.append(f"o número de série é {diz or '(nenhum)'} no arquivo e {', '.join(sorted(r.serial))} no bruto")
        mais = {}
        if ap in OU.APARELHOS:
            problemas += _o_resto_dos_outros(ap, dia, ds, r, sel, mais, avisos)
        else:
            mm = {"rd80": "rain_rate", "parsivel2": "precip_rate", "met_campina": "tbrg_precip_rate"}[ap]
            b = _var(ds, "time_bounds")
            mais["chuva_mm"] = round(float(np.nansum(_var(ds, mm) * (b[:, 1] - b[:, 0]) / 3600)), 3)
    return _fecha(ap, dia, arquivo, problemas, avisos, minutos=int(com.sum()), variaveis=conferidas, **mais,
                  **({"fora_dos_arquivos": longos} if longos else {}), **marcas)


def _passos(ap: str) -> str:
    """Como chamar as linhas da grade: minutos, ou passos de tantos minutos."""
    passo = OU.PASSO.get(ap, 60)
    return "minutos" if passo == 60 else f"passos de {passo // 60} min" if passo > 60 else f"registros de {passo} s"


def _o_resto_dos_outros(ap: str, dia: pd.Timestamp, ds, r: Registros, sel: np.ndarray, mais: dict, avisos: list[str]) -> list[str]:
    """O que só existe no Picarro, no MAAP, no campo elétrico e no GNSS: as contas que têm de fechar entre as grandezas do
    arquivo, e duas coisas que ele diz de si (de quanto em quanto tempo mede e o acerto do relógio)."""
    usa = OU.PARA_AS_CONTAS[ap]
    if not all(k in ds.variables for k in usa):              # já foi dito que faltam
        return []
    mais["contas"], problemas, estranhas = OU.contas(ap, dia, {k: _var(ds, k) for k in usa}, _var(ds, "time_bounds"), r, sel)
    avisos += estranhas
    for nome, certo in zip(("sampling_interval", "averaging_interval"), OU.INTERVALOS[ap]):
        if (tem := str(getattr(ds, nome, "(nada)"))) != certo:
            problemas.append(f"{nome} diz {tem}, e devia dizer {certo}")
    if "altitude" in r.fixas and not (tem := str(getattr(ds, "configured_altitude", "(nada)"))).startswith(f"{r.fixas['altitude']} m "):
        problemas.append(f"configured_altitude diz {tem.partition('.')[0]}, e o aparelho estava configurado com {r.fixas['altitude']} m")
    if r.relogio_min is not None:
        m = re.match(r"(-?\d+(?:\.\d+)?) minutes", str(getattr(ds, "clock_offset", "")))
        if not m or abs(float(m[1]) - r.relogio_min) > 0.06:
            problemas.append(f"clock_offset {'diz ' + m[1] + ' min' if m else 'não diz a diferença dos relógios'}, e o relógio do aparelho está a "
                             f"{_pt(round(r.relogio_min, 1))} min do relógio do computador")
    return problemas


def _fecha(ap: str, dia: pd.Timestamp, arquivo: Path, problemas: list[str], avisos: list[str], **mais) -> dict:
    return {"aparelho": ap, "dia": f"{dia:%Y-%m-%d}", "parecer": ERRADO if problemas else CERTO, "netcdf": arquivo.name,
            "sha256": hashlib.sha256(arquivo.read_bytes()).hexdigest(), "problemas": problemas, "avisos": avisos, **mais}


# --------------------------------------------------------------------------
# a rodada de todo dia
# --------------------------------------------------------------------------

LEITORES = {"rd80": ler_rd80, "met_campina": ler_estacao, **OU.LEITORES}


def _chave(ap: str, dia: pd.Timestamp | str) -> str:
    return f"{ap}|{dia if isinstance(dia, str) else f'{dia:%Y-%m-%d}'}"


def ler_livro(saida: str | Path) -> dict:
    """O que já foi auditado: {"rd80|2026-12-22": parecer}."""
    p = Path(saida) / "validacao" / "auditoria.json"
    return json.loads(p.read_text(encoding="utf-8")).get("dias", {}) if p.exists() else {}


def _citados(arquivo: Path) -> dict[str, str]:
    """Os brutos que o NetCDF diz que usou, com o SHA-256 de cada um."""
    with FO.abrir(arquivo) as ds:
        try:
            return dict(json.loads(ds.input_sha256))
        except (AttributeError, ValueError, TypeError):
            return {}


def _resumo_das(respostas: list[dict]) -> str:
    """O que as pessoas responderam sobre um dia, numa linha: se mudar, o dia é auditado de novo."""
    return "; ".join(f"{d['id']} {d['resposta']} por {d['por']} em {d['quando_utc']}" for d in respostas)


class Auditoria:
    """Uma rodada. `servidor` e `copia` são de onde sai o bruto, nesta ordem."""

    def __init__(self, saida: str | Path, prot, servidor=None, copia: FO.Copia | None = None, log=print):
        self.saida, self.prot, self.log = Path(saida), prot, log
        self.decididos = {ap: dias_decididos(PC.ler_historico(self.saida / "validacao"), ap) for ap in AUDITADOS}
        self.fontes = [f for f in (servidor, copia) if f is not None]
        self.caiu: str = ""                                  # por que o servidor saiu da rodada
        self._indices: dict[tuple[str, str], FO.Indice] = {}
        self._guardado: dict[str, tuple[bytes, str]] = {}    # os últimos arquivos lidos: um serve a dois dias

    def _indice(self, fonte, ap: str, dia: pd.Timestamp) -> FO.Indice:
        quando = f" {dia:%Y-%m-%d}" if ap == "picarro" else f" {dia:%Y-%m}" if ap in FO.POR_MES else ""      # uma pasta por dia, ou por mês
        k = (fonte.nome, ap + quando)
        if k not in self._indices:
            self._indices[k] = FO.Indice(ap, fonte.listar(ap, dia))
        return self._indices[k]

    def _baixar(self, ap: str, dia: pd.Timestamp, citados: dict[str, str]) -> tuple[dict[str, bytes], str]:
        """({arquivo: conteúdo}, de onde veio). Troca de fonte se o servidor não responder."""
        for fonte in list(self.fontes):
            try:
                nomes = self._indice(fonte, ap, dia).do_dia(dia)
                if ap == "parsivel2" and citados and not set(citados) & set(nomes):
                    nomes = sorted(citados)                  # o dia veio do arquivo diário da curadoria
                guardado = {n: self._guardado[n] for n in nomes if n in self._guardado and self._guardado[n][1] == fonte.nome}
                novo = {n: (guardado[n][0] if n in guardado else fonte.ler(ap, n), fonte.nome) for n in nomes}
                self._guardado = novo
                return {n: b for n, (b, _) in novo.items()}, fonte.nome
            except FO.SemServidor as e:
                if fonte.nome != "servidor":
                    raise
                if "não está no servidor" in str(e):         # só este arquivo; o servidor continua valendo
                    self.log(f"[auditor] {e}")
                    continue
                self.caiu = str(e)
                self.fontes = [f for f in self.fontes if f is not fonte]
                self.log(f"[auditor] {e}; sigo com a cópia do gerador")
        raise FO.SemServidor(self.caiu or "nenhuma fonte tem o arquivo bruto")

    def _ler(self, ap: str, dias: dict[pd.Timestamp, Path | None]) -> Iterator[tuple[pd.Timestamp, Registros | None, dict]]:
        """(dia, registros do bruto, de onde vieram). O Parsivel² vem em blocos, e os dias de um bloco saem juntos."""
        if ap != "parsivel2":
            for dia, arq in dias.items():
                citados = _citados(arq) if arq else {}
                try:
                    textos, de = self._baixar(ap, dia, citados)
                except FO.SemServidor as e:
                    yield dia, None, {"erro": str(e)}
                    continue
                yield dia, LEITORES[ap](textos, dia, set(citados) or None), self._origem(textos, de, citados)
            return
        # os blocos do logger vão numa passada só, na ordem; cada arquivo diário da curadoria, na dele
        juntos: dict[tuple, tuple[dict[str, bytes], dict]] = {}
        for dia, arq in dias.items():
            citados = _citados(arq) if arq else {}
            try:
                textos, de = self._baixar(ap, dia, citados)
            except FO.SemServidor as e:
                yield dia, None, {"erro": str(e)}
                continue
            chave = ("blocos",) if all(n.lower().endswith(".gz") for n in textos) else tuple(sorted(textos))
            arquivos, origem = juntos.setdefault(chave, ({}, {}))
            arquivos |= textos
            origem[dia] = self._origem(textos, de, citados)
        for arquivos, origem in juntos.values():
            falta = set(origem)
            for dia, r in ler_parsivel2((arquivos[n] for n in sorted(arquivos)), set(origem)):
                falta.discard(dia)
                yield dia, r, origem[dia]
            for dia in sorted(falta):
                yield dia, Registros(np.zeros(0), np.zeros(0), {}), origem[dia]

    @staticmethod
    def _origem(textos: dict[str, bytes], de: str, citados: dict[str, str]) -> dict:
        meus = {n: hashlib.sha256(b).hexdigest() for n, b in textos.items()}
        dele = {n: citados.get(n.rsplit("/", 1)[-1]) for n in meus}                         # o NetCDF cita só o nome, sem a pasta do mês
        return {"fonte": de, "arquivos": len(textos), "mesma_assinatura": sum(dele[n] == h for n, h in meus.items()),
                "mudaram": sorted(n for n, h in meus.items() if dele[n] not in (None, h))}

    def dia_a_dia(self, ap: str, dias: list[pd.Timestamp]) -> list[dict]:
        arquivos = dict(arquivos_do_periodo(self.saida, ap, min(dias), max(dias))) if dias else {}
        fora = []
        for dia, r, origem in self._ler(ap, {d: arquivos.get(d) for d in dias}):
            arq = arquivos.get(dia)
            if r is None:
                p = {"aparelho": ap, "dia": f"{dia:%Y-%m-%d}", "parecer": SEM_CONFERIR, "netcdf": arq.name if arq else None, "problemas": [],
                     "avisos": [origem["erro"]]}
            elif arq is None:
                p = self._sem_netcdf(ap, dia, r)
            elif not len(r):
                p = _fecha(ap, dia, arq, ["o arquivo existe, e o bruto não tem nenhum registro deste dia"], [])
            else:
                respostas = self.decididos[ap].get(f"{dia:%Y-%m-%d}", [])
                p = conferir(ap, dia, arq, r, self.prot, respostas)
                p["decisoes"] = _resumo_das([d for d in respostas if d["id"] not in p.get("a_caminho", [])])
            if origem.get("mudaram"):
                p["avisos"].append(f"{len(origem['mudaram'])} arquivo(s) do servidor não são mais os que o NetCDF diz que usou ({origem['mudaram'][0]})")
            _dizer_os_longos(self.saida, p)
            p["bruto"] = {k: v for k, v in origem.items() if k in ("fonte", "arquivos", "mesma_assinatura")}
            p["auditado_em"], p["auditor"] = f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S}", VERSAO
            self.log(f"[auditor] {NOME[ap]}, {dia:%d/%m/%Y}: {frase(p)}")
            fora.append(p)
        return fora

    def _sem_netcdf(self, ap: str, dia: pd.Timestamp, r: Registros) -> dict:
        p = {"aparelho": ap, "dia": f"{dia:%Y-%m-%d}", "parecer": SEM_DADO, "netcdf": None, "problemas": [], "avisos": []}
        if longos := _longos_de_fora(ap, dia, r, np.ones(len(r), dtype=bool)):
            p["fora_dos_arquivos"] = longos
        if (r.dura <= LONGO_S).any():
            p["parecer"] = SEM_NETCDF
            p["problemas"] = [f"o servidor tem {len(r)} registros deste dia, e não há NetCDF"
                              + (", só um reprovado" if list((self.saida / ap / "reprovados").glob(f"*{dia:%Y%m%d}*")) else "")]
        return p


def frase(p: dict) -> str:
    """O parecer numa linha."""
    if p["parecer"] == CERTO:
        b = p.get("bruto") or {}
        de = f"{b.get('arquivos', 0)} arquivo(s) do servidor" if b.get("fonte") == "servidor" else "a cópia do gerador, sem passar pelo servidor"
        return f"confere com {de}: {p['minutos']} {_passos(p['aparelho'])} e {p['variaveis']} variáveis iguais"
    if p["parecer"] == ERRADO:
        return "NÃO confere: " + "; ".join(p["problemas"][:3]) + (f"; e mais {len(p['problemas']) - 3}" if len(p["problemas"]) > 3 else "")
    return "; ".join([p["parecer"], *p["problemas"], *(p["avisos"][:1] if p["parecer"] == SEM_CONFERIR else [])])


def pendentes(saida: str | Path, ap: str, livro: dict, de: pd.Timestamp, ate: pd.Timestamp, tudo: bool = False,
              serve_a_copia: bool = False, decididos: dict[str, list[dict]] | None = None) -> list[pd.Timestamp]:
    """Os dias a auditar no período: os que nunca foram, os que o gerador refez depois, os que não
    fecharam da última vez, aqueles em que as pessoas decidiram algo desde então e, se há servidor, os
    conferidos só com a cópia do gerador."""
    arquivos = dict(arquivos_do_periodo(saida, ap, de, ate))
    fora = []
    for dia in pd.date_range(de, ate, freq="D"):
        p, arq = livro.get(_chave(ap, dia)), arquivos.get(dia)
        if not tudo and p and p["parecer"] == CERTO and arq is not None and (serve_a_copia or (p.get("bruto") or {}).get("fonte") == "servidor") \
                and p.get("decisoes", "") == _resumo_das((decididos or {}).get(f"{dia:%Y-%m-%d}", [])) \
                and p.get("sha256") == hashlib.sha256(arq.read_bytes()).hexdigest():
            continue
        fora.append(dia)
    return fora


def dos_que_ficam_fora_da_rotina(saida: str | Path, ap: str, livro: dict, dias: list[pd.Timestamp], antigos: bool) -> list[pd.Timestamp]:
    """No Picarro, no MAAP, no campo elétrico e no GNSS, que ninguém é obrigado a gerar: dos `dias` pendentes, os que têm NetCDF e
    os que ficaram no meio de dois que têm. `antigos`: também os arquivos novos ou refeitos de qualquer data, porque
    o bruto desses aparelhos chega ao servidor com semanas de atraso."""
    arquivos = dict(arquivos_do_periodo(saida, ap, pd.Timestamp("1990-01-01"), pd.Timestamp("2100-01-01")))
    perto = [d for d in dias if d in arquivos]
    fora = {d for d in dias if perto and min(perto) <= d <= max(perto)}
    if antigos:
        for dia, arq in arquivos.items():
            p = livro.get(_chave(ap, dia))
            if p is None or p["parecer"] != CERTO or p.get("sha256") != hashlib.sha256(arq.read_bytes()).hexdigest():
                fora.add(dia)
    return sorted(fora)


def pelas_decisoes(saida: str | Path, ap: str, livro: dict, decididos: dict[str, list[dict]]) -> list[pd.Timestamp]:
    """Os dias de qualquer época em que as pessoas decidiram algo desde a última auditoria, ou cujo arquivo o
    gerador refez por isso."""
    dias = {pd.Timestamp(d) for d in decididos} | {pd.Timestamp(p["dia"]) for p in livro.values() if p["aparelho"] == ap and p.get("decisoes")}
    if not dias:
        return []
    fora = []
    for dia, arq in arquivos_do_periodo(saida, ap, min(dias), max(dias)):
        p = livro.get(_chave(ap, dia))
        if dia in dias and (p is None or p["parecer"] == SEM_CONFERIR or p.get("decisoes", "") != _resumo_das(decididos.get(f"{dia:%Y-%m-%d}", []))
                            or p.get("sha256") != hashlib.sha256(arq.read_bytes()).hexdigest()):
            fora.append(dia)
    return fora


def chuva_recente(saida: str | Path, ate: pd.Timestamp, prot, dias: int = 30) -> dict:
    """O agente validador nos últimos `dias`, na memória: quem ficou sozinho em cada evento de chuva. É o que
    mostra um pluviômetro entupido no dia seguinte, e não só na rodada do mês."""
    from geracao_netcdf.validacao.agente import Agente, limpo
    a = Agente(saida, ate - pd.Timedelta(dias - 1, unit="D"), ate, prot, None, log=lambda *_: None)
    a.rodar()
    if "erro" in a.r:
        return {}
    casos = [c for c in a.casos if c.situacao in ("concordam", "limite", "divergem")]
    return limpo({"de": f"{a.de:%Y-%m-%d}", "ate": f"{a.ate:%Y-%m-%d}", "comparados": len(casos),
                  "suspeitos": [{k: getattr(c, k) for k in ("id", "inicio", "fim", "mm", "suspeito", "causa", "confianca")} for c in casos if c.suspeito],
                  "recomendacoes": [{k: x[k] for k in ("id", "aparelho", "de", "ate", "causa", "o_que_fazer", "motivo") if k in x} for x in a.recs]})


def discordancias(saida: str | Path, pareceres: list[dict]) -> list[str]:
    """O que o gerador anotou sobre os mesmos dias, lido só depois que o parecer foi gravado."""
    p = Path(saida) / "estado.json"
    if not p.exists():
        return ["o gerador não deixou anotações nesta pasta"]
    livro = json.loads(p.read_text(encoding="utf-8")).get("dias", {})
    fora = []
    for x in pareceres:
        dele = livro.get(x["aparelho"], {}).get(x["dia"])
        quem = f"{NOME[x['aparelho']]}, {pd.Timestamp(x['dia']):%d/%m/%Y}"
        if x["parecer"] == SEM_CONFERIR:
            continue
        if dele is None:
            if x["parecer"] != SEM_DADO:
                fora.append(f"{quem}: o gerador não tem anotação deste dia, e o auditor diz: {x['parecer']}")
            continue
        alertas = [a["mensagem"] for a in dele.get("achados", []) if a.get("nivel") == "alerta"]
        if x["parecer"] in (ERRADO, SEM_NETCDF) and not alertas:
            fora.append(f"{quem}: o gerador não viu problema, e o auditor viu ({x['problemas'][0]})")
        elif x["parecer"] == CERTO and dele.get("passos_com_dado") not in (None, x["minutos"]):
            fora.append(f"{quem}: o gerador diz {dele['passos_com_dado']} {_passos(x['aparelho'])} com dado, e o auditor contou {x['minutos']}")
        elif x["parecer"] == SEM_DADO and dele.get("passos_com_dado"):
            fora.append(f"{quem}: o gerador diz {dele['passos_com_dado']} {_passos(x['aparelho'])} com dado, e o auditor não achou nenhum no servidor")
    return fora


def resumo(r: dict) -> str:
    """A rodada em uma ou duas frases."""
    c = {k: [p for p in r["pareceres"] if p["parecer"] == k] for k in (CERTO, ERRADO, SEM_NETCDF, SEM_CONFERIR)}
    com = len(c[CERTO]) + len(c[ERRADO]) + len(c[SEM_NETCDF])
    if not com and not c[SEM_CONFERIR]:
        return "Nada novo para auditar."
    partes = [f"{len(c[CERTO])} de {com} arquivos conferem com o bruto" if com else ""]
    if c[SEM_NETCDF]:
        partes.append(f"{len(c[SEM_NETCDF])} dia(s) com dado no servidor não têm NetCDF")
    if c[SEM_CONFERIR]:
        partes.append(f"{len(c[SEM_CONFERIR])} dia(s) não deu para conferir")
    texto = "; ".join(x for x in partes if x) + "."
    return texto[0].upper() + texto[1:]


def _sobre_as_decisoes(livro: dict) -> list[str]:
    """Onde está a marca do que as pessoas aceitaram, e onde ainda não está."""
    por: dict[tuple[str, str, str], list[str]] = {}
    for p in livro.values():
        for campo in ("marcas", "a_caminho", "sem_onde_marcar"):
            for x in p.get(campo, []) if p["parecer"] == CERTO else []:
                por.setdefault((campo, p["aparelho"], x), []).append(p["dia"])
    if not por:
        return []
    diz = {"marcas": "a marca está em {n}, nos minutos certos", "a_caminho": "a marca ainda não chegou a {n}; a rotina do gerador a põe na próxima rodada, ou atto-campina --aplicar-decisoes, agora",
           "sem_onde_marcar": "a marca não está em {n}, porque o arquivo não tem o bit"}
    linhas = []
    for (campo, ap, x), dias in sorted(por.items(), key=lambda t: (t[0][1], t[0][2], t[0][0])):
        n = f"{len(dias)} arquivo{'s' if len(dias) > 1 else ''}, de {pd.Timestamp(min(dias)):%d/%m/%Y}" + (f" a {pd.Timestamp(max(dias)):%d/%m/%Y}" if len(dias) > 1 else "")
        linhas.append(f"- {x}, {NOME[ap]}: {diz[campo].format(n=n)}")
    return ["## O que as pessoas decidiram", "", *linhas, ""]


def markdown(r: dict, livro: dict, prot, desacordos: list[str]) -> str:
    de, ate = (f"{pd.Timestamp(r[k]):%d/%m/%Y}" for k in ("de", "ate"))
    ruins = [p for p in r["pareceres"] if p["parecer"] in (ERRADO, SEM_NETCDF, SEM_CONFERIR)]
    linhas = [f"# Auditoria do segundo agente, {de} a {ate}", "",
              f"Feita em {r['quando_utc']} UTC por um agente que não usa o código, a cópia do bruto nem as anotações do que gera os arquivos.", "",
              f"**{resumo(r)}**", ""]
    if ruins:
        linhas += ["## O que não fechou", "", *[f"- {NOME[p['aparelho']]}, {pd.Timestamp(p['dia']):%d/%m/%Y}: {frase(p)}" for p in ruins], ""]
    ch = r.get("chuva") or {}
    if ch:
        linhas += [f"## Chuva de {pd.Timestamp(ch['de']):%d/%m} a {pd.Timestamp(ch['ate']):%d/%m/%Y}", ""]
        if ch["suspeitos"]:
            from geracao_netcdf.validacao.investigacao import CAUSAS
            linhas += [f"Dos {ch['comparados']} eventos com mais de um aparelho, em {len(ch['suspeitos'])} um deles ficou longe dos outros:", "",
                       *[f"- {pd.Timestamp(c['inicio']):%d/%m/%Y %H:%M} UTC: {prot.nome(c['suspeito'])}, {CAUSAS[c['causa']]}" for c in ch["suspeitos"]], ""]
        else:
            linhas += [f"{ch['comparados']} eventos com mais de um aparelho, e nenhum deles longe dos outros." if ch["comparados"] else
                       "Nenhum evento de 1 mm ou mais medido por mais de um aparelho.", ""]
    avisos = [f"- {NOME[p['aparelho']]}, {pd.Timestamp(p['dia']):%d/%m/%Y}: {a}" for p in r["pareceres"] if p["parecer"] in (CERTO, SEM_DADO) for a in p["avisos"]]
    if avisos:
        linhas += ["## Para saber", "", *avisos[:20], *([f"- e mais {len(avisos) - 20}"] if len(avisos) > 20 else []), ""]
    linhas += _sobre_as_decisoes(livro)
    aps = [a for a in AUDITADOS if any(k.startswith(f"{a}|") for k in livro)]
    dias = sorted({k.split("|")[1] for k in livro}, reverse=True)[:30]
    if dias:
        linhas += ["## Dia a dia", "", "| Dia | " + " | ".join(NOME[a] for a in aps) + " |", "|---|" + "---|" * len(aps),
                   *[f"| {pd.Timestamp(d):%d/%m/%Y} | " + " | ".join((livro.get(_chave(a, d)) or {}).get("parecer", "") for a in aps) + " |" for d in dias], ""]
    linhas += ["## Onde os dois agentes discordam", "", "As anotações do gerador só foram abertas depois que o parecer acima estava gravado.", "",
               *([f"- {x}" for x in desacordos] or ["Em nada."]), ""]
    return "\n".join(linhas)


def rodar(saida: str | Path, dados: str | Path | None, de, ate, prot, servidor=None, aparelhos=None, tudo: bool = False, chuva: bool = True,
          log=print, antigos: bool = False) -> dict:
    """A rodada inteira. Grava o parecer antes de abrir qualquer anotação do gerador. `antigos`: vê também os dias
    de fora do período em que as pessoas decidiram algo desde a última auditoria."""
    saida, pasta = Path(saida), Path(saida) / "validacao"
    de, ate = pd.Timestamp(de).normalize(), pd.Timestamp(ate).normalize()
    pedidos = set(aparelhos or ())
    aparelhos = aparelhos or [a for a in AUDITADOS if (saida / a).is_dir()]
    livro = ler_livro(saida)
    a = Auditoria(saida, prot, servidor, FO.Copia(dados) if dados else None, log)
    pareceres = []
    for ap in aparelhos:
        dias = set(pendentes(saida, ap, livro, de, ate, tudo, servidor is None, a.decididos[ap]))
        if ap in OU.APARELHOS and ap not in pedidos:
            dias = set(dos_que_ficam_fora_da_rotina(saida, ap, livro, sorted(dias), antigos))
        elif antigos:
            dias |= set(pelas_decisoes(saida, ap, livro, a.decididos[ap]))
        if dias:
            pareceres += a.dia_a_dia(ap, sorted(dias))
    livro |= {_chave(p["aparelho"], p["dia"]): p for p in pareceres}
    r = {"versao": VERSAO, "protocolo": prot["versao"], "quando_utc": f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S}", "de": f"{de:%Y-%m-%d}",
         "ate": f"{ate:%Y-%m-%d}", "servidor": a.caiu or ("respondeu" if servidor is not None else "não foi consultado"), "pareceres": pareceres}
    if chuva:
        try:
            r["chuva"] = chuva_recente(saida, ate, prot)
        except Exception as e:                               # comparar a chuva não pode derrubar a auditoria dos arquivos
            log(f"[auditor] não deu para comparar a chuva dos aparelhos: {type(e).__name__}: {e}")
            r["chuva"] = {}
    r["resumo"] = resumo(r)
    gravar_json(pasta / "auditoria.json", {**{k: v for k, v in r.items() if k != "pareceres"}, "dias": dict(sorted(livro.items()))})
    # daqui para baixo o parecer já está gravado, e nada do que se lê pode mudá-lo
    r["desacordos"] = discordancias(saida, pareceres)
    gravar_json(pasta / "desacordos.json", r["desacordos"])
    (pasta / "AUDITORIA.md").write_text(markdown(r, livro, prot, r["desacordos"]), encoding="utf-8")
    return r


# --------------------------------------------------------------------------
# e-mail: só quando algo não fecha, uma vez por problema
# --------------------------------------------------------------------------

LEMBRETE = pd.Timedelta(7, unit="D") - pd.Timedelta(4, unit="h")


def para_avisar(saida: str | Path, r: dict, prot, agora: pd.Timestamp) -> tuple[list[str], dict]:
    """O que ainda não foi avisado (ou foi há uma semana e continua) e as anotações para gravar depois do envio."""
    from geracao_netcdf.validacao.investigacao import CAUSAS
    p = Path(saida) / "validacao" / "avisos_do_auditor.json"
    antes = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    livro = ler_livro(saida)
    itens = {f"{k}|{x['problemas'][0]}": f"{NOME[x['aparelho']]}, {pd.Timestamp(x['dia']):%d/%m/%Y}: {frase(x)}"
             for k, x in livro.items() if x["parecer"] in (ERRADO, SEM_NETCDF)}
    itens |= {f"{x['aparelho']}|{x['causa']}": f"{prot.nome(x['aparelho'])}, de {pd.Timestamp(x['de']):%d/%m} a {pd.Timestamp(x['ate']):%d/%m/%Y}: "
              f"{CAUSAS[x['causa']]}. O agente recomenda {x['o_que_fazer']}" for x in (r.get("chuva") or {}).get("recomendacoes", [])}
    novos = [k for k in itens if k not in antes or agora - pd.Timestamp(antes[k]) >= LEMBRETE]
    return [itens[k] for k in novos], {**{k: v for k, v in antes.items() if k in itens}, **{k: f"{agora:%Y-%m-%d %H:%M:%S}" for k in novos}}


def avisar(saida: str | Path, r: dict, prot, cfg: dict, smtp=None, agora: pd.Timestamp | None = None, log=print) -> int:
    from geracao_netcdf import aviso
    agora = agora if agora is not None else pd.Timestamp(datetime.now(timezone.utc)).tz_localize(None)
    itens, anotar = para_avisar(saida, r, prot, agora)
    pasta = Path(saida) / "validacao"
    if itens:
        corpo = "\n".join(["O segundo agente do ATTO-Campina, que audita o que o primeiro gera, achou:", "", *[f"- {x}" for x in itens], "",
                           "Auditoria completa:", "", (pasta / "AUDITORIA.md").read_text(encoding="utf-8"),
                           "-- ", "Mensagem automática do geracao_netcdf (atto-campina-validar)."])
        aviso.enviar(aviso.montar(f"auditoria: {len(itens)} problema(s)", corpo, cfg, [pasta / "auditoria.json"]), cfg, smtp=smtp)
        log(f"[auditor] e-mail para {', '.join(cfg['para'])}: {len(itens)} problema(s)")
    else:
        log("[auditor] nada novo para avisar")
    gravar_json(pasta / "avisos_do_auditor.json", anotar)
    return len(itens)
