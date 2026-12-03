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

Operações: "valor" (padrão: a coluna convertida de unidade) e "taxa" (quantidade
por intervalo -> por hora: x 3600 / duração do intervalo). Cada variável ganha
um qc_<variável> com os bits da ARM (sem valor; abaixo de valid_min; acima de valid_max).
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np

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
    ("mm/hr", "mm/hr"): _IDENT,
    ("W/m^2", "W/m^2"): _IDENT, ("V", "V"): _IDENT, ("count", "count"): _IDENT,
}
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
}
OPERACOES = ("valor", "taxa")
CAMPOS_VAR = {"coluna", "de", "para", "operacao", "long_name", "standard_name", "valid_min",
              "valid_max", "comment"}


class FichaFisicaInvalida(ValueError):
    def __init__(self, problemas: list[str]):
        super().__init__("; ".join(problemas))
        self.problemas = problemas


def unidade(texto: str) -> str:
    t = str(texto).strip()
    return SINONIMOS.get(t.lower(), t)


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
        if not v.get("coluna"):
            p.append(f"{nome}: falta 'coluna' (o nome da coluna no arquivo)")
        v["operacao"] = v.get("operacao") or "valor"
        if v["operacao"] not in OPERACOES:
            p.append(f"{nome}: operacao {v['operacao']!r} não existe; use {list(OPERACOES)}")
        de, para = unidade(v.get("de", "")), unidade(v.get("para", ""))
        v["de"], v["para"] = de, para
        if (de, para) not in CONVERSOES:
            possiveis = sorted(b for a, b in CONVERSOES if a == de)
            if possiveis:
                p.append(f"{nome}: não sei converter {de!r} em {para!r}; de {de!r} sei ir para {possiveis}")
            else:
                p.append(f"{nome}: unidade de origem {de!r} desconhecida; as conhecidas são "
                         f"{sorted({a for a, _ in CONVERSOES})}")
        if v["operacao"] == "taxa" and not para.endswith("/hr"):
            p.append(f"{nome}: operacao 'taxa' dá um valor por hora; 'para' deve ser algo como 'mm/hr'")
        if para.endswith("/hr") and de != para and v["operacao"] != "taxa":
            p.append(f"{nome}: de {de!r} para {para!r} só com operacao 'taxa'")
        for lim in ("valid_min", "valid_max"):
            if lim in v and not isinstance(v[lim], (int, float)):
                p.append(f"{nome}: {lim} deve ser um número")
        if not v.get("long_name"):
            p.append(f"{nome}: falta long_name (descrição curta, em inglês, como na ARM)")
    if f.get("chuva") and f["chuva"] not in variaveis:
        p.append(f"'chuva' aponta para {f['chuva']!r}, que não está em variaveis")
    if p:
        raise FichaFisicaInvalida(p)
    return f


def colunas(ficha: dict) -> list[str]:
    return list(dict.fromkeys(v["coluna"] for v in ficha["variaveis"].values()))


def valores(ficha: dict, nome: str, tabela, duracao_s) -> np.ndarray:
    v = ficha["variaveis"][nome]
    x = tabela[v["coluna"]].to_numpy(dtype=float)
    y = CONVERSOES[(v["de"], v["para"])](x)
    if v["operacao"] == "taxa":
        dur = np.asarray(duracao_s, dtype=float)
        with np.errstate(divide="ignore", invalid="ignore"):
            y = np.where(dur > 0, y * 3600.0 / dur, np.nan)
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


def calcular(ficha: dict):
    def _calcular(grade, const):
        dados = grade.dados
        passo = float(grade.passo_s)
        dur = dados["Interval"].to_numpy(float) if "Interval" in dados else np.full(len(grade), passo)
        dur = np.where(np.isfinite(dur) & (dur > 0), dur, passo)
        out = {"time_bounds": grade.limites(dur)}
        for nome, v in ficha["variaveis"].items():
            x = valores(ficha, nome, dados, dur)
            out[nome] = x
            out[f"qc_{nome}"] = qc(v, x)
        return out
    return _calcular


def receita(ficha: dict):
    """Receita para o leitor da ficha de leitura (geracao_netcdf.ficha): as
    colunas canônicas são as colunas que a ficha da física usa."""
    from geracao_netcdf.ficha import Receita
    ficha = normalizar(ficha)
    cols = colunas(ficha)
    return Receita(nome=ficha["aparelho"], contagens=[], obrigatorias=cols, opcionais=[],
                   numericas=cols, texto=[], dimensoes=lambda const: {},
                   calcular=calcular(ficha), descricao=ficha.get("titulo", ""))


# --------------------------------------------------------------------------
# esquema do NetCDF a partir da ficha
# --------------------------------------------------------------------------

def _modelo_tempo() -> dict:
    """Variáveis de tempo e de posição já no padrão ARM 1.3 (as do Parsivel²)."""
    from geracao_netcdf.aparelhos import caminho_do_aparelho
    base = json.loads((caminho_do_aparelho("parsivel2") / "netCDF_info.json").read_text(encoding="utf-8"))
    return base


def esquema(ficha: dict, sitio: dict | None = None) -> dict:
    """netCDF_info.json montado da ficha: tempo e posição no padrão ARM 1.3,
    uma variável e um qc_ por entrada da ficha, e os atributos globais."""
    ficha = normalizar(ficha)
    base = _modelo_tempo()
    V = base["variables"]
    variaveis = {k: V[k] for k in ("base_time", "time_offset", "time", "time_bounds")}
    for nome, v in ficha["variaveis"].items():
        attrs = {"Datatype": "float32", "dimensions": ["time"], "Optional": False, "value": "__AUTO__",
                 "long_name": v["long_name"], "units": v["para"], "missing_value": -9999.0}
        for k in ("valid_min", "valid_max"):
            if v.get(k) is not None:
                attrs[k] = float(v[k])
        if v.get("standard_name"):
            attrs["standard_name"] = v["standard_name"]
        attrs["ancillary_variables"] = f"qc_{nome}"
        comentario = v.get("comment") or ""
        origem = (f"From column {v['coluna']!r} of the raw file"
                  + (f", converted from {v['de']} to {v['para']}" if v["de"] != v["para"] else "")
                  + ("; amount per interval scaled to a rate (x 3600 / interval length)"
                     if v["operacao"] == "taxa" else "") + ".")
        attrs["comment"] = (comentario + " " + origem).strip()
        variaveis[nome] = attrs
        bits = {"flag_method": "bit",
                "bit_1_description": "Value is equal to missing_value.", "bit_1_assessment": "Bad",
                "bit_2_description": "Value is less than the valid_min.", "bit_2_assessment": "Bad",
                "bit_3_description": "Value is greater than the valid_max.", "bit_3_assessment": "Bad"}
        variaveis[f"qc_{nome}"] = {"Datatype": "int32", "dimensions": ["time"], "Optional": False,
                                   "value": "__AUTO__",
                                   "long_name": f"Quality check results on variable: {v['long_name']}",
                                   "units": "1", "description": ARM_QC_DESCRICAO,
                                   "standard_name": "quality_flag", **bits}
    sitio = sitio or {}
    for k in ("lat", "lon", "alt"):
        variaveis[k] = copy.deepcopy(V[k])
        if k in sitio:
            variaveis[k]["value"] = sitio[k]
    globais = copy.deepcopy(base["global attributes"])
    for k in ("serial_number", "effective_measurement_area"):
        globais.pop(k, None)
    # nome do arquivo e plataforma do próprio aparelho (o modelo de tempo vem do Parsivel²)
    plataforma = "".join(c for c in ficha["aparelho"].lower() if c.isalnum())
    globais["platform_id"] = {"value": plataforma, "Optional": False}
    globais["datastream"] = {"value": f"att{plataforma}CA.b1", "Optional": False}
    globais["title"] = {"value": ficha.get("titulo") or ficha["aparelho"], "Optional": False}
    globais["description"] = {"value": ficha.get("descricao") or ficha.get("titulo") or ficha["aparelho"],
                              "Optional": False}
    for k, val in (ficha.get("globais") or {}).items():
        globais[k] = {"value": val, "Optional": False}
    return {
        "_sobre": (f"Gerado por geracao_netcdf.fisica_ficha a partir da ficha da física de "
                   f"{ficha['aparelho']}; não edite à mão: edite a ficha e gere de novo."),
        "netcdf_format": "NETCDF4_CLASSIC",
        "global attributes": globais,
        "dimensions": {"time": "arquivo diário: o núcleo cria", "bound": 2},
        "variables": variaveis,
    }


# --------------------------------------------------------------------------
# aparelho registrado a partir das duas fichas
# --------------------------------------------------------------------------

def plugin(pasta: str | Path) -> SimpleNamespace:
    """Plug-in de um aparelho descrito só por fichas: `ficha_leitura.json` (como
    o arquivo está escrito) e `ficha_fisica.json` (o que vira cada variável)."""
    from geracao_netcdf import ficha as F
    pasta = Path(pasta)
    leitura = F.carregar(pasta / "ficha_leitura.json")
    fisica = normalizar(json.loads((pasta / "ficha_fisica.json").read_text(encoding="utf-8")))
    rec = receita(fisica)
    return SimpleNamespace(ler=lambda arquivos, const: F.ler(leitura, arquivos, rec, const),
                           dimensoes=rec.dimensoes, calcular=rec.calcular,
                           ficha_fisica=fisica, ficha_leitura=leitura)
