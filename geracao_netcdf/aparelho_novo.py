"""Aparelho novo pelo agente: dos arquivos brutos e de uma descrição a um aparelho
registrado (ficha de leitura, ficha da física, esquema e constantes) e aos
NetCDFs conferidos, sem ninguém escrever código.

    python -m geracao_netcdf.aparelho_novo --nome met_x --entrada DADOS_*.dat \\
        --descricao "estação Campbell CR800; relógio em UTC" --saida novo_met \\
        [--llm openai:qwen2.5:7b@http://localhost:11434/v1] [--registrados netcdf_atto]

1. Leitura: o TOA5 da Campbell é reconhecido pelo cabeçalho. Nos outros, `reconhecer`
   acha a tabela dentro do arquivo, os nomes, as unidades e a leitura da data em que o
   relógio anda. O que não é uma tabela no tempo (binário, perfil, espectro, uma linha
   por sensor, um balão) é recusado aqui, com o motivo.
2. Física: cada coluna vira uma variável no padrão ARM pelo nome e pela unidade
   (temperatura, umidade, pressão, vento, chuva, radiação, bateria...), com as
   conversões fixas de `fisica_ficha`. As outras que têm unidade entram com o nome e a
   unidade do arquivo. Os números dizem o resto: se a chuva é acumulada, se cada linha é
   uma basculada, que código é falta de medição, em que fuso está o relógio (pelo sol) e
   se o horário marca o começo ou o fim (por uma coluna que acumula outra).
3. Com modelo (--llm), ele só lê a descrição: o fuso e o início/fim do intervalo, onde as
   regras não leem, e a lista de nomes de um arquivo que não os traz. O programa confere
   cada resposta na descrição. Modelo que não responde não para o processo.
4. Conferência: lê, calcula, confere as faixas válidas (unidade trocada aparece
   aqui), o sol, a pressão contra a altitude, o validador ARM e, com uma referência de
   chuva do mesmo sítio, o relógio.
   Com --registrados (a pasta da rotina diária), as medidas são comparadas com as dos
   aparelhos que já existem: um "aparelho novo" com os mesmos valores, minuto a minuto,
   é o mesmo sensor num outro arquivo, e o relatório diz qual.
5. Aprovado: o aparelho fica em <saida>/aparelho/<nome>/ (copie para
   geracao_netcdf/aparelhos/ e ele vira um aparelho registrado), com os NetCDFs e o
   RELATORIO.md. O que nem o arquivo nem a descrição dizem abre o relatório e fica
   escrito no NetCDF, no atributo `assumptions`.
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
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from geracao_netcdf import autoconferencia as AC, ficha as F, fisica_ficha as FF, reconhecer as R
from geracao_netcdf.utils import abrir_nc

SITIO_ATTO = {"lat": -2.1815896, "lon": -59.0218639, "alt": 59.0}
# colunas que não são medida: o contador de linhas e outras escritas do horário
IGNORAR = ("record", "registro", "rn", "timestamp", "time", "date", "data", "hora", "ts", "id", "sample", "index", "no", "n", "reading number", "unnamed 0", "date time", "local time",
           "sample number", "record number", "line", "linha", "epoch", "epoch time", "unix", "uptime", "elapsed time", "decimal time", "julian day", "doy", "year", "month", "day", "hour", "minute", "second",
           "annotation", "statusbyte", "status", "selections", "notes", "comments", "flag", "quality")
RESERVADOS = {"time", "base_time", "time_offset", "time_bounds", "bound", "lat", "lon", "alt", "number_samples"}
FUSO_SUPOSTO = "fuso: o arquivo não diz; suposto UTC (confira na descrição)"
NOMES_SUPOSTOS = "nomes das colunas: "
MARCA_1_A_24 = "as horas vão de 1 a 24, e não de 0 a 23: suposto que cada uma é o FIM da hora (confira na descrição)"
_MARCA_SUPOSTA = "início ou fim do intervalo: o arquivo não diz|há colunas de média|as horas vão de 1 a 24"
HORA_LOCAL = "o arquivo diz que a hora é local, mas não de que lugar"
_DIZ_LOCAL = re.compile(r"(?i)local[ _]*(?:standard[ _]*)?time|(?:time|date|hora)[ _]*\(?(?:local|LT)\b|hor[aá](?:rio)?[ _]*local|\bLST\b")


@dataclass
class Amostra:
    """As primeiras linhas de um arquivo, lidas como a ficha manda."""
    horas: pd.DatetimeIndex                          # como estão no arquivo, sem fuso nem marca
    texto: pd.DataFrame
    numeros: pd.DataFrame
    passo: float | None                              # segundos entre uma linha e a seguinte
    por_hora: int = 1                                # linhas com o mesmo horário escrito

    @property
    def irregular(self) -> bool:
        from geracao_netcdf import tempo as T
        return self.por_hora == 1 and T.passo_de(pd.DatetimeIndex(np.unique(self.horas)), maximo=86400) is None


def cabecalho(arquivo: Path) -> dict:
    """TOA5 da Campbell: 1ª linha ambiente (logger, série, programa), 2ª nomes,
    3ª unidades, 4ª processamento. Outros formatos: {"tipo": "tabela"}."""
    linhas = F._texto(Path(arquivo), "utf-8").splitlines()[:4]
    if len(linhas) < 4 or not linhas[0].strip().strip('"').startswith("TOA5"):
        return {"tipo": "tabela"}
    lidas = [next(csv.reader(io.StringIO(l))) for l in linhas]
    if len(lidas[0]) < 6 or len(lidas[1]) < 2 or len({len(x) for x in lidas[1:]}) > 1:
        return {"tipo": "tabela"}                     # um TOA5 regravado pelo Excel, com tabulações ou ponto e vírgula
    amb = lidas[0] + [""] * 8
    return {"tipo": "toa5", "nomes": lidas[1], "unidades": lidas[2], "processamento": lidas[3], "tem_nomes": True, "cabecalho": linhas[:1],
            "logger": amb[2], "serie": amb[3], "programa": amb[5].replace("CPU:", "")}


def propor_leitura(arquivos: list[Path], nome: str, descricao: str = "", nomes: str = "") -> tuple[dict, dict, list[str]]:
    """A ficha de leitura, o que o cabeçalho diz e o que ficou suposto. Levanta `reconhecer.NaoServe` se o arquivo não é uma
    tabela no tempo. `nomes`: os das colunas, para o arquivo que não traz nenhum."""
    from geracao_netcdf import deteccao
    for a in map(Path, arquivos):
        if tipo := R.binario(a):
            raise R.NaoServe(f"{a.name} é um arquivo {tipo}, e não uma tabela em texto. " + (
                "Exporte a planilha para CSV e tente de novo" if "Excel" in tipo else R.CODIGO_PROPRIO))
    amostra = deteccao.arquivo_de_amostra(arquivos)      # o primeiro pode estar vazio
    cab = cabecalho(amostra)
    if cab["tipo"] == "toa5":
        leitura = {"aparelho": nome, "leitura": {
            "codificacao": "utf-8", "comentario": None, "separador": ",", "decimal": ".",
            "linha_dos_nomes": 1, "linhas_depois_dos_nomes": 2, "serie": "toa5",
            "tempo": {"colunas": ["TIMESTAMP"], "formato": "%Y-%m-%d %H:%M:%S", "fuso": "UTC", "marca": "fim"},
            "colunas": {}}}
        notas = [f"TOA5 da Campbell (logger {cab['logger']}, série {cab['serie']}, programa {cab['programa']}): "
                 "nomes na 2ª linha, unidades na 3ª; TIMESTAMP marca o FIM do intervalo (padrão Campbell)", FUSO_SUPOSTO]
        t = F.tabela_bruta(leitura["leitura"], amostra)[0].get("TIMESTAMP")
        if t is not None and t.str.contains(r"\d\.\d", regex=True).any():     # tabela mais rápida que 1 s: "12:00:00.1", e nas horas cheias sem a casa
            leitura["leitura"]["tempo"]["formato"] = "ISO8601"
        return leitura, cab, notas
    return _ler_a_tabela([Path(a) for a in arquivos], amostra, nome, descricao, nomes)


def _limpas(arquivo: Path, limpar: list[str], nomes: list[str] | None = None, separador: str = "", comentario: str | None = None) -> list[str]:
    linhas = F._linhas_uteis(F._texto(arquivo, "utf-8"), comentario)
    return F._limpar(linhas, {"limpar": limpar, "nomes": nomes, "separador": separador})[0]


def _de_1_a_24(tab: R.Tabela, achado) -> bool:
    if not re.search(r"%H(?![%:.h])", achado.formato):
        return False
    horas = [pd.to_numeric(tab.dados[c], errors="coerce") for c in achado.colunas]
    return any(len(x) >= 24 and x.min() == 1 and x.max() == 24 and x.nunique() == 24 for x in horas)


_DIZ_UTC = re.compile(r"(?<![A-Za-z])(?:UTC|GMT|Zulu)|(?:UTC|GMT)(?![A-Za-z])|(?i:\b(?:utc|gmt)\b|_(?:utc|gmt)\b|\b(?:utc|gmt)_)")


def _o_que_diz_utc(achados: list, nomes: list[str]) -> list:
    """Com a hora local e a UTC em colunas diferentes, vale a que diz que é UTC."""
    if any(_DIZ_UTC.search(nomes[c]) for c in achados[0].colunas):
        return achados
    a = next((a for a in achados[1:] if any(_DIZ_UTC.search(nomes[c]) for c in a.colunas) and a.passo == achados[0].passo
              and a.saltos <= achados[0].saltos + max(2, 0.02 * len(a.tempos)) and not set(a.colunas) & set(achados[0].colunas)), None)
    if a is None:
        return achados
    a.obs = f"há outra coluna de horário, {' e '.join(nomes[c] for c in achados[0].colunas)}, e esta é a que diz que está em UTC"
    return [a, *[x for x in achados if x is not a]]


def _ler_a_tabela(arquivos: list[Path], amostra: Path, nome: str, descricao: str, nomes: str) -> tuple[dict, dict, list[str]]:
    from geracao_netcdf import deteccao, descricao as DE, tempo as T
    linhas = _limpas(amostra, [])
    if not linhas:
        raise R.NaoServe("todos os arquivos de entrada estão vazios")
    limpar, notas = deteccao.detectar_limpeza(linhas)
    originais = linhas
    if R.unidades_nas_celulas(linhas):
        limpar.append("unidade_na_celula")
        notas.append("cada número vem com a unidade na mesma célula (como '23.4 °C'): fica só o número, e a unidade é a da coluna")
    linhas = _limpas(amostra, limpar)
    arrumar = {"limpar": limpar, "nomes": None, "separador": ""}
    try:
        tab = R.achar_tabela(linhas)
    except R.NaoServe:
        nome_sep, sep = deteccao.detectar_separador(linhas)
        largura, contador = deteccao._larguras(linhas, sep)
        if not contador:
            raise
        limpar.append("campos_a_mais_na_frente")
        notas.append(f"umas linhas têm {largura} campos e outras têm um contador antes deles: valem os {largura} últimos")
        arrumar.update(nomes=[f"c{j}" for j in range(largura)], separador=nome_sep)
        linhas = _limpas(amostra, **arrumar)
        tab = R.achar_tabela(linhas)
    comentario = next((c for c in deteccao.COMENTARIOS if any(x.lstrip().startswith(c) for x in linhas[tab.primeira:])
                       and not (tab.linha_dos_nomes is not None and linhas[tab.linha_dos_nomes].lstrip().startswith(c))), None)
    if comentario:                                    # comentários no meio dos dados, e não só no cabeçalho
        arrumar["comentario"] = comentario
        linhas = _limpas(amostra, **arrumar)
        tab = R.achar_tabela(linhas)
    if k := R.decimais_partidos(tab, linhas):
        limpar.append(f"virgula_decimal_{k}")
        notas.append(f"a vírgula separa as colunas e também as casas decimais, sem aspas: {'o último número' if k == 1 else f'os {k} últimos números'} de cada linha estava{'' if k == 1 else 'm'} em dois campos")
        linhas = _limpas(amostra, **arrumar)
        tab = R.achar_tabela(linhas)
    if (not tab.tem_nomes or tab.aviso) and (ditos := R.nomes_da_lista(nomes, tab.largura) or R.nomes_da_lista(descricao, tab.largura, na_prosa=True)):
        tab.nomes, tab.tem_nomes, tab.linha_dos_nomes = ditos, True, None
        notas.append("nomes das colunas: os que você deu, porque o arquivo não traz" + (" um para cada coluna" if tab.aviso else ""))
        tab.aviso = ""
    elif not tab.tem_nomes:
        notas.append("o arquivo não traz os nomes das colunas: ficaram c0, c1, c2..." + (f" A lista dada não serve: tem de ter {tab.largura} nomes" if nomes else ""))
    elif nomes:
        notas.append("o arquivo já traz os nomes das colunas: a lista dada não foi usada")
    if tab.aviso:
        notas.append(NOMES_SUPOSTOS + tab.aviso)

    if "unidade_na_celula" in limpar:
        nas_celulas = R.quais_unidades(originais, F.SEPARADORES[tab.separador], tab.largura)
        tab.unidades = [u or v for u, v in zip(tab.unidades, nas_celulas)]

    # a data e a hora: a leitura que faz o relógio andar em todos os arquivos, ou em que ele não volta
    do_sol = R.colunas_do_sol(tab.nomes)
    tabelas, posicoes = [T.Tabela(amostra.name, tab.dados.head(3000).drop(columns=do_sol), tab.cabecalho)], {tab.linha_dos_nomes}
    for a in [x for x in arquivos if x != amostra][:10]:
        try:
            outra = R.achar_tabela(_limpas(a, **arrumar), 3000 + tab.primeira)
        except R.NaoServe:                            # vazio, ou só com o cabeçalho: o leitor avisa
            continue
        if outra.largura == tab.largura:
            tabelas.append(T.Tabela(a.name, outra.dados.drop(columns=do_sol), outra.cabecalho))
            posicoes.add(outra.linha_dos_nomes)
    dito = DE.ler(descricao, nome)
    achados = T.descobrir(tabelas, tab.nomes, ordem=dito.get("ordem"), passo_maximo=86400) or T.descobrir_sem_passo(tabelas, tab.nomes, dito.get("ordem"))
    achados = [a for a in achados if T.algarismos_batem(a, tabelas[0])]
    if not achados:
        raise R.NaoServe(R.sem_horario(tab, linhas))
    if achados[0].base and tab.linha_dos_nomes is not None and (n := sum(x.strip() == linhas[tab.linha_dos_nomes].strip() for x in linhas)) > 1:
        raise R.NaoServe(f"o arquivo tem {n} tabelas, uma depois da outra, cada uma com o seu título, e as linhas delas só trazem a hora (como {tab.dados[achados[0].colunas[0]].iloc[0].strip()!r}): a data está só nos títulos. "
                         f"Não é a tabela de um registrador. Junte a data a cada linha e tente de novo. {R.CODIGO_PROPRIO}")
    achados = _o_que_diz_utc(achados, tab.nomes)
    if notas and notas[-1].startswith("nomes das colunas: os que você deu") and (fora := R.tempo_fora_do_lugar(tab.nomes, achados[0].colunas)):
        raise R.NaoServe(f"os nomes das colunas não casam com o arquivo: {fora}. Confira a lista")
    if esquecida := R.hora_esquecida(tab, achados[0].colunas, achados[0].formato):
        raise R.NaoServe(f"a coluna {esquecida[0]!r} traz a hora (como {esquecida[1]!r}), e não sei juntá-la com a data de {' e '.join(repr(tab.nomes[c]) for c in achados[0].colunas)}. Escreva a data e a hora num formato comum e tente de novo")
    if not re.search(r"%M|^\D", achados[0].formato) and (k := pd.Series(achados[0].tempos).value_counts().median()) > 100:
        raise R.NaoServe(f"{k:.0f} linhas têm o mesmo horário ({achados[0].tempos[0]:%d/%m/%Y %H:%M:%S}): a coluna {' e '.join(repr(tab.nomes[c]) for c in achados[0].colunas)} não traz a hora de cada uma")
    tempo = achados[0].ficha(tab.nomes)
    notas.append(f"horário em {' e '.join(tempo['colunas'])}, no formato {tempo['formato']!r}: "
                 + ("é a leitura em que o relógio anda sem saltos" if achados[0].passo and not achados[0].saltos else "é a leitura em que o relógio não anda para trás")
                 + (f" ({achados[0].obs})" if achados[0].obs else ""))
    cabecalho_ = [x for i, x in enumerate(tab.cabecalho) if i != tab.linha_dos_nomes]
    rodape = next((k for k, x in enumerate(reversed(linhas[-80:])) if len(F.nomes_da_linha(x, F.SEPARADORES[tab.separador])) == tab.largura), 0)
    cabecalho_ += linhas[len(linhas) - rodape:] if tab.largura > 1 else []       # a legenda também pode vir depois da tabela
    fuso, marca, pistas = deteccao.pistas_de_tempo(cabecalho_, tempo["colunas"], tempo["formato"], achados[0].ja_utc)
    notas += pistas
    cols = R.interpretar(tab.nomes, tab.unidades, set(achados[0].colunas), tab.processamento)
    if marca is None and tab.cabecalho and tab.cabecalho[0].lstrip('"').startswith("TOA5"):
        marca = "fim"
        notas.append("TOA5 da Campbell, regravado por outro programa: o horário marca o FIM do intervalo")
    if fuso is None and (do_cabecalho := R.fuso_no_cabecalho(cabecalho_, pd.Series(achados[0].tempos))):
        fuso = do_cabecalho[0]
        notas.append(f"fuso: {fuso}, porque o cabeçalho escreve o horário de uma das pontas do arquivo com a sigla {do_cabecalho[1]}")
    if fuso is None and (desvio := R.desvio_no_cabecalho(cabecalho_)):
        fuso = desvio[0]
        notas.append(f"fuso: {fuso}, porque o cabeçalho diz {desvio[1]!r}")
    if fuso is None and (ao_lado := R.fuso_ao_lado(cabecalho_, tempo["colunas"])):
        fuso = ao_lado[0]
        notas.append(f"fuso: {fuso}, porque o arquivo escreve {ao_lado[1]} ao lado do nome do horário")
    if fuso is None and (no_nome := R.fuso_no_nome(amostra.name)):
        fuso = no_nome[0]
        notas.append(f"fuso: {fuso}, porque o nome do arquivo traz uma hora com a sigla {no_nome[1]}")
    if fuso is None and (coluna := R.fuso_numa_coluna(tab.dados.drop(columns=achados[0].colunas).set_axis([n for j, n in enumerate(tab.nomes) if j not in achados[0].colunas], axis=1))):
        fuso = coluna[0] or None
        if fuso:
            notas.append(f"fuso: {fuso}, porque a coluna {coluna[1]!r} traz {coluna[2]} em cada linha")
        elif "fuso" not in dito:
            raise R.NaoServe(f"a coluna {coluna[1]!r} traz a sigla {coluna[2]!r}, e não sei com certeza de que fuso ela é. Diga na descrição (por exemplo, \"relógio em UTC-6\")")
    if fuso is None and (sigla := re.search(r"%\w ?([A-Z]{3,4})$", tempo["formato"])):      # cada horário traz a sigla do fuso
        fuso = R.FUSOS.get(sigla[1])
        if fuso is None and "fuso" not in dito:
            raise R.NaoServe(f"os horários trazem a sigla {sigla[1]!r}, e não sei com certeza de que fuso ela é. Diga na descrição (por exemplo, \"relógio em UTC+5\")")
        if fuso:
            notas.append(f"fuso: os horários trazem a sigla {sigla[1]}, {fuso}")
    if fuso is None:
        notas.append(FUSO_SUPOSTO)
        if any(_DIZ_LOCAL.search(x) for x in [*cabecalho_, *tempo["colunas"]]):
            notas.append(HORA_LOCAL)
    if marca is None and _de_1_a_24(tab, achados[0]):
        marca = "fim"
        notas.append(MARCA_1_A_24)
    if marca is None and any(c.estatistica in ("media", "minimo", "maximo", "desvio", "total") for c in cols):
        marca = "fim"
        notas.append("há colunas de média, mínimo, máximo ou total, que o registrador só escreve quando o intervalo acaba: suposto que o horário marca o FIM (confira na descrição)")
    elif marca is None:
        notas.append("início ou fim do intervalo: o arquivo não diz; suposto início (confira na descrição)")

    celulas = tab.dados.drop(columns=achados[0].colunas).head(300).to_numpy().ravel()
    virgula, ponto = (sum(bool(re.fullmatch(rf"[-+]?\d*{x}\d+", str(c).strip())) for c in celulas) for x in (",", r"\."))
    L = {"codificacao": "utf-8", "comentario": comentario, "separador": tab.separador, "decimal": "," if virgula > ponto else ".",
         "linha_dos_nomes": tab.linha_dos_nomes, "linhas_depois_dos_nomes": tab.primeira - (0 if tab.linha_dos_nomes is None else tab.linha_dos_nomes + 1),
         "tempo": {**tempo, "fuso": fuso or "UTC", "marca": marca or "inicio"}, "colunas": {}}
    if tab.linha_dos_nomes is None:
        L["nomes"] = tab.nomes
    elif len(posicoes) > 1:                           # o cabeçalho muda de tamanho de um arquivo para o outro
        L["linha_dos_nomes"] = " ".join(linhas[tab.linha_dos_nomes].split())[:80]
        notas.append("o cabeçalho muda de tamanho de um arquivo para o outro: a linha dos nomes é achada pelo texto dela")
    if limpar:
        L["limpar"] = limpar
    if ausentes := deteccao.detectar_ausentes(tab.dados.to_numpy().tolist()):
        L["ausentes"] = ausentes
        notas.append(f"{', '.join(ausentes)}: suposto o código de falta de medição do logger")
    return {"aparelho": nome, "leitura": L}, {"tipo": "tabela", "nomes": tab.nomes, "unidades": tab.unidades, "processamento": tab.processamento, "tem_nomes": tab.tem_nomes,
                                              "cabecalho": cabecalho_}, notas


def _tabela_de_texto(L: dict, arquivo: Path) -> tuple[pd.DataFrame, list[str]]:
    linhas, _ = F._limpar(F._linhas_uteis(F._texto(arquivo, L["codificacao"]), L.get("comentario")), L)
    L = F.com_a_linha(L, linhas, arquivo)
    return F.tabela_bruta({**L, "comentario": None}, arquivo, linhas[:F._primeira_de_dados(L) + 20000])


def amostrar(leitura: dict, arquivo: Path) -> Amostra:
    """O começo de um arquivo, lido como a ficha manda, para os números dizerem o que é cada coluna."""
    L = F.normalizar({"leitura": {**leitura["leitura"], "colunas": {}}})["leitura"]
    df, nomes = _tabela_de_texto(L, arquivo)
    h, fica = F._tempos(df, nomes, L["tempo"], arquivo, F._linhas_uteis(F._texto(arquivo, L["codificacao"]), None)[:200] if L["tempo"].get("base") else [])
    df = df[fica].reset_index(drop=True)
    texto = df[[c for c in nomes if c not in L["tempo"]["colunas"]]]
    numeros = pd.DataFrame({c: F._numero(texto[c], L["decimal"], L.get("ausentes")).to_numpy() for c in texto}, index=pd.DatetimeIndex(h.inicio))
    vale = np.asarray(numeros.index.notna())
    ordem = np.argsort(numeros.index[vale].to_numpy(), kind="stable")
    numeros, texto = numeros[vale].iloc[ordem], texto[vale].iloc[ordem]
    por_hora = R._iguais_por_hora(numeros.index) or 1 if len(numeros) else 1
    passos = pd.Series(numeros.index.unique()).diff().dt.total_seconds().dropna()
    return Amostra(numeros.index, texto.reset_index(drop=True), numeros, float(passos.median()) / por_hora if len(passos) else None, por_hora)


def olhar_as_colunas(leitura: dict, arquivos: list[Path], amostra: Amostra | None = None) -> tuple[int | None, list[str]]:
    """(passo mais comum em s, relações entre as colunas), lendo o arquivo como a ficha manda. O que a física
    amarra, como uma soma ou um acumulado, diz o que é uma coluna sem nome."""
    from geracao_netcdf import deteccao, identidades as ID
    a = amostra or amostrar(leitura, deteccao.arquivo_de_amostra(arquivos))
    return a.passo, [r["texto"] for r in ID.relacoes(a.numeros)]


# --------------------------------------------------------------------------
# a física de cada coluna
# --------------------------------------------------------------------------

_EXEMPLO_DE_UNIDADE = {"temp_mean": "temperatura em °F", "dew_point_mean": "ponto de orvalho em °F", "atmos_pressure": "pressão em hPa", "wspd_mean": "vento em km/h", "wspd_max": "rajada em km/h",
                       "tbrg_precip_total": "chuva em mm", "precip_rate": "intensidade da chuva em mm/h", "down_short_hemisp": "radiação em MJ/m²"}
_DITO_ASSIM = {"temp_mean": "a temperatura do ar", "dew_point_mean": "o ponto de orvalho", "rh_mean": "a umidade relativa do ar", "atmos_pressure": "a pressão do ar", "wspd_mean": "a velocidade do vento", "wspd_max": "a rajada do vento",
               "wdir_mean": "a direção do vento", "tbrg_precip_total": "a chuva", "precip_rate": "a intensidade da chuva", "down_short_hemisp": "a radiação solar global", "down_short_diffuse_hemisp": "a radiação difusa", "short_direct_normal": "a radiação direta", "co2": "o CO2", "ch4": "o CH4", "h2o": "o vapor de água",
               "equivalent_black_carbon": "o carbono negro", "electric_field": "o campo elétrico", "logger_volt": "a tensão da bateria"}


def propor_fisica(nome: str, cab: dict, titulo: str = "", amostras: list[Amostra] = (), descricao: str = "", alt: float | None = None) -> tuple[dict, list[str]]:
    """A ficha da física: as medidas que se reconhecem, no nome e na unidade da ARM, e as outras colunas que têm unidade, com o nome e a
    unidade do arquivo. `amostras`: o começo de alguns arquivos, para o que só os números dizem. `alt`: a altitude do aparelho, se a disseram."""
    nomes, notas = cab.get("nomes", []), []
    unidades = [*cab.get("unidades", []), *[""] * len(nomes)][:len(nomes)]
    do_tempo = {j for j, n in enumerate(nomes) if n == "TIMESTAMP" or amostras and n not in amostras[0].texto}
    cols = R.interpretar(nomes, unidades, do_tempo, cab.get("processamento", []))
    gases = any(re.fullmatch(r"no2|nox|o3|so2|co", R._simples(c.limpo)) for c in cols)              # "NO" ao lado de NO2 é o óxido nítrico, e não o número da linha
    cols = [c for c in cols if R._simples(c.limpo) not in IGNORAR or gases and c.limpo.strip() in ("NO", "no")]
    ditas = R.unidades_da_descricao(descricao)
    for outra, medida in (("wspd_max", "wspd_mean"), ("dew_point_mean", "temp_mean")):          # "vento em km/h" vale para a rajada também
        if medida in ditas:
            ditas.setdefault(outra, ditas[medida])
    for outra in ("down_short_diffuse_hemisp", "short_direct_normal"):
        if "down_short_hemisp" in ditas:
            ditas.setdefault(outra, ditas["down_short_hemisp"])
    if ditas.get("tbrg_precip_total") in ("mm", "in"):
        ditas.setdefault("precip_rate", ditas["tbrg_precip_total"] + "/hr")
    notas += R.da_legenda(cab.get("cabecalho", []), cols)
    if amostras and (com_unidade := R.unidade_numa_coluna(cols, amostras[0].texto, amostras[0].numeros)):
        notas.append("a unidade está numa coluna, igual em todas as linhas: " + ", ".join(f"{c.nome!r} em {c.unidade}" for c in com_unidade))
    notas += R.do_parametro(cols, amostras[0].texto) if amostras else []
    notas += R.colunas_da_descricao(descricao, cols)
    notas += R.siglas_da_descricao(ditas, cols, lambda c: _numeros_da(c, amostras))
    if enterradas := R.do_solo(cols):
        notas.append(f"numa tabela com medidas do solo, {[c.nome for c in enterradas]} é a temperatura do sensor enterrado, e não a do ar")
    if molhadas := R.da_agua(cols):
        notas.append(f"numa tabela de medidas da água, {[c.nome for c in molhadas]} é a da água, e não a do ar")
    if soltas := R.sem_vento(cols):
        notas.append(f"nada no arquivo fala de vento, e {[c.nome for c in soltas]} pode ser a velocidade de outra coisa: sai com o nome do arquivo")
    if outras := R.so_a_que_diz_ar(cols):
        notas.append(f"há uma coluna que diz ser do ar, e {[c.nome for c in outras]} não é a dele")
    for c in cols:                                    # "Wind" com N, NNE, NE... é a direção
        if re.search(r"\b(?:wind|vento|viento|vent)\b", R._simples(c.limpo)) and _e_rumo(c, amostras):
            c.arm = c.familia = "wdir_mean"
    # uma coluna sem número nenhum ("Temp Units", com um "C" em cada linha) não é a medida que o nome sugere
    todas = cols
    cols = [c for c in cols if not R.e_marca(c, _numeros_da(c, amostras))]
    vazias = [c for c in cols if (x := _numeros_da(c, amostras)) is not None and not len(x.dropna()) and not _e_rumo(c, amostras)]
    cols = [c for c in cols if not any(c is v for v in vazias)]
    vazias = [c.nome for c in vazias]
    if varias := R.sem_escolha(cols):
        notas.append(f"{[c.nome for c in varias]} são a mesma medida, e nenhuma diz ser a do ar de fora: cada uma sai com o seu nome. Diga na descrição qual é a do ar")
    if len(ventos := [c for c in cols if c.arm == "wdir_mean"]) > 1 and not all(em_letras := [_e_rumo(c, amostras) for c in ventos]):
        for c, letras in zip(ventos, em_letras):      # "NNW" ao lado de 337: valem os graus
            c.arm = "" if letras else c.arm
        cols = [c for c in cols if not any(c is v and letras for v, letras in zip(ventos, em_letras))]
    # num arquivo que usa 9999 ou 99.0 como falta, um 9999 sozinho numa coluna também é
    vezes = 1 if any((x := _numeros_da(c, amostras)) is not None and (R.codigos_de_falta(x) or R.so_falta(x, unidade=c.unidade) is not None) for c in cols) else 2
    evento = _coluna_de_eventos(cols, amostras)
    if evento:
        cols = [c for c in cols if c is evento]
    escolhidas, repetidas, resto = R.escolher(cols)
    variaveis: dict[str, dict] = {}
    sem_unidade, supostas, com_nome_estranho = [], [], []
    if evento:
        notas += _por_evento(variaveis, evento, cab, descricao)
        escolhidas, resto = {}, []
    pelo_orvalho = _unidade_pelo_orvalho(escolhidas, amostras)
    tentadas = []
    for arm, primeira in escolhidas.items():
        # se a melhor coluna da medida está vazia, ou não se sabe a unidade dela, vale a seguinte
        candidatas = [primeira, *sorted((c for c in resto if c.arm == arm and c.estatistica not in ("minimo", "maximo", "desvio")), key=R._ordem)]
        motivos = []
        for c in candidatas:
            para, ln, sn, vmin, vmax = R.DAS_MEDIDAS[arm][1:6]
            x = _numeros_da(c, amostras)
            rumo = arm == "wdir_mean" and _e_rumo(c, amostras)
            if x is not None and not rumo and (not len(x.dropna()) or R.so_falta(x, vmin, vmax) is not None):
                vazias.append(c.nome)
                continue
            de, como = c.unidade, ""
            if not de and arm in ditas:
                de, como = ditas[arm], "da descrição"
            elif not de:
                de, como = R.unidade_pelo_valor(arm, x, alt) if x is not None else (para, "suposta")
            if pelo_orvalho and arm in ("temp_mean", "dew_point_mean") and not c.unidade and de in ("degC", "degF", None) and como != "da descrição":
                if de != pelo_orvalho:
                    notas.append(f"{c.nome!r} está em {pelo_orvalho}{f', e não em {de}' if de else ''}: só assim a temperatura, a umidade e o ponto de orvalho fecham a conta")
                de, como = pelo_orvalho, "pela conta do ponto de orvalho"
            if de is None:
                motivos.append((c, como))
                continue
            v = {"coluna": c.nome, "de": de, "para": para, "long_name": ln, "valid_min": vmin, "valid_max": vmax}
            if sn:
                v["standard_name"] = sn
            if rumo:
                v["operacao"] = "rumo"
            elif de in FF.ENERGIA:
                v["operacao"] = "taxa"
            if como == "suposta" and para not in ("%", "degree"):       # a umidade e a direção não têm outra unidade de uso
                supostas.append(f"{arm} em {de}")
                v["comment"] = f"The raw file does not give the unit of this column: {de} assumed."
            elif como and como != "suposta":
                notas.append(f"{c.nome!r}: unidade {de}, {como}")
            if x is not None and (codigos := R.codigos_de_falta(x, vezes)):
                v["ausentes"] = codigos
            variaveis[arm] = v
            tentadas.append(c)
            break
        else:
            tentadas += [c for c, _ in motivos]
            for c, porque in motivos[:1]:
                notas.append(f"PERGUNTA: em que unidade está {c.nome!r}? Parece {_DITO_ASSIM.get(arm, arm)}, mas o arquivo não diz, e {porque}. Ficou de fora. Escreva, por exemplo, \"{_EXEMPLO_DE_UNIDADE.get(arm, 'temperatura em °C')}\"")
    resto = [c for c in resto if not any(c is t for t in tentadas)] + [c for c in escolhidas.values() if not any(c is t for t in tentadas) and c.nome not in vazias]
    # °F ou polegadas de mercúrio numa coluna: as outras também devem estar em unidades americanas, e supor outra seria contradizer o arquivo
    if americana := next((v["coluna"] for v in variaveis.values() if v["de"] in ("degF", "inHg", "mph", "in") and "coluna" in v), None):
        for arm in [n for n, v in variaveis.items() if n in ("temp_mean", "dew_point_mean", "wspd_mean", "wspd_max", "tbrg_precip_total", "precip_rate") and "assumed" in v.get("comment", "")]:
            notas.append(f"PERGUNTA: em que unidade está {variaveis[arm]['coluna']!r}? O arquivo não diz, e {americana!r} está em unidade americana. Ficou de fora. Escreva, por exemplo, \"temperatura em °F, vento em mph, chuva em polegadas\"")
            del variaveis[arm]
            supostas = [x for x in supostas if not x.startswith(arm + " ")]
    if "tbrg_precip_total" in variaveis and not evento:
        notas += _chuva(variaveis, amostras)
    if {"wspd_mean", "wdir_mean"} <= set(variaveis) and all(
            (x := _numeros_da(c, amostras)) is not None and len(x := x.dropna()) >= 100 and (x == 0).all() for a in ("wspd_mean", "wdir_mean") for c in cols if c.nome == variaveis[a]["coluna"]):
        colunas = [variaveis.pop(a)["coluna"] for a in ("wspd_mean", "wdir_mean")]
        notas.append(f"PERGUNTA: há anemômetro? {' e '.join(map(repr, colunas))} são zero em todas as linhas que olhei, a velocidade e também a direção: parece não haver sensor ligado. Ficaram de fora")
        tentadas += [c for c in cols if c.nome in colunas]
        resto = [c for c in resto if c.nome not in colunas]
    usados = set(variaveis) | RESERVADOS
    for c in resto:
        x = _numeros_da(c, amostras)
        if not c.unidade and (dita := R.unidade_dita_da_coluna(c, descricao)):
            c.unidade = dita
            notas.append(f"{c.nome!r}: unidade {dita}, da descrição")
        # sem unidade no arquivo, só a umidade e a direção entram: elas não têm outra unidade de uso
        u = c.unidade or (R.DAS_MEDIDAS[c.familia][1] if c.familia in ("rh_mean", "wdir_mean") and not c.estranhas else "")
        if c.de_dentro:
            continue
        if x is not None and (not len(x.dropna()) or R.so_falta(x, unidade=u) is not None):
            vazias.append(c.nome)
        elif not cab.get("tem_nomes", True) or (u, u) not in FF.CONVERSOES and not R._parece_unidade(u):
            sem_unidade.append(c.nome)
        else:
            # uma coluna "Value" em °C é uma temperatura, que o arquivo não diz do quê
            generica = R._simples(c.limpo) in ("value", "valor", "reading", "leitura", "measurement", "medida") and u in ("degC", "degF", "K")
            n = R.nome_de_variavel("temperature" if generica else c.limpo, usados)
            usados.add(n)
            variaveis[n] = {"coluna": c.nome, "de": u, "para": u, "long_name": "Temperature" if generica else c.limpo or c.nome,
                            "comment": "Name and unit as in the raw file." if c.unidade else f"The raw file does not give the unit of this column: {u} assumed."}
            if (u, u) not in FF.CONVERSOES:
                variaveis[n]["copia"] = True          # uma unidade que não conheço, mas que o arquivo diz
            if c.estranhas and c.familia in R.DAS_MEDIDAS:
                com_nome_estranho.append(c)
            if x is not None and (codigos := R.codigos_de_falta(x, vezes)):
                variaveis[n]["ausentes"] = codigos
    if com_nome_estranho := [c for c in com_nome_estranho if c.familia not in variaveis]:
        c = com_nome_estranho[0]
        notas.append(f"PERGUNTA: o que é {c.nome!r}? Parece {_DITO_ASSIM.get(c.familia, c.familia)}, mas não sei o que quer dizer {', '.join(repr(p) for p in c.estranhas[:4])}. Saiu com o nome e a unidade do arquivo"
                     + (f", como {len(com_nome_estranho) - 1} outra(s): {[x.nome for x in com_nome_estranho[1:9]]}" if len(com_nome_estranho) > 1 else "") + f". Se é a do ar de fora, escreva \"{c.nome} é {_DITO_ASSIM.get(c.familia, 'a temperatura do ar')}\"")
    ditos: dict[str, int] = {}
    for n, v in variaveis.items():                    # dois sensores com o mesmo nome no arquivo: o padrão quer nomes diferentes
        k = ditos[v["long_name"]] = ditos.get(v["long_name"], 0) + 1
        v["long_name"] += f" ({k})" if k > 1 else ""
    a_mais = [n for n, v in variaveis.items() if n not in R.DAS_MEDIDAS and n != "tbrg_precip_rate"]
    if a_mais:
        notas.append(f"colunas que não são uma das medidas conhecidas, com o nome e a unidade do arquivo: {[variaveis[n].get('coluna') for n in a_mais]}")
    if supostas:
        notas.append(f"UNIDADE SUPOSTA, porque o arquivo não diz: {', '.join(supostas)}. Se for outra, diga na descrição (por exemplo, \"temperatura em °F\")")
    if sem_unidade:
        notas.append(f"colunas sem variável conhecida nem unidade, deixadas de fora: {sem_unidade}")
    if vazias := list(dict.fromkeys(vazias)):
        notas.append(f"colunas sem nenhuma medida no arquivo olhado (vazias, de texto ou só com o código de falta), deixadas de fora: {vazias}")
    if amostras and (marcas := R.de_qualidade(todas, amostras[0].texto)):
        notas.append(f"MARCAS DO ARQUIVO, que não entraram: {marcas}. Veja se elas marcam dado ruim, porque os valores marcados entraram")
    for v in variaveis.values() if amostras else ():
        if v.get("coluna") in amostras[0].texto and v.get("operacao") != "rumo" and (ruins := R.nao_sao_numeros(amostras[0].texto[v["coluna"]], amostras[0].numeros[v["coluna"]]))[0]:
            aviso = f"SEM VALOR: em {v['coluna']!r}, {ruins[0]} valores não são números (como {', '.join(map(repr, ruins[1]))}) e ficaram sem valor"
            notas += [] if aviso in notas else [aviso]
    if repetidas:
        notas.append(f"outras estatísticas das mesmas medidas (mínimo, máximo, instantâneo...), deixadas de fora: {[c.nome for c in repetidas]}")
    if internas := [c.nome for c in resto if c.de_dentro]:
        notas.append(f"medidas de dentro do aparelho, que não são do ar, deixadas de fora: {internas}")
    fisica = {"aparelho": nome, "titulo": titulo or nome, "globais": {}, "variaveis": variaveis}
    if evento and variaveis:
        fisica["agregar"] = {"eventos": True}
    if chuva := next((n for n in ("tbrg_precip_rate", "precip_rate") if n in variaveis), None):
        fisica["chuva"] = chuva
    if cab.get("tipo") == "toa5" and cab.get("serie"):
        fisica["globais"]["serial_number"] = "__AUTO__"   # sai do cabeçalho de cada arquivo: o logger pode ser trocado
    return fisica, notas


def _numeros_da(c: R.Coluna, amostras: list[Amostra]) -> pd.Series | None:
    """Os números da coluna no primeiro arquivo que tem algum."""
    series = [a.numeros[c.nome] for a in amostras if c.nome in a.numeros]
    return next((x for x in series if x.notna().any()), series[0]) if series else None


def _e_rumo(c: R.Coluna, amostras: list[Amostra]) -> bool:
    """O vento escrito como N, NNE, NE..."""
    x = pd.concat([a.texto[c.nome] for a in amostras if c.nome in a.texto] or [pd.Series(dtype=str)]).astype(str).str.strip().str.upper()
    return bool(len(x)) and x.isin(FF.RUMOS).sum() > 0.5 * (~x.isin(["", "---", "--", "-", "NAN"])).sum() > 0


def _unidade_pelo_orvalho(escolhidas: dict, amostras: list[Amostra]) -> str | None:
    c = [escolhidas.get(k) for k in ("temp_mean", "rh_mean", "dew_point_mean")]
    if not amostras or None in c or any(x.unidade for x in (c[0], c[2])):
        return None
    return R.unidade_pelo_orvalho(*[_numeros_da(x, amostras).reset_index(drop=True) for x in c])


def _chuva(variaveis: dict, amostras: list[Amostra]) -> list[str]:
    """Se a coluna de chuva é a do intervalo ou um contador, e a intensidade que sai dela."""
    v, notas = variaveis["tbrg_precip_total"], []
    respostas = [r for a in amostras if (r := R.acumulada(a.numeros[v["coluna"]].drop_duplicates() if a.por_hora > 1 else a.numeros[v["coluna"]])) is not None]
    if respostas and respostas[0]:
        v["acumulada"] = True
        notas.append(f"{v['coluna']!r} só cresce: é a chuva acumulada, e vale a diferença de uma linha para a outra")
    elif amostras and not respostas and re.search(r"(?i)absol|acum|accum|cumul|counter|contador|since|desde", v["coluna"]):
        v["acumulada"] = True
        notas.append(f"{v['coluna']!r}: não choveu nos arquivos olhados; pelo nome, suposta acumulada (confira num dia com chuva)")
    elif amostras and not respostas:
        notas.append(f"{v['coluna']!r}: não choveu nos arquivos olhados, e não dá para ver se a chuva é a de cada intervalo ou acumulada; suposta a de cada intervalo (confira num dia com chuva)")
    if v["de"] in ("mm", "in"):
        variaveis["tbrg_precip_rate"] = {"coluna": v["coluna"], "de": v["de"], "para": "mm/hr", "operacao": "taxa", "long_name": "Precipitation rate",
                                         "standard_name": "lwe_precipitation_rate", "valid_min": 0, "valid_max": 1800,
                                         **{k: v[k] for k in ("acumulada", "ausentes") if k in v}}
    return notas


def _coluna_de_eventos(cols: list[R.Coluna], amostras: list[Amostra]) -> R.Coluna | None:
    """A coluna de um registrador que só grava quando acontece alguma coisa: horários sem passo, e sempre o mesmo valor."""
    if not amostras or not amostras[0].irregular:
        return None
    a = amostras[0]
    com_valor = [c for c in cols if c.nome in a.numeros and a.numeros[c.nome].notna().mean() > 0.9 and (a.numeros[c.nome] != 0).any()]
    iguais = [c for c in com_valor if a.numeros[c.nome].nunique() == 1 and a.numeros[c.nome].dropna().iloc[0] > 0]
    de_chuva = [c for c in iguais if c.familia == "tbrg_precip_total"]
    return de_chuva[0] if de_chuva and len(a.horas) >= 20 else None


def _por_evento(variaveis: dict, c: R.Coluna, cab: dict, descricao: str) -> list[str]:
    """Uma linha por basculada: a chuva do minuto é a soma das basculadas dele."""
    base = {"para": "mm", "ao_agregar": "soma", "long_name": "Precipitation total over the interval", "standard_name": "lwe_thickness_of_precipitation_amount", "valid_min": 0, "valid_max": 30}
    if c.unidade in ("mm", "in"):
        fonte, notas = {"coluna": c.nome, "de": c.unidade}, []
    elif vale := R.mm_por_evento(cab.get("cabecalho", []), descricao):
        fonte = {"expressao": f"{{{c.nome}}} * {vale[0]:g}", "de": "mm"}
        notas = [f"cada linha de {c.nome!r} vale {vale[0]:g} mm: {vale[1]}"]
    else:
        return [f"FALTA DIZER: o arquivo tem uma linha por evento ({c.nome!r}), mas não quantos mm vale cada um. Escreva na descrição, por exemplo, \"basculada de 0,2 mm\""]
    variaveis["tbrg_precip_total"] = {**fonte, **base}
    variaveis["tbrg_precip_rate"] = {**fonte, **base, "para": "mm/hr", "operacao": "taxa", "long_name": "Precipitation rate", "standard_name": "lwe_precipitation_rate", "valid_max": 1800}
    return notas + ["cada linha é um evento, e não um intervalo: a chuva do minuto é a soma dos eventos dele, e entre o primeiro e o último evento um minuto sem linha é zero. "
                    "Se o registrador parou no meio, isso não aparece no arquivo"]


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
                fonte = v.get("coluna") or v["expressao"]
                if r and r[1] >= 0.98 and not any(fonte == c for c, _ in achados):
                    achados.append((fonte, f"a coluna {fonte!r} é {pasta.name}/{outra} em {r[1]:.1%} "
                                                 f"de {r[0]} minutos" + (" com chuva" if "mm" in v["para"] else "")))
    if not achados:
        return []
    return ["MESMO SENSOR: as medidas são as de um aparelho já registrado, minuto a minuto ("
            + "; ".join(texto for _, texto in achados)
            + "). Não é um segundo instrumento: um não serve para conferir o outro."]


def fase_da_grade(horas: pd.DatetimeIndex, passo_s: int) -> int:
    """Segundos depois da hora cheia em que o aparelho sempre começa: uma boia que grava aos 50 minutos fica em 00:50, 01:50..., e não na hora seguinte.
    0 nos passos curtos, em que a diferença não importa, e no relógio que não tem hora certa."""
    if passo_s < 300 or len(horas) < 3:
        return 0
    resto = ((horas - horas.normalize()).total_seconds().to_numpy(dtype=float) % passo_s) * 2 * np.pi / passo_s
    centro = np.angle(np.exp(1j * resto).mean()) % (2 * np.pi)
    if np.mean(np.abs(np.angle(np.exp(1j * (resto - centro)))) < 0.05 * 2 * np.pi) < 0.9:
        return 0
    fase = int(round(centro * passo_s / (2 * np.pi) / 60)) * 60 % passo_s
    return fase if min(fase, passo_s - fase) >= 60 else 0


def codigos_fora_da_faixa(fisica: dict, tabela: pd.DataFrame, calc: dict) -> dict[str, list[float]]:
    """{coluna: códigos}: um 9999 que o começo do arquivo não mostrou, fora do que a medida pode ser. Só onde a linha do arquivo chega inteira aqui,
    e não a média de várias."""
    fora: dict[str, list[float]] = {}
    for n, v in fisica["variaveis"].items():
        if fisica.get("agregar") or v.get("coluna") not in tabela or v.get("valid_min") is None and v.get("valid_max") is None:
            continue
        x = np.asarray(calc[n], dtype=float)
        ruim = (x < v.get("valid_min", -np.inf)) | (x > v.get("valid_max", np.inf))
        if achados := set(pd.to_numeric(tabela[v["coluna"]][ruim], errors="coerce").dropna().astype(float)) & R.CODIGOS - set(v.get("ausentes") or []):
            fora[v["coluna"]] = sorted({*fora.get(v["coluna"], []), *achados})
    return fora


def codigos_em_conjunto(fisica: dict, tabela: pd.DataFrame, calc: dict) -> dict[str, list[float]]:
    """{coluna: códigos}: nas linhas em que uma medida é impossível (umidade 255, vento 408), o valor que outra só tem ali, e sempre o mesmo (-17,8 °C), também
    é o de um sensor que falhou."""
    if fisica.get("agregar"):
        return {}
    medidas = {n: v for n, v in fisica["variaveis"].items() if v.get("coluna") in tabela and v.get("operacao") != "rumo" and not v.get("acumulada")}
    ruim = np.zeros(len(tabela), dtype=bool)
    for n, v in medidas.items():
        x = np.asarray(calc[n], dtype=float)
        ruim |= (x < (v["valid_min"] if v.get("valid_min") is not None else -np.inf)) | (x > (v["valid_max"] if v.get("valid_max") is not None else np.inf))
    if not 2 <= ruim.sum() <= 0.2 * len(tabela):
        return {}
    fora = {}
    for n, v in medidas.items():
        x = pd.to_numeric(tabela[v["coluna"]], errors="coerce").to_numpy(dtype=float)
        ali = x[ruim & np.isfinite(x)]
        if len(ali) >= 2 and len(set(ali)) == 1 and not np.any(x[~ruim] == ali[0]) and ali[0] not in (v.get("ausentes") or []):
            fora[v["coluna"]] = [float(ali[0])]
    return fora


def pelo_sol(calc: dict, horas: pd.DatetimeIndex, fisica: dict, sitio: dict) -> float | None:
    """Quantas horas o relógio já lido como UTC está adiantado, pela radiação solar, se o aparelho mede e se sabe onde ele está."""
    if "down_short_hemisp" not in fisica["variaveis"] or sitio.get("lon") is None:
        return None
    x = pd.Series(np.asarray(calc["down_short_hemisp"], dtype=float), index=horas)
    return R.horas_pelo_sol(x[x.index.notna()].sort_index(), float(sitio["lon"]))


def conferir(leitura: dict, fisica: dict, arquivos: list[Path], pasta: Path, sitio: dict,
             referencia: pd.Series | None = None, log=print, registrados: str | Path | None = None, certo_o_fuso: bool = False) -> dict:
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
    if idx.min() < pd.Timestamp("1990-01-01") or idx.max() > pd.Timestamp.now() + pd.Timedelta(2, unit="D"):
        res["problemas"].append(f"datas fora do plausível ({idx.min()} a {idx.max()}): formato da data?")
    passos = pd.Series(np.unique(idx)).diff().dt.total_seconds().dropna()
    if len(passos) >= 3 and passos.median() > 100 * const["integration_time"] and not fisica.get("agregar") and passos.median() >= 43200:
        res["problemas"].append(f"o arquivo tem um horário a cada {passos.median() / 86400:.3g} dia(s), e {len(tabela) / len(passos):.0f} linhas para cada um: a hora de cada linha não foi lida")
    if len(passos) and passos.mode().iloc[0] != const["integration_time"]:
        res["avisos"].append(f"passo de tempo mais comum {passos.mode().iloc[0]:.0f} s; a ficha supõe "
                             f"{const['integration_time']} s (use 'passo_s' na ficha da física)")
    if fase := fase_da_grade(idx, const["integration_time"]):
        const["fase_s"] = fase
        res["avisos"].append(f"o aparelho começa sempre {fase // 60} min depois da hora cheia: os passos do NetCDF também")
    dur = tabela["Interval"] if "Interval" in tabela else float(const["integration_time"])
    calc = {n: FF.valores(fisica_n, n, tabela, dur) for n in fisica_n["variaveis"]}
    if codigos := codigos_fora_da_faixa(fisica_n, tabela, calc):
        for v in fisica_n["variaveis"].values():
            if v.get("coluna") in codigos:
                v["ausentes"] = sorted({*(v.get("ausentes") or []), *codigos[v["coluna"]]})
        rec = FF.receita(fisica_n)
        calc = {n: FF.valores(fisica_n, n, tabela, dur) for n in fisica_n["variaveis"]}
        res["avisos"] += [f"{c!r}: {', '.join(f'{x:g}' for x in xs)} não pode ser medida e é um código de falta conhecido: ficou sem valor" for c, xs in codigos.items()]
    if juntos := codigos_em_conjunto(fisica_n, tabela, calc):
        for v in fisica_n["variaveis"].values():
            if v.get("coluna") in juntos:
                v["ausentes"] = sorted({*(v.get("ausentes") or []), *juntos[v["coluna"]]})
        rec = FF.receita(fisica_n)
        calc = {n: FF.valores(fisica_n, n, tabela, dur) for n in fisica_n["variaveis"]}
        res["avisos"].append("há linhas em que os sensores falham juntos, com valores que só aparecem ali: " + ", ".join(f"{xs[0]:g} em {c!r}" for c, xs in juntos.items()) + ". Ficaram sem valor")
    achados = AC.faixas(fisica_n["aparelho"], calc, fisica_n)
    ruins = {a.detalhes["variavel"]: a.mensagem for a in achados if a.nivel == AC.ALERTA and "variavel" in a.detalhes}
    com_faixa = [n for n, v in fisica_n["variaveis"].items() if v.get("valid_max") is not None and np.isfinite(np.asarray(calc[n], dtype=float)).any() and n != "tbrg_precip_rate"]
    if ruins and len(com_faixa) >= 3 and len(set(ruins) & set(com_faixa)) <= len(com_faixa) / 3 and not fisica_n.get("ligacoes"):
        # uma coluna que não é o que o nome dizia fica de fora, e as outras valem; se são muitas, o erro é da leitura
        juntas = {n for n, v in fisica_n["variaveis"].items() if n in ruins or v.get("coluna") in {fisica_n["variaveis"][r].get("coluna") for r in ruins}}
        res["fora"] = list(ruins.values())
        fisica_n["variaveis"] = {n: v for n, v in fisica_n["variaveis"].items() if n not in juntas}
        if fisica_n.get("chuva") in juntas:
            fisica_n["chuva"] = next((n for n in ("tbrg_precip_rate", "precip_rate") if n in fisica_n["variaveis"]), None)
        leitura["leitura"]["colunas"] = {c: c for c in FF.colunas(fisica_n)}
        rec = FF.receita(fisica_n)
        calc = {n: x for n, x in calc.items() if n not in juntas}
        achados = [a for a in achados if a.detalhes.get("variavel") not in juntas]
    for a in achados:
        if a.nivel == AC.ALERTA:
            res["problemas"].append(a.mensagem)
        elif a.nivel == AC.AVISO:
            res["avisos"].append(a.mensagem)
    if referencia is not None and fisica_n.get("chuva"):
        s = pd.Series(calc[fisica_n["chuva"]], index=tabela.index).dropna()
        rel = AC.relogios(s, referencia, a=fisica_n["aparelho"], b="rd80", tolerancia_min=2)
        (res["problemas"] if rel.nivel == AC.ALERTA else res["avisos"]).append(rel.mensagem)
    sol = pelo_sol(calc, tabela.index, fisica_n, sitio)
    if sol is not None and abs(sol) > 1.5 and sitio.get("suposto") and certo_o_fuso:
        res["problemas"].append(f"não sei onde o aparelho está, e no ATTO-Campina ele não está: o arquivo diz o fuso, e pelo sol o lugar fica perto da longitude {(float(sitio['lon']) - 15 * sol + 180) % 360 - 180:.0f}. "
                                "Diga onde é com --sitio latitude,longitude,altitude")
    elif sol is not None:
        (res["avisos"] if abs(sol) <= 1.5 else res["problemas"]).append(
            f"pelo sol, o relógio está certo em UTC (o meio do dia cai a {abs(sol):.1f} h do meio-dia solar do sítio)" if abs(sol) <= 1.5 else
            f"pelo sol, o relógio está {abs(sol):.1f} h {'adiantado' if sol > 0 else 'atrasado'} em relação ao UTC que a ficha supõe: o fuso ou o lugar do aparelho está errado")
    if "atmos_pressure" in calc and np.isfinite(calc["atmos_pressure"]).any() and sitio.get("alt") is not None:
        medida, esperada = float(np.nanmedian(calc["atmos_pressure"])), R.pressao_na_altitude(float(sitio["alt"]))
        if abs(medida - esperada) > 2.5:              # 25 hPa: mais que o tempo muda, e menos que 250 m de altura
            res["avisos"].append(f"a pressão ({medida:.1f} kPa) não é a de um lugar a {sitio['alt']:g} m ({esperada:.1f} kPa): pode ser a reduzida ao nível do mar, ou o lugar do aparelho está errado")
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
    if (chegou := quantas_chegaram(res["netcdfs"], calc, fisica_n)) is not None and chegou[0] < 0.95:
        res["avisos"].append(f"só {chegou[0]:.0%} dos valores de {chegou[1]} que estão no arquivo chegaram ao NetCDF: há mais de uma linha em cada passo de {const['integration_time']} s, ou horários repetidos")
    res["etapa"] = "validador" if res["problemas"] else "ok"
    res["ok"] = not res["problemas"]
    res["leitura"], res["fisica"], res["esquema"], res["const"] = leitura, fisica_n, esq_dict, const
    return res


def quantas_chegaram(netcdfs: list, calc: dict, fisica: dict) -> tuple[float, str] | None:
    """(fração, variável) dos valores do arquivo que estão nos NetCDFs. Onde várias linhas viram uma média, ou uma diferença, a conta não se aplica."""
    if fisica.get("agregar"):
        return None
    contam = {n: int(np.isfinite(np.asarray(calc[n], dtype=float)).sum()) for n, v in fisica["variaveis"].items() if v.get("operacao", "valor") == "valor" and not v.get("acumulada") and n in calc}
    if not contam or not max(contam.values()):
        return None
    n = max(contam, key=contam.get)
    dentro = 0
    for nc in netcdfs:
        with abrir_nc(nc) as ds:
            dentro += int(np.isfinite(np.ma.filled(ds[n][:].astype(float), np.nan)).sum())
    return dentro / contam[n], n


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

def rodar(nome: str, arquivos: list[Path], pasta: Path, descricao: str = "", cliente=None,
          referencia: pd.Series | None = None, sitio: dict | None = None, max_iteracoes: int = 3,
          titulo: str = "", log=print, registrados: str | Path | None = None, nomes: str = "") -> dict:
    try:
        return _laco(nome, [Path(a) for a in arquivos], Path(pasta), descricao, cliente, referencia, sitio,
                     max_iteracoes, titulo, log, registrados, nomes)
    except Exception as e:                            # noqa: BLE001 - um arquivo estranho não pode derrubar o agente sem dizer onde
        import traceback
        (Path(pasta) / "erro.txt").write_text(traceback.format_exc(), encoding="utf-8")
        problema = f"não consegui ler este arquivo: {str(e)[:400]}. O erro inteiro está em erro.txt"
        log(f"[aparelho_novo] erro: {problema}")
        return _relatar(Path(pasta), nome, {"ok": False, "etapa": "erro", "problemas": [problema], "avisos": [], "netcdfs": []},
                        [{"n": 1, "etapa": "erro", "problemas": [problema], "avisos": []}], [])


def _laco(nome, arquivos, pasta, descricao, cliente, referencia, sitio, max_iteracoes, titulo, log,
          registrados, nomes="") -> dict:
    from geracao_netcdf import descricao as DE
    from geracao_netcdf.agente_ficha import lido_sem_modelo
    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    notas: list[str] = []
    perguntas = _Modelo(cliente, descricao, pasta, max_iteracoes, log)

    def recusar(etapa: str, problema: str) -> dict:
        log(f"[aparelho_novo] {etapa}: {problema}")
        return _relatar(pasta, nome, {"ok": False, "etapa": etapa, "problemas": [problema], "avisos": [], "netcdfs": []},
                        [{"n": 1, "etapa": etapa, "problemas": [problema], "avisos": []}], notas + perguntas.notas)
    nas_colunas = None
    try:
        leitura, cab, n1 = propor_leitura(arquivos, nome, descricao, nomes)
        if not cab.get("tem_nomes", True) and (do_modelo := perguntas.os_nomes(leitura, arquivos)):
            leitura, cab, n1 = propor_leitura(arquivos, nome, descricao, ";".join(do_modelo))
            n1 = [n for n in n1 if not n.startswith("nomes das colunas: os que você deu")]       # quem fez a lista foi o modelo, e ele diz
        notas += n1
        amostras = _amostras(leitura, arquivos, log)
        fisica, n2 = propor_fisica(nome, cab, titulo, amostras, descricao, (sitio or R.sitio_no_cabecalho(cab.get("cabecalho", [])) or {}).get("alt"))
        notas += n2
        if amostras:                                  # a forma da tabela, depois de saber os horários e as unidades
            posicao = {c: j for j, c in enumerate(cab["nomes"])}
            a = amostras[0]
            cols = R.interpretar(cab["nomes"], cab.get("unidades", []), {j for c, j in posicao.items() if c not in a.texto})
            numeros = a.numeros.rename(columns=posicao).reset_index(drop=True)
            R.conferir_a_forma(cols, a.texto.rename(columns=posicao), a.horas, numeros)
            nas_colunas = R.sitio_nas_colunas(cols, numeros)
    except R.NaoServe as e:
        return recusar("arquivo", str(e))
    try:
        passo, contas = olhar_as_colunas(leitura, arquivos, amostras[0] if amostras else None)
    except (F.FichaInvalida, ValueError, TypeError, KeyError) as e:      # sem o horário não há o que comparar
        log(f"[aparelho_novo] não deu para olhar as colunas: {str(e)[:160]}")
        passo, contas = None, []
    notas += [f"conta entre colunas: {c}" for c in contas]
    if sitio is None:
        sitio, do_arquivo = SITIO_ATTO, R.sitio_no_cabecalho(cab.get("cabecalho", []))
        if do_arquivo or nas_colunas:
            sitio = {**(do_arquivo or nas_colunas), "alt": (do_arquivo or nas_colunas).get("alt", 0.0)}
            notas.append(f"lugar do aparelho, {'do cabeçalho do arquivo' if do_arquivo else 'das colunas de latitude e longitude'}: {sitio['lat']:g}, {sitio['lon']:g}, {sitio['alt']:g} m")
        else:
            sitio = {**SITIO_ATTO, "suposto": True}
            notas.append("lugar do aparelho: o do ATTO-Campina, porque o arquivo não diz; se for outro, use --sitio")
    eventos = "agregar" in fisica                     # um registrador de eventos: já diz como juntar as linhas, e o horário é o da basculada
    if eventos:
        passo, leitura["leitura"]["tempo"]["marca"] = None, "inicio"
        notas = [n for n in notas if not n.startswith("início ou fim do intervalo")]
    if passo and passo < 45:
        fisica["agregar"] = {"amostras_min": max(1, int(30 / passo))}
        # a duração de cada linha, para voltar o horário do fim para o começo dela, e não 1 minuto
        leitura["leitura"]["integracao_s"] = min((d for d in range(1, 46) if 86400 % d == 0), key=lambda d: abs(d - passo))
        if "tbrg_precip_total" in fisica["variaveis"]:
            fisica["variaveis"]["tbrg_precip_total"]["ao_agregar"] = "soma"
        notas.append(f"uma linha a cada {passo:.3g} s: o NetCDF sai com médias de 1 minuto, desvio-padrão e número de amostras")
    elif passo and round(passo) != 60 and 86400 % max(1, round(passo)) == 0 and not (amostras and amostras[0].irregular):
        fisica["passo_s"] = int(round(passo))
        notas.append(f"passo de {passo:.0f} s, tirado dos horários")
    elif passo and round(passo) != 60:
        notas.append(f"o relógio não tem um passo que sirva para a grade do dia (o mais comum é de {passo:.0f} s): cada linha fica no minuto em que caiu, e os outros ficam sem dado")
    dito = perguntas.o_horario(DE.ler(descricao, nome))      # o fuso e o início/fim: as regras e, onde elas não leem, o modelo
    if FUSO_SUPOSTO in notas and "fuso" not in dito:
        achou = _fuso_pelo_epoch(leitura, amostras) or _fuso_pelo_sol(leitura, fisica, amostras, sitio)
        notas = [n for n in notas if n != FUSO_SUPOSTO] + achou if achou else notas
        if not achou and (HORA_LOCAL in notas or _DIZ_LOCAL.search(descricao)):         # supor UTC seria contradizer quem disse
            quem = HORA_LOCAL if HORA_LOCAL in notas else "a descrição diz que a hora é local, e não sei o fuso do lugar"
            return recusar("horário", f"{quem}. Diga na descrição, por exemplo, \"hora de Manaus\" ou \"relógio em UTC-4\"")
    if fixo := _sem_horario_de_verao(amostras, dito.get("fuso") or leitura["leitura"]["tempo"]["fuso"]):
        dito["fuso"] = fixo[0]
        notas.append(fixo[1])
    if eventos:
        dito.pop("marca", None)
    elif "marca" not in dito and amostras and any(re.match(_MARCA_SUPOSTA, n) for n in notas) and (conta := R.marca_pela_conta(amostras[0].numeros)):
        marca, acumula, mede, r = conta
        leitura["leitura"]["tempo"]["marca"] = marca
        notas = [n for n in notas if not re.match(_MARCA_SUPOSTA, n)] + [
            f"o horário marca o {'fim' if marca == 'fim' else 'início'} do intervalo, pela conta: o que {acumula!r} cresce até {'uma linha' if marca == 'fim' else 'a linha seguinte'} é o {mede!r} dela (r = {r:.2f})"]
    leitura, notas_da_descricao = DE.aplicar(leitura, dito)
    supostas = _suposicoes(leitura, fisica, notas, dito)
    notas = [n for n in notas if not ("fuso" in dito and n == FUSO_SUPOSTO or "marca" in dito and re.match(_MARCA_SUPOSTA, n))]      # a descrição já disse
    notas += notas_da_descricao + ([lido_sem_modelo(dito)] if descricao.strip() and not perguntas.respondeu else []) + perguntas.notas
    if supostas:
        fisica["globais"]["assumptions"] = "; ".join(en for _, en in supostas)
    (pasta / "proposta.json").write_text(json.dumps({"leitura": leitura, "fisica": fisica, "notas": notas},
                                                    ensure_ascii=False, indent=2), encoding="utf-8")
    if not set(fisica["variaveis"]) - {"logger_volt"}:
        perguntas.notas = []
        return recusar("colunas", _nada_a_entregar(cab, amostras, notas))
    res = conferir(leitura, fisica, arquivos, pasta / "conferencia", sitio, referencia, log, registrados, certo_o_fuso=not any("suposto UTC" in pt for pt, _ in supostas) and not any(n.startswith("fuso tirado do sol") for n in notas))
    if any(n.startswith("o relógio não tem um passo que sirva") for n in notas):      # já está dito nas notas
        res["avisos"] = [a for a in res["avisos"] if not a.startswith("passo de tempo mais comum")]
    res["avisos"] += perguntas.avisos
    log(f"[aparelho_novo] {res['etapa']}" + (f" ({len(res['problemas'])} problema(s))" if res["problemas"] else ""))
    return _relatar(pasta, nome, res, [{"n": 1, "etapa": res["etapa"], "problemas": res["problemas"], "avisos": res["avisos"]}], notas, supostas)


class _Modelo:
    """As duas perguntas curtas ao modelo, se há um: os nomes das colunas de um arquivo que não os traz e o que a descrição diz do horário.
    Ele não vê os dados nem escreve ficha, e o programa confere cada resposta na descrição. Se cai, o agente segue sem ele."""

    def __init__(self, cliente, descricao: str, pasta: Path, tentativas: int, log):
        self.cliente, self.descricao, self.pasta, self.tentativas, self.log = cliente if descricao.strip() else None, descricao, pasta, tentativas, log
        self.notas: list[str] = []
        self.avisos: list[str] = []
        self.respondeu = False
        if cliente is not None and self.cliente is None:
            self.notas.append("o modelo só lê a descrição, e ela está vazia: não foi chamado")

    def _perguntar(self, nome: str, pergunta, sem_resposta):
        from geracao_netcdf.llm import por_que_caiu
        if self.cliente is None:
            return sem_resposta
        temperatura = getattr(self.cliente, "temperatura", None)
        try:
            return pergunta()
        except Exception as e:                        # noqa: BLE001 - servidor fora do ar...
            self.notas.append(f"o modelo não respondeu ({por_que_caiu(e)}): valeram as regras")
            self.log(f"[aparelho_novo] {nome}: {self.notas[-1]}")
            self.cliente = None
            return sem_resposta
        finally:
            if hasattr(self.cliente, "temperatura"):
                self.cliente.temperatura = temperatura

    def _guardar(self, nome: str, respostas: list[str]) -> None:
        self.respondeu = True
        for i, r in enumerate(respostas, 1):
            (self.pasta / f"resposta_{nome}_{i}.md").write_text(r, encoding="utf-8")

    def os_nomes(self, leitura: dict, arquivos: list[Path]) -> list[str] | None:
        from geracao_netcdf import deteccao, pergunta_colunas as PC
        L = leitura["leitura"]
        df, cols = _tabela_de_texto(F.normalizar({"leitura": {**L, "colunas": {}}})["leitura"], deteccao.arquivo_de_amostra(arquivos))
        do_tempo = [cols.index(c) for c in L["tempo"]["colunas"]]
        nomes, problemas, respostas = self._perguntar("nomes", lambda: PC.perguntar(self.cliente, self.descricao, list(df.iloc[0]), do_tempo, self.tentativas), (None, [], []))
        self._guardar("nomes", respostas) if respostas else None
        if nomes:
            self.notas.append("os nomes das colunas são os que o modelo tirou da descrição, na ordem dela; confira: " + ", ".join(f"{k + 1} {x!r}" for k, x in enumerate(nomes)))
        elif problemas:
            self.notas.append("o modelo não conseguiu tirar os nomes das colunas da descrição: " + "; ".join(problemas)[:300])
        return nomes

    def o_horario(self, das_regras: dict) -> dict:
        from geracao_netcdf import pergunta as PE
        lido = self._perguntar("horário", lambda: PE.perguntar(self.cliente, self.descricao), PE.Leitura())
        if not lido.respostas:
            return das_regras
        self._guardar("horario", lido.respostas)
        dito, avisos = PE.juntar(das_regras, lido)
        self.avisos += avisos
        self.notas += [f"da descrição, {x}" for x in PE.resumo(das_regras, lido)]
        return dito


def _suposicoes(leitura: dict, fisica: dict, notas: list[str], dito: dict) -> list[tuple[str, str]]:
    """O que nem o arquivo nem a descrição dizem, em português para o relatório e em inglês para o NetCDF: quem abrir o arquivo tem de saber."""
    t, fora = leitura["leitura"]["tempo"], []
    if FUSO_SUPOSTO in notas and "fuso" not in dito:
        fora.append(("o fuso do relógio: suposto UTC", "time zone of the raw file not given, UTC assumed"))
    no_atto = any(n.startswith("lugar do aparelho: o do ATTO-Campina") for n in notas)
    if no_atto and any(n.startswith(("fuso tirado do sol", "fuso: UTC, porque o meio do dia")) for n in notas) and "fuso" not in dito:
        fora.append((f"o fuso do relógio: {t['fuso']}, tirado do sol como se o aparelho estivesse no ATTO-Campina", f"time zone of the raw file not given, {t['fuso']} inferred from solar noon at ATTO-Campina"))
    if any(re.match(_MARCA_SUPOSTA, n) for n in notas) and "marca" not in dito:
        fora.append((f"o horário marca o {'fim' if t['marca'] == 'fim' else 'começo'} do intervalo", f"time stamps assumed to mark the {'end' if t['marca'] == 'fim' else 'start'} of the interval"))
    unidades = [(n, v["de"]) for n, v in fisica["variaveis"].items() if "assumed" in v.get("comment", "")]
    if unidades:
        fora.append(("a unidade de " + ", ".join(f"{n} ({u})" for n, u in unidades), "units not given in the raw file, assumed: " + ", ".join(f"{n} in {u}" for n, u in unidades)))
    if suposto := next((n for n in notas if n.startswith(NOMES_SUPOSTOS + "a linha dos nomes tem")), None):
        fora.append((f"os nomes das colunas: {suposto.removeprefix(NOMES_SUPOSTOS)}", "the header line has more fields than the data lines: names matched from the left"))
    if any(n.startswith("lugar do aparelho: o do ATTO-Campina") for n in notas):
        fora.append(("o lugar do aparelho: o do ATTO-Campina", "location not given in the raw file, ATTO-Campina assumed"))
    if duvida := next((n for n in notas if "não dá para ver se a chuva" in n or "suposta acumulada" in n), None):
        fora.append((duvida.split(": ", 1)[1], "no rain in the files inspected, so whether the rain column is an accumulated total could not be checked"))
    if duvida := next((n for n in notas if "os dados não decidem entre" in n), None):
        fora.append(("a ordem do dia e do mês na data: os dados não decidem", "order of day and month in the dates not decided by the data"))
    return fora


def _amostras(leitura: dict, arquivos: list[Path], log=print) -> list[Amostra]:
    """O começo de até cinco arquivos: num dia só pode não ter chovido."""
    fora = []
    from geracao_netcdf import deteccao
    primeiro = deteccao.arquivo_de_amostra(arquivos)
    outros = [a for a in arquivos if a != primeiro]
    for a in [primeiro, *outros[:: max(1, len(outros) // 4)][:4]]:
        try:
            x = amostrar(leitura, Path(a))
            if len(x.horas):
                fora.append(x)
        except (F.FichaInvalida, ValueError, TypeError, KeyError, IndexError) as e:
            log(f"[aparelho_novo] {Path(a).name}: não deu para olhar as colunas: {str(e)[:160]}")
    return fora


def _sem_horario_de_verao(amostras: list[Amostra], fuso: str) -> tuple[str, str] | None:
    """(fuso fixo, por quê) de um registrador que fica o ano todo na hora padrão do lugar: ele passa pela hora que o horário de verão pula, ou não repete
    a que o fim dele repete."""
    if not amostras or "/" not in fuso or fuso.startswith("Etc/"):
        return None
    h = pd.DatetimeIndex(np.concatenate([a.horas.to_numpy() for a in amostras])).dropna()
    h = h.tz_localize(None) if h.tz is not None else h
    pula = h[np.asarray(h.tz_localize(fuso, ambiguous=np.zeros(len(h), dtype=bool), nonexistent="NaT").isna())]
    dobra = h[np.asarray(h.tz_localize(fuso, ambiguous="NaT", nonexistent="shift_forward").isna())]
    if len(pula) >= 2 or len(pula) and len(h) > 1 and pd.Series(np.unique(h)).diff().median() >= pd.Timedelta(30, "min"):
        porque = f"o arquivo tem linhas às {pula[0]:%H:%M de %d/%m/%Y}, uma hora que o relógio de quem segue o horário de verão pulou"
    elif len(dobra) and _nao_repetiu(h, dobra):
        porque = f"às {dobra[0]:%H:%M de %d/%m/%Y} o relógio de quem segue o horário de verão volta uma hora, e o do arquivo não voltou"
    else:
        return None
    # a hora padrão é a menor das duas do ano
    horas = min(pd.Timestamp(f"{h[0].year}-{m}-15", tz=fuso).utcoffset().total_seconds() for m in ("01", "07")) / 3600
    if horas != round(horas):
        return None
    fixo = "UTC" if not horas else f"Etc/GMT{'-' if horas > 0 else '+'}{abs(horas):.0f}"
    return fixo, f"fuso: {fixo}, a hora padrão de {fuso} o ano todo, porque {porque}"


def _nao_repetiu(h: pd.DatetimeIndex, dobra: pd.DatetimeIndex) -> bool:
    """Se, na hora que se repete, o arquivo tem todas as linhas, uma vez só, e as vizinhas também: com uma falha ali não dá para saber."""
    unicos = pd.DatetimeIndex(np.unique(h))
    passo = pd.Series(unicos).diff().median()
    dia = dobra[dobra.normalize() == dobra[0].normalize()]
    return bool(dobra.is_unique and passo > pd.Timedelta(0) and len(dia) >= pd.Timedelta(1, "h") / passo - 1e-9
                and unicos[0] < dia.min() - pd.Timedelta(6, "h") and unicos[-1] > dia.max() + pd.Timedelta(6, "h") and {dia.min() - passo, dia.max() + passo} <= set(unicos))


def _fuso_pelo_epoch(leitura: dict, amostras: list[Amostra]) -> list[str]:
    """Uma coluna de segundos desde 1970 ao lado da data diz o fuso da data."""
    achado = R.fuso_pelo_epoch(amostras[0].numeros) if amostras else None
    if achado is None:
        return []
    coluna, horas = achado
    if horas and horas != round(horas):
        leitura["leitura"]["tempo"].update(colunas=[coluna], formato="unix", fuso="UTC")
        return [f"o horário passou a ser o de {coluna!r}, em segundos desde 1970 (UTC): o relógio da data está {horas:+g} h em relação a ele"]
    leitura["leitura"]["tempo"]["fuso"] = "UTC" if not horas else f"Etc/GMT{'-' if horas > 0 else '+'}{abs(horas):.0f}"
    return [f"fuso: o relógio está em UTC{f'{horas:+.0f}' if horas else ''}, porque {coluna!r} traz os segundos desde 1970, que são sempre em UTC"]


def _fuso_pelo_sol(leitura: dict, fisica: dict, amostras: list[Amostra], sitio: dict) -> list[str]:
    """Ninguém disse o fuso, e o aparelho mede o sol: se o meio do dia não cai no do UTC, vale o fuso que ele diz."""
    v = fisica["variaveis"].get("down_short_hemisp")
    if not v or not amostras:
        return []
    x = pd.concat([a.numeros[v["coluna"]] for a in amostras if v["coluna"] in a.numeros]).sort_index()
    horas = R.horas_pelo_sol(x * (1 if v["de"] == "W/m^2" else 1000.0), float(sitio["lon"]))
    if horas is None:
        return []
    if abs(horas) <= 1.5:
        return [f"fuso: UTC, porque o meio do dia do sensor de radiação cai a {abs(horas):.1f} h do meio-dia solar deste lugar"]
    inteiras = round(horas)
    if inteiras == 0 or abs(horas - inteiras) > 0.75 or not -12 <= inteiras <= 14:
        return []
    leitura["leitura"]["tempo"]["fuso"] = f"Etc/GMT{'-' if inteiras > 0 else '+'}{abs(inteiras)}"
    return [f"fuso tirado do sol: o meio do dia cai {abs(horas):.1f} h {'depois' if horas > 0 else 'antes'} do que cairia em UTC neste lugar; o relógio está em UTC{inteiras:+d} (confira)"]


def _nada_a_entregar(cab: dict, amostras: list[Amostra], notas: list[str]) -> str:
    """Por que não saiu nenhuma medida, e o que falta para sair."""
    if falta := next((n for n in notas if n.startswith("FALTA DIZER")), None):
        return falta.removeprefix("FALTA DIZER: ")
    if perguntas := [n.removeprefix("PERGUNTA: ") for n in notas if n.startswith("PERGUNTA: ")]:
        return " ".join(perguntas[:3])
    linha = amostras[0].texto.iloc[0] if amostras and len(amostras[0].texto) else {}
    amostra = ", ".join(f"{k}={str(v).strip()!r}" for k, v in list(linha.items())[:10]) + ("..." if len(linha) > 10 else "")
    if not cab.get("tem_nomes", True):
        return (f"o arquivo não traz os nomes das {len(cab['nomes'])} colunas, e sem eles não dá para saber o que é cada uma. Diga quais são, na ordem e com a unidade, em --nomes "
                f"(por exemplo, \"data, hora, BC (ng/m3), vazao (L/min)\"), ou na descrição, depois de \"Colunas:\". Com um modelo (--llm), ele tira a lista da descrição. A primeira linha é: {amostra}")
    return (f"nenhuma coluna é uma medida que eu reconheça pelo nome e pela unidade. As colunas são: {amostra}. Diga na descrição o que elas são e em que unidade (por exemplo, \"T1 é a temperatura do ar em °C\")")


def _relatar(pasta: Path, nome: str, res: dict, tentativas: list[dict], notas: list[str], supostas: list[tuple[str, str]] = ()) -> dict:
    iguais = [a for a in res["avisos"] if a.startswith("MESMO SENSOR")]
    perguntas = [n.removeprefix("PERGUNTA: ") for n in notas if n.startswith("PERGUNTA: ")]
    relatorio = {"nome": nome, "aprovado": res["ok"], "tentativas": tentativas, "notas": notas,
                 "netcdfs": res["netcdfs"], "mesmo_sensor": iguais, "fora": res.get("fora", []), "perguntas": perguntas}
    if res["ok"]:
        relatorio["aparelho"] = str(salvar_aparelho(pasta, res))
        for nc in res["netcdfs"]:
            shutil.copy(nc, pasta / Path(nc).name)
    (pasta / "relatorio.json").write_text(json.dumps(relatorio, ensure_ascii=False, indent=2, default=str),
                                          encoding="utf-8")
    md = [f"# Aparelho novo: {nome}", "", f"**{'APROVADO' if relatorio['aprovado'] else 'REPROVADO'}**", ""]
    if iguais:
        md += [f"> **{a}**" for a in iguais] + [""]
    if not relatorio["aprovado"] and res["problemas"]:
        md += [f"> {p}" for p in res["problemas"][:5]] + [""]
    if perguntas and relatorio["aprovado"]:
        md += ["## Perguntas", "", "Responda na descrição (`--descricao`) e rode de novo:", "", *[f"- {p}" for p in perguntas], ""]
    if supostas and relatorio["aprovado"]:
        md += ["## Confira antes de usar", "", "Nem o arquivo nem a descrição dizem, e ficou suposto:", "", *[f"- {pt}" for pt, _ in supostas], "",
               "O que estiver certo ou errado, diga na descrição (`--descricao`) e rode de novo. Enquanto não disser, a suposição fica escrita no NetCDF, no atributo `assumptions`.", ""]
    if relatorio["aprovado"] and res.get("fora"):
        md += ["## Ficou de fora", "", "Estas medidas não entraram no NetCDF, porque os números não são os da unidade que o arquivo diz. As outras entraram.", "", *[f"- {m}" for m in res["fora"]], ""]
    if relatorio["aprovado"]:
        md += [f"- Aparelho gravado em `{relatorio['aparelho']}`: copie para `geracao_netcdf/aparelhos/`.",
               f"- Variáveis: {', '.join(res['fisica']['variaveis'])}",
               f"- NetCDFs: {', '.join(Path(x).name for x in res['netcdfs'])}"]
    md += ["", "## Como o arquivo foi lido", *[f"- {x}" for x in notas if not (relatorio["aprovado"] and x.startswith("PERGUNTA: "))], "", "## Tentativas"]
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
    ap.add_argument("--nomes", default="", help="os nomes das colunas, na ordem e com a unidade, para o arquivo que não traz: uma lista separada por vírgulas ou um arquivo com ela")
    ap.add_argument("--sitio", help="latitude,longitude,altitude do aparelho (padrão: o que o cabeçalho do arquivo diz, ou o ATTO-Campina)")
    ap.add_argument("--titulo", default="")
    ap.add_argument("--llm", default="nenhum")
    ap.add_argument("--registrados", help="pasta da rotina diária (uma subpasta por aparelho): confere o relógio "
                    "contra o RD-80 e avisa se o aparelho é um sensor que já está registrado")
    ap.add_argument("--referencia-chuva", help="só o relógio: pasta com NetCDFs do RD-80 do mesmo sítio")
    ap.add_argument("--max-iteracoes", type=int, default=3)
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--sitio" in argv[:-1]:                        # "-2.18,-59.02,60" começa com um menos, e o argparse o toma por outra opção
        i = argv.index("--sitio")
        argv[i:i + 2] = [f"--sitio={argv[i + 1]}"]
    a = ap.parse_args(argv)
    from geracao_netcdf.llm import criar_cliente
    if not re.fullmatch(r"[a-z][a-z0-9_]*", a.nome):
        ap.error(f"--nome {a.nome!r}: use letras minúsculas sem acento, números e _ (ex.: met_campina2)")
    faltam = [x for x in a.entrada if not Path(x).is_file()]
    if faltam:
        ap.error(f"arquivo de entrada não encontrado: {', '.join(faltam[:3])}")
    sitio = None
    if a.sitio:
        try:
            sitio = dict(zip(("lat", "lon", "alt"), [float(x) for x in a.sitio.split(",")]))
        except ValueError:
            sitio = {}
        if len(sitio) != 3:
            ap.error(f"--sitio {a.sitio!r}: use latitude,longitude,altitude (ex.: -2.18,-59.02,59)")
    nomes = Path(a.nomes).read_text(encoding="utf-8", errors="replace") if a.nomes and len(a.nomes) < 200 and Path(a.nomes).is_file() else a.nomes
    cliente = criar_cliente(a.llm) if a.llm != "nenhum" else None
    pasta_ref = a.referencia_chuva or (Path(a.registrados) / "rd80" if a.registrados else None)
    ref = chuva_de_referencia(pasta_ref) if pasta_ref else None
    if a.registrados and not Path(a.registrados).is_dir():
        ap.error(f"--registrados: a pasta {a.registrados} não existe")
    rel = rodar(a.nome, [Path(x) for x in a.entrada], Path(a.saida), a.descricao, cliente, ref,
                sitio=sitio, max_iteracoes=a.max_iteracoes, titulo=a.titulo, registrados=a.registrados, nomes=nomes)
    print((Path(a.saida) / "RELATORIO.md").read_text(encoding="utf-8"))
    return 0 if rel["aprovado"] else 1


if __name__ == "__main__":
    sys.exit(main())
