"""Os outros quatro aparelhos do servidor, para o auditor: Picarro, MAAP, campo elétrico e GNSS.

O gerador os lê por fichas, com um leitor que serve para qualquer tabela. Aqui cada um tem um leitor só dele, escrito
olhando o arquivo, e as conversões, as faixas e as regras das marcas foram digitadas de novo. O que se compara é o
mesmo dos três principais: todas as variáveis, passo a passo.

- Picarro CFGDS2402: uma linha por segundo, com o nome das colunas. O NetCDF traz a média de cada minuto, o desvio e o
  número de amostras. O aparelho alterna seis entradas de ar, e as amostras dos 2 minutos depois de uma troca ainda
  trazem o ar da entrada anterior.
- MAAP: uma linha a cada 5 minutos, sem o nome das colunas, com o fim do intervalo. Na frente vem o relógio do
  computador que gravou, entre colchetes, e um valor negativo pode vir colado no anterior.
- Campo elétrico (CS110, logger CR1000): TOA5 da Campbell, um registro por minuto, com o fim do intervalo.
- GNSS: a série inteira num arquivo só, a cada 10 minutos, sem o nome das colunas, com o começo do intervalo. De um
  ponto em diante, as linhas ganharam um contador na frente.

Dois deles não dizem o que é cada coluna. Se os dois agentes entendessem errado a mesma coluna, refazer daria igual.
Por isso `contas` confere em todo arquivo o que tem de fechar entre as grandezas, com os valores que estão no NetCDF:
a massa que cresce no filtro do MAAP, o atraso que o GNSS reparte em dois, a razão isotópica que o Picarro grava à parte.
"""
from __future__ import annotations

import re
from datetime import datetime

import numpy as np
import pandas as pd

from geracao_netcdf.validacao.registros import DIA_S, Registros, hora, na_grade, num, pt, qc_da_faixa, texto

APARELHOS = ("picarro", "maap", "efm", "gnss")
NOME = {"picarro": "Picarro", "maap": "MAAP", "efm": "medidor de campo elétrico", "gnss": "GNSS"}
PASSO = {"picarro": 60, "maap": 300, "efm": 60, "gnss": 600}

# o que cada grandeza pode valer. Fora disso o valor fica, e o qc avisa
LIMITES = {
    "picarro": {"co2_dry": (300, 2000), "co2_12c_dry": (300, 2000), "co2_13c_dry": (3, 25), "delta_13c": (-40, 10), "ch4": (1, 20), "h2o": (0, 7),
                "cavity_pressure": (18.53, 18.8), "cavity_temperature": (44.9, 45.1)},
    "maap": {"bc_mass_concentration": (-5, 100), "bc_mass_on_filter": (0, 60), "sample_flow": (1, 20)},     # sem vazão não há medida
    "efm": {"electric_field": (-20000, 20000), "leakage_current": (-4.2, 4.2), "logger_volt": (11, 16), "lithium_volt": (0, 4),
            "internal_rh": (0, 100), "internal_temperature": (-10, 70)},
    "gnss": {"precipitable_water_vapor": (0, 90), "zenith_total_delay": (2.2, 2.9), "zenith_hydrostatic_delay": (2.1, 2.4), "zenith_wet_delay": (0, 0.6),
             "mean_tropospheric_temperature": (270, 310), "atmos_pressure": (98, 102.5), "temp_mean": (10, 45), "rh_mean": (0, 104)}}
UNIDADES = {
    "picarro": {"co2_dry": "ppm", "co2_12c_dry": "ppm", "co2_13c_dry": "ppm", "delta_13c": "permil", "ch4": "ppm", "h2o": "%", "cavity_pressure": "kPa",
                "cavity_temperature": "degC", "inlet_position": "1", "number_samples": "1", "co2_dry_std": "ppm", "co2_12c_dry_std": "ppm",
                "co2_13c_dry_std": "ppm", "delta_13c_std": "permil", "ch4_std": "ppm", "h2o_std": "%", "cavity_pressure_std": "kPa",
                "cavity_temperature_std": "degC"},
    "maap": {"bc_mass_concentration": "ug/m^3", "bc_mass_on_filter": "ug", "sample_flow": "L/min", "instrument_status": "1"},
    "efm": {"electric_field": "V/m", "leakage_current": "nA", "logger_volt": "V", "lithium_volt": "V", "internal_rh": "%", "internal_temperature": "degC"},
    "gnss": {"precipitable_water_vapor": "mm", "zenith_total_delay": "m", "zenith_hydrostatic_delay": "m", "zenith_wet_delay": "m",
             "mean_tropospheric_temperature": "K", "atmos_pressure": "kPa", "temp_mean": "degC", "rh_mean": "%", "met_source": "1"}}
# de quanto em quanto tempo o aparelho mede, e de quanto é a média, como a ARM escreve
INTERVALOS = {"picarro": ("1 second", "1 minute"), "maap": ("5 minutes", "None"), "efm": ("1 minute", "None"), "gnss": ("10 minutes", "None")}
# o molde dos quatro veio do Parsivel²: nada do texto dele pode sobrar
DE_OUTRO = {ap: ("Parsivel", "DISDRODATA", "Joss", "telegram") for ap in APARELHOS}
# (o campo que diz se há registro, e o que desempata dois registros do mesmo horário: no arquivo e no bruto)
PRINCIPAL = {"picarro": ("co2_dry", "co2_dry", "co2_dry"), "maap": ("bc_mass_concentration", "bc_mass_concentration", "bc_mass_concentration"),
             "efm": ("electric_field", "electric_field", "electric_field"), "gnss": ("zenith_total_delay", "zenith_total_delay", "zenith_total_delay")}

TORR_EM_KPA = 101.325 / 760
AMOSTRAS_MIN, ASSENTA_S = 30, 120                           # do Picarro: menos amostras que isso no minuto, ou entrada recém-trocada
FONTE_DO_TEMPO = {"RADIO": 1, "GNSSM": 2}
VAZIO = np.zeros(0)


# --------------------------------------------------------------------------
# os leitores
# --------------------------------------------------------------------------

DO_PICARRO = {"co2_12c_dry": "12CO2_dry", "co2_13c_dry": "13CO2_dry", "delta_13c": "Delta_Raw", "ch4": "CH4", "h2o": "H2O",
              "cavity_pressure": "CavityPressure", "cavity_temperature": "CavityTemp", "entrada": "MPVPosition",
              # para as contas, e não para o arquivo
              "co2_12c": "12CO2", "razao": "Ratio_Raw", "epoca": "EPOCH_TIME"}


def _linhas_do_picarro(b: bytes, dia: pd.Timestamp) -> tuple[np.ndarray, np.ndarray]:
    """(segundos desde 00:00 do dia, uma coluna por grandeza de DO_PICARRO) de um arquivo."""
    linhas = texto(b).splitlines()
    nomes = linhas[0].split() if linhas else []
    if not {"DATE", "TIME", *DO_PICARRO.values()} <= set(nomes):
        return VAZIO, np.zeros((0, len(DO_PICARRO)))
    onde = [nomes.index(k) for k in DO_PICARRO.values()]
    d, h = nomes.index("DATE"), nomes.index("TIME")
    meia_noite: dict[str, float] = {}
    s, m = [], []
    for linha in linhas[1:]:
        c = linha.split()
        if len(c) != len(nomes):                             # linha cortada: o arquivo parou no meio dela
            continue
        try:
            if c[d] not in meia_noite:
                meia_noite[c[d]] = (pd.Timestamp(datetime.strptime(c[d], "%Y-%m-%d")) - dia).total_seconds()
            s.append(meia_noite[c[d]] + int(c[h][:2]) * 3600 + int(c[h][3:5]) * 60 + float(c[h][6:]))
        except ValueError:
            continue
        m.append([c[i] for i in onde])
    try:
        return np.array(s), np.array(m, dtype=float).reshape(len(s), len(onde))
    except ValueError:                                       # algum campo não é número
        return np.array(s), np.array([[num(x) for x in y] for y in m]).reshape(len(s), len(onde))


def _media_e_desvio(x: np.ndarray, comeca: np.ndarray, tamanho: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """De cada grupo de linhas seguidas, sem contar as vazias. O desvio é o da amostra (n - 1)."""
    bom = np.isfinite(x)
    n = np.add.reduceat(bom.astype(int), comeca)
    with np.errstate(divide="ignore", invalid="ignore"):
        media = np.add.reduceat(np.where(bom, x, 0.0), comeca) / np.where(n > 0, n, np.nan)
        longe = np.where(bom, x - np.repeat(media, tamanho), 0.0)
        return media, np.sqrt(np.add.reduceat(longe * longe, comeca) / np.where(n > 1, n - 1, np.nan))


def ler_picarro(textos: dict[str, bytes], dia: pd.Timestamp, citados: set[str] | None = None) -> Registros:
    """As linhas do dia, já em minutos. Há quanto tempo a entrada é a mesma se conta desde a primeira linha dos arquivos que
    o NetCDF diz que usou (`citados`): antes dela não se sabe, e conta como troca."""
    partes = []
    for nome in sorted(textos):
        s, m = _linhas_do_picarro(textos[nome], dia)
        partes.append((s, m, np.full(len(s), citados is None or nome in citados)))
    s, m, dele = (np.concatenate([p[i] for p in partes]) if partes else VAZIO for i in range(3))
    if not len(s):
        return Registros(VAZIO, VAZIO, {k: VAZIO for k in ("entrada", "n", "assentando", "co2_dry")})
    ordem = np.argsort(s, kind="stable")
    s, m, dele = s[ordem], m[ordem], dele[ordem].astype(bool)
    v = dict(zip(DO_PICARRO, m.T))
    trocou = np.r_[True, np.diff(v["entrada"]) != 0] | np.r_[True, ~dele[:-1] & dele[1:]]
    desde = s - s[np.maximum.accumulate(np.where(trocou, np.arange(len(s)), 0))]
    fica = (s >= 0) & (s < DIA_S)
    s, desde, v = s[fica], desde[fica], {k: x[fica] for k, x in v.items()}
    if not len(s):
        return Registros(VAZIO, VAZIO, {k: VAZIO for k in ("entrada", "n", "assentando", "co2_dry")})
    minuto = np.floor(s / 60).astype(int)
    comeca = np.flatnonzero(np.r_[True, np.diff(minuto) > 0])
    tamanho = np.diff(np.r_[comeca, len(s)])
    fora = {}
    grandezas = {"co2_dry": v["co2_12c_dry"] + v["co2_13c_dry"], **{k: v[k] for k in LIMITES["picarro"] if k in v}}
    grandezas["cavity_pressure"] = v["cavity_pressure"] * TORR_EM_KPA
    for nome, x in grandezas.items():
        fora[nome], fora[f"{nome}_std"] = _media_e_desvio(x, comeca, tamanho)
    menor, maior = np.minimum.reduceat(v["entrada"], comeca), np.maximum.reduceat(v["entrada"], comeca)
    fora |= {"entrada": np.where(menor == maior, menor, np.nan), "n": tamanho.astype(float),
             "assentando": np.logical_or.reduceat(desde < ASSENTA_S, comeca).astype(float),
             "umido_sem_vapor": _media_e_desvio(v["co2_12c"] / (1 - 0.0183 * v["h2o"]), comeca, tamanho)[0], "razao": _media_e_desvio(v["razao"], comeca, tamanho)[0],
             "epoca": np.maximum.reduceat(np.abs(v["epoca"] - s - (dia - pd.Timestamp(0)).total_seconds()), comeca)}
    serial = {m[1] for n in textos if (m := re.match(r"(CFGDS\d+)-", n))}
    return Registros(60.0 * minuto[comeca], np.full(len(comeca), 60.0), fora, serial=serial)


_MAAP = re.compile(r"\s*(?:\[([^\]]*)\]\s*)?(\d\d-\d\d-\d\d)\s+(\d\d:\d\d:\d\d)\s+([0-9A-Fa-f]{6})\s+(\S.*)$")
_NUMERO = re.compile(r"-?\d+(?:\.\d+)?(?:E[-+]?\d+)?")


def ler_maap(textos: dict[str, bytes], dia: pd.Timestamp, citados: set[str] | None = None) -> Registros:
    """Data, hora do FIM, estado em hexadecimal, concentração (µg/m³), massa no filtro (µg), vazão (L/h) e quatro médias
    do próprio aparelho, que não entram no arquivo."""
    s, linhas, atraso = [], [], []
    for nome in sorted(textos):
        for linha in texto(textos[nome]).splitlines():
            m = _MAAP.match(linha)
            if not m or len(x := _NUMERO.findall(m[5])) != 7 or re.sub(r"[-+\dE.\s]", "", m[5]):
                continue
            try:
                fim = datetime.strptime(f"{m[2]} {m[3]}", "%y-%m-%d %H:%M:%S")
            except ValueError:
                continue
            s.append((fim - dia.to_pydatetime()).total_seconds() - PASSO["maap"])
            linhas.append([int(m[4], 16), *map(float, x[:3])])
            try:
                atraso.append((fim - datetime.fromisoformat(m[1] or "")).total_seconds() / 60)
            except ValueError:
                atraso.append(np.nan)
    s, m, atraso = np.array(s, dtype=float), np.array(linhas, dtype=float).reshape(len(s), 4), np.array(atraso, dtype=float)
    fica = (s >= -PASSO["maap"] / 2) & (s < DIA_S - PASSO["maap"] / 2)
    r = Registros(s[fica], np.full(int(fica.sum()), float(PASSO["maap"])),
                  {"instrument_status": m[fica, 0], "bc_mass_concentration": m[fica, 1], "bc_mass_on_filter": m[fica, 2], "sample_flow": m[fica, 3] / 60})
    if np.isfinite(atraso[fica]).any():
        r.relogio_min = float(np.nanmedian(atraso[fica]))
    return r


DO_CAMPO = {"electric_field": "E_field_Avg", "leakage_current": "leakage_cur_Avg", "logger_volt": "Tensao_Bateria_Avg", "lithium_volt": "Bateria_Litio_Avg",
            "internal_rh": "Umidade_Interna_Avg", "internal_temperature": "Temp_Interna_Avg", "contador": "RECORD"}


def ler_campo(textos: dict[str, bytes], dia: pd.Timestamp, citados: set[str] | None = None) -> Registros:
    """TOA5: a 1ª linha traz o logger, a 2ª o nome das colunas, e o horário é o do FIM do minuto."""
    s, linhas, serial = [], [], set()
    for nome in sorted(textos):
        nomes: list[str] = []
        logger = ""
        for linha in texto(textos[nome]).splitlines():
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
                linhas.append([num(c[nomes.index(k)]) if k in nomes else np.nan for k in DO_CAMPO.values()])
                if logger and -30 <= s[-1] < DIA_S - 30:
                    serial.add(logger)
    s, m = np.array(s, dtype=float), np.array(linhas, dtype=float).reshape(len(s), len(DO_CAMPO))
    fica = (s >= -30) & (s < DIA_S - 30)
    return Registros(s[fica], np.full(int(fica.sum()), 60.0), {k: m[fica, i] for i, k in enumerate(DO_CAMPO)}, serial=serial)


_serie_do_gnss: tuple[bytes, dict[str, list[list[str]]]] = (b"", {})


def ler_gnss(textos: dict[str, bytes], dia: pd.Timestamp, citados: set[str] | None = None) -> Registros:
    """Estação, fonte da meteorologia, AAAAMMDDhhmmss do COMEÇO, segundos desde 01/01/2000 12:00, pressão (hPa),
    temperatura, umidade, os atrasos total, hidrostático e úmido (m), temperatura média (K) e água precipitável (mm)."""
    global _serie_do_gnss
    s, linhas = [], []
    for b in textos.values():
        if b is not _serie_do_gnss[0]:                       # são anos num arquivo só: separa por dia uma vez
            por_dia: dict[str, list[list[str]]] = {}
            for linha in texto(b).splitlines():
                c = linha.split()
                if len(c) in (12, 13) and len(c[-10]) == 14:
                    por_dia.setdefault(c[-10][:8], []).append(c[-12:])
            _serie_do_gnss = (b, por_dia)
        for c in _serie_do_gnss[1].get(f"{dia:%Y%m%d}", []):
            try:
                t = datetime.strptime(c[2], "%Y%m%d%H%M%S")
            except ValueError:
                continue
            s.append((t - dia.to_pydatetime()).total_seconds())
            linhas.append([FONTE_DO_TEMPO.get(c[1], np.nan), *map(num, c[3:])])
    m = np.array(linhas, dtype=float).reshape(len(s), 10)
    nomes = ("met_source", "segundos", "pressao_hpa", "temp_mean", "rh_mean", "zenith_total_delay", "zenith_hydrostatic_delay", "zenith_wet_delay",
             "mean_tropospheric_temperature", "precipitable_water_vapor")
    v = {k: m[:, i] for i, k in enumerate(nomes)}
    return Registros(np.array(s, dtype=float), np.full(len(s), float(PASSO["gnss"])), v | {"atmos_pressure": v["pressao_hpa"] / 10})


LEITORES = {"picarro": ler_picarro, "maap": ler_maap, "efm": ler_campo, "gnss": ler_gnss}


# --------------------------------------------------------------------------
# o arquivo refeito
# --------------------------------------------------------------------------

# de que outras medidas cada uma depende: se uma delas está fora da faixa, esta não vale, mesmo parecendo boa
SAI_DE = {
    "picarro": dict.fromkeys(("co2_dry", "co2_12c_dry", "co2_13c_dry", "delta_13c", "ch4", "h2o"), ("cavity_pressure", "cavity_temperature")),
    "maap": dict.fromkeys(("bc_mass_concentration", "bc_mass_on_filter"), ("sample_flow",)),
    "efm": {"electric_field": ("leakage_current",)},
    "gnss": {"precipitable_water_vapor": ("atmos_pressure", "temp_mean", "mean_tropospheric_temperature"), "zenith_hydrostatic_delay": ("atmos_pressure",),
             "zenith_wet_delay": ("atmos_pressure",), "mean_tropospheric_temperature": ("temp_mean",)}}


def _marcas(ap: str, valores: dict[str, np.ndarray], bit: int) -> dict[str, np.ndarray]:
    qc = {k: qc_da_faixa(valores[k], faixa) for k, faixa in LIMITES[ap].items()}
    return {k: q + np.where(np.any([qc[x] & 6 > 0 for x in SAI_DE[ap].get(k, ())] or [np.zeros(len(q), bool)], axis=0), bit, 0) for k, q in qc.items()}


def refazer_picarro(r: Registros, sel: np.ndarray, prot, ds) -> dict[str, np.ndarray]:
    g = {k: na_grade(x, sel) for k, x in r.v.items()}
    n, com = np.nan_to_num(g["n"]), sel >= 0
    marca = np.where(com & (n < AMOSTRAS_MIN), 8, 0) + np.where(com & (g["assentando"] > 0), 16, 0)
    fora = {"inlet_position": g["entrada"], "number_samples": n}
    for nome, q in _marcas("picarro", g, 32).items():
        fora |= {nome: g[nome], f"{nome}_std": g[f"{nome}_std"], f"qc_{nome}": q + marca}
    return fora


def _refazer_simples(ap: str, *estados: str):
    def refazer(r: Registros, sel: np.ndarray, prot, ds) -> dict[str, np.ndarray]:
        fora = {k: na_grade(r.v[k], sel) for k in (*LIMITES[ap], *estados)}
        return fora | {f"qc_{k}": q for k, q in _marcas(ap, fora, 8).items()}
    return refazer


REFAZER = {"picarro": refazer_picarro, "maap": _refazer_simples("maap", "instrument_status"), "efm": _refazer_simples("efm"),
           "gnss": _refazer_simples("gnss", "met_source")}


# --------------------------------------------------------------------------
# as contas que têm de fechar com os valores do NetCDF
# --------------------------------------------------------------------------

def _fecha(nome: str, a: np.ndarray, b: np.ndarray, tolerancia, passo: int, parte: float = 1.0, minimo: int = 5) -> tuple[bool, str, str]:
    """(a conta foi feita, o problema, o aviso). Uma coluna trocada ou uma unidade errada estraga quase todos os passos. Se a
    conta só falha em alguns, a leitura está certa, e quem não estava bem era o aparelho."""
    vale = np.isfinite(a) & np.isfinite(b)
    if vale.sum() < minimo:
        return False, "", ""
    longe = vale & (np.abs(a - b) > tolerancia)
    if longe.sum() <= (1 - parte) * vale.sum():
        return True, "", ""
    k = int(np.flatnonzero(longe)[0])
    texto = f"a conta de que {nome} não fecha em {int(longe.sum())} de {int(vale.sum())} passos (às {hora(k, passo)}: {pt(float(a[k]))} e {pt(float(b[k]))})"
    return (True, texto, "") if longe.sum() > vale.sum() / 2 else (True, "", texto)


def contas(ap: str, dia: pd.Timestamp, v: dict[str, np.ndarray], limites: np.ndarray, r: Registros, sel: np.ndarray) -> tuple[int, list[str], list[str]]:
    """(quantas contas deu para fazer, problemas, avisos). `v` são os valores que estão no NetCDF, e `limites`, o time_bounds."""
    p, g = PASSO[ap], {k: na_grade(x, sel) for k, x in r.v.items()}
    if ap == "picarro":
        com = sel >= 0
        feitas = [_fecha("o CO2 seco é o úmido sem o vapor", v["co2_12c_dry"], g["umido_sem_vapor"], 1e-3 * g["umido_sem_vapor"], p),
                  _fecha("a razão isotópica é a que o aparelho grava à parte", v["co2_13c_dry"] / v["co2_12c_dry"], g["razao"], 5e-3 * g["razao"], p),
                  _fecha("o CO2 é a soma dos dois isótopos", v["co2_dry"], v["co2_12c_dry"] + v["co2_13c_dry"], 1e-5 * v["co2_dry"], p),
                  _fecha("o relógio em segundos é o da data", np.where(com, g["epoca"], np.nan), np.zeros(len(sel)), 1.0, p)]
    elif ap == "maap":
        com = np.flatnonzero(np.isfinite(v["bc_mass_on_filter"]))
        cresceu = np.full(len(sel), np.nan)
        seguidos = np.diff(limites[com, 0]) < 400
        cresceu[com[1:]] = np.where(seguidos, np.diff(v["bc_mass_on_filter"][com]), np.nan)
        cresceu[cresceu < -0.05] = np.nan                    # a fita andou, e o filtro novo começa do zero
        feitas = [_fecha("a massa no filtro cresce com a concentração vezes a vazão", cresceu,
                         v["bc_mass_concentration"] * v["sample_flow"] * 60 / 1000 * p / 3600, 0.03, p, parte=0.9)]
    elif ap == "efm":
        com = np.flatnonzero(np.isfinite(g["contador"]))
        andou, passou = np.full(len(sel), np.nan), np.full(len(sel), np.nan)
        andou[com[1:]], passou[com[1:]] = np.diff(g["contador"][com]), np.diff(limites[com, 1]) / 60
        feitas = [_fecha("o contador do logger anda um por minuto", andou, passou, 0.01, p, parte=0.98)]
    else:
        umido, seco, tm = v["zenith_wet_delay"], v["zenith_hydrostatic_delay"], v["mean_tropospheric_temperature"]
        feitas = [_fecha("o atraso total é o hidrostático mais o úmido", v["zenith_total_delay"], seco + umido, 1.6e-4, p),
                  _fecha("o atraso hidrostático é o da pressão", seco, 0.0022829 * 10 * v["atmos_pressure"], 5e-4, p),
                  _fecha("a água precipitável sai do atraso úmido e da temperatura média", v["precipitable_water_vapor"], umido * 216685 / (373900 / tm + 22.1), 0.03, p),
                  _fecha("os segundos contam desde 01/01/2000, 12 h", g["segundos"], (dia - pd.Timestamp("2000-01-01 12:00")).total_seconds() + limites[:, 0], 1.0, p)]
    return sum(f for f, _, _ in feitas), [p for _, p, _ in feitas if p], [a for _, _, a in feitas if a]
