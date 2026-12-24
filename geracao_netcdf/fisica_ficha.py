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

Três operações para o que não é medida, e sim estado do aparelho, gravado como inteiro e sem qc_:
"estado" (o número da coluna, como a posição de uma válvula), "codigo" (um texto que vira
número, pela tabela `codigos` da variável) e "hexadecimal" (palavra de estado em hexadecimal).

Em vez de `coluna`, a variável pode ter `expressao`, uma conta entre colunas, como
"{12CO2_dry} + {13CO2_dry}" (ver geracao_netcdf.identidades: só contas, nenhum código).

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
- `decisoes`: as variáveis que ganham marca quando uma pessoa aceita uma recomendação do segundo agente
  sobre este aparelho (geracao_netcdf/decisoes.py). Com ela, todo qc_ traz mais dois bits, e o arquivo, o
  atributo quality_decisions. Se o que se aceitou é o relógio errado, a marca vai em todas.
"""
from __future__ import annotations

import copy
import json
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
    ("mm/hr", "mm/hr"): _IDENT,
    ("W/m^2", "W/m^2"): _IDENT, ("V", "V"): _IDENT, ("count", "count"): _IDENT, ("1", "1"): _IDENT,
    ("V/m", "V/m"): _IDENT, ("kV/m", "V/m"): lambda x: x * 1e3, ("nA", "nA"): _IDENT,
    ("ppm", "ppm"): _IDENT, ("ppb", "ppb"): _IDENT, ("ppb", "ppm"): lambda x: x * 1e-3, ("ppm", "ppb"): lambda x: x * 1e3,
    ("permil", "permil"): _IDENT, ("Torr", "kPa"): lambda x: x * 0.133322368, ("Torr", "hPa"): lambda x: x * 1.33322368,
    ("ug/m^3", "ug/m^3"): _IDENT, ("ng/m^3", "ug/m^3"): lambda x: x * 1e-3, ("ug", "ug"): _IDENT,
    ("L/h", "L/min"): lambda x: x / 60.0, ("L/min", "L/min"): _IDENT,
    ("m", "m"): _IDENT, ("m", "mm"): lambda x: x * 1e3, ("mm", "m"): lambda x: x * 1e-3, ("s", "s"): _IDENT,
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
    "v/m": "V/m", "v m-1": "V/m", "kv/m": "kV/m", "na": "nA", "ppm": "ppm", "ppmv": "ppm", "ppb": "ppb", "ppbv": "ppb",
    "permil": "permil", "‰": "permil", "per mil": "permil", "torr": "Torr", "mmhg": "Torr",
    "ug/m3": "ug/m^3", "µg/m3": "ug/m^3", "µg/m³": "ug/m^3", "ug m-3": "ug/m^3", "ng/m3": "ng/m^3", "ng/m³": "ng/m^3",
    "ug": "ug", "µg": "ug", "l/h": "L/h", "l/min": "L/min", "lpm": "L/min", "m": "m", "s": "s",
}
MEDIDAS = ("valor", "taxa")
ESTADOS = ("estado", "codigo", "hexadecimal")
OPERACOES = MEDIDAS + ESTADOS
CAMPOS_VAR = {"coluna", "expressao", "de", "para", "operacao", "codigos", "long_name", "standard_name", "valid_min",
              "valid_max", "comment", "fora_da_faixa_porque", "alerta_abaixo", "alerta_acima", "alerta_porque", "depende_de"}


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
        if not isinstance(a, dict) or set(a) - {"estado", "assenta_s", "amostras_min"}:
            p.append("agregar deve ser um objeto com estado, assenta_s e amostras_min (todos opcionais)")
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
    return list(dict.fromkeys(v["coluna"] for v in ficha["variaveis"].values() if v["operacao"] in ("codigo", "hexadecimal")))


def _hexa(x) -> float:
    try:
        return float(int(str(x).strip(), 16))
    except ValueError:
        return np.nan


def valores(ficha: dict, nome: str, tabela, duracao_s) -> np.ndarray:
    if f"{nome}__media" in tabela:                       # já agregado no passo do NetCDF
        return tabela[f"{nome}__media"].to_numpy(dtype=float)
    v = ficha["variaveis"][nome]
    if v["operacao"] == "codigo":
        return tabela[v["coluna"]].map(lambda x: v["codigos"].get(str(x).strip(), np.nan)).to_numpy(dtype=float)
    if v["operacao"] == "hexadecimal":
        return tabela[v["coluna"]].map(_hexa).to_numpy(dtype=float)
    x = ID.avaliar(v["expressao"], tabela).astype(float) if v.get("expressao") else tabela[v["coluna"]].to_numpy(dtype=float)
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
        if v["operacao"] in ESTADOS:                     # mudou no meio do passo: não há um valor só
            fora[f"{nome}__media"] = g.first().where((g.min() == g.max()) & (g.count() == g.size()))
        elif v["para"] == "degree":
            fora[f"{nome}__media"], fora[f"{nome}__desvio"] = _media_de_direcao(x, grupo)
        else:
            fora[f"{nome}__media"], fora[f"{nome}__desvio"] = g.mean(), g.std()
    saida = pd.DataFrame(fora)
    um = pd.Series(1.0, index=tabela.index)
    saida["__amostras"] = um.groupby(grupo).sum()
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
    tabela = agregar(ficha, tabela, passo)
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
                    q[n < float(regra.get("amostras_min") or 1)] |= 8
                    q[dados["__assentando"].to_numpy(float) > 0] |= 16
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
        origem = (("Mean of the samples in the interval. " if regra is not None else "") + f"From {fonte} of the raw file"
                  + (f", converted from {v['de']} to {v['para']}" if v["de"] != v["para"] else "")
                  + ("; amount per interval scaled to a rate (x 3600 / interval length)"
                     if v["operacao"] == "taxa" else "") + ".")
        attrs["comment"] = (comentario + " " + origem).strip()
        if regra is not None:
            attrs["cell_methods"] = "time: mean"
        variaveis[nome] = attrs
        if regra is not None:
            variaveis[f"{nome}_std"] = {"Datatype": "float32", "dimensions": ["time"], "Optional": False, "value": "__AUTO__",
                                        "long_name": f"Standard deviation of {v['long_name']}", "units": v["para"],
                                        "missing_value": -9999.0, "ancillary_variables": f"qc_{nome}", "cell_methods": "time: standard_deviation"}
        bits = {"flag_method": "bit",
                "bit_1_description": "Value is equal to missing_value.", "bit_1_assessment": "Bad",
                "bit_2_description": "Value is less than the valid_min.", "bit_2_assessment": "Bad",
                "bit_3_description": "Value is greater than the valid_max.", "bit_3_assessment": "Bad"}
        if regra is not None:
            minimo = int(regra.get("amostras_min") or 1)
            bits |= {"bit_4_description": f"Fewer than {minimo} samples in the interval.", "bit_4_assessment": "Indeterminate",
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
                                       "long_name": "Number of samples in the interval", "units": "1", "missing_value": -9999}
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
