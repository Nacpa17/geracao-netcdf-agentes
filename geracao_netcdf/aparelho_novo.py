"""Aparelho novo pelo agente: dos arquivos brutos e de uma descrição a um aparelho
registrado (ficha de leitura, ficha da física, esquema e constantes) e aos
NetCDFs conferidos, sem ninguém escrever código.

    python -m geracao_netcdf.aparelho_novo --nome met_x --entrada DADOS_*.dat \\
        --descricao "estação Campbell CR800; relógio em UTC" --saida novo_met \\
        [--llm openai:qwen2.5:7b@http://localhost:11434/v1] [--registrados netcdf_atto]

1. Leitura: o TOA5 da Campbell (o formato de logger mais comum) é reconhecido pelo
   cabeçalho, com nomes, unidades e processamento; os outros arquivos passam pelos
   detectores da ficha de leitura.
2. Física: cada coluna vira uma variável no padrão ARM pelo nome e pela unidade
   (temperatura, umidade, pressão, vento, chuva, radiação, bateria...), com as
   conversões fixas de `fisica_ficha`. Coluna que não se reconhece fica de fora, e
   o relatório diz quais.
3. Com modelo (--llm), ele confere as duas fichas contra a descrição e responde só
   JSON; nada que ele escreve é executado.
4. Conferência: lê, calcula, confere as faixas válidas (unidade trocada aparece
   aqui), o validador ARM e, com uma referência de chuva do mesmo sítio, o relógio.
   Reprovou: volta ao modelo com o que corrigir. Modelo que não responde não para o
   processo: ficam as fichas dos detectores, e o relatório avisa.
   Com --registrados (a pasta da rotina diária), as medidas são comparadas com as dos
   aparelhos que já existem: um "aparelho novo" com os mesmos valores, minuto a minuto,
   é o mesmo sensor num outro arquivo, e o relatório diz qual.
5. Aprovado: o aparelho fica em <saida>/aparelho/<nome>/ (copie para
   geracao_netcdf/aparelhos/ e ele vira um aparelho registrado), com os NetCDFs e o
   RELATORIO.md.
"""
from __future__ import annotations

import argparse
import copy
import csv
import io
import json
import re
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from geracao_netcdf import autoconferencia as AC, ficha as F, fisica_ficha as FF
from geracao_netcdf.agente_ficha import extrair_json
from geracao_netcdf.utils import abrir_nc

SITIO_ATTO = {"lat": -2.1815896, "lon": -59.0218639, "alt": 59.0}

# o que se reconhece pelo nome da coluna (minúsculo, sem acento) e pela unidade
# (nome ARM, unidade de destino, long_name, standard_name, faixa válida)
CONHECIDAS = [
    (("temp", "temperatura", "airt", "air_t", "t_air", "tar"), "temp_mean", "degC",
     "Temperature mean", "air_temperature", -40, 50),
    (("umid", "rh", "humid", "ur"), "rh_mean", "%", "Relative humidity mean", "relative_humidity", 0, 104),
    (("press", "pressao", "baro", "bp", "patm"), "atmos_pressure", "kPa", "Atmospheric pressure",
     "air_pressure", 80, 110),
    (("wind_speed", "wspd", "ws", "vento", "vel_vento", "velocidade"), "wspd_mean", "m/s",
     "Wind speed mean", "wind_speed", 0, 50),
    (("wind_dir", "wdir", "wd", "direcao", "dir_vento", "direction"), "wdir_mean", "degree",
     "Wind direction mean", "wind_from_direction", 0, 360),
    (("chuva", "rain", "precip", "pluv"), "tbrg_precip_total", "mm",
     "Precipitation total over the interval", "lwe_thickness_of_precipitation_amount", 0, 30),
    (("rad", "solar", "sw_in", "swin", "radiacao", "glob"), "down_short_hemisp", "W/m^2",
     "Downwelling shortwave hemispheric irradiance", "surface_downwelling_shortwave_flux_in_air", -10, 1500),
    (("batt", "bateria", "bat_v", "vbat"), "logger_volt", "V", "Logger battery voltage", None, 9, 16),
    (("e_field", "efield", "campo_eletrico"), "electric_field", "V/m", "Vertical atmospheric electric field", None, -20000, 20000),
    (("co2",), "co2", "ppm", "Carbon dioxide mole fraction", None, 200, 3000),
    (("ch4",), "ch4", "ppm", "Methane mole fraction", None, 0.5, 50),
    (("h2o",), "h2o", "%", "Water vapour mole fraction", None, 0, 10),
]
# o que o aparelho mede dele mesmo: a pressão da cavidade não é a do ar
INTERNAS = ("cavity", "interna", "interno", "internal", "box", "cell", "chamber", "etalon", "das", "panel", "ptemp", "enclosure")
IGNORAR = ("record", "registro", "rn", "timestamp", "time", "date", "data", "hora", "ts")


def _palavras(coluna: str) -> list[str]:
    """As palavras do nome de uma coluna: "Umidade_Interna_Avg" e "CavityTemp" têm mais de uma."""
    separado = re.sub(r"(?<=[a-z])(?=[A-Z])", "_", coluna)
    return [x for x in re.split(r"[^a-z0-9]+", _sem_acento(separado)) if x]


def _e_dessa(coluna: str, prefixos: tuple[str, ...]) -> bool:
    """Se o nome da coluna traz um dos prefixos. Os curtos ("ur", "ws", "rad") só valem no começo de uma
    palavra e quase inteiros: "leakage_cur" e "CavityPressure" não são umidade relativa."""
    palavras = _palavras(coluna)
    junto = "_".join(palavras)
    for p in prefixos:
        if "_" in p:
            if junto.startswith(p) or f"_{p}" in junto:
                return True
        elif any(re.fullmatch(p + r"\d*", x) if len(p) <= 3 else x.startswith(p) for x in palavras):
            return True
    return False


def _sem_acento(t: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn").lower()


def cabecalho(arquivo: Path) -> dict:
    """TOA5 da Campbell: 1ª linha ambiente (logger, série, programa), 2ª nomes,
    3ª unidades, 4ª processamento. Outros formatos: {"tipo": "tabela"}."""
    linhas = Path(arquivo).read_text(encoding="latin-1").splitlines()[:4]
    if not linhas or not linhas[0].strip().strip('"').startswith("TOA5"):
        return {"tipo": "tabela"}
    lidas = [next(csv.reader(io.StringIO(l))) for l in linhas]
    amb = lidas[0] + [""] * 8
    return {"tipo": "toa5", "nomes": lidas[1], "unidades": lidas[2], "processamento": lidas[3],
            "logger": amb[2], "serie": amb[3], "programa": amb[5].replace("CPU:", "")}


def propor_leitura(arquivos: list[Path], nome: str) -> tuple[dict, dict, list[str]]:
    from geracao_netcdf import deteccao
    amostra = deteccao.arquivo_de_amostra(arquivos)      # o primeiro pode estar vazio
    cab = cabecalho(amostra)
    if cab["tipo"] == "toa5":
        leitura = {"aparelho": nome, "leitura": {
            "codificacao": "utf-8", "comentario": None, "separador": ",", "decimal": ".",
            "linha_dos_nomes": 1, "linhas_depois_dos_nomes": 2, "serie": "toa5",
            "tempo": {"colunas": ["TIMESTAMP"], "formato": "%Y-%m-%d %H:%M:%S", "fuso": "UTC", "marca": "fim"},
            "colunas": {}}}
        notas = [f"TOA5 da Campbell (logger {cab['logger']}, série {cab['serie']}, programa {cab['programa']}): "
                 "nomes na 2ª linha, unidades na 3ª; TIMESTAMP marca o FIM do intervalo (padrão Campbell)",
                 "fuso: o arquivo não diz; suposto UTC (confira na descrição)"]
        return leitura, cab, notas
    rec = F.Receita(nome=nome, contagens=[], obrigatorias=[], opcionais=[], numericas=[], texto=[])
    leitura, notas = deteccao.propor_ficha(arquivos, rec)
    L = leitura["leitura"]
    if not L["tempo"].get("colunas"):
        notas = [n for n in notas if n != "não achei colunas de data e hora"] + _procurar_o_tempo(L, amostra)
    nomes = L.get("nomes", []) if L.get("linha_dos_nomes") is None else F.nomes_da_linha(
        F._linhas_uteis(F._texto(amostra, L["codificacao"]), L["comentario"])[L["linha_dos_nomes"]],
        F.SEPARADORES[L["separador"]])
    return leitura, {"tipo": "tabela", "nomes": nomes, "unidades": [""] * len(nomes)}, notas


def _tabela_de_texto(L: dict, arquivo: Path) -> tuple[pd.DataFrame, list[str]]:
    linhas, _ = F._limpar(F._linhas_uteis(F._texto(arquivo, L["codificacao"]), L.get("comentario")), L)
    return F.tabela_bruta({**L, "comentario": None}, arquivo, linhas[:F._primeira_de_dados(L) + 20000])


def _procurar_o_tempo(L: dict, arquivo: Path) -> list[str]:
    """Os detectores simples não acharam a data: procura a leitura que faz o relógio andar."""
    from geracao_netcdf import tempo as T
    try:
        df, nomes = _tabela_de_texto(L, arquivo)
        amostra = df.iloc[:3000].reset_index(drop=True).set_axis(range(len(nomes)), axis=1)
        achados = T.descobrir([T.Tabela(arquivo.name, amostra, [])], nomes)
    except (F.FichaInvalida, ValueError, TypeError) as e:
        return [f"não achei colunas de data e hora ({str(e)[:120]})"]
    if not achados:
        return ["não achei colunas de data e hora"]
    t = achados[0].ficha(nomes)
    L["tempo"].update(t)
    return [f"horário em {' e '.join(t['colunas'])}, no formato {t['formato']!r}: é a leitura em que o relógio anda sem saltos"
            + (f" ({achados[0].obs})" if achados[0].obs else "")]


def olhar_as_colunas(leitura: dict, arquivos: list[Path]) -> tuple[int | None, list[str]]:
    """(passo mais comum em s, relações entre as colunas), lendo o arquivo como a ficha manda. O que a física
    amarra, como uma soma ou um acumulado, diz o que é uma coluna sem nome."""
    from geracao_netcdf import deteccao, identidades as ID
    L = F.normalizar({"leitura": {**leitura["leitura"], "colunas": {}}})["leitura"]
    arquivo = deteccao.arquivo_de_amostra(arquivos)
    df, nomes = _tabela_de_texto(L, arquivo)
    h, fica = F._tempos(df, nomes, L["tempo"], arquivo, [])
    df = df[fica]
    numeros = pd.DataFrame({c: F._numero(df[c].reset_index(drop=True), L["decimal"], L.get("ausentes")).to_numpy()
                            for c in nomes if c not in L["tempo"]["colunas"]}, index=pd.DatetimeIndex(h.inicio))
    numeros = numeros[numeros.index.notna()].sort_index(kind="mergesort")
    passos = pd.Series(numeros.index).diff().dt.total_seconds().dropna()
    passo = float(passos.median()) if len(passos) else None
    return passo, [r["texto"] for r in ID.relacoes(numeros)]


def propor_fisica(nome: str, cab: dict, titulo: str = "") -> tuple[dict, list[str]]:
    variaveis, notas, ignoradas, internas = {}, [], [], []
    tempo = {c.lower() for c in ("TIMESTAMP",)}
    for col, uni in zip(cab.get("nomes", []), cab.get("unidades", [""] * 999)):
        chave = _sem_acento(col)
        if chave in IGNORAR or chave in tempo:
            continue
        achou = None
        for prefixos, arm, para, ln, sn, vmin, vmax in CONHECIDAS:
            de = FF.unidade(uni) if uni else para
            # a unidade desempata: uma coluna em nA não é umidade, com o nome que tiver
            cabe = (de, para) in FF.CONVERSOES or uni in ("", None) or arm in ("temp_mean", "atmos_pressure") and de in ("degree", "1")
            if _e_dessa(col, prefixos) and cabe and arm != "logger_volt" and any(x.startswith(INTERNAS) for x in _palavras(col)):
                internas.append(col)
                break
            if _e_dessa(col, prefixos) and cabe:
                achou = (arm, para, ln, sn, vmin, vmax)
                break
        if not achou:
            if col not in internas:
                ignoradas.append(col)
            continue
        arm, para, ln, sn, vmin, vmax = achou
        de = FF.unidade(uni) if uni else para
        if arm == "temp_mean" and de == "degree":          # "graus" numa coluna de temperatura
            de = "degC"
        if arm == "atmos_pressure" and de not in ("hPa", "kPa", "Pa"):
            de = "hPa"
        if arm in variaveis:
            ignoradas.append(col)
            continue
        v = {"coluna": col, "de": de, "para": para, "long_name": ln, "valid_min": vmin, "valid_max": vmax}
        if sn:
            v["standard_name"] = sn
        variaveis[arm] = v
        if arm == "tbrg_precip_total":
            variaveis["tbrg_precip_rate"] = {"coluna": col, "de": "mm", "para": "mm/hr", "operacao": "taxa",
                                             "long_name": "Precipitation rate",
                                             "standard_name": "lwe_precipitation_rate",
                                             "valid_min": 0, "valid_max": 1800}
    if ignoradas:
        notas.append(f"colunas sem variável conhecida, deixadas de fora: {ignoradas}")
    if internas:
        notas.append(f"medidas de dentro do aparelho, que não são do ar, deixadas de fora: {internas}")
    fisica = {"aparelho": nome, "titulo": titulo or nome, "globais": {}, "variaveis": variaveis}
    if "tbrg_precip_rate" in variaveis:
        fisica["chuva"] = "tbrg_precip_rate"
    if cab.get("tipo") == "toa5" and cab.get("serie"):
        fisica["globais"]["serial_number"] = "__AUTO__"   # sai do cabeçalho de cada arquivo: o logger pode ser trocado
    return fisica, notas


# --------------------------------------------------------------------------
# conferência
# --------------------------------------------------------------------------

def _iguais(nova: pd.Series, outra: pd.Series, chuva: bool) -> tuple[int, float] | None:
    """(minutos comparados, fração igual) das duas séries, no melhor de -1, 0 e +1 minuto
    (o mesmo arquivo pode marcar o começo ou o fim do intervalo). None: não dá para dizer."""
    melhor = None
    for desvio in (0, -1, 1):
        t = nova.index + pd.Timedelta(desvio, unit="min")
        comum = pd.DataFrame({"a": nova.set_axis(t), "b": outra}).dropna()
        if chuva:                                         # zero igual a zero não diz nada
            comum = comum[(comum.a > 0) | (comum.b > 0)]
        # a chuva fraca só tem uma basculada por minuto: o que diz é em que minutos ela cai
        if len(comum) < 10 or not chuva and comum.a.nunique() < 3:
            continue
        folga = 1e-3 * comum[["a", "b"]].abs().max(axis=1) + 1e-6
        igual = float(((comum.a - comum.b).abs() <= folga).mean())
        if melhor is None or igual > melhor[1]:
            melhor = (len(comum), igual)
    return melhor


def mesmo_sensor(calc: dict, indice: pd.DatetimeIndex, fisica: dict, registrados: str | Path) -> list[str]:
    """Compara cada medida do aparelho novo com as dos já registrados (a pasta da rotina
    diária, uma subpasta por aparelho), na mesma unidade. Dois sensores no mesmo lugar nunca
    dão os mesmos valores todo minuto: se dão, é um sensor só."""
    from geracao_netcdf import produto as P
    dias = pd.DatetimeIndex(sorted({pd.Timestamp(d) for d in indice.dropna().normalize()}))
    achados = []
    for pasta in sorted(x for x in Path(registrados).iterdir() if x.is_dir()):
        arquivos = [nc for d in dias if (nc := P.arquivo_do_dia(registrados, pasta.name, d))]
        if not arquivos:
            continue
        with abrir_nc(arquivos[0]) as ds:
            unidades = {n: getattr(v, "units", "") for n, v in ds.variables.items()
                        if v.dimensions == ("time",) and v.dtype.kind == "f" and not n.startswith("time")}
        lidos = [P.ler(nc, unidades) for nc in arquivos]
        for nome, v in fisica["variaveis"].items():
            for outra, unidade in unidades.items():
                if unidade != v["para"]:
                    continue
                s = pd.concat([pd.Series(d[outra], index=d["tempo"]) for d in lidos if outra in d])
                nova = pd.Series(np.asarray(calc[nome], dtype=float), index=indice)
                nova = nova[nova.index.notna() & ~nova.index.duplicated()]
                r = _iguais(nova, s[~s.index.duplicated()], chuva=v["para"] in ("mm", "mm/hr"))
                if r and r[1] >= 0.98 and not any(v["coluna"] == c for c, _ in achados):
                    achados.append((v["coluna"], f"a coluna {v['coluna']!r} é {pasta.name}/{outra} em {r[1]:.1%} "
                                                 f"de {r[0]} minutos" + (" com chuva" if "mm" in v["para"] else "")))
    if not achados:
        return []
    return ["MESMO SENSOR: as medidas são as de um aparelho já registrado, minuto a minuto ("
            + "; ".join(texto for _, texto in achados)
            + "). Não é um segundo instrumento: um não serve para conferir o outro."]


def conferir(leitura: dict, fisica: dict, arquivos: list[Path], pasta: Path, sitio: dict,
             referencia: pd.Series | None = None, log=print, registrados: str | Path | None = None) -> dict:
    from geracao_netcdf.esquema import carregar_esquema
    from geracao_netcdf.gerar import gerar
    from geracao_netcdf.validador import validar
    res = {"ok": False, "etapa": "", "problemas": [], "avisos": [], "netcdfs": []}
    try:
        fisica_n = FF.normalizar(fisica)
    except FF.FichaFisicaInvalida as e:
        res.update(etapa="ficha_fisica", problemas=e.problemas)
        return res
    leitura = copy.deepcopy(leitura)
    if isinstance(leitura, dict) and "leitura" not in leitura and "tempo" in leitura:
        leitura = {"leitura": leitura}                # o modelo mandou só a parte de dentro
    if not isinstance(leitura, dict) or not isinstance(leitura.get("leitura"), dict):
        res.update(etapa="leitura", problemas=["a ficha de leitura precisa de um objeto 'leitura'"])
        return res
    leitura["leitura"]["colunas"] = {c: c for c in FF.colunas(fisica_n)}
    rec = FF.receita(fisica_n)
    const = {"integration_time": int(fisica.get("passo_s", 60))}
    try:
        tabela = FF.ler(leitura, fisica_n, arquivos, rec, const)
    except F.FichaInvalida as e:
        res.update(etapa="leitura", problemas=e.problemas)
        return res
    except Exception as e:
        res.update(etapa="leitura", problemas=[f"{type(e).__name__}: {e}"])
        return res
    if len(tabela) == 0:
        res.update(etapa="leitura", problemas=["nenhuma linha de dado lida"])
        return res
    idx = tabela.index
    if idx.min() < pd.Timestamp("2000-01-01") or idx.max() > pd.Timestamp.now() + pd.Timedelta(2, unit="D"):
        res["problemas"].append(f"datas fora do plausível ({idx.min()} a {idx.max()}): formato da data?")
    passos = pd.Series(idx).diff().dt.total_seconds().dropna()
    if len(passos) and passos.mode().iloc[0] != const["integration_time"]:
        res["avisos"].append(f"passo de tempo mais comum {passos.mode().iloc[0]:.0f} s; a ficha supõe "
                             f"{const['integration_time']} s (use 'passo_s' na ficha da física)")
    dur = tabela["Interval"] if "Interval" in tabela else float(const["integration_time"])
    calc = {n: FF.valores(fisica_n, n, tabela, dur) for n in fisica_n["variaveis"]}
    for a in AC.faixas(fisica_n["aparelho"], calc, fisica_n):
        if a.nivel == AC.ALERTA:
            res["problemas"].append(a.mensagem)
        elif a.nivel == AC.AVISO:
            res["avisos"].append(a.mensagem)
    if referencia is not None and fisica_n.get("chuva"):
        s = pd.Series(calc[fisica_n["chuva"]], index=tabela.index).dropna()
        rel = AC.relogios(s, referencia, a=fisica_n["aparelho"], b="rd80", tolerancia_min=2)
        (res["problemas"] if rel.nivel == AC.ALERTA else res["avisos"]).append(rel.mensagem)
    if registrados is not None:
        res["avisos"] += mesmo_sensor(calc, tabela.index, fisica_n, registrados)
    res["avisos"] += tabela.attrs.get("avisos", [])
    for a in AC.contas(fisica_n["aparelho"], tabela.attrs.get("conferencias") or []):
        (res["problemas"] if a.nivel == AC.ALERTA else res["avisos"]).append(a.mensagem)
    if res["problemas"]:
        res["etapa"] = "conferencia"
        return res
    esq_dict = FF.esquema(fisica_n, sitio)
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / "netCDF_info.json").write_text(json.dumps(esq_dict, ensure_ascii=False, indent=2), encoding="utf-8")
    esq = carregar_esquema(pasta / "netCDF_info.json")
    saida_nc = pasta / "netcdf"
    shutil.rmtree(saida_nc, ignore_errors=True)
    plugin = FF_plugin(leitura, fisica_n, rec)
    try:
        rels = gerar(plugin, arquivos, esq, const, saida_nc)
    except Exception as e:
        res.update(etapa="geracao", problemas=[f"{type(e).__name__}: {e}"])
        return res
    for r in rels:
        v = validar(r["arquivo"], esquema=esq, padrao="arm")
        if v.erros:
            res["problemas"] += [f"{Path(r['arquivo']).name}: {p.mensagem}" for p in v.erros[:5]]
        res["netcdfs"].append(r["arquivo"])
    res["etapa"] = "validador" if res["problemas"] else "ok"
    res["ok"] = not res["problemas"]
    res["leitura"], res["fisica"], res["esquema"], res["const"] = leitura, fisica_n, esq_dict, const
    return res


def FF_plugin(leitura, fisica, rec):
    from types import SimpleNamespace
    return SimpleNamespace(ler=lambda arquivos, const: FF.ler(leitura, fisica, arquivos, rec, const),
                           dimensoes=rec.dimensoes, calcular=rec.calcular, globais=FF.globais)


def salvar_aparelho(pasta: Path, res: dict) -> Path:
    """Grava o aparelho como os registrados: fichas, esquema, constantes e o __init__."""
    nome = res["fisica"]["aparelho"]
    destino = pasta / "aparelho" / nome
    destino.mkdir(parents=True, exist_ok=True)
    leitura = copy.deepcopy(res["leitura"])
    leitura["aparelho"] = nome
    for arq, conteudo in (("ficha_leitura.json", leitura), ("ficha_fisica.json", res["fisica"]),
                          ("netCDF_info.json", res["esquema"]),
                          ("variables_info.json", {**res["const"], "time_zone": leitura["leitura"]["tempo"]["fuso"],
                                                   "timestamp_reference": "end" if leitura["leitura"]["tempo"]["marca"] == "fim" else "start"})):
        (destino / arq).write_text(json.dumps(conteudo, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (destino / "__init__.py").write_text(
        f'"""{res["fisica"].get("titulo", nome)}: aparelho descrito só por fichas (gerado por\n'
        'geracao_netcdf.aparelho_novo). Copie esta pasta para geracao_netcdf/aparelhos/."""\n'
        "from pathlib import Path\n\nfrom geracao_netcdf.fisica_ficha import plugin as _plugin\n\n"
        "_p = _plugin(Path(__file__).resolve().parent)\n"
        "ler, dimensoes, calcular, globais = _p.ler, _p.dimensoes, _p.calcular, _p.globais\n"
        "ficha_fisica, ficha_leitura = _p.ficha_fisica, _p.ficha_leitura\n", encoding="utf-8")
    return destino


# --------------------------------------------------------------------------
# o agente
# --------------------------------------------------------------------------

def pedido(descricao: str, cab: dict, leitura: dict, fisica: dict, notas: list[str]) -> str:
    tabela = "\n".join(f"| {n} | {u} | {p} |" for n, u, p in zip(
        cab.get("nomes", []), cab.get("unidades", [""] * 999), cab.get("processamento", [""] * 999)))
    conversoes = ", ".join(sorted(f"{a}->{b}" for a, b in FF.CONVERSOES))
    return f"""Aparelho NOVO. Confira as duas fichas abaixo contra a descrição e o cabeçalho do arquivo.

Descrição de quem conhece o aparelho:
{descricao or '(sem descrição)'}

Colunas do arquivo (nome | unidade | processamento):
| nome | unidade | processamento |
|---|---|---|
{tabela}

O que os detectores supuseram:
{chr(10).join('- ' + n for n in notas) or '- nada'}

Ficha de leitura proposta (separador, linhas de cabeçalho, tempo; o fuso e o início/fim do
intervalo só a descrição pode dizer):
```json
{json.dumps(leitura, ensure_ascii=False, indent=2)}
```

Ficha da física proposta (nome da variável no padrão ARM -> coluna, unidade de origem "de",
unidade de destino "para", operacao "valor" ou "taxa" (quantidade por intervalo -> por hora),
long_name, standard_name CF, valid_min, valid_max):
```json
{json.dumps(fisica, ensure_ascii=False, indent=2)}
```
Conversões possíveis: {conversoes}.

Responda com um único bloco ```json contendo {{"leitura": <ficha de leitura completa>,
"fisica": <ficha da física completa>}}. Corrija o que a descrição contradiz (fuso, início ou fim do
intervalo, unidade de alguma coluna) e inclua colunas que ficaram de fora, se você souber o que são."""


def rodar(nome: str, arquivos: list[Path], pasta: Path, descricao: str = "", cliente=None,
          referencia: pd.Series | None = None, sitio: dict | None = None, max_iteracoes: int = 3,
          titulo: str = "", log=print, registrados: str | Path | None = None) -> dict:
    temperatura = getattr(cliente, "temperatura", None)
    try:
        return _laco(nome, [Path(a) for a in arquivos], Path(pasta), descricao, cliente, referencia, sitio,
                     max_iteracoes, titulo, log, registrados)
    finally:
        if hasattr(cliente, "temperatura"):
            cliente.temperatura = temperatura


def _laco(nome, arquivos, pasta, descricao, cliente, referencia, sitio, max_iteracoes, titulo, log,
          registrados) -> dict:
    from geracao_netcdf import descricao as DE
    from geracao_netcdf.agente import subir_temperatura
    from geracao_netcdf.agente_ficha import lido_sem_modelo
    from geracao_netcdf.llm import por_que_caiu
    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    leitura, cab, notas = propor_leitura(arquivos, nome)
    fisica, n2 = propor_fisica(nome, cab, titulo)
    notas += n2
    try:
        passo, contas = olhar_as_colunas(leitura, arquivos)
    except (F.FichaInvalida, ValueError, TypeError, KeyError) as e:      # sem o horário não há o que comparar
        log(f"[aparelho_novo] não deu para olhar as colunas: {str(e)[:160]}")
        passo, contas = None, []
    notas += [f"conta entre colunas: {c}" for c in contas]
    if passo and passo < 45:
        fisica["agregar"] = {"amostras_min": max(1, int(30 / passo))}
        notas.append(f"uma linha a cada {passo:.3g} s: o NetCDF sai com médias de 1 minuto, desvio-padrão e número de amostras")
    elif passo and round(passo) != 60 and 86400 % max(1, round(passo)) == 0:
        fisica["passo_s"] = int(round(passo))
        notas.append(f"passo de {passo:.0f} s, tirado dos horários")
    dito = DE.ler(descricao, nome)                    # o fuso e o início/fim, por regras
    com_o_dito, notas_da_descricao = DE.aplicar(leitura, dito)
    if cliente is None and descricao.strip():
        leitura = com_o_dito
        notas += [*notas_da_descricao, lido_sem_modelo(dito)]
    (pasta / "proposta.json").write_text(json.dumps({"leitura": leitura, "fisica": fisica, "notas": notas},
                                                    ensure_ascii=False, indent=2), encoding="utf-8")
    tentativas = []
    mensagens = []
    res = None
    vistas: dict[str, int] = {}
    repeticoes = 0
    for n in range(1, max_iteracoes + 1):
        if cliente is not None:
            if not mensagens:
                mensagens = [{"role": "user", "content": pedido(descricao, cab, leitura, fisica, notas)}]
            try:
                resposta = cliente.conversar(mensagens)
            except Exception as e:                    # noqa: BLE001 - servidor fora do ar...
                problema = f"o modelo não respondeu ({por_que_caiu(e)})"
                log(f"[aparelho_novo] tentativa {n}: {problema}")
                tentativas.append({"n": n, "etapa": "modelo", "problemas": [problema]})
                notas.append(problema + ("" if res else f": valeram as fichas dos detectores; {lido_sem_modelo(dito)}"))
                cliente = None
                if res:                               # a última ficha já foi conferida e falhou
                    break
                leitura, resposta = com_o_dito, ""
        if cliente is not None:
            (pasta / f"resposta_{n}.md").write_text(resposta, encoding="utf-8")
            nova = extrair_json(resposta)
            if isinstance(nova, dict) and "leitura" in nova and "fisica" in nova:
                leitura, fisica = nova["leitura"], nova["fisica"]
                if isinstance(fisica, dict):
                    fisica["aparelho"] = nome         # o nome é o que a pessoa deu
            else:
                tentativas.append({"n": n, "etapa": "json", "problemas": ["a resposta não trouxe o JSON pedido"]})
                mensagens = mensagens[:1] + [{"role": "assistant", "content": resposta},
                                             {"role": "user", "content": "Responda só com o bloco ```json "
                                              "com as chaves leitura e fisica."}]
                continue
        res = conferir(leitura, fisica, arquivos, pasta / "conferencia", sitio or SITIO_ATTO, referencia, log,
                       registrados)
        if cliente is not None and res["ok"]:
            res["avisos"] += DE.conflitos(leitura, dito)
        tentativas.append({"n": len(tentativas) + 1, "etapa": res["etapa"], "problemas": res["problemas"],
                           "avisos": res["avisos"]})
        log(f"[aparelho_novo] tentativa {n}: {res['etapa']}" + (f" ({len(res['problemas'])} problema(s))"
                                                                if res["problemas"] else ""))
        if res["ok"] or cliente is None:
            break
        retorno = ("A conferência reprovou:\n" + "\n".join(f"- {p}" for p in res["problemas"])
                   + "\nCorrija e responda de novo com o JSON completo.")
        k = vistas.setdefault(json.dumps([leitura, fisica], sort_keys=True, default=str), n)
        if k != n:                                    # a mesma resposta: avisa e passa a sortear
            repeticoes += 1
            retorno = (f"ATENÇÃO: estas fichas são iguais às da tentativa {k}, que já tinha falhado. Mude o "
                       "campo que causa o erro abaixo.\n\n" + retorno)
            subir_temperatura(cliente, repeticoes)
        mensagens = mensagens[:1] + [{"role": "assistant", "content": resposta}, {"role": "user", "content": retorno}]
    if res is None:                                   # nenhuma resposta trouxe as fichas
        leitura = com_o_dito
        res = conferir(leitura, fisica, arquivos, pasta / "conferencia", sitio or SITIO_ATTO, referencia, log,
                       registrados)
        tentativas.append({"n": len(tentativas) + 1, "etapa": res["etapa"], "problemas": res["problemas"],
                           "avisos": res["avisos"]})
        notas.append(f"o modelo não devolveu as fichas: valeram as dos detectores; {lido_sem_modelo(dito)}")
    iguais = [a for a in res["avisos"] if a.startswith("MESMO SENSOR")]
    relatorio = {"nome": nome, "aprovado": res["ok"], "tentativas": tentativas, "notas": notas,
                 "netcdfs": res["netcdfs"], "mesmo_sensor": iguais}
    if res["ok"]:
        relatorio["aparelho"] = str(salvar_aparelho(pasta, res))
        for nc in res["netcdfs"]:
            shutil.copy(nc, pasta / Path(nc).name)
    (pasta / "relatorio.json").write_text(json.dumps(relatorio, ensure_ascii=False, indent=2, default=str),
                                          encoding="utf-8")
    md = [f"# Aparelho novo: {nome}", "", f"**{'APROVADO' if relatorio['aprovado'] else 'REPROVADO'}**", ""]
    if iguais:
        md += [f"> **{a}**" for a in iguais] + [""]
    if relatorio["aprovado"]:
        md += [f"- Aparelho gravado em `{relatorio['aparelho']}`: copie para `geracao_netcdf/aparelhos/`.",
               f"- Variáveis: {', '.join(res['fisica']['variaveis'])}",
               f"- NetCDFs: {', '.join(Path(x).name for x in res['netcdfs'])}"]
    md += ["", "## O que foi suposto", *[f"- {x}" for x in notas], "", "## Tentativas"]
    for t in tentativas:
        md.append(f"- {t['n']}: {t['etapa']}" + "".join(f"\n  - {p}" for p in t["problemas"]))
        md += [f"  - (aviso) {a}" for a in t.get("avisos", [])]
    (pasta / "RELATORIO.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return relatorio


def chuva_de_referencia(pasta_nc: str | Path) -> pd.Series | None:
    """Intensidade de chuva de NetCDFs de outro aparelho do sítio (RD-80: rain_rate)."""
    partes = []
    for nc in sorted(Path(pasta_nc).glob("*.nc")):
        with abrir_nc(nc) as ds:
            var = next((v for v in ("rain_rate", "precip_rate") if v in ds.variables), None)
            if var is None:
                continue
            base = pd.Timestamp(int(ds["base_time"][...]), unit="s")
            t = base + pd.to_timedelta(np.asarray(ds["time"][:], dtype=float), unit="s")
            partes.append(pd.Series(np.ma.filled(ds[var][:].astype(float), np.nan), index=t))
    return pd.concat(partes).dropna() if partes else None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m geracao_netcdf.aparelho_novo", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--nome", required=True, help="nome curto do aparelho (ex.: met_campina2)")
    ap.add_argument("--entrada", nargs="+", required=True)
    ap.add_argument("--saida", required=True)
    ap.add_argument("--descricao", default="")
    ap.add_argument("--titulo", default="")
    ap.add_argument("--llm", default="nenhum")
    ap.add_argument("--registrados", help="pasta da rotina diária (uma subpasta por aparelho): confere o relógio "
                    "contra o RD-80 e avisa se o aparelho é um sensor que já está registrado")
    ap.add_argument("--referencia-chuva", help="só o relógio: pasta com NetCDFs do RD-80 do mesmo sítio")
    ap.add_argument("--max-iteracoes", type=int, default=3)
    a = ap.parse_args(argv)
    from geracao_netcdf.llm import criar_cliente
    if not re.fullmatch(r"[a-z][a-z0-9_]*", a.nome):
        ap.error(f"--nome {a.nome!r}: use letras minúsculas sem acento, números e _ (ex.: met_campina2)")
    faltam = [x for x in a.entrada if not Path(x).is_file()]
    if faltam:
        ap.error(f"arquivo de entrada não encontrado: {', '.join(faltam[:3])}")
    cliente = criar_cliente(a.llm) if a.llm != "nenhum" else None
    pasta_ref = a.referencia_chuva or (Path(a.registrados) / "rd80" if a.registrados else None)
    ref = chuva_de_referencia(pasta_ref) if pasta_ref else None
    if a.registrados and not Path(a.registrados).is_dir():
        ap.error(f"--registrados: a pasta {a.registrados} não existe")
    rel = rodar(a.nome, [Path(x) for x in a.entrada], Path(a.saida), a.descricao, cliente, ref,
                max_iteracoes=a.max_iteracoes, titulo=a.titulo, registrados=a.registrados)
    print((Path(a.saida) / "RELATORIO.md").read_text(encoding="utf-8"))
    return 0 if rel["aprovado"] else 1


if __name__ == "__main__":
    sys.exit(main())
