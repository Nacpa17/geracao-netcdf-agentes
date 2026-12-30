"""Ficha da física: o que transforma as colunas lidas nas variáveis do NetCDF,
para aparelhos em que a física é conversão de unidade e conta simples (estação
meteorológica, pluviômetro, sensores de temperatura, umidade, pressão, vento...).

O modelo de linguagem só preenche um JSON; as conversões e operações possíveis
são fixas e testadas aqui, como na ficha de leitura. Exemplo:

    {
      "aparelho": "met_campina",
      "titulo": "Estação meteorológica (Campbell CR800) do ATTO-Campina",
      "globais": {"datastream": "attmetCA.b1", "platform_id": "met", ...},
      "variaveis": {
        "temp_mean": {"coluna": "Temperatura", "de": "degC", "para": "degC",
                      "long_name": "Temperature mean", "standard_name": "air_temperature",
                      "valid_min": -20, "valid_max": 50},
        "atmos_pressure": {"coluna": "Pressao", "de": "hPa", "para": "kPa", ...},
        "tbrg_precip_rate": {"coluna": "Chuva_Tot", "de": "mm", "para": "mm/hr",
                             "operacao": "taxa", ...}
      },
      "chuva": "tbrg_precip_rate"     # opcional: a intensidade de chuva, para conferir o relógio
    }

Operações: "valor" (padrão: a coluna convertida de unidade), "taxa" (quantidade por
intervalo -> por hora, x 3600 / duração do intervalo; energia por intervalo, em kJ/m^2,
-> potência média, em W/m^2) e "rumo" (o vento escrito como N, NNE, NE... -> graus).
Cada variável ganha um qc_<variável> com os bits da ARM (sem valor; abaixo de valid_min;
acima de valid_max).

Três operações para o que não é medida, e sim estado do aparelho, gravado como inteiro e sem qc_:
"estado" (o número da coluna, como a posição de uma válvula), "codigo" (um texto que vira
número, pela tabela `codigos` da variável) e "hexadecimal" (palavra de estado em hexadecimal).

Em vez de `coluna`, a variável pode ter `expressao`, uma conta entre colunas, como
"{12CO2_dry} + {13CO2_dry}" (ver geracao_netcdf.identidades: só contas, nenhum código).

Opcionais de cada variável:

- `acumulada`: true se a coluna é um contador que só cresce, como a chuva desde que o aparelho foi
  ligado. Vale a diferença de uma linha para a outra; onde o contador recomeça, o que ele já contou. Depois de
  uma lacuna não se sabe em que passo caiu o que ele somou, e o valor fica ausente (a não ser que seja zero).
- `ausentes`: códigos de falta de medição só desta coluna, como [999.0]. Os que valem para o arquivo todo
  ficam na ficha de leitura.
- `ao_agregar`: "soma" para uma quantidade por linha, como a chuva; o padrão é a média.
- `copia`: true para uma unidade que o arquivo diz e que não está na tabela de conversões: sai como está, com `de` igual a `para`.

Opcionais da ficha inteira:

- em cada variável, `alerta_abaixo` ou `alerta_acima`, com `alerta_porque`: o valor é real, mas pede
  manutenção (a bateria do logger acabando). `fora_da_faixa_porque`: já se sabe por que tanto valor sai
  da faixa (o sensor saturou), e a conferência avisa em vez de suspeitar da unidade.
- `depende_de`, numa variável: as outras de que ela foi calculada, ou sem as quais não há medida (a vazão, para o
  carbono negro). Se uma delas está fora da faixa, esta ganha um bit no qc, mesmo com um valor plausível.
- `conferencias`: contas que têm de fechar entre as colunas do arquivo. São refeitas a cada leitura:
  coluna trocada ou unidade errada aparece aqui mesmo quando os valores são plausíveis.
- `agregar`: para o aparelho que grava mais rápido que o passo do NetCDF. Cada passo traz a média, o
  desvio-padrão (<variável>_std) e o número de amostras (number_samples). Com `estado` (a coluna que diz
  que entrada de ar está ligada) e `assenta_s`, os passos em que o aparelho ainda media o ar da entrada
  anterior ganham um bit no qc: {"estado": "MPVPosition", "assenta_s": 120, "amostras_min": 30}.
  {"eventos": true} é para o registrador que só grava quando acontece alguma coisa, uma linha por
  basculada do pluviômetro: o passo traz a soma, e entre o primeiro e o último evento a falta de linha
  é zero, e não falta de dado.
- `decisoes`: as variáveis que ganham marca quando uma pessoa aceita uma recomendação do segundo agente
  sobre este aparelho (geracao_netcdf/decisoes.py). Com ela, todo qc_ traz mais dois bits, e o arquivo, o
  atributo quality_decisions. Se o que se aceitou é o relógio errado, a marca vai em todas.
"""
from __future__ import annotations

import copy
import json
import re
import unicodedata
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

from geracao_netcdf import identidades as ID
from geracao_netcdf.escrita import ARM_QC_DESCRICAO

# unidade de origem -> (unidade de destino -> função)
_IDENT = (lambda x: x)
CONVERSOES = {
    ("degC", "degC"): _IDENT, ("degC", "K"): lambda x: x + 273.15, ("K", "degC"): lambda x: x - 273.15,
    ("K", "K"): _IDENT,
    ("hPa", "kPa"): lambda x: x * 0.1, ("hPa", "hPa"): _IDENT, ("kPa", "kPa"): _IDENT,
    ("Pa", "kPa"): lambda x: x * 1e-3, ("kPa", "hPa"): lambda x: x * 10.0,
    ("%", "%"): _IDENT, ("%", "1"): lambda x: x * 0.01, ("1", "%"): lambda x: x * 100.0,
    ("m/s", "m/s"): _IDENT, ("km/h", "m/s"): lambda x: x / 3.6, ("knot", "m/s"): lambda x: x * 0.514444,
    ("degree", "degree"): _IDENT,
    ("mm", "mm"): _IDENT, ("mm", "mm/hr"): _IDENT,      # mm/hr só com operacao "taxa"
    ("mm/hr", "mm/hr"): _IDENT, ("kg/m^2", "mm"): _IDENT,      # 1 kg de água em 1 m² tem 1 mm
    ("W/m^2", "W/m^2"): _IDENT, ("V", "V"): _IDENT, ("count", "count"): _IDENT, ("1", "1"): _IDENT,
    ("V/m", "V/m"): _IDENT, ("kV/m", "V/m"): lambda x: x * 1e3, ("nA", "nA"): _IDENT,
    ("ppm", "ppm"): _IDENT, ("ppb", "ppb"): _IDENT, ("ppb", "ppm"): lambda x: x * 1e-3, ("ppm", "ppb"): lambda x: x * 1e3,
    ("permil", "permil"): _IDENT, ("Torr", "kPa"): lambda x: x * 0.133322368, ("Torr", "hPa"): lambda x: x * 1.33322368,
    ("ug/m^3", "ug/m^3"): _IDENT, ("ng/m^3", "ug/m^3"): lambda x: x * 1e-3, ("ug", "ug"): _IDENT,
    ("L/h", "L/min"): lambda x: x / 60.0, ("L/min", "L/min"): _IDENT,
    ("m", "m"): _IDENT, ("m", "mm"): lambda x: x * 1e3, ("mm", "m"): lambda x: x * 1e-3, ("s", "s"): _IDENT,
    ("ng/m^3", "ng/m^3"): _IDENT, ("mg/m^3", "ug/m^3"): lambda x: x * 1e3,
    # as unidades dos registradores americanos
    ("degF", "degC"): lambda x: (x - 32.0) / 1.8, ("degF", "K"): lambda x: (x - 32.0) / 1.8 + 273.15,
    ("mph", "m/s"): lambda x: x * 0.44704, ("inHg", "kPa"): lambda x: x * 3.38638867, ("inHg", "hPa"): lambda x: x * 33.8638867,
    ("psi", "kPa"): lambda x: x * 6.89475729, ("bar", "kPa"): lambda x: x * 100.0, ("atm", "kPa"): lambda x: x * 101.325,
    ("W/ft^2", "W/m^2"): lambda x: x * 10.7639104, ("ly/min", "W/m^2"): lambda x: x * 697.33, ("Btu/hr/ft^2", "W/m^2"): lambda x: x * 3.15459,
    ("in", "mm"): lambda x: x * 25.4, ("in", "mm/hr"): lambda x: x * 25.4, ("in/hr", "mm/hr"): lambda x: x * 25.4, ("cm", "mm"): lambda x: x * 10.0, ("ft", "m"): lambda x: x * 0.3048,
    # energia por intervalo: em J/m^2, e a operação "taxa" divide pelos segundos do intervalo
    ("J/m^2", "W/m^2"): _IDENT, ("kJ/m^2", "W/m^2"): lambda x: x * 1e3, ("MJ/m^2", "W/m^2"): lambda x: x * 1e6, ("Wh/m^2", "W/m^2"): lambda x: x * 3.6e3,
}
ENERGIA = ("J/m^2", "kJ/m^2", "MJ/m^2", "Wh/m^2")
# unidades que só se copiam: a coluna entra no NetCDF com o nome e a unidade que tem no arquivo
SO_COPIA = ("degF", "mph", "inHg", "psi", "in", "in/hr", "cm", "ft", "km", "mile", "mg/m^3", "g/m^3", "g/kg", "g/g", "mg/L", "m^3/m^3", "uS/cm", "mS/cm", "S/m",
            "umol/m^2/s", "mmol/m^2/s", "mmol/mol", "umol/mol", "nmol/mol", "1/m", "1/Mm", "1/km", "1/cm^3", "1/L", "m^2/m^2", "dB", "dBZ", "dBm", "A", "mA", "uA", "mV",
            "Hz", "kHz", "W", "kW", "MJ/m^2", "kJ/m^2", "J/m^2", "Wh/m^2", "NTU", "PSU", "Pa", "bar", "dbar", "hour", "min", "day", "L", "mL", "L/s", "m^3/s", "m^3",
            "um", "nm", "kg/m^3", "g", "kg", "N/m^2", "rpm", "lux", "kPa/hr", "ohm", "kohm", "cm/s", "ft/s", "count/s", "pA", "1/mm", "S", "nmi", "cfm", "mm/min",
            "Wh", "kWh", "MW", "VA", "kVA", "var", "J", "kJ", "MJ", "J/cm^2", "kJ/kg", "mW/cm^2", "uW/cm^2", "ug/L", "ng/L", "umol/L", "mmol/L", "mg/kg", "m^3/h", "ft^3/s", "g/m^2",
            "kg/m^2", "kg/m^2/s", "m^2/s", "m^2", "1/s", "MHz", "GHz", "mm/day", "pH", "km/h", "knot", "Torr",
            "W/ft^2", "ly/min", "Btu/hr/ft^2", "ppt", "RFU", "FNU", "FTU", "g/cm^3", "ohm cm", "ohm m", "mL/L", "g/L", "Bq/m^3", "Bq/L", "pCi/L", "uSv/h", "nSv/h", "mSv", "umol/m^3", "mmol/m^3", "umol/kg", "mol/m^2/s", "mol/m^2/day", "kg/ha", "ft^3", "gal", "gal/min", "yd", "acre ft", "deg/s", "T", "mT", "uT", "nT", "gauss",
            "m/s^2", "cd", "mV/m", "1/d", "%/hr", "degC/hr", "hPa/hr", "ug/m^2/s", "nmol/m^2/s", "mg/m^2/s", "W/m^2/sr", "W/m^2/nm", "W/m^2/um", "g/m^2/s", "mm/s", "um/s", "cm^3/s", "L/s/m^2")
CONVERSOES |= {(u, u): _IDENT for u in SO_COPIA}
# como as unidades aparecem nos cabeçalhos -> nome canônico (udunits/CF)
SINONIMOS = {
    "c": "degC", "°c": "degC", "degc": "degC", "deg c": "degC", "celsius": "degC", "oc": "degC",
    "graus c": "degC", "k": "K", "kelvin": "K",
    "hpa": "hPa", "mbar": "hPa", "mb": "hPa", "kpa": "kPa", "pa": "Pa",
    "%": "%", "percent": "%", "1": "1",
    "m/s": "m/s", "m s-1": "m/s", "km/h": "km/h", "kt": "knot", "knot": "knot", "knots": "knot",
    "deg": "degree", "degree": "degree", "degrees": "degree", "°": "degree", "graus": "degree",
    "mm": "mm", "mm/h": "mm/hr", "mm/hr": "mm/hr", "mm h-1": "mm/hr",
    "w/m2": "W/m^2", "w/m^2": "W/m^2", "w m-2": "W/m^2", "v": "V", "volts": "V",
    "v/m": "V/m", "v m-1": "V/m", "kv/m": "kV/m", "na": "nA", "ppm": "ppm", "ppmv": "ppm", "ppb": "ppb", "ppbv": "ppb",
    "permil": "permil", "‰": "permil", "per mil": "permil", "torr": "Torr", "mmhg": "Torr",
    "ug/m3": "ug/m^3", "µg/m3": "ug/m^3", "µg/m³": "ug/m^3", "ug m-3": "ug/m^3", "ng/m3": "ng/m^3", "ng/m³": "ng/m^3",
    "ug": "ug", "µg": "ug", "l/h": "L/h", "l/min": "L/min", "lpm": "L/min", "m": "m", "s": "s",
    "ºc": "degC", "*c": "degC", "*f": "degF", "deg_c": "degC", "degrees c": "degC", "degree c": "degC", "c deg": "degC", "°f": "degF", "ºf": "degF", "f": "degF", "degf": "degF", "deg f": "degF",
    "deg_f": "degF", "degrees f": "degF", "fahrenheit": "degF", "deg k": "K", "degk": "K",
    "mbars": "hPa", "millibar": "hPa", "millibars": "hPa", "inhg": "inHg", "in hg": "inHg", "in. hg": "inHg", "in of mercury": "inHg", "mm hg": "Torr", "psi": "psi", "bar": "bar",
    "dbar": "dbar", "decibars": "dbar", "%rh": "%", "% rh": "%", "rh%": "%", "°%": "%", "pct": "%", "porcentagem": "%",
    "m.s-1": "m/s", "m s^-1": "m/s", "m*s-1": "m/s", "ms-1": "m/s", "m/sec": "m/s", "mps": "m/s", "meters/second": "m/s", "meters/sec": "m/s", "kmh": "km/h", "km/hr": "km/h", "kph": "km/h", "km h-1": "km/h",
    "kts": "knot", "kn": "knot", "mph": "mph", "mi/h": "mph", "ø": "degree", "º": "degree", "degt": "degree", "degn": "degree", "deg true": "degree", "degrees true": "degree", "deg.": "degree",
    "azimuth": "degree", "gr": "degree", "mm/min": "mm/min", "mm h^-1": "mm/hr", "mm.h-1": "mm/hr", "mm/hour": "mm/hr", "in": "in", "inch": "in", "inches": "in", "in.": "in",
    "in/hr": "in/hr", "in/h": "in/hr", "inches/hour": "in/hr", "cm": "cm", "ft": "ft", "feet": "ft", "km": "km", "mi": "mile", "miles": "mile", "nmi": "nmi", "meters": "m", "metros": "m", "sec": "s", "seconds": "s",
    "w/m²": "W/m^2", "wm-2": "W/m^2", "w m^-2": "W/m^2", "w.m-2": "W/m^2", "w/m**2": "W/m^2", "w/sqm": "W/m^2", "watts/m2": "W/m^2", "w/sq.m": "W/m^2", "wm2": "W/m^2",
    "j/m2": "J/m^2", "j/m²": "J/m^2", "j/m^2": "J/m^2", "kj/m2": "kJ/m^2", "kj/m²": "kJ/m^2", "kj/m^2": "kJ/m^2", "kj m-2": "kJ/m^2", "mj/m2": "MJ/m^2", "mj/m²": "MJ/m^2", "mj/m^2": "MJ/m^2",
    "wh/m2": "Wh/m^2", "wh/m²": "Wh/m^2", "wh/m^2": "Wh/m^2", "volt": "V", "vdc": "V", "mv": "mV", "ma": "mA", "ua": "uA", "µa": "uA", "a": "A", "amps": "A",
    "ug/m^3": "ug/m^3", "μg/m3": "ug/m^3", "μg/m³": "ug/m^3", "μg/m^3": "ug/m^3", "µg/m^3": "ug/m^3", "ug/m³": "ug/m^3", "µg m-3": "ug/m^3", "μg m-3": "ug/m^3", "ug m^-3": "ug/m^3", "ng/m^3": "ng/m^3",
    "ng m-3": "ng/m^3", "mg/m3": "mg/m^3", "mg/m³": "mg/m^3", "mg/m^3": "mg/m^3", "g/m3": "g/m^3", "g/m³": "g/m^3", "g/kg": "g/kg", "mg/l": "mg/L",
    "m3/m3": "m^3/m^3", "m³/m³": "m^3/m^3", "m^3/m^3": "m^3/m^3", "us/cm": "uS/cm", "µs/cm": "uS/cm", "ms/cm": "mS/cm", "s/m": "S/m",
    "umol/m2/s": "umol/m^2/s", "µmol/m2/s": "umol/m^2/s", "umol m-2 s-1": "umol/m^2/s", "µmol m-2 s-1": "umol/m^2/s", "µmol/m²/s": "umol/m^2/s", "umol/s/m2": "umol/m^2/s", "µmol/s/m²": "umol/m^2/s", "ue": "umol/m^2/s",
    "umol/mol": "umol/mol", "µmol/mol": "umol/mol", "mmol/mol": "mmol/mol", "nmol/mol": "nmol/mol", "#/cm3": "1/cm^3", "#/cm³": "1/cm^3", "cm-3": "1/cm^3", "1/cm3": "1/cm^3",
    "dbz": "dBZ", "dbm": "dBm", "hz": "Hz", "ntu": "NTU", "psu": "PSU", "hr": "hour", "hours": "hour", "minutes": "min", "days": "day", "kg/m3": "kg/m^3", "deg from n": "degree", "deg from north": "degree", "degrees from north": "degree", "° from north": "degree", "m-1": "1/m", "km-1": "1/km", "s-1": "1/s", "cfm": "cfm", "m3/s": "m^3/s", "m3/sec": "m^3/s", "cumecs": "m^3/s", "cubic feet per second": "ft^3/s", "cubic meters per second": "m^3/s", "degrees celsius": "degC", "degrees fahrenheit": "degF", "millimeters": "mm", "millimetres": "mm",
    "w/ft2": "W/ft^2", "w/ft²": "W/ft^2", "w/sf": "W/ft^2", "w/sqft": "W/ft^2", "w/sq ft": "W/ft^2", "w/sq.ft": "W/ft^2", "btu/hr/ft2": "Btu/hr/ft^2", "ly/min": "ly/min", "langley/min": "ly/min", "cal/cm2/min": "ly/min", "cal/cm²/min": "ly/min",
    "ppt": "ppt", "pptv": "ppt", "ppth": "ppt", "psal": "PSU", "pss": "PSU", "rfu": "RFU", "fnu": "FNU", "ftu": "FTU", "%sat": "%", "% sat": "%", "%satn": "%", "% air sat": "%", "% saturation": "%", "g/cm3": "g/cm^3", "g/cm³": "g/cm^3", "g/cc": "g/cm^3",
    "ohm-cm": "ohm cm", "ohm*cm": "ohm cm", "ω⋅cm": "ohm cm", "ω·cm": "ohm cm", "ωcm": "ohm cm", "ohm.cm": "ohm cm", "ohm-m": "ohm m", "ω·m": "ohm m", "ω": "ohm", "kω": "kohm", "ohms": "ohm",
    "gpm": "gal/min", "gal": "gal", "gallons": "gal", "cf": "ft^3", "cubic feet": "ft^3", "usv/h": "uSv/h", "µsv/h": "uSv/h", "μsv/h": "uSv/h", "bq/m3": "Bq/m^3", "bq/m³": "Bq/m^3",
    "degree celsius": "degC", "deg celsius": "degC", "degree fahrenheit": "degF", "degc.": "degC", "deg.c": "degC", "degree kelvin": "K",
    "kmph": "km/h", "km/hour": "km/h", "kilometers/hour": "km/h", "miles/hour": "mph", "mi/hr": "mph", "meter/sec": "m/s", "metres/sec": "m/s", "m/sec.": "m/s",
    "milligrams per liter": "mg/L", "microsiemens per centimeter": "uS/cm", "millimeters of mercury": "Torr", "miles per hour": "mph", "kilometers per hour": "km/h", "micrograms per cubic meter": "ug/m^3", "hectopascals": "hPa", "cfs": "ft^3/s", "ft3/s": "ft^3/s", "lux": "lux", "lx": "lux", "rpm": "rpm",
}
# as que mudam de sentido com a caixa: o decibel e o decibar, o picoampère e o pascal, o inverso do megametro e o do milímetro
COM_CAIXA = {"dB": "dB", "db": "dbar", "Db": "dbar", "pA": "pA", "Mm-1": "1/Mm", "Mm^-1": "1/Mm", "1/Mm": "1/Mm", "mm-1": "1/mm", "1/mm": "1/mm", "S": "S", "NM": "nmi"}
MEDIDAS = ("valor", "taxa", "rumo")
ESTADOS = ("estado", "codigo", "hexadecimal")
OPERACOES = MEDIDAS + ESTADOS
CAMPOS_VAR = {"coluna", "expressao", "de", "para", "operacao", "codigos", "long_name", "standard_name", "valid_min",
              "valid_max", "comment", "fora_da_faixa_porque", "alerta_abaixo", "alerta_acima", "alerta_porque", "depende_de",
              "acumulada", "ausentes", "ao_agregar", "copia"}      # copia: a unidade do arquivo, que não conheço, sai como está


class FichaFisicaInvalida(ValueError):
    def __init__(self, problemas: list[str]):
        super().__init__("; ".join(problemas))
        self.problemas = problemas


RUMOS = {r: 22.5 * i for i, r in enumerate(("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"))}
RUMOS |= {r.replace("W", "O"): g for r, g in RUMOS.items() if "W" in r}      # o oeste em português


def _sem_enfeite(t: str) -> str:
    """"g/m**3", "g m⁻³", "g.m^-3" e "g/m³" são a mesma unidade."""
    t = unicodedata.normalize("NFKC", t).replace("\u2212", "-").replace("\u03bc", "u").replace("**", "^").replace("^", "").lower()
    t = re.sub(r"\s*(?:\bper\b|/)\s*", "/", t)
    return re.sub(r"[\s.*\u00b7]*(?<![a-z])([a-z]+)-(\d)(?!\d)", lambda m: "/" + m[1] + ("" if m[2] == "1" else m[2]), t).strip()


_SEM_ENFEITE = {_sem_enfeite(u): u for u in dict.fromkeys(b for a in CONVERSOES for b in a) if u not in COM_CAIXA.values() and len(u) > 3} | {
    _sem_enfeite(k): u for k, u in SINONIMOS.items() if len(k) > 3}


def unidade(texto: str) -> str:
    # o ° que passou por uma codificação errada
    t = " ".join(str(texto).replace("\u252c\u2591", "°").replace("Â°", "°").replace("\ufffdC", "°C").replace("\ufffdF", "°F").split())
    return COM_CAIXA.get(t) or SINONIMOS.get(t.lower()) or _SEM_ENFEITE.get(_sem_enfeite(t), t)


def normalizar(ficha: dict) -> dict:
    """Confere a ficha inteira e devolve uma cópia com as unidades canônicas.
    Todos os problemas de uma vez, prontos para o modelo ou a pessoa corrigir."""
    f = copy.deepcopy(ficha)
    p = []
    if not f.get("aparelho"):
        p.append("falta 'aparelho' (nome curto, sem espaços)")
    variaveis = f.get("variaveis")
    if not isinstance(variaveis, dict) or not variaveis:
        p.append("falta 'variaveis' (nome da variável no NetCDF -> como calcular)")
        raise FichaFisicaInvalida(p)
    for nome, v in variaveis.items():
        if not isinstance(v, dict):
            p.append(f"{nome}: deve ser um objeto")
            continue
        extra = set(v) - CAMPOS_VAR
        if extra:
            p.append(f"{nome}: campos desconhecidos {sorted(extra)}; os possíveis são {sorted(CAMPOS_VAR)}")
        if bool(v.get("coluna")) == bool(v.get("expressao")):
            p.append(f"{nome}: falta 'coluna' (o nome da coluna no arquivo)" if not v.get("coluna") else
                     f"{nome}: use 'coluna' ou 'expressao', e não as duas")
        elif v.get("expressao"):
            try:
                ID.analisar(v["expressao"])
            except ID.ExpressaoInvalida as e:
                p.append(f"{nome}: {e}")
        v["operacao"] = v.get("operacao") or "valor"
        if v["operacao"] not in OPERACOES:
            p.append(f"{nome}: operacao {v['operacao']!r} não existe; use {list(OPERACOES)}")
        if v["operacao"] in ESTADOS:
            v["de"] = v["para"] = "1"
            if v["operacao"] == "codigo" and not (isinstance(v.get("codigos"), dict) and v["codigos"]
                                                  and all(isinstance(k, int) for k in v["codigos"].values())):
                p.append(f"{nome}: a operacao 'codigo' precisa de 'codigos', um número inteiro para cada texto da coluna")
        if v["operacao"] == "rumo":
            v["de"] = v["para"] = "degree"
        de, para = unidade(v.get("de", "")), unidade(v.get("para", ""))
        v["de"], v["para"] = de, para
        if (de, para) not in CONVERSOES and not (v.get("copia") and de and de == para and v["operacao"] == "valor"):
            possiveis = sorted(b for a, b in CONVERSOES if a == de)
            if possiveis:
                p.append(f"{nome}: não sei converter {de!r} em {para!r}; de {de!r} sei ir para {possiveis}")
            else:
                p.append(f"{nome}: unidade de origem {de!r} desconhecida; as conhecidas são "
                         f"{sorted({a for a, _ in CONVERSOES})}")
        potencia = de in ENERGIA and para == "W/m^2"
        if v["operacao"] == "taxa" and not para.endswith("/hr") and not potencia:
            p.append(f"{nome}: operacao 'taxa' dá um valor por hora; 'para' deve ser algo como 'mm/hr'")
        if (para.endswith("/hr") and not de.endswith("/hr") or potencia) and v["operacao"] != "taxa":
            p.append(f"{nome}: de {de!r} para {para!r} só com operacao 'taxa'")
        if not isinstance(v.get("acumulada", False), bool) or v.get("acumulada") and (v["operacao"] not in ("valor", "taxa") or not v.get("coluna")):
            p.append(f"{nome}: 'acumulada' é true ou false, e só vale para uma coluna, com operacao 'valor' ou 'taxa'")
        if v.get("ausentes") is not None and not (isinstance(v["ausentes"], list) and all(isinstance(x, (int, float)) for x in v["ausentes"])):
            p.append(f"{nome}: ausentes deve ser uma lista de números, como [999.0]")
        if v.get("ao_agregar", "media") not in ("media", "soma"):
            p.append(f"{nome}: ao_agregar deve ser \"media\" ou \"soma\"")
        for lim in ("valid_min", "valid_max", "alerta_abaixo", "alerta_acima"):
            if lim in v and not isinstance(v[lim], (int, float)):
                p.append(f"{nome}: {lim} deve ser um número")
        if not v.get("long_name"):
            p.append(f"{nome}: falta long_name (descrição curta, em inglês, como na ARM)")
    if f.get("chuva") and f["chuva"] not in variaveis:
        p.append(f"'chuva' aponta para {f['chuva']!r}, que não está em variaveis")
    for nome, v in variaveis.items():
        for x in (v.get("depende_de") or []) if isinstance(v, dict) else []:
            if x == nome or x not in variaveis or variaveis[x].get("operacao") in ESTADOS:
                p.append(f"{nome}: depende_de cita {x!r}, que não é outra medida da ficha")
    for x in f.get("decisoes") or []:
        if x not in variaveis or variaveis[x].get("operacao") in ESTADOS:
            p.append(f"decisoes cita {x!r}, que não é uma medida da ficha")
    if f.get("conferencias"):
        p += ID.problemas(f["conferencias"])
    if f.get("agregar") is not None:
        a = f["agregar"]
        if not isinstance(a, dict) or set(a) - {"estado", "assenta_s", "amostras_min", "eventos"}:
            p.append("agregar deve ser um objeto com estado, assenta_s, amostras_min e eventos (todos opcionais)")
        elif a.get("eventos") and any(isinstance(v, dict) and v.get("operacao") in MEDIDAS and v.get("ao_agregar") != "soma" for v in variaveis.values()):
            p.append("com agregar.eventos, cada linha é um evento: toda medida precisa de \"ao_agregar\": \"soma\"")
        elif a.get("assenta_s") and not a.get("estado"):
            p.append("agregar: 'assenta_s' só faz sentido com 'estado', a coluna que diz quando a entrada mudou")
    if p:
        raise FichaFisicaInvalida(p)
    return f


def colunas(ficha: dict) -> list[str]:
    """Todas as colunas do arquivo que a ficha usa: nas variáveis, nas conferências e na agregação."""
    usadas: list[str] = []
    for v in ficha["variaveis"].values():
        usadas += [v["coluna"]] if v.get("coluna") else ID.colunas(v["expressao"])
    usadas += ID.usadas(ficha.get("conferencias"))
    if (ficha.get("agregar") or {}).get("estado"):
        usadas.append(ficha["agregar"]["estado"])
    return list(dict.fromkeys(usadas))


def colunas_de_texto(ficha: dict) -> list[str]:
    return list(dict.fromkeys(v["coluna"] for v in ficha["variaveis"].values() if v["operacao"] in ("codigo", "hexadecimal", "rumo")))


def _hexa(x) -> float:
    try:
        return float(int(str(x).strip(), 16))
    except ValueError:
        return np.nan


def diferenca(x: pd.Series, passo_s: float) -> np.ndarray:
    """Quanto o contador andou desde a linha anterior (a tabela está na ordem do relógio)."""
    v = x.to_numpy(dtype=float)
    dt = np.r_[np.nan, (x.index[1:] - x.index[:-1]).total_seconds().to_numpy(dtype=float)] if len(x) else np.zeros(0)
    d = np.r_[np.nan, np.diff(v)] if len(v) else v
    with np.errstate(invalid="ignore"):
        d = np.where(d < 0, v, d)                        # recomeçou: o que ele já contou desde o zero
        d = np.where((dt > 1.5 * passo_s) & (d != 0), np.nan, d)
    return np.round(d, 6)


def _separar_acumuladas(ficha: dict, tabela: pd.DataFrame, passo_s: float) -> pd.DataFrame:
    """Uma coluna a mais para cada contador, com a diferença entre linhas: tem de ser feita antes de separar os dias."""
    cols = list(dict.fromkeys(v["coluna"] for v in ficha["variaveis"].values() if v.get("acumulada")))
    if not cols or not len(tabela):
        return tabela
    atributos = dict(tabela.attrs)
    tabela = tabela.sort_index(kind="mergesort")
    passos = pd.Series(tabela.index).diff().dt.total_seconds()
    comum = float(passos[passos > 0].median()) if (passos > 0).any() else passo_s
    for c in cols:
        tabela[f"{c}__diferenca"] = diferenca(tabela[c], max(comum, 1.0))
    tabela.attrs = atributos
    return tabela


def valores(ficha: dict, nome: str, tabela, duracao_s) -> np.ndarray:
    if f"{nome}__media" in tabela:                       # já agregado no passo do NetCDF
        return tabela[f"{nome}__media"].to_numpy(dtype=float)
    v = ficha["variaveis"][nome]
    if v["operacao"] == "codigo":
        return tabela[v["coluna"]].map(lambda x: v["codigos"].get(str(x).strip(), np.nan)).to_numpy(dtype=float)
    if v["operacao"] == "hexadecimal":
        return tabela[v["coluna"]].map(_hexa).to_numpy(dtype=float)
    if v["operacao"] == "rumo":
        return tabela[v["coluna"]].map(lambda x: RUMOS.get(str(x).strip().upper(), np.nan)).to_numpy(dtype=float)
    coluna = f"{v['coluna']}__diferenca" if v.get("acumulada") else v.get("coluna")
    x = ID.avaliar(v["expressao"], tabela).astype(float) if v.get("expressao") else tabela[coluna].to_numpy(dtype=float)
    if v.get("ausentes"):
        x = np.where(np.isin(x, np.asarray(v["ausentes"], dtype=float)), np.nan, x)
    y = (CONVERSOES.get((v["de"], v["para"])) or _IDENT)(x)
    if v["operacao"] == "taxa":
        dur = np.asarray(duracao_s, dtype=float)
        por = 1.0 if v["de"] in ENERGIA else 3600.0       # J/m^2 no intervalo -> W/m^2; mm no intervalo -> mm/hr
        with np.errstate(divide="ignore", invalid="ignore"):
            y = np.where(dur > 0, y * por / dur, np.nan)
    return y


def qc(v: dict, x: np.ndarray) -> np.ndarray:
    q = np.zeros(x.shape, dtype=np.int64)
    falta = ~np.isfinite(x)
    q[falta] |= 1
    with np.errstate(invalid="ignore"):
        if v.get("valid_min") is not None:
            q[~falta & (x < v["valid_min"])] |= 2
        if v.get("valid_max") is not None:
            q[~falta & (x > v["valid_max"])] |= 4
    return q


def _segundos_desde_a_troca(estado: pd.Series) -> np.ndarray:
    """Há quanto tempo a entrada é a mesma. Antes da primeira linha não se sabe: conta como troca."""
    muda = (estado != estado.shift()).to_numpy()
    t = pd.Series(estado.index)
    return (t - t.where(muda).ffill()).dt.total_seconds().to_numpy()


def _media_de_direcao(x: pd.Series, grupo) -> tuple[pd.Series, pd.Series]:
    """Média e desvio de ângulos: entre 350 e 10 graus o meio é 0, e não 180."""
    r = np.deg2rad(x)
    s, c = np.sin(r).groupby(grupo).mean(), np.cos(r).groupby(grupo).mean()
    juntos = np.sqrt(s**2 + c**2).clip(1e-12, 1.0)
    return np.rad2deg(np.arctan2(s, c)) % 360, np.rad2deg(np.sqrt(-2 * np.log(juntos)))


def agregar(ficha: dict, tabela: pd.DataFrame, passo_s: float) -> pd.DataFrame:
    """Uma linha por passo, com a média, o desvio e o número de amostras de cada variável."""
    regra = ficha.get("agregar")
    if regra is None or not len(tabela):
        return tabela
    tabela = tabela.sort_index(kind="mergesort")
    grupo = tabela.index.floor(f"{int(passo_s)}s")
    dur = tabela["Interval"].to_numpy(float) if "Interval" in tabela else np.full(len(tabela), float(passo_s))
    fora: dict[str, pd.Series] = {}
    for nome, v in ficha["variaveis"].items():
        x = pd.Series(valores(ficha, nome, tabela, dur), index=tabela.index)
        g = x.groupby(grupo)
        if v.get("ao_agregar") == "soma":
            fora[f"{nome}__media"] = g.sum(min_count=1)
            if v["operacao"] == "taxa" and not regra.get("eventos"):    # a taxa de cada linha já é por hora: vale a média
                fora[f"{nome}__media"] = g.mean()
        elif v["operacao"] in ESTADOS:                   # mudou no meio do passo: não há um valor só
            fora[f"{nome}__media"] = g.first().where((g.min() == g.max()) & (g.count() == g.size()))
        elif v["para"] == "degree":
            fora[f"{nome}__media"], fora[f"{nome}__desvio"] = _media_de_direcao(x, grupo)
        else:
            fora[f"{nome}__media"], fora[f"{nome}__desvio"] = g.mean(), g.std()
    saida = pd.DataFrame(fora)
    um = pd.Series(1.0, index=tabela.index)
    saida["__amostras"] = um.groupby(grupo).sum()
    if regra.get("eventos"):                             # entre o primeiro e o último evento, minuto sem linha é minuto sem chuva
        saida = saida.reindex(pd.date_range(saida.index[0], saida.index[-1], freq=f"{int(passo_s)}s"), fill_value=0.0)
    saida["__assentando"] = 0.0
    if regra.get("estado") and regra.get("assenta_s"):
        cedo = _segundos_desde_a_troca(tabela[regra["estado"]]) < float(regra["assenta_s"])
        saida["__assentando"] = pd.Series(cedo.astype(float), index=tabela.index).groupby(grupo).max()
    saida["Interval"] = float(passo_s)
    saida.index = pd.DatetimeIndex(saida.index, name="time")
    saida.attrs = dict(tabela.attrs)
    return saida


def ler(leitura: dict, ficha: dict, arquivos, rec, const) -> pd.DataFrame:
    """Lê com a ficha de leitura, refaz as conferências nas linhas como estão no arquivo e agrega."""
    from geracao_netcdf import ficha as F
    tabela = F.ler(leitura, arquivos, rec, const)
    contas = ID.conferir(ficha.get("conferencias") or [], tabela)
    passo = float((const or {}).get("integration_time", 60))
    tabela = agregar(ficha, _separar_acumuladas(ficha, tabela, passo), passo)
    tabela.attrs["conferencias"] = contas
    return tabela


def calcular(ficha: dict):
    regra = ficha.get("agregar")

    def _calcular(grade, const):
        dados = grade.dados
        passo = float(grade.passo_s)
        dur = dados["Interval"].to_numpy(float) if "Interval" in dados else np.full(len(grade), passo)
        dur = np.where(np.isfinite(dur) & (dur > 0), dur, passo)
        out = {"time_bounds": grade.limites(dur)}
        calc = {nome: valores(ficha, nome, dados, dur) for nome in ficha["variaveis"]}
        for nome, v in ficha["variaveis"].items():
            x = out[nome] = calc[nome]
            if v["operacao"] in ESTADOS:
                continue
            q = qc(v, x)
            for outra in v.get("depende_de") or []:
                q[(qc(ficha["variaveis"][outra], calc[outra]) & 6) > 0] |= 32 if regra is not None else 8
            if regra is not None:
                n = dados["__amostras"].to_numpy(float)
                with np.errstate(invalid="ignore"):
                    if not regra.get("eventos"):           # nenhum evento no passo é uma medida: zero
                        q[n < float(regra.get("amostras_min") or 1)] |= 8
                    q[dados["__assentando"].to_numpy(float) > 0] |= 16
                if v.get("ao_agregar") != "soma":
                    out[f"{nome}_std"] = dados[f"{nome}__desvio"].to_numpy(float)
            out[f"qc_{nome}"] = q
        if regra is not None:
            out["number_samples"] = dados["__amostras"].fillna(0).to_numpy(float)
        return out
    return _calcular


def receita(ficha: dict):
    """Receita para o leitor da ficha de leitura (geracao_netcdf.ficha): as
    colunas canônicas são as colunas que a ficha da física usa."""
    from geracao_netcdf.ficha import Receita
    ficha = normalizar(ficha)
    cols, texto = colunas(ficha), colunas_de_texto(ficha)
    return Receita(nome=ficha["aparelho"], contagens=[], obrigatorias=cols, opcionais=[],
                   numericas=[c for c in cols if c not in texto], texto=texto, dimensoes=lambda const: {},
                   calcular=calcular(ficha), descricao=ficha.get("titulo", ""))


# --------------------------------------------------------------------------
# esquema do NetCDF a partir da ficha
# --------------------------------------------------------------------------

def _modelo_tempo() -> dict:
    """Variáveis de tempo e de posição já no padrão ARM 1.3 (as do Parsivel²)."""
    from geracao_netcdf.aparelhos import caminho_do_aparelho
    base = json.loads((caminho_do_aparelho("parsivel2") / "netCDF_info.json").read_text(encoding="utf-8"))
    return base


def _variavel_de_estado(v: dict) -> dict:
    attrs = {"Datatype": "int32", "dimensions": ["time"], "Optional": False, "value": "__AUTO__", "long_name": v["long_name"],
             "units": "1", "missing_value": -9999}
    origem = f"From column {v['coluna']!r} of the raw file."
    if v["operacao"] == "codigo":
        attrs["flag_values"] = sorted(v["codigos"].values())
        attrs["flag_meanings"] = " ".join(k for k, _ in sorted(v["codigos"].items(), key=lambda x: x[1]))
    elif v["operacao"] == "hexadecimal":
        origem = f"Integer value of the hexadecimal status word in column {v['coluna']!r} of the raw file."
    attrs["comment"] = ((v.get("comment") or "") + " " + origem).strip()
    return attrs


LIMITES_DO_TEMPO = ("Seconds relative to time:units (ARM Data File Standards 1.3, 6.1.4). Start and end of each sampling interval, whichever of "
                    "the two the raw time stamp marks. Time steps without observation carry the nominal step [time, time + step].")


# o que uma pessoa aceitou marcar, das recomendações do segundo agente (geracao_netcdf/decisoes.py)
BITS_DE_DECISAO = (("Flagged as bad by a person after the validation of the site instruments, see the global attribute quality_decisions.", "Bad"),
                   ("Flagged as suspect by a person after the validation of the site instruments, see the global attribute quality_decisions.",
                    "Indeterminate"))


def _bit_de_decisao(ficha: dict) -> int:
    """O primeiro bit livre, o mesmo em todas as variáveis do aparelho."""
    depende = any(v.get("depende_de") for v in ficha["variaveis"].values())
    return (6 if depende else 5) + 1 if ficha.get("agregar") is not None else 5 if depende else 4


def _por_extenso(segundos: float) -> str:
    """300 -> '5 minutes', como a ARM escreve os intervalos."""
    n, unidade_ = (segundos / 60, "minute") if segundos % 60 == 0 else (segundos, "second")
    return f"{n:g} {unidade_}{'' if n == 1 else 's'}"


def esquema(ficha: dict, sitio: dict | None = None) -> dict:
    """netCDF_info.json montado da ficha: tempo e posição no padrão ARM 1.3,
    uma variável e um qc_ por entrada da ficha, e os atributos globais."""
    ficha = normalizar(ficha)
    base = _modelo_tempo()
    V = base["variables"]
    variaveis = {k: V[k] for k in ("base_time", "time_offset", "time", "time_bounds")}
    variaveis["time_bounds"] = V["time_bounds"] | {"comment": LIMITES_DO_TEMPO}        # o texto do molde fala do telegrama do Parsivel²
    regra = ficha.get("agregar")
    for nome, v in ficha["variaveis"].items():
        if v["operacao"] in ESTADOS:
            variaveis[nome] = _variavel_de_estado(v)
            continue
        attrs = {"Datatype": "float32", "dimensions": ["time"], "Optional": False, "value": "__AUTO__",
                 "long_name": v["long_name"], "units": v["para"], "missing_value": -9999.0}
        for k in ("valid_min", "valid_max"):
            if v.get(k) is not None:
                attrs[k] = float(v[k])
        if v.get("standard_name"):
            attrs["standard_name"] = v["standard_name"]
        attrs["ancillary_variables"] = f"qc_{nome}"
        comentario = v.get("comment") or ""
        fonte = f"column {v['coluna']!r}" if v.get("coluna") else f"the expression {v['expressao']!r} over the columns"
        soma = v.get("ao_agregar") == "soma" and (v["operacao"] != "taxa" or bool((regra or {}).get("eventos")))
        eventos = regra is not None and bool(regra.get("eventos"))
        origem = (("" if regra is None else "Sum of the events in the interval; between the first and the last event of the record, an interval without events is zero. " if eventos
                   else "Sum of the samples in the interval. " if soma else "Mean of the samples in the interval. ") + f"From {fonte} of the raw file"
                  + (", an accumulated total: difference between consecutive records" if v.get("acumulada") else "")
                  + (", compass points converted to degrees" if v["operacao"] == "rumo" else "")
                  + (f", converted from {v['de']} to {v['para']}" if v["de"] != v["para"] else "")
                  + (("; energy per interval divided by the interval length" if v["de"] in ENERGIA else "; amount per interval scaled to a rate (x 3600 / interval length)")
                     if v["operacao"] == "taxa" else "")
                  + (f"; {', '.join(f'{x:g}' for x in v['ausentes'])} in the raw file means no measurement" if v.get("ausentes") else "") + ".")
        attrs["comment"] = (comentario + " " + origem).strip()
        if regra is not None:
            attrs["cell_methods"] = "time: sum" if soma else "time: mean"
        variaveis[nome] = attrs
        if regra is not None and v.get("ao_agregar") != "soma":
            variaveis[f"{nome}_std"] = {"Datatype": "float32", "dimensions": ["time"], "Optional": False, "value": "__AUTO__",
                                        "long_name": f"Standard deviation of {v['long_name']}", "units": v["para"],
                                        "missing_value": -9999.0, "ancillary_variables": f"qc_{nome}", "cell_methods": "time: standard_deviation"}
        bits = {"flag_method": "bit",
                "bit_1_description": "Value is equal to missing_value.", "bit_1_assessment": "Bad",
                "bit_2_description": "Value is less than the valid_min.", "bit_2_assessment": "Bad",
                "bit_3_description": "Value is greater than the valid_max.", "bit_3_assessment": "Bad"}
        if regra is not None:
            minimo = int(regra.get("amostras_min") or 1)
            bits |= {"bit_4_description": "Not used." if eventos else f"Fewer than {minimo} samples in the interval.", "bit_4_assessment": "Indeterminate",
                     "bit_5_description": (f"The inlet ({regra['estado']}) changed less than {regra['assenta_s']:g} s before a sample of the "
                                           "interval: the value may still be from the previous inlet." if regra.get("assenta_s") else "Not used."),
                     "bit_5_assessment": "Bad"}
        if v.get("depende_de"):
            k = 6 if regra is not None else 4
            bits |= {f"bit_{k}_description": f"A quantity this one depends on ({', '.join(v['depende_de'])}) is outside its valid range.",
                     f"bit_{k}_assessment": "Bad"}
        if ficha.get("decisoes"):
            for k, (texto, avaliacao) in enumerate(BITS_DE_DECISAO, _bit_de_decisao(ficha)):
                bits |= {f"bit_{k}_description": texto, f"bit_{k}_assessment": avaliacao}
        variaveis[f"qc_{nome}"] = {"Datatype": "int32", "dimensions": ["time"], "Optional": False,
                                   "value": "__AUTO__",
                                   "long_name": f"Quality check results on variable: {v['long_name']}",
                                   "units": "1", "description": ARM_QC_DESCRICAO,
                                   "standard_name": "quality_flag", **bits}
    if regra is not None:
        variaveis["number_samples"] = {"Datatype": "int32", "dimensions": ["time"], "Optional": False, "value": "__AUTO__",
                                       "long_name": f"Number of {'events' if regra.get('eventos') else 'samples'} in the interval", "units": "1", "missing_value": -9999}
    sitio = sitio or {}
    for k in ("lat", "lon", "alt"):
        variaveis[k] = copy.deepcopy(V[k])
        if k in sitio:
            variaveis[k]["value"] = sitio[k]
    globais = copy.deepcopy(base["global attributes"])
    for k in ("serial_number", "effective_measurement_area", "quality_decisions"):
        globais.pop(k, None)
    # nome do arquivo e plataforma do próprio aparelho (o modelo de tempo vem do Parsivel²)
    plataforma = "".join(c for c in ficha["aparelho"].lower() if c.isalnum())
    globais["platform_id"] = {"value": plataforma, "Optional": False}
    globais["datastream"] = {"value": f"att{plataforma}CA.b1", "Optional": False}
    passo = _por_extenso(ficha.get("passo_s") or 60)      # o molde é do Parsivel², de 1 minuto
    globais["sampling_interval"] = {"value": passo, "Optional": False}
    if regra is not None:                                 # o passo é a média de amostras mais frequentes
        globais["averaging_interval"] = {"value": passo, "Optional": False}
    globais["title"] = {"value": ficha.get("titulo") or ficha["aparelho"], "Optional": False}
    globais["description"] = {"value": ficha.get("descricao") or ficha.get("titulo") or ficha["aparelho"],
                              "Optional": False}
    for k, val in (ficha.get("globais") or {}).items():
        globais[k] = {"value": val, "Optional": False}
    constantes = {}
    if ficha.get("decisoes"):                        # "default": as variáveis que o segundo agente valida; relógio errado pega todas
        todas = [n for n in variaveis if n.startswith("qc_") and n != "qc_time"]
        k = _bit_de_decisao(ficha)
        constantes = {"constantes": {"decision_bits": {"bad": k, "suspect": k + 1, "variables": {
            "default": [f"qc_{n}" for n in ficha["decisoes"]], "relogio": todas}}}}
        globais["quality_decisions"] = {"value": "__AUTO__", "Optional": False}
    return {
        "_sobre": (f"Gerado por geracao_netcdf.fisica_ficha a partir da ficha da física de "
                   f"{ficha['aparelho']}; não edite à mão: edite a ficha e gere de novo."),
        "netcdf_format": "NETCDF4_CLASSIC",
        **constantes,
        "global attributes": globais,
        "dimensions": {"time": "arquivo diário: o núcleo cria", "bound": 2},
        "variables": variaveis,
    }


# --------------------------------------------------------------------------
# aparelho registrado a partir das duas fichas
# --------------------------------------------------------------------------

def globais(grade, const) -> dict[str, str]:
    """O que o arquivo bruto diz de si em cada dia: que logger gravou, e a diferença entre o relógio do aparelho e o do
    computador que o gravou. Só entra no NetCDF o que o esquema pede (`__AUTO__`)."""
    from geracao_netcdf.ficha import RELOGIO, SERIE
    series = grade.dados[SERIE].dropna().unique() if SERIE in grade.dados else ()
    x = pd.to_numeric(grade.dados[RELOGIO], errors="coerce").dropna() if RELOGIO in grade.dados else ()
    return {"serial_number": ", ".join(sorted(map(str, series))) or "unknown",
            "clock_offset": f"{x.median():.1f} minutes: instrument clock minus the clock of the computer that logged it, median of the day"
            if len(x) else "unknown"}


def plugin(pasta: str | Path) -> SimpleNamespace:
    """Plug-in de um aparelho descrito só por fichas: `ficha_leitura.json` (como
    o arquivo está escrito) e `ficha_fisica.json` (o que vira cada variável)."""
    from geracao_netcdf import ficha as F
    pasta = Path(pasta)
    leitura = F.carregar(pasta / "ficha_leitura.json")
    fisica = normalizar(json.loads((pasta / "ficha_fisica.json").read_text(encoding="utf-8")))
    rec = receita(fisica)
    guardada: dict = {}

    def _ler(arquivos, const):
        """A mesma leitura vale para todos os dias de um arquivo que cobre meses: guarda a última."""
        chave = tuple((str(a), Path(a).stat().st_size, Path(a).stat().st_mtime_ns) for a in arquivos) + (repr(sorted((const or {}).items())),)
        if guardada.get("chave") != chave:
            guardada.update(chave=chave, tabela=ler(leitura, fisica, arquivos, rec, const))
        return guardada["tabela"]
    return SimpleNamespace(ler=_ler, dimensoes=rec.dimensoes, calcular=rec.calcular, globais=globais,
                           ficha_fisica=fisica, ficha_leitura=leitura)
