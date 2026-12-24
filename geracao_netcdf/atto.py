"""Busca, gera, confere e avisa: os dados do ATTO-Campina (RD-80, Parsivel² e
estação meteorológica).

    atto-campina --ontem --avisar           # todo dia: ontem e os dias ainda incompletos
    atto-campina --de 2024-01-19 --ate 2024-01-21
    atto-campina --semana --avisar          # relatório da última semana completa, em PDF
    atto-campina --aplicar-decisoes         # marca nos arquivos já gerados o que as pessoas aceitaram
    atto-campina --rastrear arquivo.nc      # do NetCDF ao bruto e à URL de origem
    atto-campina --verificar                # confere a máquina: rede, disco, relógio, e-mail
    atto-campina --testar-email             # manda um e-mail de teste

Para cada aparelho e dia:
1. coleta: baixa do FTP do LFA/USP só o que ainda não tem e anota no manifesto
   a URL, a data e o SHA-256 de cada arquivo bruto;
2. NetCDF diário no padrão ARM, com o SHA-256 dos brutos (atributo input_sha256):
   do NetCDF se chega ao bruto e à URL de origem. Um dia só é refeito se os brutos
   mudaram; um NetCDF reprovado no validador vai para <aparelho>/reprovados/;
3. conferência do próprio trabalho: cobertura do dia, coerência com o que o próprio aparelho calcula,
   status do sensor, número de série, faixas válidas, sensor travado, validador;
4. figuras do dia e do período.
A chuva de cada aparelho contra a do RD-80, dia a dia, confere os relógios e mostra o
pluviômetro que não viu a chuva. Com --avisar, os alertas vão por e-mail, uma vez por
ocorrência (configuração em geracao_netcdf/aviso.py).

O FTP recebe o dado em lote: o RD-80 por volta das 09:30 UTC, com o dado até as 08:00; a
estação por volta das 10:20 UTC, com o arquivo da véspera; o Parsivel² em blocos, a cada
poucas semanas. Por isso o --ontem não se assusta com o dia pela metade e volta aos dias
anteriores até eles se completarem (e recupera sozinho o que perdeu com a máquina desligada).

O que uma pessoa aceitou, das recomendações do segundo agente, entra no arquivo como uma marca de
qualidade (geracao_netcdf/decisoes.py). A rotina refaz sozinha os dias em que isso mudou, também os antigos.

Saída: <saida>/<aparelho>/*.nc, <saida>/figuras/*.png, <saida>/conferencia.json,
<saida>/CONFERENCIA.md, <saida>/estado.json (o livro dos dias) e <saida>/logs/. Códigos de
saída: 0 sem alertas, 1 com alertas, 2 erro na chamada. Nada aqui usa GPU nem modelo de
linguagem.
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from geracao_netcdf import VERSAO, autoconferencia as AC, coleta as C, decisoes as DE, fisica_ficha as FF, produto as P
from geracao_netcdf.aparelhos import caminho_do_aparelho, carregar, listar as listar_aparelhos
from geracao_netcdf.esquema import carregar_constantes, carregar_esquema
from geracao_netcdf.estado import EmUso, Estado, Trava, assinatura, gravar_json
from geracao_netcdf.gerar import gerar
from geracao_netcdf.utils import abrir_nc

APARELHOS = ("rd80", "parsivel2", "met_campina")         # os da rotina, por padrão


def conhecidos() -> list[str]:
    """Os da rotina e os outros que se sabe buscar no FTP, pela ficha: entram com --aparelhos."""
    return [*APARELHOS, *(a for a in listar_aparelhos() if a not in APARELHOS and C.fonte(a))]


# atraso físico aceitável contra o RD-80 (o pluviômetro de báscula só registra quando enche)
TOLERANCIA_RELOGIO = {"parsivel2": 0, "met_campina": 2}
# quanto o último dado no FTP pode ter de idade, pelo ritmo com que cada aparelho chega (visto
# em dezembro de 2026). O RD-80 e a estação, uma vez por dia; o Parsivel², quando alguém no
# sítio fecha e manda o bloco do logger
LIMITE_SEM_DADO_H = {"rd80": 30.0, "met_campina": 40.0, "parsivel2": 40 * 24.0}
RECUPERAR = 10               # dias que o --ontem sempre olha
RECUPERAR_MAX = 120          # e até onde ele volta, se ficou mais tempo sem dado ou desligado
UM_DIA = pd.Timedelta(1, unit="D")


class Diario:
    """Mostra na tela e guarda em <saida>/logs/atto-AAAA-MM.log."""

    def __init__(self, saida: Path, log=print):
        self.log = log
        self.arquivo = saida / "logs" / f"atto-{datetime.now(timezone.utc):%Y-%m}.log"
        self.arquivo.parent.mkdir(parents=True, exist_ok=True)

    def __call__(self, texto) -> None:
        self.log(texto)
        with open(self.arquivo, "a", encoding="utf-8") as f:
            f.write(f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S} {texto}\n")


# --------------------------------------------------------------------------
# o que há de bruto
# --------------------------------------------------------------------------

def _locais(aparelho: str, dias, espelho: C.Espelho) -> dict[pd.Timestamp, list[Path]]:
    """Sem índice (sem rede): o que já está no espelho, escolhido pelas mesmas regras."""
    pasta = espelho.raiz / C.INDICES[aparelho]
    aqui = [C.Entrada(p.name, str(p), "", "") for p in sorted(pasta.glob("*")) if p.is_file()]
    urls = C.urls_rd80 if aparelho == "rd80" else C.urls_met
    return {d: [Path(p) for p, _ in urls([d], aqui)] for d in dias}


def brutos(aparelho: str, dias: list[pd.Timestamp], espelho: C.Espelho, indice: list | None,
           baixar: bool, log) -> dict[pd.Timestamp, C.Brutos]:
    """Os arquivos brutos de cada dia, baixados se preciso."""
    if aparelho == "parsivel2":
        return C.brutos_parsivel2(dias, espelho, baixar=baixar, log=log)
    if aparelho not in C.INDICES:
        return C.brutos_da_ficha(aparelho, dias, espelho, baixar=baixar, log=log)
    if indice is None:
        return {d: C.Brutos(x, x) for d, x in _locais(aparelho, dias, espelho).items()}
    urls = C.urls_rd80 if aparelho == "rd80" else C.urls_met
    marcas = {f"{x:{f}}" for d in dias for x in (d - UM_DIA, d, d + UM_DIA) for f in ("%Y%m%d", "%Y_%m_%d")}
    perto = [e for e in indice if any(m in e.nome for m in marcas)] if len(dias) <= 40 else indice
    por_dia = {d: urls([d], perto) for d in dias}
    alvos = list(dict.fromkeys(a for lista in por_dia.values() for a in lista))
    feitos = dict(zip((u for u, _ in alvos), espelho.baixar_varios(alvos)))
    novos = [c.name for c, novo in feitos.values() if c is not None and novo]
    if novos:
        log(f"[coleta] {aparelho}: {len(novos)} arquivo(s) novo(s), de {novos[0]} a {novos[-1]}")
    saida = {}
    for d, lista in por_dia.items():
        arquivos = [feitos[u][0] for u, _ in lista if feitos[u][0] is not None]
        saida[d] = C.Brutos(arquivos, arquivos)
    return saida


def ultimo_dado(aparelho: str, indice: list | None,
                por_dia: dict[pd.Timestamp, C.Brutos]) -> pd.Timestamp | None:
    """Até quando há dado no FTP. No Parsivel², pelos próprios dias (a data de um bloco é a
    de quando ele foi mandado, que pode ser bem depois do último registro)."""
    if aparelho not in C.INDICES:
        com = [d for d, b in por_dia.items() if b]
        return max(com) + UM_DIA - pd.Timedelta(1, unit="min") if com else None
    datas = [e.modificado for e in indice or [] if e.modificado]
    return pd.Timestamp(max(datas)) if datas else None


def dias_a_olhar(aparelho: str, ontem: pd.Timestamp, estado: Estado,
                 recuperar: int = RECUPERAR) -> list[pd.Timestamp]:
    """Os dias que a rotina diária olha: ontem, os `recuperar` anteriores e, se o aparelho (ou
    esta máquina) ficou mais tempo parado, desde o último dia com dado. Olhar é barato: só é
    refeito o dia cujos brutos mudaram."""
    inicio = ontem - pd.Timedelta(max(recuperar, 1) - 1, unit="D")
    ultimo = estado.ultimo_com_dado(aparelho)
    if ultimo is not None and recuperar > 1:
        inicio = min(inicio, max(ultimo, ontem - pd.Timedelta(RECUPERAR_MAX - 1, unit="D")))
    return C.dias_entre(inicio, ontem)


# --------------------------------------------------------------------------
# um dia de um aparelho
# --------------------------------------------------------------------------

def _conferir_dia(ap, plugin, do_dia, const, serial_antes, d) -> list[AC.Achado]:
    if ap == "parsivel2":
        return AC.coerencia_parsivel2(do_dia, const, d) + AC.registros_longos(do_dia, d) + AC.estado_parsivel2(do_dia, serial_antes, d)
    if ap == "rd80":
        return AC.coerencia_rd80(do_dia, const, d)
    ficha = getattr(plugin, "ficha_fisica", None)
    if ficha:
        dur = do_dia["Interval"] if "Interval" in do_dia else 60.0
        calc = {n: FF.valores(ficha, n, do_dia, dur) for n in ficha["variaveis"]}
        return AC.faixas(ap, calc, ficha, d) + AC.contas(ap, do_dia.attrs.get("conferencias") or [], d) + [
            AC.Achado(ap, AC.AVISO, "RELOGIO_DO_APARELHO", a, d) for a in do_dia.attrs.get("avisos") or [] if "relógio do aparelho" in a]
    if hasattr(plugin, "estado"):                # o ceilômetro e o radar de chuva: o que tem de fechar, e o que pede manutenção
        return AC.contas(ap, do_dia.attrs.get("conferencias") or [], d) + [AC.Achado(ap, AC.AVISO, "MANUTENCAO", x, d) for x in plugin.estado(do_dia, const)]
    return []


def arquivo_do_esquema(ap: str, proposta: bool = False) -> Path:
    """O esquema do aparelho. Com `proposta`, o que está à espera do grupo (docs/decisoes_do_grupo.md),
    para os aparelhos que têm um: hoje, só o RD-80."""
    pasta = caminho_do_aparelho(ap)
    novo = pasta / "netCDF_info_proposta_arm.json"
    return novo if proposta and novo.exists() else pasta / "netCDF_info.json"


def tem_marca(ap: str, proposta: bool = False) -> bool:
    """Se o esquema do aparelho tem onde pôr a marca do que uma pessoa aceitou."""
    return bool(carregar_esquema(arquivo_do_esquema(ap, proposta)).constantes.get("decision_bits"))


def processar_dia(ap: str, dia: pd.Timestamp, arquivos: C.Brutos, saida: Path, serial_antes: str | None,
                  linha: str, proposta: bool = False, decisoes: list[DE.Decisao] | None = None) -> tuple[dict, list[AC.Achado]]:
    """Lê, gera o NetCDF, valida e confere. Devolve o registro do dia e os achados. O NetCDF só
    vai para a pasta do aparelho se passar no validador; reprovado, fica em reprovados/."""
    pasta = caminho_do_aparelho(ap)
    plugin = carregar(ap)
    const = carregar_constantes(pasta / "variables_info.json")
    esq = carregar_esquema(arquivo_do_esquema(ap, proposta))
    d = f"{dia:%Y-%m-%d}"
    passos = 86400 // int(const.get("integration_time", 60))
    registro = {"passos_com_dado": 0, "passos": passos, "netcdf": None, "arquivos": len(arquivos.origem)}
    if not arquivos:
        return registro, []
    try:
        tabela = plugin.ler(arquivos.leitura, const)
    except Exception as e:                   # a leitura quebrou: formato mudou?
        return registro, [AC.Achado(ap, AC.ALERTA, "LEITURA", f"{type(e).__name__}: {e}", d)]
    do_dia = tabela[(tabela.index >= dia) & (tabela.index < dia + UM_DIA)]
    do_dia.attrs = dict(tabela.attrs)
    # o NetCDF sai da mesma tabela (lida uma vez); os SHA-256 são dos brutos
    lido = SimpleNamespace(ler=lambda _a, _c: tabela, dimensoes=plugin.dimensoes,
                           calcular=plugin.calcular, globais=getattr(plugin, "globais", None))
    trabalho = saida / ".trabalho" / ap
    shutil.rmtree(trabalho, ignore_errors=True)
    try:
        rel = gerar(lido, arquivos.origem, esq, const, trabalho, dias=[dia], linha_de_comando=linha, decisoes=decisoes)
    except Exception as e:                   # um dia ruim não para os outros
        return registro, [AC.Achado(ap, AC.ALERTA, "ERRO_NA_GERACAO", f"{type(e).__name__}: {e}", d)]
    if not rel:
        return registro, []
    achados = _conferir_dia(ap, plugin, do_dia, const, serial_antes, d)
    nota = AC.netcdf(ap, rel[0]["arquivo"], esq, d)
    achados.append(nota)
    gerado = Path(rel[0]["arquivo"])
    reprovado = nota.nivel == AC.ALERTA
    destino = saida / ap / ("reprovados" if reprovado else "") / gerado.name
    destino.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(gerado, destino)
    registro["passos_com_dado"] = int(rel[0]["passos_com_dado"])
    registro["ultimo"] = f"{do_dia.index.max():%Y-%m-%d %H:%M}"
    if reprovado:
        nota.mensagem += f" (guardado em {destino.relative_to(saida).as_posix()}, fora da entrega)"
    else:
        (saida / ap / "reprovados" / gerado.name).unlink(missing_ok=True)      # agora passou
        registro["netcdf"] = destino.relative_to(saida).as_posix()
        registro["resumo"] = P.resumo_do_dia(saida, ap, dia)
    if ap == "parsivel2" and len(do_dia):
        seriais = sorted({str(int(s)) for s in do_dia["serial_number"].dropna().unique()})
        registro["serial"] = seriais[-1] if seriais else None
    return registro, achados


def _assinatura_do_dia(ap, dia, arquivos: C.Brutos, espelho, proposta: bool, decididas: list[DE.Decisao]) -> str:
    """De que o arquivo do dia é feito: os brutos, o esquema e o que as pessoas aceitaram. Se algum muda, o dia é refeito."""
    assin = assinatura([(p.name, espelho.sha(p)) for p in arquivos.origem])
    if arquivo_do_esquema(ap, proposta) != arquivo_do_esquema(ap):
        assin += "+proposta"
    marcas = DE.assinatura(DE.do_dia(decididas, dia))
    return assin + (f"+decisoes:{marcas}" if marcas else "")


def _fazer(ap, dia, arquivos, saida, estado: Estado, linha, proposta, decididas, assin, agora) -> dict:
    """Processa o dia e anota no livro."""
    registro, achados = processar_dia(ap, dia, arquivos, saida, estado.serial_antes(ap, dia), linha, proposta, decididas)
    registro.update(assinatura=assin, versao=VERSAO, processado_em=f"{agora:%Y-%m-%d %H:%M:%S}", achados=[a.to_dict() for a in achados],
                    decisoes=DE.assinatura(DE.do_dia(decididas, dia)))
    estado.anotar(ap, dia, registro)
    return registro


def dias_com_decisao_nova(saida: Path, estado: Estado, ap: str, decididas: list[DE.Decisao]) -> dict[pd.Timestamp, int]:
    """{dia já gerado em que o que as pessoas aceitaram não é mais o que está no arquivo: de quantos brutos ele saiu}.
    Um NetCDF de que o livro não sabe (veio de outra pasta) também conta."""
    livro = estado.dias.get(ap, {})
    tocados = DE.dias(decididas) | {d for d, r in livro.items() if r.get("decisoes")}
    soltos = {p.name.split(".")[-3]: p for p in (saida / ap).glob("*.nc")} if tocados - set(livro) else {}
    fora = {}
    for d in sorted(tocados):
        r, dia = livro.get(d), pd.Timestamp(d)
        if r is None and (p := soltos.get(f"{dia:%Y%m%d}")):
            with abrir_nc(p) as nc:
                r = {"netcdf": p.name, "arquivos": len(json.loads(getattr(nc, "input_sha256", "{}")))}
        if r and r.get("netcdf") and (r.get("decisoes") or "") != DE.assinatura(DE.do_dia(decididas, dia)):
            fora[dia] = r.get("arquivos") or 1
    return fora


def _aplicar(ap, menos: set, espelho, estado: Estado, saida, linha, proposta, decididas, agora, trava, com_rede, log) -> tuple[list[str], list[str]]:
    """Refaz os dias já gerados (fora os de `menos`) em que as decisões mudaram. Os achados desses dias ficam no
    livro, e não viram alerta: são antigos. Devolve (os refeitos, os que ficaram como estavam por falta do bruto)."""
    brutos_de = dias_com_decisao_nova(saida, estado, ap, decididas)
    dias = [d for d in brutos_de if d not in menos]
    feitos: list[str] = []
    sem_bruto: list[str] = []
    if not dias:
        return feitos, sem_bruto
    log(f"[decisoes] {ap}: o que as pessoas aceitaram mudou em {len(dias)} dia(s) já gerado(s), de {dias[0]:%d/%m/%Y} a {dias[-1]:%d/%m/%Y}")
    indice = None
    if ap in C.INDICES and com_rede:
        try:
            indice = C.listar(f"{espelho.base}{C.INDICES[ap]}")
        except OSError:
            com_rede = False                                 # com o que já está na máquina
    for k in range(0, len(dias), 40):                        # em partes, para não perder tudo se cair no meio
        parte = dias[k:k + 40]
        try:
            por_dia = brutos(ap, parte, espelho, indice, com_rede, log)
        except OSError:
            com_rede, indice = False, None
            por_dia = brutos(ap, parte, espelho, None, False, log)
        for dia in parte:
            arquivos = por_dia.get(dia) or C.Brutos([], [])
            if len(arquivos.origem) < brutos_de[dia]:                                     # faria um arquivo pior que o que já há
                sem_bruto.append(f"{dia:%Y-%m-%d}")
                continue
            trava.renovar()
            _fazer(ap, dia, arquivos, saida, estado, linha, proposta, decididas, _assinatura_do_dia(ap, dia, arquivos, espelho, proposta, decididas), agora)
            feitos.append(f"{dia:%Y-%m-%d}")
        estado.salvar()
    log(f"[decisoes] {ap}: {len(feitos)} dia(s) refeito(s)" + (f"; {len(sem_bruto)} sem o bruto, que ficaram como estavam" if sem_bruto else ""))
    return feitos, sem_bruto


def aplicar_decisoes(aparelhos, dados: str | Path, saida: str | Path, baixar: bool = True, proposta: bool = False, log=print,
                     agora: pd.Timestamp | None = None) -> dict[str, dict]:
    """--aplicar-decisoes: o que a rotina faria amanhã, agora. Um registro por aparelho com alguma decisão."""
    saida = Path(saida)
    fora: dict[str, dict] = {}
    agora = agora if agora is not None else pd.Timestamp(datetime.now(timezone.utc)).tz_localize(None)
    with Trava(saida) as trava:
        espelho, estado, log = C.Espelho(Path(dados)), Estado(saida), Diario(saida, log)
        linha = " ".join(shlex.quote(a) for a in sys.argv)
        for ap in aparelhos:
            todas = DE.aceitas(saida, ap)
            marca = tem_marca(ap, proposta)
            feitos, sem_bruto = _aplicar(ap, set(), espelho, estado, saida, linha, proposta, todas, agora, trava, baixar, log) if marca else ([], [])
            if todas or feitos or sem_bruto:
                fora[ap] = {"decisoes": len(todas), "refeitos": len(feitos), "sem_bruto": len(sem_bruto), "tem_marca": marca,
                            "dias_marcados": sum(1 for r in estado.dias.get(ap, {}).values() if r.get("decisoes"))}
        shutil.rmtree(saida / ".trabalho", ignore_errors=True)
    return fora


# --------------------------------------------------------------------------
# entre aparelhos
# --------------------------------------------------------------------------

def _chuva_por_dia(estado: Estado, aparelhos, dias) -> dict[str, dict[str, float]]:
    """Chuva do dia de cada aparelho, só dos que têm o dia (quase) inteiro: meio dia de um
    contra o dia inteiro do outro não diz nada."""
    por_dia: dict[str, dict[str, float]] = {}
    for d in dias:
        for ap in aparelhos:
            r = estado.dia(ap, d) or {}
            resumo = r.get("resumo") or {}
            if resumo.get("chuva_mm") is not None and r["passos_com_dado"] >= 0.9 * r["passos"]:
                por_dia.setdefault(f"{d:%Y-%m-%d}", {})[ap] = resumo["chuva_mm"]
    return por_dia


def conferir_entre_aparelhos(saida: Path, estado: Estado, aparelhos, dias: list[pd.Timestamp],
                             periodo: str, ao_vivo: bool) -> list[AC.Achado]:
    """Relógios e chuva de um aparelho contra o outro. Sem o RD-80, o Parsivel² é a referência."""
    achados: list[AC.Achado] = []
    for d, chuva in _chuva_por_dia(estado, aparelhos, dias).items():
        achados += AC.totais(d, chuva)
    # um dia isolado pode ser pancada localizada: na rotina diária, olha o último mês
    olhar = dias if not ao_vivo else C.dias_entre(max(dias) - pd.Timedelta(29, unit="D"), max(dias))
    perdida = AC.chuva_perdida(_chuva_por_dia(estado, aparelhos, olhar))
    # o alerta já conta os dias: não repete um aviso para cada um
    achados = [a for a in achados if not any(p.aparelho == a.aparelho and a.dia in p.detalhes["dias"]
                                             for p in perdida)] + perdida
    series = {ap: [s for d in dias if (s := P.chuva_do_dia(saida, ap, d)) is not None] for ap in aparelhos}
    ref = next((a for a in ("rd80", "parsivel2") if series.get(a)), None)
    for ap in aparelhos:
        if ref and ap != ref and series.get(ap):
            achados.append(AC.relogios(pd.concat(series[ap]), pd.concat(series[ref]), periodo, a=ap, b=ref,
                                       tolerancia_min=TOLERANCIA_RELOGIO.get(ap, 0)))
    return achados


# --------------------------------------------------------------------------
# a rodada
# --------------------------------------------------------------------------

def processar(aparelhos, dias, dados: str | Path, saida: str | Path, baixar: bool = True,
              ao_vivo: bool = False, figuras: bool = True, aviso_cfg: dict | None = None,
              smtp=None, log=print, refazer: bool = False, recuperar: int = RECUPERAR,
              agora: pd.Timestamp | None = None, semana: bool = False, proposta: bool = False) -> list[AC.Achado]:
    """`ao_vivo` (--ontem): `dias` é só o de ontem, e cada aparelho volta também aos dias
    incompletos; os problemas viram ocorrências. Sem ele, processa os dias pedidos. `semana`:
    a rodada é do relatório semanal e não troca a conferência do dia, que o painel mostra. `proposta`:
    usa o esquema que espera a aprovação do grupo, onde houver um."""
    saida = Path(saida)
    saida.mkdir(parents=True, exist_ok=True)
    with Trava(saida) as trava:
        return _processar(aparelhos, list(dias), Path(dados), saida, baixar, ao_vivo, figuras, aviso_cfg,
                          smtp, Diario(saida, log), refazer, recuperar, agora, trava, semana, proposta)


def _processar(aparelhos, dias, dados, saida, baixar, ao_vivo, figuras, aviso_cfg, smtp, log, refazer,
               recuperar, agora, trava, semana, proposta) -> list[AC.Achado]:
    espelho = C.Espelho(dados)
    estado = Estado(saida)
    agora = agora if agora is not None else pd.Timestamp(datetime.now(timezone.utc)).tz_localize(None)
    linha = " ".join(shlex.quote(a) for a in sys.argv)
    ontem = max(dias)
    log(f"[atto] {'rotina diária' if ao_vivo else 'período'}: "
        f"{', '.join(aparelhos)}; {min(dias):%d/%m/%Y}" + (f" a {ontem:%d/%m/%Y}" if len(dias) > 1 else ""))
    achados: list[AC.Achado] = []
    if ilegiveis := DE.ler(saida)[1]:
        achados.append(AC.Achado("decisoes", AC.AVISO, "DECISAO_ILEGIVEL", f"validacao/decisoes.jsonl tem {ilegiveis} linha(s) sem leitura (a energia caiu na "
                                 "hora de gravar?); o que elas diziam precisa ser registrado de novo"))
    erros_ftp: list[str] = []
    olhados: set[pd.Timestamp] = set(dias)
    refeitos: dict[str, list[str]] = {}
    marcados: dict[str, list[str]] = {}
    chegada: dict[str, str] = {}

    for ap in aparelhos:
        indice, com_rede = None, baixar
        if ap in C.INDICES and baixar:
            try:
                indice = C.listar(f"{espelho.base}{C.INDICES[ap]}")
            except OSError as e:
                erros_ftp.append(str(e))
                com_rede = False                    # segue com o que já está no espelho
        dias_ap = dias_a_olhar(ap, ontem, estado, recuperar) if ao_vivo else dias
        marca = tem_marca(ap, proposta)
        decididas = DE.aceitas(saida, ap) if marca else []
        try:
            por_dia = brutos(ap, dias_ap, espelho, indice, com_rede, log)
        except OSError as e:
            erros_ftp.append(str(e))
            com_rede = False
            por_dia = brutos(ap, dias_ap, espelho, None, False, log)
        ultimo = ultimo_dado(ap, indice, por_dia) if com_rede else None
        for dia in dias_ap:
            d = f"{dia:%Y-%m-%d}"
            arquivos = por_dia.get(dia) or C.Brutos([], [])
            assin = _assinatura_do_dia(ap, dia, arquivos, espelho, proposta, decididas)
            registro = None if refazer else estado.feito(ap, dia, assin, VERSAO)
            novo = registro is None
            if novo:
                trava.renovar()
                registro = _fazer(ap, dia, arquivos, saida, estado, linha, proposta, decididas, assin, agora)
                if registro["passos_com_dado"]:
                    refeitos.setdefault(ap, []).append(d)
            # na rotina diária, o relatório é do dia de ontem, do que foi refeito e do que falta
            if ao_vivo and dia != ontem and not novo and estado.completo(ap, dia):
                continue
            olhados.add(dia)
            # com o FTP fora do ar, um dia sem dado não é culpa do aparelho
            falta = ultimo < dia + UM_DIA if ultimo is not None else baixar and not com_rede
            if ap not in C.INDICES and ap != "parsivel2" and agora - dia > pd.Timedelta(30, unit="D"):
                falta = False                       # destes só se sabe dos dias pedidos: um dia antigo pela metade é o que há
            sem_leitura = any(a["codigo"] in ("LEITURA", "ERRO_NA_GERACAO") for a in registro["achados"])
            if not sem_leitura:
                achados.append(AC.cobertura(ap, registro["passos_com_dado"], registro["passos"], d, falta))
            achados += [AC.Achado(**a) for a in registro["achados"]]
        if ao_vivo and marca:                       # uma decisão pode ser sobre um mês de dois anos atrás
            feitos, sem_bruto = _aplicar(ap, set(dias_ap), espelho, estado, saida, linha, proposta, decididas, agora, trava, com_rede, log)
            if feitos:
                marcados[ap] = feitos
            if sem_bruto:
                achados.append(AC.Achado(ap, AC.AVISO, "DECISAO_SEM_BRUTO", "o arquivo não ganhou a marca de uma decisão nova, porque o bruto não está na "
                                         f"máquina nem no servidor: {AC._faixa_de_dias(sem_bruto)}"))
        estado.salvar()                             # o que já foi feito não se perde se algo cair
        if ap == "parsivel2" and ultimo is not None:       # até o último telegrama de verdade
            ultimo = min(ultimo, estado.ultimo_registro(ap) or ultimo)
        if ultimo is not None:
            chegada[ap] = f"{ultimo:%Y-%m-%d %H:%M}"
        if ao_vivo and com_rede:
            limite = LIMITE_SEM_DADO_H.get(ap) or (C.fonte(ap) or {}).get("atraso_h", 30.0)
            achados.append(AC.atraso(ap, ultimo, agora, limite))

    if baixar:
        falhas = erros_ftp or [m for _, m in espelho.falhas[:1]]
        if falhas:
            achados.append(AC.Achado("ftp", AC.ALERTA, "FTP_FORA",
                                     f"o servidor não respondeu ({falhas[0]}); usei o que já estava na "
                                     "máquina", "", {"falhas": len(erros_ftp) + len(espelho.falhas)}))
        else:
            achados.append(AC.Achado("ftp", AC.OK, "FTP_NO_AR", "respondeu normalmente"))

    olhados_l = sorted(olhados)
    periodo = f"{min(dias):%d/%m/%Y}" + (f" a {ontem:%d/%m/%Y}" if len(dias) > 1 else "")
    achados += conferir_entre_aparelhos(saida, estado, aparelhos, olhados_l,
                                        periodo if not ao_vivo else "", ao_vivo)
    imagens = _figuras(saida, dias, aparelhos, refeitos, ao_vivo, semana, ontem, achados) if figuras else []

    fechadas: list[dict] = []
    if ao_vivo:
        from geracao_netcdf import aviso
        quando = agora.tz_localize(timezone.utc).to_pydatetime()
        fechadas = aviso.atualizar_ocorrencias(estado.ocorrencias, achados, aparelhos, quando)
    titulo = f"Conferência do gerador, ATTO-Campina, {periodo}"
    ocorrencias = estado.ocorrencias if ao_vivo else None
    md = AC.relatorio_md(achados, titulo, ocorrencias)
    if any(refeitos.values()) and ao_vivo:
        md += "\n## Processado agora\n" + "".join(
            f"- {AC.NOME.get(a, a)}: {AC._faixa_de_dias(ds)}\n" for a, ds in refeitos.items())
    if marcados:
        md += "\n## Refeitos pelas decisões\n\nO que as pessoas aceitaram das recomendações do segundo agente agora está marcado em:\n\n" + "".join(
            f"- {AC.NOME.get(a, a)}: {AC._faixa_de_dias(ds)}\n" for a, ds in marcados.items())
    if semana:
        estado.salvar()
        shutil.rmtree(saida / ".trabalho", ignore_errors=True)
        return achados
    gravar_json(saida / "conferencia.json", {
        "titulo": titulo, "quando_utc": f"{agora:%Y-%m-%d %H:%M:%S}", "versao": VERSAO,
        "aparelhos": list(aparelhos), "dias": [f"{x:%Y-%m-%d}" for x in dias], "refeitos": refeitos,
        "ultimo_dado_utc": chegada, "alertas": sum(a.nivel == AC.ALERTA for a in achados),
        "figuras": imagens, "ocorrencias": list((ocorrencias or {}).values()),
        "achados": [a.to_dict() for a in achados]})
    (saida / "CONFERENCIA.md").write_text(md, encoding="utf-8")
    if aviso_cfg is not None:
        from geracao_netcdf import aviso
        anexos = [saida / "conferencia.json", *[saida / x for x in imagens[-1:]]]
        try:
            if ao_vivo:
                aviso.avisar_ocorrencias(estado.ocorrencias, fechadas, titulo, md, aviso_cfg, anexos,
                                         agora=quando, smtp=smtp, log=log)
            else:
                aviso.avisar(achados, titulo, md, estado.dados, aviso_cfg, anexos, smtp=smtp, log=log)
        except Exception as e:               # e-mail fora do ar: fica no relatório e no código de saída
            log(f"[aviso] não deu para mandar o e-mail: {e}")
            achados.append(AC.Achado("aviso", AC.ALERTA, "EMAIL", f"não deu para mandar o e-mail: {e}"))
            (saida / "CONFERENCIA.md").write_text(AC.relatorio_md(achados, titulo, ocorrencias), encoding="utf-8")
    estado.salvar()
    shutil.rmtree(saida / ".trabalho", ignore_errors=True)
    log(f"[atto] fim: {sum(len(x) for x in refeitos.values())} dia(s) processado(s), "
        f"{sum(a.nivel == AC.ALERTA for a in achados)} alerta(s)")
    return achados


def _figuras(saida, dias, aparelhos, refeitos, ao_vivo, semana, ontem, achados) -> list[str]:
    """Figuras dos dias que mudaram (ou que ainda não têm) e a do período."""
    from geracao_netcdf import figuras as FG
    imagens: list[str] = []
    mudou = {pd.Timestamp(x) for ds in refeitos.values() for x in ds}
    try:
        for dia in sorted(set(dias) | mudou):
            feita = saida / "figuras" / f"dia_{dia:%Y%m%d}.png"
            p = feita if feita.exists() and dia not in mudou else FG.dia(saida, dia, aparelhos)
            if p:
                imagens.append(p.relative_to(saida).as_posix())
        p = None
        if ao_vivo:                          # sempre a mesma figura, com os últimos dias
            p = FG.periodo(saida, C.dias_entre(ontem - pd.Timedelta(RECUPERAR - 1, unit="D"), ontem),
                           aparelhos, nome="ultimos_dias")
        elif len(dias) > 1 and not semana:   # a semana já tem o PDF
            p = FG.periodo(saida, dias, aparelhos)
        if p:
            imagens.append(p.relative_to(saida).as_posix())
    except Exception as e:                   # figura não pode derrubar a rodada
        achados.append(AC.Achado("figuras", AC.AVISO, "FIGURAS", f"{type(e).__name__}: {e}"))
    return imagens


def texto_das_decisoes(r: dict[str, dict]) -> str:
    if not r:
        return "Nenhuma decisão aceita: nada a marcar."
    linhas = []
    for ap, x in r.items():
        nome = AC.NOME.get(ap, ap)
        if not x["tem_marca"]:
            linhas.append(f"{nome}: {x['decisoes']} decisão(ões) aceita(s), e o esquema do grupo não tem onde marcar. Com --proposta, tem (docs/decisoes_do_grupo.md, Q5).")
            continue
        linhas.append(f"{nome}: {x['decisoes']} decisão(ões) aceita(s), {x['refeitos']} dia(s) refeito(s) agora, {x['dias_marcados']} com marca"
                      + (f"; {x['sem_bruto']} sem o bruto, que ficaram como estavam" if x["sem_bruto"] else "") + ".")
    return "\n".join(linhas)


def _semana(a, cfg) -> int:
    """--semana: garante os sete dias processados e faz o relatório."""
    from geracao_netcdf import aviso, relatorio_semanal as RS
    hoje = pd.Timestamp(datetime.now(timezone.utc)).tz_localize(None)
    try:
        rotulo, dias = RS.semana(None if a.semana == "ultima" else a.semana, hoje)
    except ValueError as e:
        print(f"Semana inválida: {e}", file=sys.stderr)
        return 2
    achados = processar(a.aparelhos, dias, a.dados, a.saida, baixar=not a.sem_baixar,
                        figuras=not a.sem_figuras, refazer=a.refazer, semana=True, proposta=a.proposta)
    pdf, resumo = RS.gerar(a.saida, rotulo, dias, a.aparelhos, achados)
    print(f"\n{resumo.texto}\n\nRelatório: {pdf}")
    if cfg is not None:
        periodo = f"{dias[0]:%d/%m} a {dias[-1]:%d/%m/%Y}"
        corpo = "\n".join([f"Semana {rotulo}, de {periodo} (UTC).", "", resumo.texto, "",
                           *(["Alertas:", *[f"- {x}" for x in resumo.alertas], ""] if resumo.alertas else []),
                           "O relatório completo está no PDF.", "", "-- ",
                           "Mensagem automática do geracao_netcdf (atto-campina)."])
        try:
            aviso.enviar(aviso.montar(f"semana {rotulo} ({periodo})", corpo, cfg, [pdf]), cfg)
            print(f"E-mail mandado para {', '.join(cfg['para'])}.")
        except Exception as e:
            print(f"E-mail: não deu para mandar ({e}). O PDF está pronto.", file=sys.stderr)
            return 1
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="atto-campina", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    quando = ap.add_mutually_exclusive_group(required=True)
    quando.add_argument("--ontem", action="store_true",
                        help="a rotina diária: o dia de ontem (UTC) e os que ainda estão incompletos, "
                             "conferindo também se o dado continua chegando")
    quando.add_argument("--de", help="primeiro dia (AAAA-MM-DD, UTC)")
    quando.add_argument("--semana", nargs="?", const="ultima", metavar="AAAA-Wnn",
                        help="relatório da semana em PDF (padrão: a última completa)")
    quando.add_argument("--aplicar-decisoes", action="store_true",
                        help="marca nos NetCDFs já gerados o que as pessoas aceitaram das recomendações do segundo agente (a "
                             "rotina diária faz isso sozinha)")
    quando.add_argument("--rastrear", metavar="NETCDF", help="do NetCDF ao bruto e à URL, conferindo cada passo")
    quando.add_argument("--verificar", action="store_true",
                        help="confere a máquina: programas, disco, relógio, FTP, e-mail, agendamento")
    quando.add_argument("--testar-email", action="store_true", help="manda um e-mail de teste e sai")
    ap.add_argument("--ate", help="último dia (padrão: o mesmo de --de)")
    ap.add_argument("--aparelhos", nargs="+", choices=conhecidos(), default=list(APARELHOS),
                    help=f"padrão: {' '.join(APARELHOS)}")
    ap.add_argument("--dados", default="dados_atto", help="espelho dos brutos (padrão: dados_atto)")
    ap.add_argument("--saida", default="netcdf_atto", help="NetCDFs, figuras e conferência (padrão: netcdf_atto)")
    ap.add_argument("--recuperar", type=int, default=RECUPERAR, metavar="DIAS",
                    help=f"com --ontem, quantos dias olhar para trás (padrão: {RECUPERAR}; 1 = só ontem)")
    ap.add_argument("--refazer", action="store_true", help="processa de novo mesmo o que não mudou")
    ap.add_argument("--proposta", action="store_true", default=os.environ.get("ATTO_PROPOSTA") == "sim",
                    help="NetCDF do RD-80 com o esquema que espera a aprovação do grupo: padrão ARM 1.3 e as marcas do botão "
                         "de teste, do ruído e do padrão eletrônico (também: ATTO_PROPOSTA=sim)")
    ap.add_argument("--sem-baixar", action="store_true", help="usa só o que já está em --dados")
    ap.add_argument("--sem-figuras", action="store_true")
    ap.add_argument("--avisar", action="store_true", help="manda por e-mail os alertas (ou o relatório da semana)")
    ap.add_argument("--config-email", help="JSON do e-mail (padrão: ~/.config/atto-campina/email.json)")
    a = ap.parse_args(argv)
    if a.verificar:
        from geracao_netcdf import verificar as VE
        itens = VE.verificar(a.dados, a.saida, a.config_email)
        print(VE.texto(itens))
        return 1 if any(i.nivel == VE.ERRO for i in itens) else 0
    if a.rastrear:
        from geracao_netcdf import rastrear as R
        if not Path(a.rastrear).exists():
            print(f"não achei {a.rastrear}", file=sys.stderr)
            return 2
        r = R.rastrear(a.rastrear, a.dados)
        print(R.texto(r))
        return 0 if r.ok else 1
    cfg, sem_email = None, ""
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
            if a.testar_email:
                return 2
            sem_email = str(e)               # processar é mais importante que avisar: segue
    try:
        if a.aplicar_decisoes:
            print(texto_das_decisoes(aplicar_decisoes(a.aparelhos, a.dados, a.saida, not a.sem_baixar, a.proposta)))
            return 0
        if a.semana:
            return _semana(a, cfg)
        if a.ontem:
            hoje = pd.Timestamp(datetime.now(timezone.utc)).tz_localize(None).normalize()
            dias = [hoje - UM_DIA]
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
                            figuras=not a.sem_figuras, aviso_cfg=cfg, refazer=a.refazer,
                            recuperar=a.recuperar, proposta=a.proposta)
    except EmUso as e:
        print(f"Não rodei: {e}.", file=sys.stderr)
        return 2
    print()
    print((Path(a.saida) / "CONFERENCIA.md").read_text(encoding="utf-8"))
    if sem_email:
        print(f"E-mail não mandado: {sem_email}", file=sys.stderr)
    return 1 if sem_email or any(x.nivel == AC.ALERTA for x in achados) else 0


if __name__ == "__main__":
    raise SystemExit(main())
