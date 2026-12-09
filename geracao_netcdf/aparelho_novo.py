"""Aparelho novo pelo agente: dos arquivos brutos e de uma descrição a um aparelho
registrado (ficha de leitura, ficha da física, esquema e constantes) e aos
NetCDFs conferidos, sem ninguém escrever código.

    python -m geracao_netcdf.aparelho_novo --nome met_x --entrada DADOS_*.dat \\
        --descricao "estação Campbell CR800; relógio em UTC" --saida novo_met \\
        [--llm openai:qwen2.5:7b@http://localhost:11434/v1] [--referencia-chuva netcdf_atto/rd80]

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
   Reprovou: volta ao modelo com o que corrigir.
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
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from geracao_netcdf import auditoria as AU, ficha as F, fisica_ficha as FF
from geracao_netcdf.agente_ficha import extrair_json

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
]
IGNORAR = ("record", "registro", "rn", "timestamp", "time", "date", "data", "hora", "ts")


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
    cab = cabecalho(arquivos[0])
    if cab["tipo"] == "toa5":
        leitura = {"aparelho": nome, "leitura": {
            "codificacao": "utf-8", "comentario": None, "separador": ",", "decimal": ".",
            "linha_dos_nomes": 1, "linhas_depois_dos_nomes": 2,
            "tempo": {"colunas": ["TIMESTAMP"], "formato": "%Y-%m-%d %H:%M:%S", "fuso": "UTC", "marca": "fim"},
            "colunas": {}}}
        notas = [f"TOA5 da Campbell (logger {cab['logger']}, série {cab['serie']}, programa {cab['programa']}): "
                 "nomes na 2ª linha, unidades na 3ª; TIMESTAMP marca o FIM do intervalo (padrão Campbell)",
                 "fuso: o arquivo não diz; suposto UTC (confira na descrição)"]
        return leitura, cab, notas
    from geracao_netcdf import deteccao
    rec = F.Receita(nome=nome, contagens=[], obrigatorias=[], opcionais=[], numericas=[], texto=[])
    leitura, notas = deteccao.propor_ficha(arquivos, rec)
    nomes = F.nomes_da_linha(Path(arquivos[0]).read_text(encoding="latin-1").splitlines()[
        leitura["leitura"]["linha_dos_nomes"] or 0], leitura["leitura"]["separador"]) \
        if leitura["leitura"].get("linha_dos_nomes") is not None else leitura["leitura"].get("nomes", [])
    return leitura, {"tipo": "tabela", "nomes": nomes, "unidades": [""] * len(nomes)}, notas


def propor_fisica(nome: str, cab: dict, titulo: str = "") -> tuple[dict, list[str]]:
    variaveis, notas, ignoradas = {}, [], []
    tempo = {c.lower() for c in ("TIMESTAMP",)}
    for col, uni in zip(cab.get("nomes", []), cab.get("unidades", [""] * 999)):
        chave = _sem_acento(col)
        if chave in IGNORAR or chave in tempo:
            continue
        achou = None
        for prefixos, arm, para, ln, sn, vmin, vmax in CONHECIDAS:
            if any(chave.startswith(p) or p in chave.replace("-", "_") for p in prefixos):
                achou = (arm, para, ln, sn, vmin, vmax)
                break
        if not achou:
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
    fisica = {"aparelho": nome, "titulo": titulo or nome, "globais": {}, "variaveis": variaveis}
    if "tbrg_precip_rate" in variaveis:
        fisica["chuva"] = "tbrg_precip_rate"
    if cab.get("tipo") == "toa5" and cab.get("serie"):
        fisica["globais"]["serial_number"] = f"{cab['serie']} ({cab.get('logger', '')} logger)".strip()
    return fisica, notas


# --------------------------------------------------------------------------
# conferência
# --------------------------------------------------------------------------

def conferir(leitura: dict, fisica: dict, arquivos: list[Path], pasta: Path, sitio: dict,
             referencia: pd.Series | None = None, log=print) -> dict:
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
    leitura["leitura"]["colunas"] = {c: c for c in FF.colunas(fisica_n)}
    rec = FF.receita(fisica_n)
    const = {"integration_time": int(fisica.get("passo_s", 60))}
    try:
        tabela = F.ler(leitura, arquivos, rec, const)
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
    for a in AU.faixas(fisica_n["aparelho"], calc, fisica_n):
        if a.nivel == AU.ALERTA:
            res["problemas"].append(a.mensagem)
        elif a.nivel == AU.AVISO:
            res["avisos"].append(a.mensagem)
    if referencia is not None and fisica_n.get("chuva"):
        s = pd.Series(calc[fisica_n["chuva"]], index=tabela.index).dropna()
        rel = AU.relogios(s, referencia, a=fisica_n["aparelho"], b="rd80", tolerancia_min=2)
        (res["problemas"] if rel.nivel == AU.ALERTA else res["avisos"]).append(rel.mensagem)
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
    return SimpleNamespace(ler=lambda arquivos, const: F.ler(leitura, arquivos, rec, const),
                           dimensoes=rec.dimensoes, calcular=rec.calcular)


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
        "ler, dimensoes, calcular = _p.ler, _p.dimensoes, _p.calcular\n"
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
          titulo: str = "", log=print) -> dict:
    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    leitura, cab, notas = propor_leitura(arquivos, nome)
    fisica, n2 = propor_fisica(nome, cab, titulo)
    notas += n2
    (pasta / "proposta.json").write_text(json.dumps({"leitura": leitura, "fisica": fisica, "notas": notas},
                                                    ensure_ascii=False, indent=2), encoding="utf-8")
    tentativas = []
    mensagens = []
    res = None
    for n in range(1, max_iteracoes + 1):
        if cliente is not None:
            if not mensagens:
                mensagens = [{"role": "user", "content": pedido(descricao, cab, leitura, fisica, notas)}]
            resposta = cliente.conversar(mensagens)
            (pasta / f"resposta_{n}.md").write_text(resposta, encoding="utf-8")
            nova = extrair_json(resposta)
            if isinstance(nova, dict) and "leitura" in nova and "fisica" in nova:
                leitura, fisica = nova["leitura"], nova["fisica"]
            else:
                tentativas.append({"n": n, "etapa": "json", "problemas": ["a resposta não trouxe o JSON pedido"]})
                mensagens = mensagens[:1] + [{"role": "assistant", "content": resposta},
                                             {"role": "user", "content": "Responda só com o bloco ```json "
                                              "com as chaves leitura e fisica."}]
                continue
        res = conferir(leitura, fisica, arquivos, pasta / "conferencia", sitio or SITIO_ATTO, referencia, log)
        tentativas.append({"n": n, "etapa": res["etapa"], "problemas": res["problemas"], "avisos": res["avisos"]})
        log(f"[aparelho_novo] tentativa {n}: {res['etapa']}" + (f" ({len(res['problemas'])} problema(s))"
                                                                if res["problemas"] else ""))
        if res["ok"] or cliente is None:
            break
        retorno = ("A conferência reprovou:\n" + "\n".join(f"- {p}" for p in res["problemas"])
                   + "\nCorrija e responda de novo com o JSON completo.")
        mensagens = mensagens[:1] + [{"role": "assistant", "content": resposta}, {"role": "user", "content": retorno}]
    relatorio = {"nome": nome, "aprovado": bool(res and res["ok"]), "tentativas": tentativas, "notas": notas,
                 "netcdfs": res["netcdfs"] if res else []}
    if res and res["ok"]:
        relatorio["aparelho"] = str(salvar_aparelho(pasta, res))
        for nc in res["netcdfs"]:
            shutil.copy(nc, pasta / Path(nc).name)
    (pasta / "relatorio.json").write_text(json.dumps(relatorio, ensure_ascii=False, indent=2, default=str),
                                          encoding="utf-8")
    md = [f"# Aparelho novo: {nome}", "", f"**{'APROVADO' if relatorio['aprovado'] else 'REPROVADO'}**", ""]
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
    import netCDF4
    partes = []
    for nc in sorted(Path(pasta_nc).glob("*.nc")):
        with netCDF4.Dataset(nc) as ds:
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
    ap.add_argument("--referencia-chuva", help="pasta com NetCDFs do RD-80 do mesmo sítio (confere o relógio)")
    ap.add_argument("--max-iteracoes", type=int, default=3)
    a = ap.parse_args(argv)
    from geracao_netcdf.llm import criar_cliente
    cliente = criar_cliente(a.llm) if a.llm != "nenhum" else None
    ref = chuva_de_referencia(a.referencia_chuva) if a.referencia_chuva else None
    rel = rodar(a.nome, [Path(x) for x in a.entrada], Path(a.saida), a.descricao, cliente, ref,
                max_iteracoes=a.max_iteracoes, titulo=a.titulo)
    print((Path(a.saida) / "RELATORIO.md").read_text(encoding="utf-8"))
    return 0 if rel["aprovado"] else 1


if __name__ == "__main__":
    sys.exit(main())
