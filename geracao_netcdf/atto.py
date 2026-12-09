"""Busca, processa, audita e avisa: os dados do ATTO-Campina (RD-80, Parsivel² e
estação meteorológica).

    atto-campina --de 2024-01-19 --ate 2024-01-21
    atto-campina --ontem --avisar           # todo dia: o dia anterior + e-mail se houver alerta
    atto-campina --testar-email             # confere a configuração do e-mail

Para cada aparelho e dia:
1. coleta: baixa do FTP do LFA/USP só o que ainda não tem e anota no manifesto
   a URL, a data e o SHA-256 de cada arquivo bruto;
2. NetCDF diário no padrão ARM, com o SHA-256 dos brutos (atributo input_sha256):
   do NetCDF se chega ao bruto e à URL de origem;
3. auditoria: cobertura do dia, coerência com o que o próprio aparelho calcula,
   status do sensor, número de série, faixas válidas, sensor travado, validador;
4. figuras do dia e do período.
No período, a chuva de cada aparelho contra a do RD-80 confere os relógios. Com
--avisar, os alertas novos vão por e-mail (configuração em geracao_netcdf/aviso.py).

Saída: <saida>/<aparelho>/*.nc, <saida>/figuras/*.png, <saida>/auditoria.json e
<saida>/AUDITORIA.md. Códigos de saída: 0 sem alertas, 1 com alertas, 2 erro na
chamada. Nada aqui usa GPU nem modelo de linguagem.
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

from geracao_netcdf import VERSAO, auditoria as AU, coleta as C, fisica_ficha as FF
from geracao_netcdf.aparelhos import caminho_do_aparelho, carregar
from geracao_netcdf.esquema import carregar_constantes, carregar_esquema
from geracao_netcdf.gerar import gerar

APARELHOS = ("rd80", "parsivel2", "met_campina")
# atraso físico aceitável contra o RD-80 (o pluviômetro de báscula só registra quando enche)
TOLERANCIA_RELOGIO = {"parsivel2": 0, "met_campina": 2}


def chuva(aparelho: str, tabela: pd.DataFrame, plugin) -> pd.Series | None:
    """Intensidade de chuva (mm/h) que o aparelho mede, pelo início do minuto."""
    if len(tabela) == 0:
        return None
    if aparelho == "rd80" and "RI" in tabela:
        return tabela["RI"].dropna()
    if aparelho == "parsivel2" and "precip_rate" in tabela:
        return tabela["precip_rate"].dropna()
    ficha = getattr(plugin, "ficha_fisica", None)
    if ficha and ficha.get("chuva"):
        dur = tabela["Interval"] if "Interval" in tabela else 60.0
        return pd.Series(FF.valores(ficha, ficha["chuva"], tabela, dur), index=tabela.index).dropna()
    return None


def brutos_do_dia(aparelho: str, dia: pd.Timestamp, espelho: C.Espelho, indices: dict,
                  baixar: bool, log) -> list[Path]:
    if aparelho == "parsivel2":
        alvos = C.urls_parsivel2([dia], espelho.base)
    elif aparelho == "rd80" and indices.get("rd80") is not None:
        alvos = C.urls_rd80([dia], indices["rd80"])
    elif aparelho == "met_campina" and indices.get("met_campina") is not None:
        alvos = C.urls_met([dia], indices["met_campina"])
    else:                               # sem rede: o que já está no espelho
        if aparelho == "rd80":
            return [p for d in (dia - pd.Timedelta(1, unit="D"), dia)
                    for p in sorted((espelho.raiz / "JOSS" / "trf").glob(f"RD-{d:%Y%m%d}-*.trf"))]
        if aparelho == "met_campina":
            return [p for d in (dia, dia + pd.Timedelta(1, unit="D"))
                    for p in sorted((espelho.raiz / "EstacaoMet").glob(f"DADOS_ATTO_{d:%Y_%m_%d}_*.dat"))]
        return []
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


def _auditar_dia(ap, plugin, do_dia, const, estado, d) -> list[AU.Achado]:
    if ap == "parsivel2":
        achados = AU.coerencia_parsivel2(do_dia, const, d)
        achados += AU.estado_parsivel2(do_dia, estado.get("serial_parsivel2"), d)
        seriais = sorted({str(int(s)) for s in do_dia["serial_number"].dropna().unique()})
        if seriais:
            estado["serial_parsivel2"] = seriais[-1]
        return achados
    if ap == "rd80":
        return AU.coerencia_rd80(do_dia, const, d)
    ficha = getattr(plugin, "ficha_fisica", None)
    if ficha:
        dur = do_dia["Interval"] if "Interval" in do_dia else 60.0
        calc = {n: FF.valores(ficha, n, do_dia, dur) for n in ficha["variaveis"]}
        return AU.faixas(ap, calc, ficha, d)
    return []


def processar(aparelhos, dias, dados: str | Path, saida: str | Path, baixar: bool = True,
              ao_vivo: bool = False, figuras: bool = True, aviso_cfg: dict | None = None,
              smtp=None, log=print) -> list[AU.Achado]:
    saida = Path(saida)
    espelho = C.Espelho(dados)
    estado_p = saida / "estado.json"
    estado = json.loads(estado_p.read_text(encoding="utf-8")) if estado_p.exists() else {}
    achados: list[AU.Achado] = []
    series: dict[str, list[pd.Series]] = {a: [] for a in aparelhos}
    indices: dict[str, list | None] = {}
    for ap in aparelhos:
        if ap in C.INDICES and baixar:
            try:
                indices[ap] = C.listar(f"{espelho.base}{C.INDICES[ap]}")
            except OSError as e:
                indices[ap] = None
                achados.append(AU.Achado(ap, AU.ALERTA, "FTP_FORA", f"não deu para ler o índice do FTP: {e}"))
    agora = pd.Timestamp(datetime.now(timezone.utc)).tz_localize(None)
    linha = " ".join(shlex.quote(a) for a in sys.argv)

    for ap in aparelhos:
        pasta = caminho_do_aparelho(ap)
        plugin = carregar(ap)
        const = carregar_constantes(pasta / "variables_info.json")
        esq = carregar_esquema(pasta / "netCDF_info.json")
        for dia in dias:
            d = f"{dia:%Y-%m-%d}"
            arquivos = brutos_do_dia(ap, dia, espelho, indices, baixar, log)
            if not arquivos:
                achados.append(AU.Achado(ap, AU.ALERTA, "SEM_DADO", "nenhum arquivo bruto no FTP", d))
                continue
            try:
                tabela = plugin.ler(arquivos, const)
            except Exception as e:           # a leitura quebrou: formato mudou?
                achados.append(AU.Achado(ap, AU.ALERTA, "LEITURA",
                                         f"{type(e).__name__}: {e}", d))
                continue
            do_dia = tabela[(tabela.index >= dia) & (tabela.index < dia + pd.Timedelta(1, unit="D"))]
            # o NetCDF sai da mesma tabela (lida uma vez); os SHA-256 são dos brutos
            lido = SimpleNamespace(ler=lambda _a, _c, t=tabela: t, dimensoes=plugin.dimensoes,
                                   calcular=plugin.calcular, globais=getattr(plugin, "globais", None))
            try:
                rel = gerar(lido, arquivos, esq, const, saida / ap, dias=[dia], linha_de_comando=linha)
            except Exception as e:           # um dia ruim não para os outros
                achados.append(AU.Achado(ap, AU.ALERTA, "ERRO_NA_GERACAO", f"{type(e).__name__}: {e}", d))
                continue
            presentes = rel[0]["passos_com_dado"] if rel else 0
            achados.append(AU.cobertura(ap, presentes, 86400 // int(const.get("integration_time", 60)), d))
            if not rel:
                continue
            achados += _auditar_dia(ap, plugin, do_dia, const, estado, d)
            achados.append(AU.netcdf(ap, rel[0]["arquivo"], esq, d))
            s = chuva(ap, do_dia, plugin)
            if s is not None:
                series[ap].append(s)

    # chuva do dia em cada aparelho: algum não viu a chuva que os outros viram?
    for dia in dias:
        d = f"{dia:%Y-%m-%d}"
        por_aparelho = {}
        for ap in aparelhos:
            partes = [s_[(s_.index >= dia) & (s_.index < dia + pd.Timedelta(1, unit="D"))] for s_ in series.get(ap, [])]
            partes = [x for x in partes if len(x)]
            if partes:
                por_aparelho[ap] = float(pd.concat(partes).sum()) / 60.0
        achados += AU.totais(d, por_aparelho)
    periodo = f"{dias[0]:%d/%m/%Y}" + (f" a {dias[-1]:%d/%m/%Y}" if len(dias) > 1 else "")
    if "rd80" in aparelhos and series.get("rd80"):
        ref = pd.concat(series["rd80"])
        for ap in aparelhos:
            if ap != "rd80" and series.get(ap):
                achados.append(AU.relogios(pd.concat(series[ap]), ref, periodo, a=ap, b="rd80",
                                           tolerancia_min=TOLERANCIA_RELOGIO.get(ap, 0)))
    if ao_vivo:
        for ap, idx in indices.items():
            if idx:
                mods = [pd.Timestamp(e.modificado) for e in idx if e.modificado]
                achados.append(AU.atraso(ap, max(mods) if mods else None, agora))

    imagens = []
    if figuras:
        from geracao_netcdf import figuras as FG
        try:
            for dia in dias:
                p = FG.dia(saida, dia, aparelhos)
                if p:
                    imagens.append(str(p.relative_to(saida)))
            if len(dias) > 1:
                p = FG.periodo(saida, dias, aparelhos)
                if p:
                    imagens.append(str(p.relative_to(saida)))
        except Exception as e:               # figura não pode derrubar a auditoria
            achados.append(AU.Achado("figuras", AU.AVISO, "FIGURAS", f"{type(e).__name__}: {e}"))

    saida.mkdir(parents=True, exist_ok=True)
    titulo = f"Auditoria ATTO-Campina, {periodo}"
    md = AU.relatorio_md(achados, titulo)
    (saida / "auditoria.json").write_text(json.dumps({
        "titulo": titulo, "quando_utc": f"{agora:%Y-%m-%d %H:%M:%S}", "versao": VERSAO,
        "aparelhos": list(aparelhos), "dias": [f"{d:%Y-%m-%d}" for d in dias],
        "alertas": sum(a.nivel == AU.ALERTA for a in achados), "figuras": imagens,
        "achados": [a.to_dict() for a in achados]}, ensure_ascii=False, indent=2), encoding="utf-8")
    (saida / "AUDITORIA.md").write_text(md, encoding="utf-8")
    if aviso_cfg is not None:
        from geracao_netcdf import aviso
        try:
            aviso.avisar(achados, titulo, md, estado, aviso_cfg, anexo_json=saida / "auditoria.json",
                         smtp=smtp, log=log)
        except Exception as e:               # e-mail fora do ar: fica no relatório e no código de saída
            achados.append(AU.Achado("aviso", AU.ALERTA, "EMAIL", f"não deu para mandar o e-mail: {e}"))
            (saida / "AUDITORIA.md").write_text(AU.relatorio_md(achados, titulo), encoding="utf-8")
    estado_p.write_text(json.dumps(estado, ensure_ascii=False, indent=2), encoding="utf-8")
    return achados


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="atto-campina", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    quando = ap.add_mutually_exclusive_group(required=True)
    quando.add_argument("--de", help="primeiro dia (AAAA-MM-DD, UTC)")
    quando.add_argument("--ontem", action="store_true",
                        help="o dia de ontem (UTC), conferindo também se o dado continua chegando")
    quando.add_argument("--testar-email", action="store_true", help="manda um e-mail de teste e sai")
    ap.add_argument("--ate", help="último dia (padrão: o mesmo de --de)")
    ap.add_argument("--aparelhos", nargs="+", choices=APARELHOS, default=list(APARELHOS))
    ap.add_argument("--dados", default="dados_atto", help="espelho dos brutos (padrão: dados_atto)")
    ap.add_argument("--saida", default="netcdf_atto", help="NetCDFs, figuras e auditoria (padrão: netcdf_atto)")
    ap.add_argument("--sem-baixar", action="store_true", help="usa só o que já está em --dados")
    ap.add_argument("--sem-figuras", action="store_true")
    ap.add_argument("--avisar", action="store_true", help="manda os alertas novos por e-mail")
    ap.add_argument("--config-email", help="JSON do e-mail (padrão: ~/.config/atto-campina/email.json)")
    a = ap.parse_args(argv)
    cfg = None
    if a.avisar or a.testar_email:
        from geracao_netcdf import aviso
        try:
            cfg = aviso.carregar_config(a.config_email)
            if a.testar_email:
                aviso.testar(cfg)
                print(f"E-mail de teste mandado para {', '.join(cfg['para'])}.")
                return 0
        except (aviso.ErroDeConfiguracao, OSError) as e:
            print(f"E-mail: {e}", file=sys.stderr)
            return 2
    if a.ontem:
        hoje = pd.Timestamp(datetime.now(timezone.utc)).tz_localize(None).normalize()
        dias = [hoje - pd.Timedelta(1, unit="D")]
    else:
        try:
            dias = C.dias_entre(a.de, a.ate or a.de)
        except ValueError as e:
            print(f"Data inválida: {e}", file=sys.stderr)
            return 2
        if not dias:
            print("--ate é antes de --de", file=sys.stderr)
            return 2
    achados = processar(a.aparelhos, dias, a.dados, a.saida, baixar=not a.sem_baixar, ao_vivo=a.ontem,
                        figuras=not a.sem_figuras, aviso_cfg=cfg)
    print()
    print((Path(a.saida) / "AUDITORIA.md").read_text(encoding="utf-8"))
    return 1 if any(x.nivel == AU.ALERTA for x in achados) else 0


if __name__ == "__main__":
    raise SystemExit(main())
