"""Gera os NetCDFs diários de um aparelho: plug-in + esquema -> arquivos.

Uso:
    # aparelho registrado (esquema e constantes vêm da pasta do plug-in)
    python -m geracao_netcdf.gerar --aparelho rd80 --entrada pasta_dos_txt --saida saida/rd80

    # um dia só (lê todos os arquivos, inclusive os vizinhos que cruzam a meia-noite)
    python -m geracao_netcdf.gerar --aparelho rd80 --entrada pasta --saida saida --dia 16/12/2024

    # um dia só, lendo apenas os arquivos com a data (ou um dia vizinho) no nome
    python -m geracao_netcdf.gerar --aparelho rd80 --entrada pasta --saida saida -p 16/12/2024

    # plug-in avulso (ex.: escrito pelo agente) com esquema/constantes próprios
    python -m geracao_netcdf.gerar --modulo plugin.py --esquema netCDF_info.json \\
        --constantes variables_info.json --entrada amostras --saida saida --validar

Dias sem nenhuma observação não geram arquivo.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shlex
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from geracao_netcdf import VERSAO, decisoes as DE
from geracao_netcdf.aparelhos import caminho_do_aparelho, carregar
from geracao_netcdf.escrita import escrever_netcdf
from geracao_netcdf.esquema import Esquema, carregar_constantes, carregar_esquema
from geracao_netcdf.grade import (dias_com_dados, montar_grade,
                               preparar_observacoes)


def listar_arquivos(entradas: list[str], extensao: str | None) -> list[Path]:
    arquivos: list[Path] = []
    for e in entradas:
        p = Path(e)
        if p.is_dir():
            arquivos += sorted(x for x in p.iterdir() if x.is_file()
                               and not x.name.startswith(".")
                               and (not extensao or x.name.endswith(extensao)))
        elif p.exists():
            arquivos.append(p)
        else:
            raise FileNotFoundError(f"entrada não encontrada: {e}")
    return arquivos


def selecionar_por_nome(arquivos: list[Path], dia: datetime) -> list[Path]:
    """Arquivos cujo nome traz o dia anterior, o próprio dia ou o seguinte.

    Equivale ao `-p` do JOSS_gen_netCDF.py: reconhece datas AAAAMMDD em qualquer
    parte do nome e o padrão do DISDRODATA, RD-aammdd-hhmmss. Os vizinhos entram
    porque um arquivo aberto na véspera pode ter dados que cruzam a meia-noite."""
    vizinhos = [dia + timedelta(days=k) for k in (-1, 0, 1)]
    marcas = [f"{d:%Y%m%d}" for d in vizinhos] + [f"RD-{d:%y%m%d}-" for d in vizinhos]
    return [a for a in arquivos if any(m in a.name for m in marcas)]


def _sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


FORMATOS = ("NETCDF4", "NETCDF4_CLASSIC", "NETCDF3_64BIT_OFFSET")
TIPOS_SO_NETCDF4 = {"int64", "uint8", "uint16", "uint32", "uint64", "str"}


def conferir_formato(esquema: Esquema, formato: str) -> None:
    """O modelo clássico (netCDF-3 e NETCDF4_CLASSIC) não tem int64, inteiros sem
    sinal nem strings de tamanho variável: avisa antes de ler os dados."""
    if formato not in FORMATOS:
        raise ValueError(f"formato {formato!r} não suportado; use um de {', '.join(FORMATOS)}")
    if formato == "NETCDF4":
        return
    ruins = sorted(f"{n} ({v.tipo})" for n, v in esquema.variaveis.items()
                   if not v.opcional and v.tipo in TIPOS_SO_NETCDF4)
    if ruins:
        raise ValueError(f"o formato {formato} não aceita estes tipos: {', '.join(ruins)}; "
                         "use um esquema com int32 (ex.: o netCDF_info_proposta_arm.json "
                         "do RD-80)")


def gerar(plugin, arquivos: list[Path], esquema: Esquema, const: dict,
          saida: str | Path, dias: list | None = None,
          linha_de_comando: str | None = None, formato: str | None = None,
          decisoes: list[DE.Decisao] | None = None) -> list[dict]:
    """Roda o plug-in e grava um NetCDF por dia com dados. Devolve um
    relatório por arquivo gerado. `formato`: o do esquema, se não for dado,
    ou NETCDF4. `decisoes`: o que uma pessoa aceitou marcar neste aparelho
    (só entra se o esquema tiver os bits, em `decision_bits`)."""
    if not arquivos:
        raise ValueError("nenhum arquivo de entrada")
    formato = formato or esquema.formato or "NETCDF4"
    conferir_formato(esquema, formato)
    const = {**const, **esquema.constantes}
    passo, fase = int(const.get("integration_time", 60)), int(const.get("fase_s", 0))
    obs = plugin.ler(list(arquivos), const)
    if not isinstance(obs, pd.DataFrame):
        raise TypeError("`ler` deve devolver um pandas.DataFrame")
    obs = preparar_observacoes(obs, passo, fase)
    datastream = esquema.datastream or "dados"
    dinamicos = {
        "command_line": linha_de_comando or " ".join(shlex.quote(a) for a in sys.argv),
        "process_version": VERSAO,
        "input_source": ", ".join(a.name for a in arquivos),
        "input_sha256": json.dumps({a.name: _sha256(a) for a in arquivos}),
        "sampling_interval": f"{passo} seconds",
        "averaging_interval": "None",
    }
    if const.get("sensor_area") is not None:
        dinamicos["effective_measurement_area"] = f"{const['sensor_area']} m^2"
    if const.get("calibration_date"):
        dinamicos["calib_date"] = " ".join(sorted(const["calibration_date"]))

    alvo = [pd.Timestamp(d).normalize() for d in dias] if dias else dias_com_dados(obs)
    # dimensão "bound" (início/fim) dos time_bounds: não tem variável própria
    usa_bound = any("bound" in v.dims for n, v in esquema.variaveis.items()
                    if n not in esquema.proibidas)
    relatorios = []
    for dia in alvo:
        grade = montar_grade(obs, dia, passo, fase)
        if grade.n_obs == 0:
            print(f"{dia:%d/%m/%Y}: nenhuma observação — arquivo não gerado")
            continue
        dims = {"time": grade.segundos, **plugin.dimensoes(const)}
        if usa_bound:
            dims.setdefault("bound", 2)
        variaveis = {"base_time": int(grade.dia.timestamp()),
                     "time_offset": grade.segundos, "time": grade.segundos,
                     "qc_time": grade.qc_time}
        if "time_bounds" in esquema.variaveis:
            variaveis["time_bounds"] = grade.limites()   # o plug-in pode refinar
        calculadas = plugin.calcular(grade, const)
        if not isinstance(calculadas, dict):
            raise TypeError("`calcular` deve devolver um dict {variavel: array}")
        # opcional: atributos globais que dependem do dado do dia (ex.: o número
        # de série que o próprio aparelho grava); só valem os que o esquema marca __AUTO__
        globais_do_dia = plugin.globais(grade, const) if callable(getattr(plugin, "globais", None)) else {}
        variaveis.update(calculadas)
        for nome_var, var in esquema.variaveis.items():   # renomeadas no esquema
            origem = var.nome_no_plugin
            if origem and nome_var not in variaveis and origem in variaveis:
                variaveis[nome_var] = variaveis.pop(origem)
        if const.get("decision_bits"):
            hoje = DE.do_dia(decisoes or [], grade.dia)
            DE.marcar(variaveis, const["decision_bits"], grade.tempos, hoje)
            globais_do_dia = {**globais_do_dia, "quality_decisions": DE.texto(hoje)}
        dinamicos["history"] = (f"created {datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S} UTC "
                                f"by geracao_netcdf ({VERSAO})")
        nome = f"{datastream}.{grade.tempos[0]:%Y%m%d.%H%M%S}.nc"      # a data e a hora do primeiro passo (ARM)
        rel = escrever_netcdf(Path(saida) / nome, esquema, dims, variaveis, dia,
                              passo, {**globais_do_dia, **dinamicos}, formato=formato)
        rel["dia"] = f"{dia:%Y-%m-%d}"
        rel["observacoes"] = int(grade.n_obs)
        rel["passos_com_dado"] = int(grade.presente.sum())
        relatorios.append(rel)
        print(f"{dia:%d/%m/%Y}: {nome} ({grade.presente.sum()}/{len(grade)} passos com dado)")
    return relatorios


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--aparelho", help="plug-in registrado (ex.: rd80)")
    ap.add_argument("--modulo", help="plug-in avulso (.py)")
    ap.add_argument("--esquema", help="netCDF_info.json (padrão: o do aparelho)")
    ap.add_argument("--constantes", help="variables_info.json (padrão: o do aparelho)")
    ap.add_argument("--entrada", nargs="+", required=True,
                    help="arquivos ou pastas com os dados brutos")
    ap.add_argument("--saida", required=True, help="pasta dos NetCDFs")
    quais = ap.add_mutually_exclusive_group()
    quais.add_argument("--dia", action="append",
                       help="dd/mm/aaaa (pode repetir); padrão: todos os dias com dado")
    quais.add_argument("-p", "--por-nome", metavar="DD/MM/AAAA",
                       help="usa só os arquivos com o dia anterior, o próprio dia ou o "
                            "seguinte no nome e gera só esse dia (como o -p do "
                            "JOSS_gen_netCDF.py)")
    ap.add_argument("--formato", choices=FORMATOS,
                    help="formato do NetCDF (padrão: o do esquema, ou NETCDF4)")
    ap.add_argument("--validar", action="store_true",
                    help="valida cada arquivo gerado (código de saída 1 se houver erro)")
    a = ap.parse_args()
    if not a.aparelho and not a.modulo:
        ap.error("informe --aparelho ou --modulo")
    plugin = carregar(a.modulo or a.aparelho)
    pasta = caminho_do_aparelho(a.aparelho) if a.aparelho else None
    esquema_p = a.esquema or (pasta / "netCDF_info.json" if pasta else None)
    const_p = a.constantes or (pasta / "variables_info.json" if pasta else None)
    if not esquema_p or not const_p:
        ap.error("com --modulo, informe também --esquema e --constantes")
    esquema = carregar_esquema(esquema_p)
    const = carregar_constantes(const_p)
    arquivos = listar_arquivos(a.entrada, const.get("input_file_extension"))
    dias = [datetime.strptime(d, "%d/%m/%Y") for d in a.dia] if a.dia else None
    if a.por_nome:
        dia = datetime.strptime(a.por_nome, "%d/%m/%Y")
        arquivos = selecionar_por_nome(arquivos, dia)
        if not arquivos:
            print(f"Nenhum arquivo com {dia:%d/%m/%Y} ou um dia vizinho no nome.")
            sys.exit(2)
        dias = [dia]
    linha = "python -m geracao_netcdf.gerar " + " ".join(shlex.quote(x) for x in sys.argv[1:])
    try:
        conferir_formato(esquema, a.formato or esquema.formato or "NETCDF4")
    except ValueError as e:
        ap.error(str(e))
    relatorios = gerar(plugin, arquivos, esquema, const, a.saida, dias, linha,
                       formato=a.formato)
    if not relatorios:
        print("Nenhum arquivo gerado.")
        sys.exit(2)
    if a.validar:
        from geracao_netcdf.validador import validar
        com_erro = 0
        for r in relatorios:
            res = validar(r["arquivo"], esquema)
            print(res.texto(curto=True))
            com_erro += bool(res.erros)
        sys.exit(1 if com_erro else 0)


if __name__ == "__main__":
    main()
