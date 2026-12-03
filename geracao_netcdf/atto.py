"""Busca, processa e audita os dados do ATTO-Campina (RD-80 e Parsivel²).

    python -m geracao_netcdf.atto --de 2024-01-19 --ate 2024-01-21
    python -m geracao_netcdf.atto --ontem        # para rodar todo dia; avisa se o dado parou

Para cada aparelho e dia:
1. coleta: baixa do FTP do LFA/USP só o que ainda não tem e anota no manifesto
   a URL, a data e o SHA-256 de cada arquivo bruto;
2. NetCDF diário no padrão ARM, com o SHA-256 dos brutos (atributo input_sha256):
   do NetCDF se chega ao bruto e à URL de origem;
3. auditoria: cobertura do dia, coerência com o que o próprio aparelho calcula,
   status do sensor, número de série, validador do esquema e do padrão ARM.
No período, a chuva do Parsivel² contra a do RD-80 confere os relógios.

Saída: <saida>/<aparelho>/*.nc, <saida>/auditoria.json e <saida>/AUDITORIA.md.
Códigos de saída: 0 sem alertas, 1 com alertas (para o agendador avisar), 2 erro na chamada.
Nada aqui usa GPU nem modelo de linguagem.
"""
from __future__ import annotations

import argparse
import json
import shlex
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from geracao_netcdf import VERSAO, auditoria as AU, coleta as C
from geracao_netcdf.aparelhos import caminho_do_aparelho, carregar
from geracao_netcdf.esquema import carregar_constantes, carregar_esquema
from geracao_netcdf.gerar import gerar

APARELHOS = ("rd80", "parsivel2")
CHUVA = {"rd80": "RI", "parsivel2": "precip_rate"}      # intensidade que o aparelho grava


def brutos_do_dia(aparelho: str, dia: pd.Timestamp, espelho: C.Espelho, indice_rd80,
                  baixar: bool, log) -> list[Path]:
    if aparelho == "parsivel2":
        alvos = C.urls_parsivel2([dia], espelho.base)
    elif indice_rd80 is not None:
        alvos = C.urls_rd80([dia], indice_rd80)
    else:                               # sem rede: o que já está no espelho
        locais = []
        for d in (dia - pd.Timedelta(days=1), dia):
            locais += sorted((espelho.raiz / "JOSS" / "trf").glob(f"RD-{d:%Y%m%d}-*.trf"))
        return locais
    locais = []
    for url, mod in alvos:
        caminho = espelho.local(url)
        if baixar:
            try:
                caminho, novo = espelho.baixar(url, mod)
                if novo:
                    log(f"[coleta] {aparelho}: baixado {caminho.name}")
            except OSError as e:
                log(f"[coleta] {aparelho}: não deu para baixar {url}: {e}")
                continue
        if caminho.exists():
            locais.append(caminho)
    return locais


def processar(aparelhos, dias, dados: str | Path, saida: str | Path, baixar: bool = True,
              ao_vivo: bool = False, log=print) -> list[AU.Achado]:
    saida = Path(saida)
    espelho = C.Espelho(dados)
    estado_p = saida / "estado.json"
    estado = json.loads(estado_p.read_text(encoding="utf-8")) if estado_p.exists() else {}
    achados: list[AU.Achado] = []
    chuva: dict[str, list[pd.Series]] = {a: [] for a in aparelhos}
    indice_rd80 = None
    if "rd80" in aparelhos and baixar:
        try:
            indice_rd80 = C.listar(f"{espelho.base}JOSS/trf/")
        except OSError as e:
            achados.append(AU.Achado("rd80", AU.ALERTA, "FTP_FORA",
                                     f"não deu para ler o índice do FTP: {e}"))
    agora = pd.Timestamp(datetime.now(timezone.utc)).tz_localize(None)
    linha = " ".join(shlex.quote(a) for a in sys.argv)

    for ap in aparelhos:
        pasta = caminho_do_aparelho(ap)
        plugin = carregar(ap)
        const = carregar_constantes(pasta / "variables_info.json")
        esq = carregar_esquema(pasta / "netCDF_info.json")
        for dia in dias:
            d = f"{dia:%Y-%m-%d}"
            arquivos = brutos_do_dia(ap, dia, espelho, indice_rd80, baixar, log)
            if not arquivos:
                achados.append(AU.Achado(ap, AU.ALERTA, "SEM_DADO", "nenhum arquivo bruto no FTP", d))
                continue
            tabela = plugin.ler(arquivos, const)
            do_dia = tabela[(tabela.index >= dia) & (tabela.index < dia + pd.Timedelta(days=1))]
            # o NetCDF sai da mesma tabela (lida uma vez); os SHA-256 são dos brutos
            lido = SimpleNamespace(ler=lambda _a, _c, t=tabela: t, dimensoes=plugin.dimensoes,
                                   calcular=plugin.calcular, globais=getattr(plugin, "globais", None))
            try:
                rel = gerar(lido, arquivos, esq, const, saida / ap, dias=[dia], linha_de_comando=linha)
            except Exception as e:          # um dia ruim não para os outros
                achados.append(AU.Achado(ap, AU.ALERTA, "ERRO_NA_GERACAO",
                                         f"{type(e).__name__}: {e}", d))
                continue
            presentes = rel[0]["passos_com_dado"] if rel else 0
            achados.append(AU.cobertura(ap, presentes, 86400 // int(const.get("integration_time", 60)), d))
            if not rel:
                continue
            if ap == "parsivel2":
                achados += AU.coerencia_parsivel2(do_dia, const, d)
                achados += AU.estado_parsivel2(do_dia, estado.get("serial_parsivel2"), d)
                seriais = sorted({str(int(s)) for s in do_dia["serial_number"].dropna().unique()})
                if seriais:
                    estado["serial_parsivel2"] = seriais[-1]
            else:
                achados += AU.coerencia_rd80(do_dia, const, d)
            achados.append(AU.netcdf(ap, rel[0]["arquivo"], esq, d))
            if CHUVA[ap] in do_dia:
                chuva[ap].append(do_dia[CHUVA[ap]].dropna())
            if ao_vivo and len(do_dia):
                estado[f"ultimo_{ap}"] = f"{do_dia.index.max():%Y-%m-%d %H:%M}"

    if {"rd80", "parsivel2"} <= set(aparelhos) and chuva["rd80"] and chuva["parsivel2"]:
        periodo = f"{dias[0]:%d/%m/%Y}" + (f" a {dias[-1]:%d/%m/%Y}" if len(dias) > 1 else "")
        achados.append(AU.relogios(pd.concat(chuva["parsivel2"]), pd.concat(chuva["rd80"]), periodo))
    if ao_vivo and indice_rd80:
        modificados = [pd.Timestamp(e.modificado) for e in indice_rd80 if e.modificado]
        achados.append(AU.atraso("rd80", max(modificados) if modificados else None, agora))

    saida.mkdir(parents=True, exist_ok=True)
    estado_p.write_text(json.dumps(estado, ensure_ascii=False, indent=2), encoding="utf-8")
    titulo = (f"Auditoria ATTO-Campina, {dias[0]:%d/%m/%Y}"
              + (f" a {dias[-1]:%d/%m/%Y}" if len(dias) > 1 else ""))
    (saida / "auditoria.json").write_text(json.dumps({
        "titulo": titulo, "quando_utc": f"{agora:%Y-%m-%d %H:%M:%S}", "versao": VERSAO,
        "aparelhos": list(aparelhos), "dias": [f"{d:%Y-%m-%d}" for d in dias],
        "alertas": sum(a.nivel == AU.ALERTA for a in achados),
        "achados": [a.to_dict() for a in achados]}, ensure_ascii=False, indent=2), encoding="utf-8")
    (saida / "AUDITORIA.md").write_text(AU.relatorio_md(achados, titulo), encoding="utf-8")
    return achados


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m geracao_netcdf.atto", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    quando = ap.add_mutually_exclusive_group(required=True)
    quando.add_argument("--de", help="primeiro dia (AAAA-MM-DD, UTC)")
    quando.add_argument("--ontem", action="store_true",
                        help="o dia de ontem (UTC), conferindo também se o dado continua chegando")
    ap.add_argument("--ate", help="último dia (padrão: o mesmo de --de)")
    ap.add_argument("--aparelhos", nargs="+", choices=APARELHOS, default=list(APARELHOS))
    ap.add_argument("--dados", default="dados_atto", help="espelho dos brutos (padrão: dados_atto)")
    ap.add_argument("--saida", default="netcdf_atto", help="NetCDFs e auditoria (padrão: netcdf_atto)")
    ap.add_argument("--sem-baixar", action="store_true", help="usa só o que já está em --dados")
    a = ap.parse_args(argv)
    if a.ontem:
        hoje = pd.Timestamp(datetime.now(timezone.utc)).tz_localize(None).normalize()
        dias = [hoje - pd.Timedelta(days=1)]
    else:
        try:
            dias = C.dias_entre(a.de, a.ate or a.de)
        except ValueError as e:
            print(f"Data inválida: {e}", file=sys.stderr)
            return 2
        if not dias:
            print("--ate é antes de --de", file=sys.stderr)
            return 2
    achados = processar(a.aparelhos, dias, a.dados, a.saida, baixar=not a.sem_baixar, ao_vivo=a.ontem)
    alertas = [x for x in achados if x.nivel == AU.ALERTA]
    print()
    print((Path(a.saida) / "AUDITORIA.md").read_text(encoding="utf-8"))
    return 1 if alertas else 0


if __name__ == "__main__":
    raise SystemExit(main())
