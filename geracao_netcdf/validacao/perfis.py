"""Os dois aparelhos que medem perfis, para o auditor: o ceilômetro Lufft CHM 15k e o radar de chuva METEK MRR-2.

- Ceilômetro: o aparelho grava um NetCDF clássico por dia, e o computador do sítio grava ao lado o telegrama que ele manda
  a cada 15 s, em texto, com soma de conferência. O NetCDF é lido aqui byte a byte, pela especificação do formato, e não
  pela biblioteca que o gerador usa. O telegrama traz de novo as nuvens, as temperaturas e os estados, por outro caminho:
  se alguém trocar uma variável ou uma unidade, ele não bate.
- MRR-2: blocos de texto de um minuto, com o espectro de gotas inteiro. A chuva, a água e a refletividade são refeitas do
  número de gotas que está no NetCDF.

As regras das marcas (a janela suja, o ruído do radar, o receptor parado) foram escritas de novo, pelo que a descrição de
cada bit diz no arquivo.
"""
from __future__ import annotations

import re
import struct
from datetime import datetime

import numpy as np
import pandas as pd

from geracao_netcdf.validacao.registros import DIA_S, Registros, fecha, na_grade, num, qc_da_faixa, texto

APARELHOS = ("ceilometro", "mrr")
NOME = {"ceilometro": "ceilômetro", "mrr": "radar de chuva"}
PASSO = {"ceilometro": 15, "mrr": 60}
LIMITES = {"ceilometro": {"cloud_base_height": (0, 15400), "aerosol_layer_height": (0, 15400)}, "mrr": {"rain_rate": (0, 400), "radar_reflectivity": (-100, 70)}}
_KELVIN = ("internal_temperature", "external_temperature", "detector_temperature", "laser_module_temperature")
UNIDADES = {
    "ceilometro": {"range": "m", "height": "m", "cloud_base_height": "m", "cloud_base_height_uncertainty": "m", "cloud_penetration_depth": "m",
                   "cloud_penetration_depth_uncertainty": "m", "aerosol_layer_height": "m", "vertical_optical_range": "m", "vertical_optical_range_uncertainty": "m",
                   "maximum_detection_height": "m", "range_corrected_signal": "1", "window_transmission": "%", "laser_quality": "%", "detector_quality": "%",
                   "laser_life_time": "h", "laser_pulse_count": "count", "zenith_angle": "degree", "azimuth_angle": "degree", **dict.fromkeys(_KELVIN, "degC")},
    "mrr": {"range": "m", "doppler_velocity": "m/s", "drop_diameter": "mm", "rain_rate": "mm/h", "radar_reflectivity": "dBZ", "radar_reflectivity_attenuated": "dBZ",
            "path_integrated_attenuation": "dB", "liquid_water_content": "g/m^3", "fall_velocity": "m/s", "number_density_drops": "1/(m^3 mm)", "spectral_reflectivity": "dB",
            "valid_spectra_fraction": "%"}}
INTERVALOS = {"ceilometro": ("15 seconds", "15 seconds"), "mrr": ("10 seconds", "1 minute")}
DE_OUTRO = {ap: ("Parsivel", "DISDRODATA", "Joss", "MAAP", "black carbon") for ap in APARELHOS}
# (o campo que diz se há registro, e o que desempata dois registros do mesmo horário: no arquivo e no bruto)
PRINCIPAL = {"ceilometro": ("service_code", "range_corrected_signal", "sinal"), "mrr": ("valid_spectra_fraction", "rain_rate", "rain_rate")}
VAZIO = np.zeros(0)


# --------------------------------------------------------------------------
# ceilômetro
# --------------------------------------------------------------------------

_TIPOS = {1: ">i1", 2: "S1", 3: ">i2", 4: ">i4", 5: ">f4", 6: ">f8"}


def ler_netcdf3(b: bytes) -> tuple[dict[str, str], dict[str, np.ndarray]]:
    """(atributos globais de texto, variáveis) de um NetCDF clássico, pela especificação do formato: um cabeçalho, as variáveis
    fixas e, depois, os registros, cada um com um pedaço de todas as outras."""
    if b[:3] != b"CDF" or b[3] not in (1, 2):
        raise ValueError("não é um NetCDF clássico")
    p = 4

    def inteiro() -> int:
        nonlocal p
        p += 4
        return struct.unpack_from(">i", b, p - 4)[0]

    def nome() -> str:
        nonlocal p
        n = inteiro()
        comeca = p
        p += (n + 3) // 4 * 4
        return b[comeca:comeca + n].decode("latin-1")

    def atributos() -> dict[str, str]:
        nonlocal p
        fora = {}
        marca, n = inteiro(), inteiro()
        for _ in range(n if marca else 0):
            k, tipo, quantos = nome(), inteiro(), inteiro()
            tamanho = quantos * np.dtype(_TIPOS[tipo]).itemsize
            if tipo == 2:
                fora[k] = b[p:p + tamanho].decode("latin-1").rstrip("\0")
            p += (tamanho + 3) // 4 * 4
        return fora

    n_registros = inteiro()
    marca, n = inteiro(), inteiro()
    dims = [(nome(), inteiro()) for _ in range(n if marca else 0)]
    globais = atributos()
    marca, n = inteiro(), inteiro()
    fixas, soltas = {}, {}
    for _ in range(n if marca else 0):
        k = nome()
        ids = [inteiro() for _ in range(inteiro())]
        atributos()
        tipo, tamanho = _TIPOS[inteiro()], inteiro()
        onde = inteiro() if b[3] == 1 else inteiro() * 2**32 + inteiro() % 2**32
        por_registro = bool(ids) and dims[ids[0]][1] == 0
        forma = tuple(dims[i][1] for i in ids[1 if por_registro else 0:])
        (soltas if por_registro else fixas)[k] = (tipo, forma, tamanho, onde)
    v = {k: np.frombuffer(b, tipo, int(np.prod(forma)), onde).reshape(forma) for k, (tipo, forma, _, onde) in fixas.items()}
    if soltas:
        comeco, passo = min(x[3] for x in soltas.values()), sum(x[2] for x in soltas.values())
        linha = np.dtype({"names": list(soltas), "formats": [(tipo, forma) for tipo, forma, _, _ in soltas.values()],
                          "offsets": [x[3] - comeco for x in soltas.values()], "itemsize": passo})
        cabem = (len(b) - comeco) // passo
        registros = np.frombuffer(b, linha, max(min(n_registros if n_registros >= 0 else cabem, cabem), 0), comeco)
        v |= {k: registros[k] for k in soltas}
    return globais, v


# do NetCDF do aparelho: o que vira o quê. Nas alturas e nos índices, negativo é um código, e não um valor
_COM_CODIGO = {"sky_condition": "sci", "total_cloud_cover": "tcc", "base_cloud_cover": "bcc", "vertical_optical_range": "vor", "vertical_optical_range_uncertainty": "voe",
               "maximum_detection_height": "mxd", "window_transmission": "state_optics", "cloud_base_height": "cbh", "cloud_base_height_uncertainty": "cbe",
               "cloud_penetration_depth": "cdp", "cloud_penetration_depth_uncertainty": "cde", "aerosol_layer_height": "pbl", "aerosol_layer_quality": "pbs"}
_DIRETOS = {"laser_quality": "state_laser", "detector_quality": "state_detector", "laser_life_time": "life_time", "laser_pulse_count": "laser_pulses", "signal_baseline": "base",
            "signal_standard_deviation": "stddev", "service_code": "error_ext"}
_TEMPERATURAS = dict(zip(_KELVIN, ("temp_int", "temp_ext", "temp_det", "temp_lom")))


def _telegramas(b: bytes, dia: pd.Timestamp) -> list[tuple[float, list[str]]]:
    """Os telegramas estendidos inteiros. A soma de todos os bytes, com os de controle (2, 13, 10 e 4) e a própria soma, dá zero."""
    fora = []
    for linha in b.split(b"\n"):
        linha = linha.strip(b"\r\x02\x04")
        if not linha.startswith(b"X1TA;") or linha.count(b";") != 70:
            continue
        try:
            if (sum(linha[:-2]) + 2 + 13 + 10 + 4 + int(linha[-2:], 16)) % 256:
                continue
            c = linha.decode("latin-1").split(";")
            fim = datetime.strptime(f"{c[3]} {c[4]}", "%d.%m.%y %H:%M:%S")
        except ValueError:
            continue
        fora.append(((fim - dia.to_pydatetime()).total_seconds() - float(c[2]), c))
    return fora


def ler_ceilometro(textos: dict[str, bytes], dia: pd.Timestamp, citados: set[str] | None = None) -> Registros:
    """As cópias do dia juntas, um registro por horário. O telegrama vai em `v` com o nome tele_<variável>, casado pelo horário."""
    partes, serial, fixas = [], set(), None
    for nome in sorted(textos):
        if not nome.endswith(".nc"):
            continue
        g, v = ler_netcdf3(textos[nome])
        serial |= {m[0] for k in ("source", "serlom") if (m := re.search(r"\d{3,}", g.get(k, "")))}
        dura = v["average_time"] / 1000.0
        inicio = np.round(v["time"].astype(float)) - dura - (dia - pd.Timestamp("1904-01-01")).total_seconds()
        negativo = lambda x: np.where(x < 0, np.nan, x.astype(float))
        d = {k: negativo(v[x]) for k, x in _COM_CODIGO.items()}
        d |= {k: v[x].astype(float) for k, x in _DIRETOS.items()} | {k: v[x] / 10.0 - 273.15 for k, x in _TEMPERATURAS.items()}
        for k in ("aerosol_layer_height", "aerosol_layer_quality"):
            d[k] = d[k][:, :3]
        olhou = v["cbh"][:, 0] >= -1
        d |= {"calibration_pulse": v["p_calc"] / 1e5, "sinal": v["beta_raw"], "number_cloud_layers": np.where(olhou, (v["cbh"] >= 0).sum(axis=1), np.nan)}
        partes.append((inicio, dura, d, float(v["life_time"].min()) if len(dura) else np.inf))
        fixas = fixas or {"range": v["range"].astype(float), "inclina": float(v["zenith"]), "aponta": float(v["azimuth"])}
    if not partes:
        return Registros(VAZIO, VAZIO, {})
    # duas cópias do dia têm os mesmos registros. Outros valores nos mesmos horários é o relógio que voltou: vale o que tem menos horas de laser
    partes.sort(key=lambda p: p[3])
    base = dict(zip(partes[0][0], partes[0][2]["signal_baseline"]))
    for p in partes[1:]:
        em_comum = [base[x] == y for x, y in zip(p[0], p[2]["signal_baseline"]) if x in base]
        if len(em_comum) >= 10 and np.mean(em_comum) <= 0.5:
            partes = [q for q in partes if q is not p]
    s, dura = np.concatenate([p[0] for p in partes]), np.concatenate([p[1] for p in partes])
    v = {k: np.concatenate([p[2][k] for p in partes]) for k in partes[0][2]}
    _, primeiro = np.unique(s, return_index=True)
    fica = primeiro[(s[primeiro] >= -7.5) & (s[primeiro] < DIA_S - 7.5)]
    s, dura, v = s[fica], dura[fica], {k: x[fica] for k, x in v.items()}
    tele = {}
    for nome in sorted(textos):
        if nome.endswith(".dat"):
            tele |= dict(_telegramas(textos[nome], dia))
    if tele:
        v["telegrama"] = np.array([tele.get(float(x), [""] * 71) for x in s], dtype=object)
    # de 12/09 a 31/10/2021, a temperatura do aparelho só acompanha a da estação do sítio 36 h depois
    atrasado = pd.Timestamp("2021-09-12") <= dia <= pd.Timestamp("2021-10-31")
    return Registros(s, dura, v, serial=serial, fixas=fixas, relogio_min=-36 * 60.0 if atrasado else None)


def refazer_ceilometro(r: Registros, sel: np.ndarray, prot, ds) -> dict[str, np.ndarray]:
    fora = {k: na_grade(x, sel) for k, x in r.v.items() if k not in ("sinal", "telegrama")}
    fora["range_corrected_signal"] = na_grade(r.v["sinal"], sel)
    fora |= {"range": r.fixas["range"], "height": r.fixas["range"] * np.cos(r.fixas["inclina"] * np.pi / 180), "layer": np.arange(1.0, 10), "aerosol_layer": np.arange(1.0, 4),
             "zenith_angle": np.array(r.fixas["inclina"]), "azimuth_angle": np.array(r.fixas["aponta"])}
    olhou = np.isfinite(fora["number_cloud_layers"])
    with np.errstate(invalid="ignore"):
        ceu, suja = np.where(fora["sky_condition"] >= 1, 8, 0), fora["window_transmission"] < 50
    for k in LIMITES["ceilometro"]:                          # sem nuvem não é falta de dado
        q = qc_da_faixa(fora[k], LIMITES["ceilometro"][k]) & 6
        fora[f"qc_{k}"] = q + np.where(olhou, ceu + 16 * suja, 1)[:, None]
    fora["qc_sky_condition"] = np.where(np.isfinite(fora["sky_condition"]), 2 * suja, 1)
    return fora


# do telegrama estendido (manual do CHM 15k, tabela 9): em que campo está cada variável, e em que unidade
_NO_TELEGRAMA = {**{f"cloud_base_height|{i}": 6 + i for i in range(9)}, **{f"cloud_penetration_depth|{i}": 15 + i for i in range(9)},
                 **{f"cloud_base_height_uncertainty|{i}": 32 + i for i in range(9)}, **{f"cloud_penetration_depth_uncertainty|{i}": 41 + i for i in range(9)},
                 "vertical_optical_range": 24, "maximum_detection_height": 25, "sky_condition": 28, "service_code": 29, "vertical_optical_range_uncertainty": 50,
                 "external_temperature": 54, "internal_temperature": 55, "detector_temperature": 56, "laser_life_time": 59, "window_transmission": 60, "detector_quality": 62,
                 "laser_quality": 63, "aerosol_layer_height|0": 64, "aerosol_layer_height|1": 65, "aerosol_layer_quality|0": 66, "aerosol_layer_quality|1": 67,
                 "base_cloud_cover": 68, "total_cloud_cover": 69}


def _do_telegrama(nome: str, c: np.ndarray) -> np.ndarray:
    if nome == "service_code":
        return np.array([float(int(x, 16)) if x else np.nan for x in c])
    x = np.array([num(y) for y in c])
    return x / 10 - 273.15 if nome in _KELVIN else np.where(x < 0, np.nan, x) if nome in _COM_CODIGO else x


def contas_ceilometro(v: dict[str, np.ndarray], r: Registros, sel: np.ndarray) -> list[tuple[bool, str, str]]:
    p, feitas = PASSO["ceilometro"], []
    if "telegrama" in r.v:
        t = np.full((len(sel), 71), "", dtype=object)
        t[sel >= 0] = r.v["telegrama"][sel[sel >= 0]]
        tem = t[:, 0] == "X1TA"
        diferem = {}
        for nome, campo in _NO_TELEGRAMA.items():
            k, _, i = nome.partition("|")
            meu, dele = (v[k][:, int(i)] if i else v[k])[tem], _do_telegrama(k, t[tem, campo])
            ruim = (np.isnan(meu) != np.isnan(dele)) | (np.abs(meu - dele) > 0.006)
            if ruim.any():
                diferem[k] = diferem.get(k, 0) + int(ruim.sum())
        frase = "; ".join(f"{k} em {n}" for k, n in sorted(diferem.items(), key=lambda x: -x[1])[:3])
        muito = max(diferem.values(), default=0) > 0.01 * tem.sum()
        feitas.append((bool(tem.sum() > 5), f"o telegrama do próprio aparelho não diz o mesmo que o arquivo: {frase}" if muito else "",
                       f"alguns telegramas não dizem o mesmo que o arquivo: {frase}" if diferem and not muito else ""))
    # a base da nuvem é uma altura: é nela, e não na distância ao longo do feixe, que o sinal mais cresce
    base, z, sinal = v["cloud_base_height"][:, 0], v["height"], v["range_corrected_signal"]
    onde = np.full(len(base), np.nan)
    for i in np.flatnonzero((base > 1000) & (base < 6000))[::5]:
        perto = np.flatnonzero((z > 0.75 * base[i]) & (z < 1.25 * base[i]))
        x = np.convolve(sinal[i, perto], np.ones(3) / 3, "same")
        if x.max() > 30 * np.std(sinal[i, (z > 0.5 * base[i]) & (z < 0.75 * base[i])]):
            onde[i] = z[perto[1 + int(np.argmax(np.diff(x[1:-1])))]]
    feitas.append(fecha("o sinal sobe na altura da base da nuvem", onde, base, 0.06 * base, p, parte=0.7, minimo=30))
    return feitas


# --------------------------------------------------------------------------
# radar de chuva
# --------------------------------------------------------------------------

_BLOCO = re.compile(r"MRR (?P<fim>\d{12}) UTC AVE\s+(?P<dura>\d+) .*?\bASL\s+(?P<altitude>-?\d+) .*?\bDSN (?P<serie>\d+) .*?\bMDQ\s+(?P<bons>\d+)")
_DO_MRR = {"RR": "rain_rate", "LWC": "liquid_water_content", "Z": "radar_reflectivity", "z": "radar_reflectivity_attenuated", "W": "fall_velocity", "PIA": "path_integrated_attenuation"}


def _colunas(linha: str) -> list[float]:
    return [num(linha[i:i + 7]) for i in range(3, 3 + 31 * 7, 7)]


def ler_mrr(textos: dict[str, bytes], dia: pd.Timestamp, citados: set[str] | None = None) -> Registros:
    """Um bloco por minuto, com o FIM dele no cabeçalho. Um bloco sem a linha das alturas não mediu nada."""
    blocos = []
    for nome in sorted(textos):
        for pedaco in re.split(r"(?m)^(?=MRR )", texto(textos[nome]).replace("\r", "")):
            if not (m := _BLOCO.match(pedaco)) or int(m["bons"]) == 0:
                continue
            linhas = {x[:3].strip(): x for x in pedaco.split("\n")[1:] if x[3:].strip()}
            if "H" in linhas and np.isfinite(h := _colunas(linhas["H"])).all():
                blocos.append((datetime.strptime(m["fim"], "%y%m%d%H%M%S"), float(m["dura"]), float(m["bons"]), m["serie"], tuple(h), linhas, int(m["altitude"])))
    if not blocos:
        return Registros(VAZIO, VAZIO, {})
    alturas = [b[4] for b in blocos]
    vale = max(sorted(set(alturas)), key=alturas.count)
    blocos = sorted((b for b in blocos if b[4] == vale), key=lambda b: b[0])
    tabelas = ["".join(x for k, x in b[5].items() if k[0] == "D" and k[1:].isdigit()) for b in blocos]
    da_tabela = blocos[tabelas.index(max(dict.fromkeys(tabelas), key=tabelas.count))]            # a mais repetida
    s = np.array([(b[0] - dia.to_pydatetime()).total_seconds() - b[1] for b in blocos])
    blocos, s = [b for b, x in zip(blocos, s) if -30 <= x < DIA_S - 30], s[(s >= -30) & (s < DIA_S - 30)]
    n = len(blocos)
    if not n:
        return Registros(VAZIO, VAZIO, {})
    v = {nome: np.full((n, 31), np.nan) for nome in _DO_MRR.values()}
    espectro = {k: np.full((n, 31, 64), np.nan, dtype=np.float32) for k in "FN"}
    for i, b in enumerate(blocos):
        for chave, x in b[5].items():
            if chave in _DO_MRR:
                v[_DO_MRR[chave]][i] = _colunas(x)
            elif chave[0] in espectro and chave[1:].isdigit():
                espectro[chave[0]][i, :, int(chave[1:])] = _colunas(x)
    v |= {"valid_spectra_fraction": np.array([b[2] for b in blocos]), "spectral_reflectivity": espectro["F"], "number_density_drops": espectro["N"] / 1000}
    diametro = np.full((31, 64), np.nan)
    for chave, x in da_tabela[5].items():
        if chave[0] == "D" and chave[1:].isdigit():
            diametro[:, int(chave[1:])] = _colunas(x)
    return Registros(s, np.array([b[1] for b in blocos]), v, serial={b[3] for b in blocos},
                     fixas={"altura": np.array(vale), "transferencia": np.array(_colunas(blocos[0][5]["TF"])), "diametro": diametro,
                            "altitude": da_tabela[6]})


def refazer_mrr(r: Registros, sel: np.ndarray, prot, ds) -> dict[str, np.ndarray]:
    fora = {k: na_grade(x, sel) for k, x in r.v.items()}
    com = sel >= 0
    fora |= {"range": r.fixas["altura"], "transfer_function": r.fixas["transferencia"], "drop_diameter": r.fixas["diametro"], "spectral_line": np.arange(64.0),
             "doppler_velocity": 0.1887 * np.arange(64)}
    dbz = fora["radar_reflectivity"]
    eco = np.isfinite(dbz[com])
    parte = eco.mean(axis=0) if com.any() else np.zeros(31)
    parado = (parte > 0.2).sum() < 31 / 2                    # o receptor sempre tem ruído
    marca = np.where(com[:, None], np.where(r.fixas["transferencia"] < 0.1, 8, 0) + (32 if parado else 0), 1)
    if com.sum() >= 360:                                     # 6 h
        for k in np.flatnonzero(parte > 0.5):                # chuva não passa de metade do dia: a mediana é o ruído
            x = np.sort(dbz[com, k][eco[:, k]])
            meio, baixo = np.interp([0.5 * (len(x) - 1), 0.16 * (len(x) - 1)], np.arange(len(x)), x)
            teto = np.round(meio + 3 * max(1.0, meio - baixo), 2)
            marca[:, k] += np.where(np.nan_to_num(np.round(dbz[:, k], 2), nan=np.inf) < teto + 0.005, 16, 0)
    for k, faixa in LIMITES["mrr"].items():
        fora[f"qc_{k}"] = marca + (qc_da_faixa(fora[k], faixa) & 6)
    fora["qc_rain_rate"] = fora["qc_rain_rate"] | np.isnan(fora["rain_rate"])               # sem eco a refletividade fica vazia, e a chuva, não
    return fora


def contas_mrr(v: dict[str, np.ndarray]) -> list[tuple[bool, str, str]]:
    """Com os valores do NetCDF: a chuva, a água e a refletividade têm de sair do número de gotas, do diâmetro e da queda."""
    n, d, w = np.nan_to_num(v["number_density_drops"]), v["drop_diameter"], v["doppler_velocity"]
    largura = np.full_like(d, np.nan)
    for k in range(len(d)):                                  # quanto o diâmetro muda de uma linha do espectro para a outra
        ok = np.flatnonzero(np.isfinite(d[k]))
        largura[k, ok] = np.gradient(d[k, ok])
    peso = n * np.nan_to_num(largura)
    d0 = np.nan_to_num(d)
    chuva, agua = 0.6e-3 * np.pi * (peso * d0**3 * w).sum(axis=2), 1e-3 * np.pi / 6 * (peso * d0**3).sum(axis=2)
    with np.errstate(divide="ignore", invalid="ignore"):
        dbz = 10 * np.log10((peso * d0**6).sum(axis=2))
    rr = v["rain_rate"]
    # no ruído não fecha: a média de um minuto junta chuvas de 10 s que o aparelho não deixa negativas, e gotas que ele deixa
    forte = np.where((rr >= 0.5) & (v["qc_rain_rate"].astype(int) & 48 == 0), 1.0, np.nan)
    def uma(nome, a, b, folga):
        return fecha(nome, np.ravel(a * forte), np.ravel(b * forte), np.ravel(np.broadcast_to(folga, rr.shape)), PASSO["mrr"], parte=0.9, minimo=20)
    feitas = [uma("a chuva sai do número de gotas", chuva, rr, 0.08 * rr + 0.01), uma("a água sai do número de gotas", agua, v["liquid_water_content"], 0.15 * agua + 0.01),
              uma("a refletividade sai do número de gotas", dbz, v["radar_reflectivity"], 1.5)]
    # `fecha` fala do passo: aqui cada linha é um minuto numa altura, e a hora certa é a do minuto
    return [(f, re.sub(r" \(às [\d:]+: ([^)]*)\)", r" (por exemplo, \1)", p), re.sub(r" \(às [\d:]+: ([^)]*)\)", r" (por exemplo, \1)", a)) for f, p, a in feitas]


LEITORES = {"ceilometro": ler_ceilometro, "mrr": ler_mrr}
REFAZER = {"ceilometro": refazer_ceilometro, "mrr": refazer_mrr}
PARA_AS_CONTAS = {"ceilometro": sorted({k.partition("|")[0] for k in _NO_TELEGRAMA} | {"height", "range_corrected_signal"}),
                  "mrr": ["number_density_drops", "drop_diameter", "doppler_velocity", "rain_rate", "qc_rain_rate", "liquid_water_content", "radar_reflectivity"]}


def contas(ap: str, dia: pd.Timestamp, v: dict[str, np.ndarray], limites: np.ndarray, r: Registros, sel: np.ndarray) -> tuple[int, list[str], list[str]]:
    feitas = contas_ceilometro(v, r, sel) if ap == "ceilometro" else contas_mrr(v)
    return sum(f for f, _, _ in feitas), [p for _, p, _ in feitas if p], [a for _, _, a in feitas if a]
