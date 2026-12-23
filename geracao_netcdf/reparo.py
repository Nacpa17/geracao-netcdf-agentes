"""Correção da ficha pela estrutura do arquivo e pela física do aparelho, sem modelo.

O próprio arquivo tem quase tudo o que uma ficha precisa:

1. estrutura: o separador é o que divide os dados em linhas do mesmo tamanho; as linhas de cabeçalho
   são as que vêm antes dos dados; a dos nomes é a que tem um nome diferente para cada coluna (ou
   está num comentário, ou tem uma coluna a menos, como o R grava);
2. tempo: a leitura certa é a que faz o relógio andar de passo em passo em todos os arquivos (ver
   `tempo`). Daí sai também a duração do intervalo;
3. colunas: no RD-80, a chuva calculada de 20 colunas de contagem tem de bater com a coluna RI do
   próprio aparelho. Uma coluna de deslocamento já muda a conta em 20% a 50%: só o conjunto certo
   passa. Daí saem também o RA (RI x duração) e o acumulado (soma do RA). Os nomes das colunas não
   entram nessa conta; eles só valem quando não choveu, e o relatório avisa.

O que o arquivo não mostra (o fuso e se o horário marca o início ou o fim do intervalo)
fica como estava na ficha: vem da descrição ou dos pontos de controle. A ficha corrigida
passa pela mesma conferência de qualquer outra; se nada serve, a ficha volta reprovada.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from geracao_netcdf import conferencia as C, ficha as F, tempo as T
from geracao_netcdf.aparelhos.rd80 import gotas
from geracao_netcdf.deteccao import SINONIMOS, _chave, detectar_ausentes

SEPARADORES = [",", ";", "\t", "|", "espacos"]
COMENTARIOS = ("#", "%", "//", "!", "*", ";", "--", "REM")
MAX_LINHAS = 20000             # bastam para reconhecer o formato
SEM_VALOR = ("NAN", "NA", "INF", "-INF", "+INF", "NULL", "NONE", "N/A", "ND")


# o que vai também para os avisos do relatório
SEM_FISICA = "falta chuva, ou uma coluna de chuva, para a física conferir; confira com um dia de chuva"
OS_NOMES_DISCORDAM = "mas os nomes das colunas dizem que as contagens são outras; confira"


@dataclass
class Estrutura:
    """Um jeito de dividir o arquivo em colunas que faz sentido."""
    separador: str
    comentario: str | None
    linha_dos_nomes: int | None
    linhas_depois: int
    nomes: list[str]
    dados: pd.DataFrame                   # tudo texto, colunas 0..n-1
    com_nomes: bool = True                # os nomes vieram do arquivo

    def leitura(self, codificacao: str = "utf-8", decimal: str = ".") -> dict:
        """A parte da ficha que divide o arquivo em colunas."""
        L = {"codificacao": codificacao, "comentario": self.comentario, "separador": self.separador, "decimal": decimal,
             "linha_dos_nomes": self.linha_dos_nomes, "linhas_depois_dos_nomes": self.linhas_depois}
        if self.linha_dos_nomes is None:
            L["nomes"] = list(self.nomes)
        return L


# --------------------------------------------------------------------------
# 1. estrutura
# --------------------------------------------------------------------------

def _tem_letra(x: str) -> bool:
    return bool(re.search(r"[A-Za-zÀ-ÿ]", x)) and x.upper() not in SEM_VALOR and not re.fullmatch(
        r"[\d.,]+[eE][+-]?\d+|[AaPp]\.?[Mm]\.?", x)


def _e_cabecalho(campos: list[str], seguintes: list[list[str]]) -> bool:
    """Uma linha de nomes que parece dado (0.359, 0.455...): tem letra onde as de baixo têm número."""
    return bool(seguintes) and any(
        _tem_letra(x) and all(j < len(s) and s[j] and not _tem_letra(s[j]) for s in seguintes) for j, x in enumerate(campos))


def _nomes_de(campos: list[str], k: int) -> list[str] | None:
    """Os campos servem de nomes para k colunas? Um nome diferente para cada, com letra em algum."""
    cheios = [c for c in campos if c]
    if len(campos) != k or len(cheios) < k - 2 or len(set(cheios)) < len(cheios) - 1:
        return None
    letras = sum(_tem_letra(c) for c in cheios)
    numerados = sum(bool(re.fullmatch(r"\d+([.,]\d+)?", c)) for c in cheios)      # o diâmetro como nome
    return F.nomear(campos) if letras >= 0.5 * len(cheios) or letras >= 2 and letras + numerados == len(cheios) else None


DE_TEMPO = re.compile(r"(?i)time|date|data|hora|stamp|tempo|horario")
SO_DATA = re.compile(r"\d{1,4}[-/.]\d{1,3}(?:[-/.]\d{1,4})?")
SO_HORA = re.compile(r"\d{1,2}:\d{2}")


def _contagens_em_inteiros(nomes: list[str | None], dados: list[list[str]], n: int = 20) -> bool:
    """Os nomes numerados de 1 a n (n1, canal07, Class_20) caem em colunas de números inteiros, e a coluna
    sem nome não cai em uma?"""
    grupos: dict[str, dict[int, int]] = {}
    for j, x in enumerate(nomes):
        m = re.fullmatch(r"(.*?)[\s_\-(\[.]*0*(\d+)[)\]]?", x.strip()) if x else None
        if m:
            grupos.setdefault(m[1].lower(), {})[int(m[2])] = j
    certos = [g for g in grupos.values() if all(i in g for i in range(1, n + 1))]

    def inteira(j: int) -> bool:
        return all(re.fullmatch(r"\d+", d[j]) or d[j].upper() in ("", *SEM_VALOR) for d in dados[:200] if j < len(d))
    return len(certos) == 1 and all(inteira(certos[0][i]) for i in range(1, n + 1)) and not inteira(nomes.index(None))


def _nomes_a_menos(campos: list[str], k: int, dados: list[list[str]]) -> list[str] | None:
    """Uma linha com um nome a menos que as colunas: qual coluna ficou sem nome?"""
    if len(campos) != k - 1 or sum(_tem_letra(c) for c in campos) < 0.5 * len(campos):
        return None
    # a data e a hora de uma coluna só, partidas pelo espaço
    j = next((j for j, c in enumerate(campos) if DE_TEMPO.search(c)), None)
    if j is not None and all(SO_DATA.fullmatch(d[j]) and SO_HORA.match(d[j + 1]) for d in dados[:5]) \
            and not (j + 2 < k and DE_TEMPO.search(campos[j + 1])):
        return F.nomear([*campos[:j + 1], f"{campos[j]} (2)", *campos[j + 1:]])
    seguidas = [d[0] for d in dados[:5]]
    if all(x.isdigit() for x in seguidas) and all(int(b) - int(a) == 1 for a, b in zip(seguidas, seguidas[1:])):
        return F.nomear(["c0", *campos])              # o R não dá nome à coluna dos números das linhas
    if all(not d[-1] for d in dados[:20]):            # separador sobrando só nos dados
        return F.nomear([*campos, ""])
    # a coluna da data ou da hora sem nome (o índice do pandas): as contagens têm de cair em inteiros
    serve = [nomes for nomes in ([None, *campos], [*campos, None]) if _contagens_em_inteiros(nomes, dados)]
    return F.nomear([x or "" for x in serve[0]]) if len(serve) == 1 else None


def _nomes_em_outro_lugar(antes: list[str], comentadas: list[str], sep: str, k: int, dados: list[list[str]]) -> list[str] | None:
    """Os nomes quando nenhuma linha os traz do jeito normal."""
    for linha in reversed(antes[-4:]):                # nomes com um espaço dentro, em tabela por espaços
        if sep == r"\s+":
            achados = _nomes_de([x.strip() for x in re.split(r"\s{2,}|\t", linha.strip())], k)
            if achados:
                return achados
        achados = _nomes_a_menos(F.nomes_da_linha(linha, sep), k, dados)
        if achados:
            return achados
    for linha in reversed(comentadas[-3:]):           # numpy.savetxt: os nomes dentro de um comentário
        limpa = re.sub(r"^\s*(?:[#%!*;]+|//|--|REM)\s*", "", linha)
        for campos in (F.nomes_da_linha(limpa, sep), [x.strip() for x in re.split(r"\s{2,}|\t", limpa.strip())]):
            achados = _nomes_de(campos, k) or _nomes_a_menos(campos, k, dados)
            if achados:
                return achados
    return None


def estruturas(texto: str, minimo: int) -> list[Estrutura]:
    """As divisões possíveis do arquivo, com pelo menos `minimo` colunas, da mais provável
    para a menos: a que explica mais linhas; no empate, um separador escrito vale mais que os
    espaços (que também cortam uma data com a hora) e, depois, a de mais colunas."""
    todas = [x for x in texto.splitlines() if x.strip()][:MAX_LINHAS]
    achadas = []
    for nome in SEPARADORES:
        sep = F.SEPARADORES[nome]
        campos = [F.nomes_da_linha(x, sep) for x in todas]
        if len(campos) < 2:
            continue
        # o tamanho mais comum, do meio para o fim: o cabeçalho não atrapalha
        k, _ = Counter(len(c) for c in campos[len(campos) // 3:]).most_common(1)[0]
        if k < minimo:
            continue
        serve = [len(c) == k and F.parece_dado(c) for c in campos]
        inicio = next((i for i in range(len(serve)) if all(serve[i:i + 5])), None)
        if inicio is None or not F.poucas(serve[inicio:].count(False), len(serve) - inicio):
            continue
        while inicio + 1 < len(campos) and _e_cabecalho(campos[inicio], [c for c, bom in zip(campos[inicio + 1:inicio + 6], serve[inicio + 1:inicio + 6]) if bom]):
            inicio += 1
        dados = [c for c, bom in zip(campos[inicio:], serve[inicio:]) if bom]
        # comentário: o começo que as linhas de cima têm e nenhuma de dados tem
        marcas = Counter(m for x in todas[:inicio] for m in COMENTARIOS if x.lstrip().startswith(m))
        comentario = next((m for m, _ in marcas.most_common()
                           if not any(x.lstrip().startswith(m) for x in todas[inicio:inicio + 2000])), None)
        comentadas = [x for x in todas[:inicio] if comentario and x.lstrip().startswith(comentario)]
        antes = [x for x in todas[:inicio] if x not in comentadas]
        i_nomes, nomes = None, None
        for i, x in enumerate(antes):
            nomes = _nomes_de(F.nomes_da_linha(x, sep), k)
            if nomes:
                i_nomes = i
                break
        nomes = nomes or _nomes_em_outro_lugar(antes, comentadas, sep, k, dados)
        achadas.append((len(dados), nome != "espacos", k, Estrutura(
            separador=nome, comentario=comentario, linha_dos_nomes=i_nomes,
            linhas_depois=len(antes) if i_nomes is None else len(antes) - i_nomes - 1,
            nomes=nomes or [f"c{j}" for j in range(k)], dados=pd.DataFrame(dados), com_nomes=bool(nomes))))
    # poucas linhas a mais não valem: num arquivo por TAB, os espaços da data também "explicam" tudo
    mais = max((x[0] for x in achadas), default=0)
    achadas.sort(key=lambda x: (x[0] >= 0.95 * mais, x[1], x[0], x[2]), reverse=True)
    return [e for *_, e in achadas]


# --------------------------------------------------------------------------
# 2. colunas: pela física (RD-80) ou, sem chuva, pelos nomes
# --------------------------------------------------------------------------

def _decimal(df: pd.DataFrame, separador: str) -> str:
    if separador == ",":
        return "."
    texto = df.head(400).stack()
    virgula = texto.str.fullmatch(r"[-+]?\d+,\d+").sum()
    ponto = texto.str.fullmatch(r"[-+]?\d+\.\d+").sum()
    return "," if virgula > ponto else "."


def colunas_pela_fisica(numeros: np.ndarray, livres: list[int], const: dict,
                        passo: float) -> tuple[dict, str] | None:
    """Acha as 20 colunas de contagem e o RI pela conta da chuva, e daí RA, RAT e Interval.
    Devolve ({papel: índice ou lista de índices}, explicação); None se nada bate ou se há
    chuva de menos para decidir. Sem uma coluna em mm/h, serve uma proporcional à chuva (mm no
    intervalo, mm/min): aí as contagens saem sem o RI."""
    D3 = np.asarray(const["drop_mean_diam"], float) ** 3
    n_classes = len(D3)
    fator = (np.pi / 6.0) * 3.6e-3 / (float(const["sensor_area"]) * passo)
    # os minutos sem medição (NAN, -9999) não entram na conta
    X = numeros[np.isfinite(numeros[:, livres]).mean(axis=1) > 0.7] if livres else numeros
    if len(X) < 5:
        return None
    with np.errstate(invalid="ignore"):
        inteira = np.isfinite(X).all(axis=0) & (X >= 0).all(axis=0) & (X == np.round(X)).all(axis=0)
        finita = np.isfinite(X).mean(axis=0) > 0.99
        # num dia seco, colunas que não são gota nem chuva batem entre si: o número do registro anda de um em
        # um, a duração é sempre a mesma e o acumulado nunca diminui
        passos = np.diff(X, axis=0)
        contador = {j for j in livres if finita[j] and np.median(passos[:, j]) != 0
                    and np.mean(passos[:, j] == np.median(passos[:, j])) > 0.95}
        contador |= {j for j in livres if finita[j] and np.median(X[:, j]) != 0 and np.mean(X[:, j] == np.median(X[:, j])) > 0.95}
        acumulado = {j for j in livres if finita[j] and len(X) >= 60 and (passos[:, j] >= 0).all()}
    # a duração do intervalo: a coluna que vale o passo quase sempre
    intervalos = [j for j in livres if inteira[j] and abs(np.median(X[:, j]) - passo) <= 1
                  and np.mean(np.abs(X[:, j] - passo) <= 1) > 0.9]
    dur = X[:, intervalos[0]] if intervalos else np.full(len(X), passo)
    dur = np.where(dur > 0, dur, passo)
    achados, parecidos = [], []
    for i in range(len(livres) - n_classes + 1):
        janela = livres[i:i + n_classes]
        if janela[-1] - janela[0] != n_classes - 1 or not inteira[janela].all() or contador & set(janela):
            continue
        for ordem in (janela, janela[::-1]):               # da menor classe para a maior, ou ao contrário
            calc = fator * (X[:, ordem] * D3).sum(axis=1) * passo / dur
            for j in livres:
                if j in janela or not finita[j] or j in intervalos or j in contador | acumulado:
                    continue
                ri = X[:, j]
                ok = np.isfinite(ri) & (ri > 0.1) & (calc > 0.1)
                if ok.sum() >= 5:
                    razao = float(np.median(calc[ok] / ri[ok]))
                    varia = ri[ok].std() > 0 and calc[ok].std() > 0
                    corr = float(np.corrcoef(calc[ok], ri[ok])[0, 1]) if varia else 0.0
                    if abs(razao - 1) <= 0.05 and corr >= 0.98:
                        achados.append((abs(razao - 1) + 1 - corr, ordem, j, razao, corr, int(ok.sum())))
                        continue
                ok = np.isfinite(ri) & (ri > 0.02) & (calc > 0.1)
                if ok.sum() >= 5:
                    r = calc[ok] / ri[ok]
                    razao, dispersao = float(np.median(r)), float(np.median(np.abs(r / np.median(r) - 1)))
                    if dispersao <= 0.01:                  # a janela errada varia com o tamanho das gotas
                        parecidos.append((dispersao, ordem, j, razao, 1 - dispersao, int(ok.sum())))
    # a chuva em outra unidade: mm no intervalo, mm/min, mm/s, m/s, décimos ou centésimos de mm/h, pol/h
    fatores = (3600.0 / passo, 60.0, 3600.0, 3.6e6, 0.1, 0.01, 25.4)
    parecidos = [x for x in parecidos if x[5] >= 10 and any(abs(x[3] / f - 1) <= 0.01 for f in fatores)]
    if not achados and not parecidos:
        return None
    achados = achados or parecidos
    achados.sort(key=lambda x: x[0])
    _, contagens, j_ri, razao, corr, n = achados[0]
    papeis: dict = {"contagens": contagens}
    em_mm_h = abs(razao - 1) <= 0.05
    if em_mm_h:
        papeis["RI"] = j_ri
    if intervalos:
        papeis["Interval"] = intervalos[0]
    resto = [j for j in livres if j not in contagens and (j != j_ri or not em_mm_h) and j not in intervalos and finita[j]]
    ri = np.nan_to_num(X[:, j_ri]) if em_mm_h else fator * (X[:, contagens] * D3).sum(axis=1) * passo / dur
    ra = ri * dur / 3600.0
    for j in resto:                                       # RA: a chuva do intervalo
        if ra.sum() > 0 and np.abs(X[:, j] - ra).max() <= max(2e-3, 0.02 * ra.max()) \
                and abs(np.nansum(X[:, j]) / ra.sum() - 1) < 0.05:
            papeis["RA"] = j
            break
    for j in resto:                                       # RAT: o acumulado, que só cresce
        if j == papeis.get("RA"):
            continue
        d = np.diff(X[:, j])
        if (d >= -1e-6).mean() > 0.999 and ra.sum() > 0 and \
                abs(d[d > 0].sum() / ra[1:].sum() - 1) < 0.05 and np.corrcoef(d, ra[1:])[0, 1] > 0.9:
            papeis["RAT"] = j
            break
    if em_mm_h:
        return papeis, (f"a chuva calculada das contagens bate com ela em {n} minutos (razão "
                        f"{razao:.3f}, correlação {corr:.4f})")
    return papeis, (f"a chuva calculada das contagens é proporcional à coluna {j_ri + 1} em {n} registros "
                    f"({razao:.4g} mm/h para cada unidade dela)")


MAIS_NOMES = {"RI": ["r", "rr", "taxa", "taxadechuva", "i", "intensity", "rainrate", "rrate", "precipitationrate"],
              "Interval": ["inttime", "tint", "secs", "integrationtime", "sampleinterval", "integracaos"],
              "RAT": ["sumra", "raintotal", "raintot", "acumulado", "accum", "psum", "rainaccum"],
              "RA": ["rainmm", "amount", "p", "precip", "rainfall"], "Status": ["stat", "situacao", "st"]}


def colunas_pelos_nomes(nomes: list[str], livres: list[int], numeros: np.ndarray, const: dict,
                        passo: float, textos: pd.DataFrame | None = None) -> dict | None:
    """As 20 contagens quando não choveu: numeradas de 1 a 20, com o diâmetro no nome ou, sem nomes, as
    únicas 20 colunas inteiras seguidas. O resto, pelos nomes de sempre."""
    diam = np.asarray(const["drop_mean_diam"], float)
    n = len(diam)
    with np.errstate(invalid="ignore"):
        inteira = {j for j in livres if np.isfinite(numeros[:, j]).any()
                   and np.nanmin(numeros[:, j]) >= 0 and np.nanmax(np.abs(numeros[:, j] - np.round(numeros[:, j]))) == 0}
    if textos is not None:                            # 0.0000 é uma taxa seca, e não uma contagem
        inteira -= {j for j in inteira if textos[j].head(400).str.fullmatch(r"\d+[.,]\d{2,}").mean() > 0.5}
    grupos: dict[str, dict[int, int]] = {}
    for j in livres:
        m = re.fullmatch(r"(.*?)[\s_\-(\[.]*0*(\d+)[)\]]?", nomes[j].strip())
        if m and j in inteira and not re.fullmatch(r"c\d+", nomes[j]):
            grupos.setdefault(m[1].strip().lower(), {})[int(m[2])] = j
    certos = [g for g in grupos.values() if all(i in g for i in range(1, n + 1))]
    if len(certos) == 1:
        contagens = [certos[0][i] for i in range(1, n + 1)]
    else:
        achadas: dict[int, int] = {}
        for j in livres:                              # D_0.359, 0.455: o diâmetro médio da classe
            m = re.search(r"(\d+[.,]\d+)\D*$", nomes[j])
            if m and j in inteira:
                d = float(m[1].replace(",", "."))
                i = int(np.argmin(np.abs(diam - d)))
                if abs(diam[i] - d) <= 0.02 * d:
                    achadas[i] = j
        if len(achadas) == n:
            contagens = [achadas[i] for i in range(n)]
        else:
            seguidas, atual = [], []
            for j in sorted(livres):
                atual = [*atual, j] if j in inteira and (not atual or j == atual[-1] + 1) else [j] if j in inteira else []
                if atual and (j + 1 not in inteira or j + 1 not in livres):
                    seguidas.append(atual)
            def sobra(j: int) -> bool:                # a duração do intervalo ou o número do registro, ao lado
                x = numeros[:, j][np.isfinite(numeros[:, j])]
                return bool(len(x) > 2 and ((x == passo).all() or (np.diff(x) == 1).all()))

            seguidas = [x[1:] if len(x) == n + 1 and sobra(x[0]) else x[:-1] if len(x) == n + 1 and sobra(x[-1]) else x
                        for x in seguidas]
            seguidas = [x for x in seguidas if len(x) == n]
            if len(seguidas) != 1 or any(not re.fullmatch(r"c\d+", nomes[j]) for j in seguidas[0]):
                return None
            contagens = seguidas[0]
    papeis: dict = {"contagens": contagens}
    chaves = {j: _chave(nomes[j]) for j in livres if j not in contagens}
    for papel, sinonimos in SINONIMOS.items():
        serve = [j for j, k in chaves.items() if k in sinonimos or k in MAIS_NOMES.get(papel, [])]
        if len(serve) == 1:
            papeis[papel] = serve[0]
    if "Interval" in papeis:                          # o nome diz, mas o valor tem de ser uma duração
        x = numeros[:, papeis["Interval"]]
        if not (np.isfinite(x).any() and 1 <= np.nanmedian(x) <= 3600):
            del papeis["Interval"]
    return papeis


# --------------------------------------------------------------------------
# tudo junto
# --------------------------------------------------------------------------

def _nome_ou_intervalo(nomes: list[str]):
    faixa = f"{nomes[0]}..{nomes[-1]}"
    return faixa if F.expandir_intervalo(faixa) == nomes else nomes


def _tabelas(L: dict, arquivos: list[Path]) -> list[T.Tabela] | None:
    """Os arquivos divididos em colunas com a mesma leitura; None se algum não se divide assim."""
    saida = []
    for a in arquivos:
        texto = F._texto(a, L["codificacao"])
        linhas = F._linhas_uteis(texto, L["comentario"])
        inicio = F._primeira_de_dados(L)
        if len(linhas) <= inicio:
            continue
        try:
            df, _ = F.tabela_bruta(L, a, linhas)
        except F.FichaInvalida:
            return None
        df = df.copy()
        df.columns = range(df.shape[1])
        df = df.apply(lambda c: c.str.strip())
        # o cabeçalho que o logger repetiu no meio não é dado
        letras = sum(df[j].str.contains(r"[A-Za-z]{2}", regex=True).to_numpy(int) for j in df.columns[:6])
        estranhas = np.flatnonzero(letras > np.median(letras))
        fora = [i for i in estranhas if not F.parece_dado(list(df.iloc[i]))] if len(estranhas) <= max(20, len(df) // 50) else []
        if fora:
            df = df.drop(index=df.index[fora]).reset_index(drop=True)
        saida.append(T.Tabela(a.name, df, F.cabecalho_de(texto, linhas, inicio)))
    return saida or None


def _amostra(arquivos: list[Path], n: int = T.MAX_TABELAS) -> list[Path]:
    """Os arquivos que decidem o formato: os maiores, e uma sequência, para ver a virada de um para o outro."""
    cheios = [Path(a) for a in arquivos if Path(a).stat().st_size]
    if len(cheios) <= n:
        return cheios
    maiores = set(sorted(cheios, key=lambda a: -a.stat().st_size)[:n // 4])
    return [a for i, a in enumerate(cheios) if a in maiores or i < n // 2 or i >= len(cheios) - n // 4]


def _candidatas(ficha: dict, arquivos: list[Path], rec: F.Receita, const: dict, fuso: str, marca: str, ordem: str | None = None):
    """As fichas que os arquivos sustentam, da mais provável para a menos: (ficha, porquê, conferida
    pela física)."""
    L0 = ficha.get("leitura") if isinstance(ficha.get("leitura"), dict) else {}
    t0 = L0.get("tempo") if isinstance(L0.get("tempo"), dict) else {}
    codificacao = L0.get("codificacao") or "utf-8"
    amostra = _amostra(arquivos)
    if not amostra:
        return
    maior = _maiores(amostra, 1)[0]
    try:
        texto = F._texto(maior, codificacao)
    except LookupError:                               # codificação inventada
        codificacao, texto = "utf-8", F._texto(maior, "utf-8")
    if rec.nome == "rd80" and gotas.e_gotas(texto):
        yield ({"aparelho": rec.nome, "leitura": {"formato": "gotas", "codificacao": codificacao,
                                                  "tempo": {"fuso": fuso, "marca": marca}}},
               ["é o dado cru do RD-80: uma linha a cada poucos segundos, com um código por gota; as gotas são "
                "somadas nas 20 classes da tabela do fabricante"], True)
        return
    proporcionais, pelos_nomes = [], []
    for e in estruturas(texto, minimo=len(rec.contagens) + 1):
        tabelas = _tabelas(e.leitura(codificacao), [maior, *[a for a in amostra if a != maior]])
        if tabelas is None:
            continue
        achados = T.descobrir(tabelas, e.nomes, t0.get("formato"), ordem)
        if not achados:
            continue
        tabelas.sort(key=lambda t: -len(t.dados))
        decimal = _decimal(e.dados, e.separador)
        ausentes = L0.get("ausentes") or detectar_ausentes(e.dados.to_numpy().tolist())
        matrizes = {}
        for a in achados[:4]:
            if a.saltos > achados[0].saltos and a is not achados[0]:
                break                                 # o relógio anda pior: só a melhor leitura vale
            livres = [j for j in e.dados.columns if j not in a.colunas]
            papeis, porque = None, ""
            for i, tab in enumerate(tabelas[:5]):     # um arquivo sem chuva não decide: tenta o seguinte
                if i not in matrizes:
                    matrizes[i] = np.column_stack([F._numero(tab.dados[j], decimal, ausentes).to_numpy(float)
                                                   for j in tab.dados.columns])
                fisica = colunas_pela_fisica(matrizes[i], livres, const, a.passo)
                if fisica:
                    papeis, porque = fisica
                    break
            conferida = papeis is not None
            if conferida and e.com_nomes:             # a física vale, mas os nomes podem dizer outra coisa
                dizem = colunas_pelos_nomes(e.nomes, livres, matrizes[0], const, a.passo, tabelas[0].dados)
                if dizem and dizem["contagens"] != papeis["contagens"]:
                    porque += f"; {OS_NOMES_DISCORDAM}: {F._resumo([e.nomes[j] for j in dizem['contagens']], 2)}"
            if papeis is None:
                papeis = colunas_pelos_nomes(e.nomes, livres, matrizes[0], const, a.passo, tabelas[0].dados)
                if papeis is None:
                    continue
            pronta = _montar(e, a, papeis, porque, conferida, codificacao, decimal, ausentes, rec, const, fuso, marca, t0)
            if conferida and "RI" in papeis:
                yield *pronta, True
            else:
                (proporcionais if conferida else pelos_nomes).append(pronta)
    for ficha_nova, notas in proporcionais:
        yield ficha_nova, notas, True
    for ficha_nova, notas in pelos_nomes:
        yield ficha_nova, notas, False


def _montar(e: Estrutura, a: T.Achado, papeis: dict, porque: str, conferida: bool, codificacao: str, decimal: str,
            ausentes: list, rec: F.Receita, const: dict, fuso: str, marca: str, t0: dict) -> tuple[dict, list[str]]:
    nomes = list(e.nomes)
    leitura = e.leitura(codificacao, decimal)
    if a.ja_utc:                                      # o texto do horário já diz que é UTC
        fuso = "UTC"
    if a.faixa:                                       # e a faixa já diz o início
        marca = "inicio"
    leitura["tempo"] = {**a.ficha(nomes), "fuso": fuso, "marca": marca}
    leitura["colunas"] = {k: _nome_ou_intervalo([nomes[j] for j in v]) if k == "contagens" else nomes[v]
                          for k, v in papeis.items()}
    if ausentes:
        leitura["ausentes"] = list(ausentes)
    if a.passo != int(const.get("integration_time", 60)):
        leitura["integracao_s"] = a.passo
    cab = (f"nomes na linha {e.linha_dos_nomes}" if e.linha_dos_nomes is not None else
           "nomes tirados do cabeçalho" if e.com_nomes else "sem linha de nomes")
    notas = [f"correção pela física: separador {e.separador!r}, {cab}, {e.linhas_depois} linha(s) entre "
             f"{'os nomes' if e.linha_dos_nomes is not None else 'o começo'} e os dados; tempo em "
             f"{leitura['tempo']['colunas']} como {a.formato!r}"
             + (", início e fim do intervalo" if a.faixa else "")
             + (f", com a data d{'o nome do arquivo' if a.base['de'] == 'nome' else 'o cabeçalho'} ({a.base['formato']!r})"
                if a.base else "")]
    if conferida:
        ri = f", RI em {nomes[papeis['RI']]!r}" if "RI" in papeis else ""
        notas.append(f"contagens em {F._resumo([nomes[j] for j in papeis['contagens']], 2)}{ri}: {porque}")
    else:
        notas.append(f"contagens em {F._resumo([nomes[j] for j in papeis['contagens']], 2)}, "
                     + ("pelos nomes" if e.com_nomes else "as únicas 20 colunas inteiras seguidas")
                     + f": {SEM_FISICA}"
                     + ("" if e.com_nomes else ", inclusive se a 1ª é a das gotas menores"))
    if a.passo != int(const.get("integration_time", 60)):
        notas.append(f"cada registro dura {a.passo} s (as constantes do aparelho dizem {const.get('integration_time', 60)} s)")
    if a.obs:
        notas.append(f"tempo: {a.obs}")
    if t0.get("fuso") not in (None, fuso) or t0.get("marca") not in (None, marca):
        notas.append(f"fuso {t0.get('fuso')!r} e marca {t0.get('marca')!r} lidos como {fuso!r} e {marca!r}")
    return {"aparelho": rec.nome, "leitura": leitura}, notas


# o que o modelo escreve no lugar do nome da IANA e de inicio/fim
FUSOS = {"gmt": "UTC", "z": "UTC", "utc": "UTC", "brasilia": "America/Sao_Paulo", "brt": "America/Sao_Paulo",
         "sao paulo": "America/Sao_Paulo", "manaus": "America/Manaus", "amazonas": "America/Manaus"}
FINS = ("fim", "final", "end", "termino")
INICIOS = ("inicio", "comeco", "start", "begin")


def _simples(x) -> str:
    return unicodedata.normalize("NFKD", str(x)).encode("ascii", "ignore").decode().strip().lower().replace("_", " ")


def fuso_e_marca(tempo: dict | None) -> tuple[str, str] | None:
    """O fuso e a marca de uma ficha, que só a descrição diz: o arquivo não serve para
    corrigi-los. "UTC-4" e "Brasília" têm uma leitura só; o que não dá para entender devolve
    None, e a ficha volta ao modelo em vez de virar UTC calada."""
    tempo = tempo if isinstance(tempo, dict) else {}
    fuso, marca = tempo.get("fuso") or "UTC", tempo.get("marca") or "inicio"
    simples = _simples(fuso)
    achado = re.fullmatch(r"(?:utc|gmt)?\s*([-+])\s*0?(\d{1,2})(?::?00)?", str(fuso).lower().replace("\u2212", "-").strip())
    if achado:                                        # na IANA o sinal é ao contrário
        horas = int(achado[2])
        fuso = f"Etc/GMT{'+' if achado[1] == '-' else '-'}{horas}" if horas else "UTC"
    else:
        fuso = FUSOS.get(simples, str(fuso))
    try:
        pd.Timestamp("2024-01-01").tz_localize(fuso)
    except Exception:                                 # noqa: BLE001 - nome que não é da IANA
        return None
    m = _simples(marca)
    marca = "fim" if m.startswith(FINS) else "inicio" if m.startswith(INICIOS) else None
    return (fuso, marca) if marca else None


def _maiores(arquivos, n: int) -> list[Path]:
    """Os maiores primeiro: têm mais minutos, e mais chance de chuva."""
    return sorted((Path(a) for a in arquivos), key=lambda a: -a.stat().st_size)[:n]


def reparar(ficha: dict, arquivos: list[Path], rec: F.Receita, const: dict,
            ordem: str | None = None) -> tuple[dict, list[str]] | None:
    """Uma ficha que passa na leitura, na prévia e na coerência em TODOS os arquivos, com o
    que mudou; None se não há."""
    if rec.nome not in C.COERENCIA or not rec.contagens:
        return None                                   # sem a física para conferir, seria adivinhar
    lidos = fuso_e_marca((ficha.get("leitura") if isinstance(ficha.get("leitura"), dict) else {}).get("tempo"))
    if lidos is None:
        return None
    for nova, notas, _ in _candidatas(ficha, [Path(a) for a in arquivos], rec, const, *lidos, ordem):
        if C.conferir_leitura(nova, list(arquivos), rec, const)[0] is None:
            return deepcopy(nova), notas
    return None


def por_que_nao(arquivos: list[Path], rec: F.Receita, const: dict) -> str:
    """O que faltou para achar uma ficha, em palavras que digam a uma pessoa o que mandar."""
    cheios = _maiores([a for a in arquivos if Path(a).stat().st_size], 1)
    if not cheios or not rec.contagens:
        return ""
    achadas = estruturas(F._texto(cheios[0], "utf-8"), minimo=len(rec.contagens) + 1)
    if not achadas:
        return (f"{cheios[0].name}: nenhum separador divide os dados em linhas de pelo menos {len(rec.contagens) + 1} colunas iguais "
                f"(o horário e as {len(rec.contagens)} contagens); confira se é o arquivo dos dados")
    e = achadas[0]
    tabelas = _tabelas(e.leitura(), _amostra(arquivos)) or []
    achados = T.descobrir(tabelas, e.nomes)
    if not achados:
        return (f"dividi os dados em {len(e.nomes)} colunas (separador {e.separador!r}), mas nenhuma leitura da data e da hora, "
                "nem com o nome do arquivo ou o cabeçalho, faz o relógio andar de passo em passo; diga na descrição como elas estão")
    return (f"achei a data e a hora ({achados[0].formato!r}), mas não quais colunas são as {len(rec.contagens)} contagens: os nomes não "
            "dizem e falta chuva para a física conferir; mande junto um arquivo com chuva")


def conferir_sem_ri(ficha: dict, arquivos: list[Path], rec: F.Receita, const: dict,
                    max_arquivos: int = 5) -> tuple[str | None, str | None]:
    """Coerência de uma ficha que não aponta a coluna RI: (problema, aviso). Alguma coluna do
    arquivo pode ser o RI mesmo assim. Se 20 outras colunas batem com ela, e não as da ficha,
    as contagens estão trocadas: sem esta conferência, a ficha passaria errada."""
    f = F.normalizar(ficha)
    if f["leitura"].get("formato") == "gotas":
        return None, None                              # a tabela de canais é a do fabricante
    L, cols = f["leitura"], f["leitura"]["colunas"]
    passo = float(F.constantes(f, const).get("integration_time", 60))
    lista = cols.get("contagens")
    lista = F.expandir_intervalo(lista) if isinstance(lista, str) else [str(x) for x in lista or []]
    for arquivo in _maiores(arquivos, max_arquivos):
        if arquivo.stat().st_size == 0:
            continue
        df, nomes = F.tabela_bruta(L, arquivo)
        if len(df) < 5:
            continue
        df = df.head(MAX_LINHAS)
        numeros = np.column_stack([F._numero(df.iloc[:, j], L["decimal"], L.get("ausentes")).to_numpy(float)
                                   for j in range(len(nomes))])
        tempo = {F._achar(c, nomes) for c in f["leitura"]["tempo"]["colunas"]}
        fisica = colunas_pela_fisica(numeros, [j for j, n in enumerate(nomes) if n not in tempo], const, passo)
        if fisica is None:
            continue
        papeis, porque = fisica
        certas = [nomes[j] for j in papeis["contagens"]]
        if "RI" not in papeis:                        # só uma coluna proporcional à chuva
            if certas == [F._achar(str(n), nomes) for n in lista or []]:
                return None, porque
            return (f"as contagens apontadas ({F._resumo(lista or [], 2)}) não batem com a chuva do arquivo; as de "
                    f"{F._resumo(certas, 2)} batem ({porque}): corrija 'contagens'"), None
        ri = nomes[papeis["RI"]]
        if certas == [F._achar(str(n), nomes) for n in lista or []]:
            return None, f"a coluna {ri!r} é o RI do aparelho ({porque}); a ficha não a apontava"
        return (f"as contagens apontadas ({F._resumo(lista or [], 2)}) não batem com nenhuma coluna de chuva do "
                f"arquivo; as de {F._resumo(certas, 2)} batem com {ri!r}, que é o RI ({porque}): corrija "
                "'contagens' e aponte o RI"), None
    return None, None
