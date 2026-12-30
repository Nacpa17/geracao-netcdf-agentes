"""O que é um arquivo de aparelho desconhecido, antes de qualquer ficha.

Três perguntas, respondidas só com o arquivo:

1. **É uma série no tempo?** As fichas descrevem uma tabela em texto, com um valor por coluna e por horário. Um binário,
   um perfil, um espectro, uma linha por sensor ou um balão que sobe precisam de código próprio. `NaoServe` diz qual é o
   caso e o que fazer, em vez de tentar e entregar outra coisa.
2. **Onde está a tabela e o que é cada coluna?** `achar_tabela` procura o maior bloco de linhas iguais, com qualquer
   cabeçalho em volta. `interpretar` tira do nome a unidade ("Temp, °C", "P [hPa]", "Humidity_%") e a estatística (média,
   mínimo, instantâneo), porque um mesmo sensor aparece em várias colunas e só uma é a média.
3. **O que só os números dizem?** Se a chuva é acumulada, se cada linha é um evento, se 999 é falta de medição, em que
   unidade está a pressão e, pelo sol, em que fuso está o relógio.
"""
from __future__ import annotations

import math
import re
import unicodedata
import zoneinfo
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from geracao_netcdf import fisica_ficha as FF, tempo as T
from geracao_netcdf.ficha import UNIDADE_NA_CELULA, conteudo, nomear, nomes_da_linha, poucas

# --------------------------------------------------------------------------
# 1. é uma tabela no tempo?
# --------------------------------------------------------------------------

ASSINATURAS = ((b"\x89HDF", "NetCDF-4 ou HDF5"), (b"CDF\x01", "NetCDF"), (b"CDF\x02", "NetCDF"), (b"CDF\x05", "NetCDF"), (b"PK\x03\x04", "zip ou planilha do Excel"),
               (b"\xd0\xcf\x11\xe0", "planilha antiga do Excel"), (b"7z\xbc\xaf", "7z"), (b"Rar!", "rar"), (b"%PDF", "PDF"), (b"\x89PNG", "imagem"), (b"\xff\xd8\xff", "imagem"),
               (b"BUFR", "BUFR"), (b"GRIB", "GRIB"))
CODIGO_PROPRIO = "Precisa de código próprio, como o ceilômetro e o radar de chuva"


class NaoServe(ValueError):
    """O arquivo não é uma tabela no tempo. A mensagem diz o que ele é e o que fazer."""


def binario(arquivo: str | Path) -> str | None:
    """O formato, se o arquivo não é texto."""
    dados = conteudo(arquivo)[:4096]
    for inicio, nome in ASSINATURAS:
        if dados.startswith(inicio):
            return nome
    if not dados or dados[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return None
    return "um formato binário" if sum(b < 7 or 13 < b < 27 for b in dados.replace(b"\x00" * 16, b"")) > 0.05 * len(dados) else None


NUMERO = re.compile(r"[-+]?(?:\d+(?:[.,]\d+)*|[.,]\d+)(?:[eE][-+]?\d+)?%?")
HORARIO = re.compile(r"(?=.*\d)[\d:/.\-T Zz+]*[:/\-][\d:/.\-T Zz+]*(?: ?(?:[AaPp]\.?[Mm]?\.?|UTC|GMT))?")
FALTA = {"nan", "na", "n/a", "null", "none", "-", "--", "---", "no answer", "no data", "inf", "-inf", "mm", "///", "*", "#n/a", "nodata", "missing", "m"}


def _e_dado(campo: str) -> bool:
    c = campo.strip()
    return bool(NUMERO.fullmatch(c) or HORARIO.fullmatch(c) or c.lower() in FALTA or len(c) < 30 and re.search(r"\d", c) and T.UM_MES.search(c))


def _linha_de_dado(campos: list[str]) -> bool:
    cheios = [c for c in campos if c.strip()]
    if len(cheios) == 1 and len(campos) >= 3:         # o horário e o resto em branco: o registrador ligado, sem o sensor
        return bool(re.search(r"\d[:\-/.]\d", cheios[0]) and HORARIO.fullmatch(cheios[0].strip()))
    return len(cheios) >= 2 and sum(map(_e_dado, cheios)) >= 0.5 * len(cheios) and any(re.search(r"\d", c) for c in cheios)


@dataclass
class Tabela:
    """Onde está a tabela dentro do arquivo. As linhas são contadas sem as vazias."""
    separador: str
    largura: int
    primeira: int                                   # a primeira linha de dados
    linha_dos_nomes: int | None                     # None: sem nomes, ou nomes que o leitor não tira de uma linha só
    nomes: list[str]
    tem_nomes: bool
    unidades: list[str]
    processamento: list[str]                        # "Avg", "Smp", "Max"..., se há uma linha só com isso
    dados: pd.DataFrame                             # as linhas da tabela, como texto, com as colunas 0, 1, 2...
    cabecalho: list[str]
    de_fora: int                                    # linhas depois da primeira com outro número de campos
    aviso: str = ""                                 # o que se supôs para dar nome às colunas


SEPARADORES = (("\t", "\t"), (";", ";"), (",", ","), ("|", "|"), ("espacos", r"\s+"))
CONHECIDAS_UNIDADES = {b for a in FF.CONVERSOES for b in a} | set(FF.SINONIMOS.values())
UNIDADES_DE_DATA = {"ts", "rn", "yr", "mo", "dy", "hr", "mn", "yyyy", "yy", "mm", "dd", "hh", "utc", "local", "degt", "sec", "min", "hhmm", "aaaa", "h", "unitless", "none", "-", "n/a", "na"}


def _so_unidades(campos: list[str]) -> bool:
    """Uma linha de unidades: quase tudo o que está escrito é unidade, e uma linha de nomes nunca é."""
    cheios = [c.strip(" #()[]") for c in campos if c.strip(" #()[]")]
    return bool(cheios) and sum(FF.unidade(c) in CONHECIDAS_UNIDADES or c.lower() in UNIDADES_DE_DATA for c in cheios) >= 0.6 * len(cheios)


def _de_letras(campos: list[str]) -> bool:
    cheios = [c for c in campos if c.strip()]
    return len(cheios) > 0 and sum(bool(re.search(r"[A-Za-zÀ-ÿ%°]", c)) for c in cheios) >= 0.5 * len(cheios)


def _sem_a_sobra(campos: list[list[str]], dado: list[bool]) -> list[list[str]]:
    """Umas linhas de dados com o separador sobrando no fim e outras sem: é a mesma tabela, com a largura das que não têm."""
    com = Counter(len(c) for c, d in zip(campos, dado) if d and not c[-1].strip())
    sem = Counter(len(c) + 1 for c, d in zip(campos, dado) if d and c[-1].strip())
    larguras = {n for n in com if sem[n]}
    return [c[:-1] if d and len(c) in larguras and not c[-1].strip() else c for c, d in zip(campos, dado)] if larguras else campos


def _primeira_linha(campos: list[list[str]], certo: list[bool]) -> int:
    """A primeira linha de dados: a que abre cinco seguidas ("Serial Number,2635257", no cabeçalho, também parece dado), ou uma de antes com a mesma
    forma, se entre as duas só há lixo, e não uma linha de nomes."""
    p = next((i for i in range(len(certo) - 4) if all(certo[i:i + 5])), certo.index(True))

    def forma(i: int) -> str:
        return re.sub(r"-?\d+(?:\.\d+)?", "9", " ".join(x.strip() for x in campos[i][:2]))
    for i in range(p - 1, max(-1, p - 8), -1):
        if certo[i] and forma(i) == forma(p):
            p = i
        elif _de_letras(campos[i]) and len(campos[i]) >= len(campos[p]) - 1:
            break
    return p


def achar_tabela(linhas: list[str], maximo: int = 20000) -> Tabela:
    linhas = linhas[:maximo]
    melhor = None
    for nome, sep in SEPARADORES:
        campos = [nomes_da_linha(x, sep) for x in linhas]
        dado = [_linha_de_dado(c) for c in campos]
        if nome != "espacos":
            campos = _sem_a_sobra(campos, dado)
        conta = Counter(len(c) for c, d in zip(campos, dado) if d)
        if not conta:
            continue
        largura, vezes = conta.most_common(1)[0]
        # o espaço também parte a data da hora e os nomes compridos: só vale quando nenhum separador de verdade serve
        if melhor is None or vezes > (2.0 if nome == "espacos" else 1.1) * melhor[0] or nome != "espacos" and vezes >= 0.9 * melhor[0] and largura > melhor[1]:
            melhor = (vezes, largura, nome, sep, campos, dado, conta)
    if melhor is None or melhor[0] < 5:
        raise NaoServe("não achei uma tabela no arquivo: nenhum separador divide pelo menos 5 linhas em colunas iguais de números e datas")
    vezes, largura, nome, sep, campos, dado, conta = melhor
    outras = {n: v for n, v in conta.items() if n != largura and v >= max(20, 0.1 * vezes)}
    if outras:
        raise NaoServe(f"as linhas não têm todas o mesmo número de campos: umas têm {largura} e outras, {', '.join(map(str, sorted(outras)))}. Ou são de tipos diferentes, cada um com as suas colunas, ou há "
                       f"separadores soltos no meio dos textos; ler tudo como uma tabela trocaria uma medida pela outra. {CODIGO_PROPRIO}")
    certo = [d and len(c) == largura for c, d in zip(campos, dado)]
    primeira = _primeira_linha(campos, certo)
    dados = pd.DataFrame([c for c, ok in zip(campos[primeira:], certo[primeira:]) if ok], dtype=str)
    for j in range(min(largura, 12)):                 # "Average,24.1,80" no fim: uma linha de resumo, e não de medida
        if T._parece_tempo(dados[j]) and (sem := ~dados[j].str.contains(r"\d")).any() and poucas(int(sem.sum()), len(dados)):
            dados = dados[~sem].reset_index(drop=True)
    linha, nomes, unidades, processamento = _nomes_e_unidades(campos, linhas, primeira, largura, dados)
    aviso = ""
    if nomes is None and primeira and (com_sobra := _nomes_com_sobra(campos[primeira - 1], dados)):
        nomes, aviso = com_sobra
    if nomes is not None and linha is None:           # um cabeçalho de muitas linhas: "lat" só está na primeira
        de_cima = [c for c in campos[max(0, primeira - 15):primeira] if len(c) == largura]
        nomes = [next((c[j].strip() for c in de_cima if 0 < len(c[j].strip()) <= 40 and _de_letras([c[j]])), n) if re.fullmatch(rf"c{j}", n) else n for j, n in enumerate(nomes)]
        nomes = nomear(nomes) if len(set(nomes)) < len(nomes) else nomes
    return Tabela(nome, largura, primeira, linha, nomes or [f"c{j}" for j in range(largura)], nomes is not None, unidades, processamento, dados, linhas[:primeira],
                  int(len(campos) - primeira - sum(certo[primeira:])), aviso)


def _so_processamento(campos: list[str]) -> bool:
    """A linha do TOA5 que diz o que cada coluna é: Avg, Smp, Max, Tot, WVc..."""
    cheios = [_simples(c) for c in campos if c.strip()]
    return len(cheios) >= 2 and sum(any(c in xs for xs in ESTATISTICAS.values()) for c in cheios) >= 0.8 * len(cheios)


def _nomes_e_unidades(campos: list[list[str]], linhas: list[str], primeira: int, largura: int, dados: pd.DataFrame) -> tuple[int | None, list[str] | None, list[str], list[str]]:
    """(a linha dos nomes, se o leitor pode usá-la como está; os nomes; as unidades; o processamento), subindo a partir da primeira linha de dados."""
    unidades, processamento, nomes, linha = [""] * largura, [], None, None
    for i in range(primeira - 1, max(-1, primeira - 8), -1):
        c = campos[i]
        if re.fullmatch(r"[\s\-=_*+|#;,]*", linhas[i]) or len(c) >= 3 and all(re.fullmatch(r"\d{1,3}[sdnf]", x.strip()) for x in c):    # um traço, ou o tamanho de cada campo ("5s 20d 14n")
            continue
        if nomes is None and largura >= 4 and len(c) == largura and sum(bool(x.strip()) for x in c) == 1:       # "phenomenonTime,,,,": só o nome do horário, embaixo dos outros
            continue
        sobra = len(c) == largura + 1 and not c[-1]   # o separador que sobra no fim da linha
        if sobra:
            c = c[:largura]
        elif nomes is None and len(c) == largura - 1 and _de_letras(c) and (dados[largura - 1].str.strip() == "").all():       # sobra nos dados, e não nos nomes
            return None, nomear([*c, ""]), unidades, processamento
        elif nomes is None and len(c) == largura - 1 and _de_letras(c) and _contador(dados[0]):       # o R não dá nome ao número da linha
            return None, nomear(["", *c]), unidades, processamento
        if nomes is None and len(c) == largura - 1 and _de_letras(c) and largura >= 3 and dados[0].map(lambda x: bool(re.search(r"[/\-]", x))).all() and \
                dados[1].map(lambda x: ":" in x).all():
            return None, nomear([c[0], f"{c[0]} (2)", *c[1:]]), unidades, processamento       # "TIMESTAMP" é a data e a hora, que o espaço separou
        if len(c) != largura:
            break
        if nomes is None and _so_processamento(c):
            processamento = c
        elif nomes is None and _so_unidades(c):
            unidades = [x.strip(" #()[]") for x in c]
        elif nomes is None and _de_letras(c):
            nomes, linha = c, None if sobra else i
        elif nomes is not None and _de_letras(c) and len(set(nomes)) < len(nomes) and sum(bool(x) for x in c) >= 0.5 * largura:
            # os nomes em mais de uma linha: "Temp" em cima de "Out", "Hi" em cima de "Temp". Sozinha, a de baixo se repete
            for j, n in enumerate(nomes):
                limpo, u = _unidade_no_nome(n)
                if u and not unidades[j]:
                    nomes[j], unidades[j] = limpo, u
            nomes, linha = [" ".join(x for x in (a, b) if x) for a, b in zip(c, nomes)], None
        else:
            break
    # entre os nomes e os dados pode haver o lugar, a altura, o método: a linha dos nomes é a que mais fala de medidas
    acima = [c[:largura] for c in campos[max(0, primeira - 15):primeira] if len(c) == largura or len(c) == largura + 1 and not c[-1].strip()]
    if acima:
        melhor = max(acima, key=_quantas_medidas)
        ja_usada = nomes is not None and all(x.strip() in n for x, n in zip(melhor, nomes))
        if not ja_usada and _quantas_medidas(melhor) >= max(2, _quantas_medidas(nomes or []) + 2):
            de_unidades = max(acima, key=lambda c: sum(FF.unidade(x.strip(" #()[]")) in CONHECIDAS_UNIDADES for x in c))
            tem = [x.strip(" #()[]") if FF.unidade(x.strip(" #()[]")) in CONHECIDAS_UNIDADES else "" for x in de_unidades]
            ditas = [bool(_unidade_no_nome(x)[1]) for x in melhor]
            return None, nomear(_das_outras_linhas(melhor, [c for c in acima if c is not melhor and c is not de_unidades])), ["" if d else u for d, u in zip(ditas, tem)] if sum(map(bool, tem)) >= 2 and de_unidades is not melhor else [""] * largura, processamento
    return linha, nomear(nomes) if nomes is not None else None, unidades, processamento


def _das_outras_linhas(nomes: list[str], outras: list[list[str]]) -> list[str]:
    """Um cabeçalho de muitas linhas: "lat" só está na primeira, e as quatro "water temperature" se separam pela que diz "result" e "resultQuality"."""
    nomes = [x.strip() for x in nomes]
    for j, n in enumerate(nomes):
        nomes[j] = n or next((c[j].strip() for c in outras if 0 < len(c[j].strip()) <= 40), "")
    for n in {x for x in nomes if x and nomes.count(x) > 1}:
        iguais = [j for j, x in enumerate(nomes) if x == n]
        for c in outras:
            ao_lado = [c[j].strip() for j in iguais]
            if len(set(ao_lado)) > 1 and all(len(x) <= 30 for x in ao_lado):
                for j, x in zip(iguais, ao_lado):
                    nomes[j] = f"{nomes[j]} {x}".strip()
    return nomes


def _nomes_com_sobra(c: list[str], dados: pd.DataFrame) -> tuple[list[str], str] | None:
    """A linha dos nomes com mais campos do que as de dados: (os nomes, o que se supôs). None: não dá para saber de quem é cada nome."""
    largura = dados.shape[1]
    c = [x.strip() for x in c]
    nomes = 0
    while nomes < len(c) and re.search(r"[^\W\d_]", c[nomes]) and not _e_dado(c[nomes]):
        nomes += 1
    if not largura < len(c) <= largura + 3 or nomes < 3:
        return None
    com_hora = [bool(dados[j].head(20).map(lambda v: bool(re.search(r"\d[:h]\d", v) and HORARIO.fullmatch(v.strip()))).all()) for j in (0, 1)]
    if len(c) == largura + 1 and re.fullmatch(r"(?i)\W*(?:date|data|fecha|datum|day|dia)\W*", c[0]) and re.fullmatch(r"(?i)\W*(?:time|hora|hour|zeit|uhrzeit|heure)\W*", c[1]) and com_hora[0] and not com_hora[1]:
        return nomear([f"{c[0]} {c[1]}", *c[2:]]), ""                               # "Date,Time" em cima de "2023-01-01 10:00"
    if not com_hora[0] or not re.search(r"(?i)date|time|data|hora|fecha|datum|zeit|stamp|utc", c[0]):
        return None
    if nomes <= largura and not any(re.search(r"[^\W\d_]{2}", x) for x in c[nomes:]):       # "DATE,T,RH,RAW,114,32,2": o que sobra no fim não é nome
        return nomear(c[:nomes] + [""] * (largura - nomes)), f"a linha dos nomes tem {len(c)} campos e as de dados, {largura}: valem os {nomes} nomes do começo, e as outras colunas ficaram sem nome"
    # todos são nomes, e um não tem coluna. Se os do começo casam com os números, falta o último, como leem os outros programas
    casam = [x for x in map(lambda j: _casa(c[j], dados[j]), range(largura)) if x is not None]
    if len(c) == largura + 1 and _de_letras(c) and casam.count(True) >= 3 and all(casam):
        return nomear(c[:largura]), f"a linha dos nomes tem {len(c)} nomes e as de dados, {largura} campos: supus que o último, {c[-1]!r}, é o que ficou sem coluna"
    return None


def _casa(nome: str, coluna: pd.Series) -> bool | None:
    """Se os números cabem na medida que o nome diz, na unidade que ele diz. None: o nome não diz."""
    limpo, u = _unidade_no_nome(nome)
    arm = _o_que_e(_simples(limpo), u)
    if arm not in ("temp_mean", "dew_point_mean", "rh_mean", "atmos_pressure"):
        return None
    para, _, _, vmin, vmax = DAS_MEDIDAS[arm][1:6]
    x = pd.to_numeric(coluna, errors="coerce").dropna()
    x = x.rename(None)
    if len(x) < 5:
        return None
    if not u and arm != "rh_mean":
        if arm != "atmos_pressure":
            return None
        return bool(any(vmin <= x.median() * k <= vmax for k in (1, 0.1, 1e-3)))
    v = FF.CONVERSOES[(u or para, para)](x.quantile([0.1, 0.5, 0.9]))
    return bool(v.between(vmin, vmax).all())


def _quantas_medidas(campos: list[str]) -> int:
    """Quantas células são o nome de uma medida."""
    return sum(bool(_o_que_e(_simples(n := _unidade_no_nome(x)[0]), "")) and not _e_dado(n) for x in campos if x.strip() and len(x) < 80)


def _contador(x: pd.Series) -> bool:
    """1, 2, 3... ou 0, 1, 2...: o número da linha."""
    n = pd.to_numeric(x, errors="coerce")
    return len(n) > 3 and bool(n.notna().all() and (n.diff().iloc[1:] == 1).all())


def _iguais_por_hora(horas: pd.DatetimeIndex) -> int | None:
    """Quantas linhas cada horário tem, se quase todos têm o mesmo número e ele não é 1."""
    vezes = pd.Series(horas).value_counts()
    n = int(vezes.mode().iloc[0])
    return n if n > 1 and (vezes == n).mean() >= 0.8 else None


IDENTIFICA = re.compile(r"\b(?:sensor|name|nome|param\w*|variable|variavel|station|estacao|site|channel|canal|device|probe|node|mac|serial|stid|location|id|units?|unidades?)\b")


def conferir_a_forma(cols: list["Coluna"], dados: pd.DataFrame, horas: pd.DatetimeIndex, numeros: pd.DataFrame) -> None:
    """Levanta NaoServe se a tabela é um perfil, um espectro, uma linha por sensor ou uma medida em movimento."""
    espectro(cols)
    n, repetem = _iguais_por_hora(horas), float(pd.Series(horas).duplicated().mean()) > 0.2
    lugar = _onde(cols, numeros)
    if lugar is not None:
        _um_lugar_so(lugar, horas)
    for c in cols:
        x = dados[c.posicao]
        k = x.nunique()
        if x.map(lambda v: bool(HORARIO.fullmatch(v.strip()))).any():
            continue                                  # outra data, como a do dia local
        if (x.str.strip() == "").mean() > 0.1:
            continue                                  # uma coluna quase vazia não diz de quem é a linha
        por_hora = n is not None and k == n and not x.map(_e_dado).any()
        # 0, 1, 2 que duram horas são um estado; o número de uma estação se alterna, ou repete os horários das outras
        de_origem = x.map(_e_dado).mean() < 0.5 or repetem or float((x != x.shift()).iloc[1:].mean()) > 0.3
        if por_hora or 2 <= k <= 200 and len(x) >= 3 * k and x.value_counts().min() >= 3 and IDENTIFICA.search(_simples(c.nome)) and c.unidade == "" and de_origem:
            exemplos = ", ".join(map(str, x.unique()[:3]))
            raise NaoServe(f"o arquivo tem linhas de {k} origens diferentes, com o nome de cada uma na coluna {c.nome!r} ({exemplos}...): na mesma coluna estão medidas de "
                           f"coisas diferentes. Separe uma origem por arquivo, ou uma coluna para cada sensor. {CODIGO_PROPRIO}")
    if n is not None:
        for c in cols:
            if c.posicao in numeros and numeros[c.posicao].nunique() == n:
                por = pd.Series(numeros[c.posicao].to_numpy()).groupby(horas)
                if por.nunique().eq(n).mean() > 0.8 and n >= 5:
                    raise NaoServe(f"cada horário se repete em {n} linhas, uma para cada valor de {c.nome!r}: é um perfil, com um bloco por horário. {CODIGO_PROPRIO}")
    duracao_h = (horas.max() - horas.min()).total_seconds() / 3600
    for c in cols:
        if c.posicao not in numeros:
            continue
        x = numeros[c.posicao].dropna()
        if len(x) < 20:
            continue
        if (desceu := _desceu_na_agua(c, x, duracao_h)) is not None:
            raise NaoServe(f"a sonda foi descida na água: {c.nome!r} muda {desceu:.1f} m em {duracao_h * 60:.0f} minutos. É um perfil, com cada linha numa profundidade, e não a série de um "
                           f"lugar só; a média de 1 minuto misturaria as profundidades. {CODIGO_PROPRIO}")
        if duracao_h <= 48 and _muda_de_altura(c, x):
            raise NaoServe(f"o aparelho se move: {c.nome!r} vai de {x.min():g} a {x.max():g} {c.unidade} em {duracao_h:.1f} h, como num balão, num avião ou num mergulho. "
                           f"Não é uma estação num lugar só. {CODIGO_PROPRIO}")


def _onde(cols: list["Coluna"], numeros: pd.DataFrame) -> pd.DataFrame | None:
    """Latitude e longitude de cada linha, se o arquivo traz. Palavras inteiras: o calor latente e a onda longa não são lugar."""
    fora = {}
    for eixo, nome, limite in (("lat", r"lat|latitude", 90), ("lon", r"lon|longitude|lng|long", 360)):
        for c in cols:
            if c.posicao in numeros and c.unidade in ("", "degree") and re.fullmatch(rf"(?:\w+ )?(?:{nome})(?: \w+)?", _simples(c.limpo)):
                x = numeros[c.posicao]
                if x.notna().mean() > 0.3 and x.abs().max() <= limite:
                    fora[eixo] = x.to_numpy(float)
                    break
    return pd.DataFrame(fora) if len(fora) == 2 else None


def _um_lugar_so(lugar: pd.DataFrame, horas: pd.DatetimeIndex) -> None:
    """Levanta NaoServe se as linhas são de lugares diferentes ou se o aparelho anda. O GPS de um aparelho parado varia uns metros."""
    vale = lugar.notna().all(axis=1).to_numpy()
    l, h = lugar[vale], horas[vale]
    if len(l) < 20:
        return
    km = np.column_stack([l.lat * 111.2, l.lon * 111.2 * math.cos(math.radians(float(l.lat.median())))])
    faixa = float(np.hypot(*(np.quantile(km, 0.98, axis=0) - np.quantile(km, 0.02, axis=0))))
    if faixa <= 0.3:
        return
    salto = np.hypot(*np.diff(km, axis=0).T)
    entre = np.abs(np.diff(h.to_numpy()) / np.timedelta64(1, "h"))
    if np.median(salto) > 50 and np.median(salto / np.maximum(entre, 1e-3)) > 1500:
        raise NaoServe(f"cada linha é de um lugar diferente (de uma para a outra, a posição muda {np.median(salto):.0f} km): não é a série de uma estação. "
                       f"Separe um lugar por arquivo. {CODIGO_PROPRIO}")
    raise NaoServe(f"o aparelho se move: a posição muda {faixa:.1f} km no arquivo (latitude de {l.lat.min():g} a {l.lat.max():g}, longitude de {l.lon.min():g} a {l.lon.max():g}). "
                   f"Não é uma estação num lugar só. {CODIGO_PROPRIO}")


def espectro(cols: list["Coluna"]) -> None:
    """O nome de cada coluna é um número (9.396 nm, 0.50) ou uma classe (Bin 1, Bin 2): a mesma medida em cada tamanho, altura ou comprimento de onda."""
    tamanhos = []
    for c in cols:
        m = re.fullmatch(r"(?:[^\dA-Za-z]{0,3}|(?:bin|class\w*|size|diam\w*)[ _#]*)(\d+(?:[.,]\d+)?)\s*([a-zA-Zµμ/]{0,4})", c.nome.strip(), re.I)
        if m:
            tamanhos.append((float(m[1].replace(",", ".")), m[2]))
    valores = [x for x, _ in tamanhos]
    if len(tamanhos) >= 8 and (valores == sorted(valores) or valores == sorted(valores, reverse=True)):
        u = f" {tamanhos[0][1]}" if tamanhos[0][1] else ""
        raise NaoServe(f"{len(tamanhos)} colunas são a mesma medida em pontos de uma escala, de {valores[0]:g} a {valores[-1]:g}{u}: é um espectro ou um perfil, "
                       f"e não um valor por horário. {CODIGO_PROPRIO}")


def _desceu_na_agua(c: "Coluna", x: pd.Series, duracao_h: float) -> float | None:
    """Quantos metros a sonda andou, se a profundidade dela muda mais depressa do que a maré faz (uns 3 m por hora)."""
    if c.unidade not in ("m", "ft", "cm") or not re.fullmatch(r"(?:sensor |instrument |probe |sonde )?(?:depth|profundidade|profundidad|profondeur|tiefe)(?: \w*\d\w*)*", _simples(c.limpo)):
        return None
    faixa = float(x.quantile(0.98) - x.quantile(0.02)) * {"ft": 0.3048, "cm": 0.01}.get(c.unidade, 1)
    return faixa if faixa > 2 and faixa > 6 * max(duracao_h, 1 / 60) else None


def _muda_de_altura(c: "Coluna", x: pd.Series) -> bool:
    """Se a pressão, a altura ou a profundidade variam mais do que variam para um aparelho parado."""
    faixa = float(x.quantile(0.98) - x.quantile(0.02))
    hpa = {"hPa": 1, "kPa": 10, "Pa": 0.01}.get(c.unidade, 0)
    # acima de 1100 hPa é pressão debaixo da água, que a maré também muda
    pressao = re.search(r"\b(?:pres\w*|p|prdm)\b", _simples(c.limpo)) and (hpa * faixa > 60 and hpa * x.max() <= 1100 or c.unidade == "dbar" and faixa > 15)
    # a altitude de densidade, a base da nuvem e a camada de mistura mudam com o tempo que faz, e não com o lugar
    altura = c.unidade in ("m", "km", "ft") and re.search(r"\b(?:alt\w*|geopot\w*|height|hght|hgt|altura|depth|profundidade)\b", _simples(c.limpo)) and \
        not re.search(r"\b(?:density|pressure|densidade|pressao|cloud|base|nuvem|ceiling|teto|layer|mixing|pbl|camada|mistura|echo|eco|snow|neve)\b", _simples(c.limpo)) and faixa * {"km": 1000, "ft": 0.3}.get(c.unidade, 1) > 100
    return bool(pressao or altura)


SO_A_HORA = re.compile(r"\s*\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?Z?\s*")


_DO_SOL = re.compile(r"\b(?:sun ?rise|sun ?set|moon ?rise|moon ?set|dawn|dusk|nascer|por do sol|poente|ocaso|lever|coucher|puesta|salida del sol|alba|tramonto|sonnenaufgang|sonnenuntergang)\b")


def colunas_do_sol(nomes: list[str]) -> list[int]:
    """A hora do nascer ou do pôr do sol, que não é a da medida."""
    return [j for j, n in enumerate(nomes) if _DO_SOL.search(_simples(n))]


def sem_horario(tab: Tabela, linhas: list[str]) -> str:
    """Por que não há data e hora em cada linha, em palavras."""
    from geracao_netcdf.ficha import _numero
    cols = interpretar(tab.nomes, tab.unidades)
    espectro(cols)
    blocos = sum(bool(SO_A_HORA.fullmatch(x)) for x in linhas)
    if blocos >= 3:
        return f"a hora não está nas linhas da tabela, e sim sozinha numa linha antes de cada bloco ({blocos} vezes): é um bloco por horário, como um perfil. {CODIGO_PROPRIO}"
    listas = sum(bool(re.search(r"\[\s*[-+\d.]+(?:[\s,;]+[-+\d.]+){3,}", x)) for x in linhas)
    if listas >= max(5, 0.05 * len(linhas)):
        return f"há listas de números entre colchetes em {listas} linhas: cada linha traz muitos valores do mesmo horário, como um perfil. {CODIGO_PROPRIO}"
    do_sol = [tab.nomes[j] for j in colunas_do_sol(tab.nomes)]
    if do_sol:
        return (f"as horas do arquivo são as de {', '.join(map(repr, do_sol))}, o nascer e o pôr do sol, e não as da medida. Sem a data e a hora de cada medida não há como fazer uma série no tempo")
    for j in list(tab.dados.columns)[:12]:
        x = tab.dados[j].astype(str).str.strip()
        anos = pd.to_numeric(x.str.extract(r"^(\d{4})-\d{2}-\d{2}[T ]\d{2}:\d{2}")[0], errors="coerce").dropna()
        if len(anos) >= 0.9 * len(x) and (velhas := int((anos < 1990).sum())):
            return (f"{velhas} de {len(x)} linhas têm datas de {int(anos.min())}{f' a {int(anos[anos < 1990].max())}' if anos[anos < 1990].nunique() > 1 else ''} em {tab.nomes[j]!r}: "
                    "a data delas se perdeu quando o arquivo foi montado. Tire essas linhas, ou use o arquivo original do registrador")
        x = x.head(2000)
        for f in T.DATAS if T._parece_tempo(x) else ():
            if T._le(x, f) and x.nunique() > 0.9 * len(x) and (dias := T.ler_texto(x, f)[0]).is_monotonic_increasing and (dias[-1] - dias[0]).days >= len(x) - 1:
                return (f"as linhas só trazem a data ({tab.nomes[j]!r}, {x.iloc[0]!r}), sem a hora: é um valor por dia, ou mais espaçado ainda, e o NetCDF do grupo é de passos dentro do dia. "
                        f"{CODIGO_PROPRIO}")
    so_hora = [j for j in list(tab.dados.columns)[:12] if tab.dados[j].head(200).str.strip().str.fullmatch(r"\d{1,2}[:h]\d{2}(?::\d{2}(?:[.,]\d+)?)?(?: ?[AaPp]\.?[Mm]\.?)?").all()]
    if so_hora:
        n, v = tab.nomes[so_hora[0]], tab.dados[so_hora[0]].iloc[0].strip()
        return (f"as linhas só trazem a hora ({n!r}, {v!r}), sem a data. Se o arquivo é de um dia só, acrescente a data em cada linha, ao lado da hora, e tente de novo. "
                "Sem ela não há como fazer uma série no tempo")
    for c in cols:
        x = _numero(tab.dados[c.posicao], ".").dropna()
        if len(x) >= 10 and _muda_de_altura(c, x):
            return f"as linhas não trazem data e hora completas, e {c.nome!r} vai de {x.iloc[0]:g} a {x.iloc[-1]:g} {c.unidade}: é um perfil, e não uma série no tempo. {CODIGO_PROPRIO}"
    amostra = ", ".join(f"{n}={v!r}" for n, v in list(zip(tab.nomes, tab.dados.iloc[0]))[:8])
    return f"não achei a data e a hora de cada linha. A primeira linha da tabela é: {amostra}{'...' if tab.largura > 8 else ''}. Sem o horário não há como fazer uma série no tempo"


# --------------------------------------------------------------------------
# 2. o que é cada coluna
# --------------------------------------------------------------------------

ESTATISTICAS = {
    "media": ("avg", "mean", "media", "medio", "average", "vct", "vec", "vector", "wvc", "wvt"), "minimo": ("min", "minimum", "minimo", "minima", "low", "lo", "mn"),
    "maximo": ("max", "maximum", "maximo", "maxima", "high", "hi", "mx"), "instantaneo": ("act", "inst", "smp", "sample", "current", "atual", "instantaneo", "instantanea"),
    "desvio": ("std", "sd", "stdev", "stddev", "sigma", "desvio"), "total": ("tot", "total", "sum", "soma")}
DE_DENTRO = r"internal\w*|interna|interno|intern|cavity\w*|chamber|cell|box|enclosure|panel|ptemp|logger|cpu|chip|board|das|etalon|case|lamp|detector|laser|dma|warm"
# os nomes em português, inglês, espanhol, francês, alemão e italiano, sem acento
_FORA_DO_AR = DE_DENTRO + r"|soil|solo|suelo|suolo|terreno|terra|sol|boden\w*|ground|water|agua|acqua|mare|sea|mar|mer|eau|wasser\w*|wtmp|sst|surface|superficie|oberflach\w*|skin|infra\w*|tir|battery|bateria|chn|indoor|innen\w*|interior|interieur\w*|in|heat|index|" \
                          r"chill|feels|apparent|sensacao|globe|wet|humide|virtual|potential|dig|con|sat|noz|coo|mes|deck|leaf|folha|road|t?dew\w*|orvalho|rocio|rosee|taupunkt\w*|dwpt|density|moisture|vwc|port|probe|sonda|" \
                          r"ratio|razao|wall|parede|roof temp\w*|temp\w* roof|telhado|snow|neve|inlet|outlet|exhaust|target|set|setpoint|error|diff\w*|delta|trend|" \
                          r"engine|coolant|motor|oil|oleo|intake|gear\w*|brake|tyre|tire|bed|nozzle|hot ?end|extruder|heater|boiler|fridge|freezer|oven|forno|body|core|corporal|pool|tank|tanque|pipe|supply|return|gpu|ssd|hdd|disk|" \
                          r"module|modulo|junction|transformer|winding|bearing|reactor|bath|plate|stator|rotor|inverter|grain|wood|canopy|dossel|black|bulk"
_DE_MAQUINA = r"engine|coolant|motor|intake|inlet|outlet|exhaust|supply|return|compress\w*|manifold|conditioner|duct|heater"
_VENTO = r"wind|vento|viento|vent"
_DO_VENTO = rf"(?: (?:de|do|del|du|von|{_VENTO}))"
# (nome ARM, unidade, long_name, standard_name, faixa válida, o que o nome traz, o que ele não pode trazer)
SIGLAS = {"dew_point_mean": "td", "temp_mean": "t|ta|tt", "atmos_pressure": "p|pa|bp|bar", "tbrg_precip_total": "p", "equivalent_black_carbon": "bc", "wspd_mean": "wv|ff|vv", "wdir_mean": "dd"}   # valem se o nome é só isso
MEDIDAS = [
    ("dew_point_mean", "degC", "Dew point temperature mean", "dew_point_temperature", -60, 40, r"t?dew\w*|orvalho|rocio|rosee|taupunkt\w*|dwpt|dewp|rugiada", DE_DENTRO + r"|in|indoor|depress\w*|frost"),
    ("temp_mean", "degC", "Temperature mean", "air_temperature", -40, 50, r"temp\w*|airt\w*|air t(?:c|f|emp\w*)?|tair|t air|t ar|tar|t out|tout|t ext|atmp|tamb|outtemp|lufttemp\w*|aussentemp\w*|dry bulb|bulbo seco", _FORA_DO_AR),
    ("rh_mean", "%", "Relative humidity mean", "relative_humidity", 0, 104, r"rh(?!o)\w?|ur|umid\w*|humi?d\w*|humed\w*|hum|hu|relh|rhum|hr|feuchte|\w*feuchtigkeit", _FORA_DO_AR + r"|absolut\w*|specific|especifica|mixing|ext|max"),
    ("atmos_pressure", "kPa", "Atmospheric pressure", "air_pressure", 50, 110, r"press\w*|pres|presion|baro\w*|bp|patm|luftdruck",
     DE_DENTRO + r"|sea|mar|mer|slp|vapou?r|vp|dif\w*|reduzid\w*|gauge|trend|tend\w*|ptdy|nozzle|sheath|noz|altimeter|water|agua|oil|tyre|tire|blood|line|pump|manifold|boost|fuel|brake|systolic|diastolic|cabin|hydraulic|suction|steam|vacuum|partial"),
    ("wspd_max", "m/s", "Wind speed of gust", "wind_speed_of_gust", 0, 90, r"gust\w*|gst|rajada\w*|rafaga\w*|rafale\w*|raffica|raffiche|windbo\w*|bo?en\w*|windspitze\w*|spitzenwind\w*|wpgt|hi speed|high speed", r"dir\w*|direcao|deg"),
    ("wspd_mean", "m/s", "Wind speed mean", "wind_speed", 0, 50, rf"ws\w?|wspd|wsp|windspeed|windspd|velvento|windgeschw\w*|(?:{_VENTO}|vel\w*|vitesse|speed)(?: (?:speed|spd|vel\w*|vitesse|of)|{_DO_VENTO})*",
     r"dir\w*|deg\w*|bearing|heading|angle|azimuth|gust\w*|rajada\w*|rafag\w*|rafal\w*|u|v|w|chill|run|samp|tx|cross\w*|head\w*|tail\w*|vertical|sound|som|fan|flow|motor|gps|ground|vehicle|car|rpm|shaft|pump|flap"),
    ("wdir_mean", "degree", "Wind direction mean", "wind_from_direction", 0, 360, rf"wd\w?|wdir|winddir\w*|windricht\w*|(?:{_VENTO}|dir\w*)(?: dir\w*|{_DO_VENTO})+|(?:{_VENTO}) (?:bearing|heading|from|deg\w*|angle|azimuth)|winddeg\w*", r"gust\w*|rajada\w*|rafag\w*|fast|hi|std|samp"),
    ("precip_rate", "mm/hr", "Precipitation rate computed by the instrument", "lwe_precipitation_rate", 0, 500, r"(?:rain\w*|chuva|lluvia|precip\w*|pluv\w*)(?: \w+)* ?(?:rate|intens\w*|taxa)|rainrate|(?:rate|intens\w*|taxa)(?: \w+)* "
                                                                                                                r"(?:rain\w*|chuva|lluvia|precip\w*)", r"max|hi|high"),
    ("tbrg_precip_total", "mm", "Precipitation total over the interval", "lwe_thickness_of_precipitation_amount", 0, 200, r"rain\w*|chuva|lluvia|pluie|regen|pioggia|precip\w*|niederschlag\w*|pluv\w*|prcp|ppt|events",
     r"rate|intens\w*|taxa|prob\w*|flag|type|tipo|status|rain state|on off|24h|rolling|past|last|previous|ultim\w*|derni\w*|letzt\w*|days?|daily|dailyrain\w*|month\w*|mois|mes|mese|monat\w*|week\w*|semaine|semana|woche|settimana|year\w*|storm|diaria|semanal|mensal|anual|precipitable|precipitavel|water|agua|chance|forecast|sensor|detect\w*|analog"),
    ("down_short_hemisp", "W/m^2", "Downwelling shortwave hemispheric irradiance", "surface_downwelling_shortwave_flux_in_air", -20, 1500,
     r"rad|radia\w*|solar\w*|sw|swin|sw in|swdn|global|pyran\w*|piran\w*|slrw\w*|slr\w*|ghi|srad\w*|irradia\w*|globalstrahl\w*|strahlung|rayonnement",
     r"net|saldo|liquida|neta|up|out|refle\w*|long\w*|lw|ir|par|uv\w*|diff\w*|difusa|albedo|dose|hi|high|direct\w*|dni|dhi|nip|active|reactive|power|intensity|current|voltage|volt\w*|energy|energia|panel|painel|charge|battery|"
     r"cell|pv|gamma|beta|alpha|terrestrial|infra\w*|zenith|azimuth|angle|elevation|time|warming|clear|toa|extra\w*"),
    ("down_short_diffuse_hemisp", "W/m^2", "Downwelling shortwave diffuse hemispheric irradiance", "surface_diffuse_downwelling_shortwave_flux_in_air", -20, 1000,
     r"dhi|(?:diffuse|difusa|diffus\w*|diffuse)(?: \w+)?(?: (?:rad|radia\w*|irradia\w*|solar))|(?:rad|radia\w*|irradia\w*|solar|horizontal|strahlung)(?: \w+)? (?:diffuse|difusa|diffus\w*)", r"net|up|out|refle\w*|long\w*|lw|ir|par|uv\w*|clear\w*|flag"),
    ("short_direct_normal", "W/m^2", "Shortwave direct normal irradiance", "surface_direct_along_beam_shortwave_flux_in_air", -20, 1500,
     r"dni|nip|(?:direct|direta|beam|direkt\w*)(?: normal)?(?: (?:rad|radia\w*|irradia\w*|solar))|(?:rad|radia\w*|irradia\w*|solar|strahlung)(?: normal)? (?:direct|direta|beam|direkt\w*)", r"net|up|out|refle\w*|long\w*|lw|ir|par|uv\w*|clear\w*|flag|horizontal"),
    ("equivalent_black_carbon", "ng/m^3", "Equivalent black carbon mass concentration", None, -5000, 200000, r"bc\d?|ebc|black carbon|carbono negro", r"atn|status|sen|ref"),
    ("electric_field", "V/m", "Vertical atmospheric electric field", None, -20000, 20000, r"e field|efield|campo eletrico|electric field", r"status"),
    ("co2", "ppm", "Carbon dioxide mole fraction", None, 200, 3000, r"co2\w*", DE_DENTRO + r"|flux|dry|13|12|abs\w*|std|soil|water"),
    ("ch4", "ppm", "Methane mole fraction", None, 0.5, 50, r"ch4\w*", r"flux|dry|abs\w*|std"),
    ("h2o", "%", "Water vapour mole fraction", None, 0, 10, r"h2o\w*", r"flux|abs\w*|std"),
    ("logger_volt", "V", "Logger battery voltage", None, 2, 60, r"batt\w*|bateria|vbat|bat|supply", r"5v|3v|lithium|litio"),
]
DAS_MEDIDAS = {m[0]: m for m in MEDIDAS}
SEM_UNIDADE_SERVE = {"rh", "ws", "wd", "bp", "bc", "ta", "pa", "ur"}      # as siglas curtas que valem sem unidade ao lado
SO_COM_UNIDADE = {"down_short_hemisp": r"rad|global|sw|solar|solar w", "tbrg_precip_total": r"events", "wspd_mean": r"speed|vel\w*|vitesse", "rh_mean": r"hr|hu"}      # palavras que sozinhas não dizem a medida
# as siglas da meteorologia (METAR, ASOS) que já trazem a unidade
GLOSSARIO = {"tmpf": ("temp_mean", "degF"), "tmpc": ("temp_mean", "degC"), "dwpf": ("dew_point_mean", "degF"), "dwpc": ("dew_point_mean", "degC"), "drct": ("wdir_mean", "degree"), "sknt": ("wspd_mean", "knot"),
             "t2m": ("temp_mean", ""), "d2m": ("dew_point_mean", ""), "t2mdew": ("dew_point_mean", ""), "rh2m": ("rh_mean", "%")}
BRACOS = re.compile(r"[\[(]([^\[\]()]*(?:\([^()]*\))?[^\[\]()]*)[\])]")
# a unidade grudada no fim do nome, sem colchetes: "Temperature_F", "Chuva_mm", "Humidity_%". As curtas só com a medida ao lado
_DE_TEMP = r"\w*temp\w*|t?dew\w*|orvalho|t|tair|airt\w*|chill|index|tmin|tmax|tavg|tmean"
_DE_CHUVA = r"\w*rain\w*|chuva|prec\w*|pluv\w*|ppt|prcp|lluvia"
SUFIXOS = {"%": "%", "c": _DE_TEMP, "f": _DE_TEMP, "k": r"\w*temp\w*|t", "degc": "", "degf": "", "celsius": "", "fahrenheit": "", "kelvin": "",
           "hpa": "", "kpa": "", "mbar": "", "mb": r"pres\w*|baro\w*|bp|slp", "pa": r"pres\w*|baro\w*", "inhg": "", "mmhg": "", "mm": _DE_CHUVA, "in": _DE_CHUVA + r"|pres\w*|baro\w*",
           "mph": "", "kmh": "", "kph": "", "knots": "", "kts": "", "kt": r"wind\w*|gust|ws|wspd", "mps": "", "ms": r"wind\w*|gust\w*|ws|wspd|vento|vel\w*", "m/s": "", "km/h": "", "deg": r"wind\w*|dir\w*|wd|wdir",
           "w/m2": "", "wm2": "", "w/m^2": "", "ppm": "", "ppb": "", "ug/m3": "", "ug/m^3": "", "ugm3": "", "ng/m3": "", "mg/m3": "", "v": r"bat\w*|vbat|volt\w*", "volts": "", "lpm": "", "mm/hr": "", "mm/h": "", "in/hr": "",
           "m": r"visib\w*|height|altura|depth|profundidade|level|nivel|stage|gage|gauge|distance|distancia|snow|elev\w*", "cm": r"depth|profundidade|level|nivel|stage|snow|neve|height|altura", "km": r"visib\w*|distance|distancia",
           "pct": "", "percent": "", "perc": r"hum\w*|rh|umid\w*", "lux": "", "hz": "", "dba": "", "kwh": "", "kw": ""}
NO_SUFIXO = {"ms": "m/s", "ugm3": "ug/m^3", "perc": "%"}
# "wind_speed_m_s", "press_mm_hg", "pm25_ug_m3", "temp_deg_c": a unidade partida pelo mesmo traço que separa as palavras
_PARTIDAS = [(re.compile(rf"(?i)(?<=[a-z\d])[_ ](?:{x})$"), y) for x, y in ((r"mm[_ ]hg", "_mmHg"), (r"in[_ ]hg", "_inHg"), (r"m[_ ](?:s|sec)", "_m/s"), (r"km[_ ]hr?", "_km/h"), (r"h[_ ]pa", "_hPa"), (r"k[_ ]pa", "_kPa"), (r"w[_ ](?:per[_ ])?m[_ ]?2", "_W/m2"),
             (r"(?P<u>[unm]g)[_ ](?:per[_ ])?m[_ ]?3", r"_\g<u>/m3"), (r"deg(?:rees?)?[_ ](?P<t>[cf])", r"_deg\g<t>"), (r"mm[_ ]hr?", "_mm/h"))]


# as palavras que podem acompanhar o nome de uma medida sem mudar o que ela é. O que não está aqui não é ignorado: "Total Dissolved Solids ppt"
# tem ppt, e nem por isso é chuva; "Concrete Temp" é uma temperatura, e não a do ar. A coluna fica com o nome dela, e o relatório pergunta
_ACOMPANHA = (r"of|the|at|in|on|from|and|for|de|da|do|das|dos|ao|aos|del|della|dell|di|du|des|au|aux|la|le|les|il|el|em|na|no|der|die|im|am|von|et|und|por|per|"
              r"air|aire|aria|ar|luft|ambient\w*|ambiant\w*|outdoor|outside|out|ext|external|exterior|externa|externo|esterna|esterno|exterieur\w*|aussen\w*|atmos\w*|"
              r"sensor|station|estacao|estacion|stazione|results?|resultado|weather\w*|meteo\w*|met|wx|aws|tower|torre|mast|data|dato|dado|reading|value|valor|valore|wert|messwert|leitura|medida|measured|measurement|measure|observed|observation|obs|current|now|"
              r"raw|corrected|corr|compensated|calibrated|cal|final|main|primary|mean|average|avg|media|medio|hour|hourly|hora|horari[oa]s?|horaire|orari[oa]|minute|interval|height|altura|metre|metres|meter|meters|level|levels|nivel|niveau|port|channel|canal|"
              r"dht|bme|bmp|sht|hmp|hdc|aht|vaisala|davis|vantage|onset|hobo|lufft|gill|campbell|young|kestrel|thies|wxt|netatmo|ecowitt|ambientweather|celsius|centigrade|fahrenheit|kelvin|degrees?|percent|percentage")
_ACOMPANHA_A = {
    "temp_mean": r"temperature\w*|temperatur\w*|dry|bulb|bulbo|seco|seca|thermomet\w*|termomet\w*|thermohygro\w*|therm|hygro\w*|screen|abrigo",
    "dew_point_mean": r"temp\w*|point|ponto|punto|pto|temperatur\w*|taupunkt\w*|deg",
    "rh_mean": r"relativ\w*|relat|rel|humidity|hygro\w*|higro\w*|thermohygro\w*",
    "atmos_pressure": r"baro\w*|station|absol\w*|abs|local|surface|sfc|qfe|druck|pressione|site",
    "wspd_mean": rf"{_VENTO}|speed\w*|spd|vel\w*|vitesse|geschwindigkeit|horizontal|scalar|escalar|resultant|vector\w*|vetorial|sonic|ultrason\w*|anemom\w*|cup|force|strength|intensity",
    "wspd_max": rf"{_VENTO}|speed\w*|spd|vel\w*|vitesse|geschwindigkeit|peak|pico|maxim\w*|anemom\w*|burst",
    "wdir_mean": rf"{_VENTO}|direc\w*|direz\w*|dir|vane|true|north|norte|richtung|deg|bearing|heading|angle|azimuth|vector\w*|resultant|anemom\w*|veleta",
    "precip_rate": r"rain\w*|precip\w*|chuva|lluvia|pluie|pioggia|liquid|hour|hora|gauge|instant\w*",
    "tbrg_precip_total": r"accum\w*|acum\w*|cumul\w*|absol|amount|quantity|quantidade|menge|sum\w*|gauge|bucket|tipping|tips?|tb|tbrg|increment\w*|liquid|depth|fall|counter|contador|precip\w*|rain\w*|bascula\w*|pluvio\w*|total\w*|since|midnight|instant\w*",
    "down_short_hemisp": r"short|wave|shortwave|global\w*|globale|solar\w*|radia\w*|irradia\w*|strahlung\w*|horiz\w*|hemispher\w*|downwelling|downward|down|dn|incoming|incident\w*|flux|pyran\w*|piran\w*|kipp|zonen|total|broadband|solare|sun|surface|light",
    "down_short_diffuse_hemisp": r"short|wave|shortwave|solar\w*|radia\w*|irradia\w*|strahlung\w*|horizontal|hemispher\w*|downwelling|down|flux|diffuse|difusa|component",
    "short_direct_normal": r"short|wave|shortwave|solar\w*|radia\w*|irradia\w*|strahlung\w*|normal|beam|flux|direct|direta|incidence|component",
    "equivalent_black_carbon": r"equivalent|black|carbon\w*|mass|conc\w*|negro|channel|canal|babs|ae",
    "electric_field": r"electric\w*|eletric\w*|field|campo|vertical|mill|potential|gradient|gradiente|efm|dc",
    "co2": r"carbon\w*|dioxide|dioxido|conc\w*|gas|mole|molar|mol|fraction|fracao|mixing|ratio|licor|li",
    "ch4": r"methane|metano|conc\w*|gas|mole|molar|mol|fraction|fracao|mixing|ratio",
    "h2o": r"water|vapou?r|vapor|agua|conc\w*|gas|mole|molar|mol|fraction|fracao|mixing|ratio",
    "logger_volt": r"volt\w*|tensao|voltaje|spannung|tension|logger|datalogger|power|system|internal|charge|bus|node|alimentacao|supply|batt\w*|bateria"}


def palavras_estranhas(simples: str, arm: str) -> list[str]:
    """As palavras do nome que não sei o que querem dizer. Letra solta, código com algarismo ("AS19", "2m") e unidade não contam."""
    sigla = rf"(?:{SIGLAS[arm]})\d*" if arm in SIGLAS else "$^"
    resto = re.sub(rf"(?:^|(?<= ))(?:{DAS_MEDIDAS[arm][6]})\d*(?= |$)", " ", simples)
    acompanha = re.compile(rf"(?:{_ACOMPANHA}|{_ACOMPANHA_A.get(arm, '$^')}|{sigla})")
    conta = ["x"] if re.search(r"\w x \w", simples) else []                    # "temp_x_hour": uma conta entre colunas
    conta += re.findall(r"\b\d+(?:h|hrs?|hours?|horas?|d|days?|dias?|mins?|minutes?|minutos?)\b", simples)      # "temperature_24h_mean", "rain_1h": de outro prazo
    return conta + [p for p in resto.split() if len(p) > 1 and not re.search(r"\d", p) and not acompanha.fullmatch(p) and not any(p in e for e in ESTATISTICAS.values())
            and p not in SUFIXOS and FF.unidade(p) not in CONHECIDAS_UNIDADES]


def _simples(texto: str) -> str:
    """'WindDir_D1_WVT' -> 'wind dir d1 wvt'; 'Umidade relativa' -> 'umidade relativa'."""
    t = "".join(c for c in unicodedata.normalize("NFD", str(texto)) if unicodedata.category(c) != "Mn")
    t = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", t).lower()
    return " ".join(x for x in re.split(r"[^a-z0-9]+", t) if x)


@dataclass
class Coluna:
    posicao: int
    nome: str                                       # como o leitor a chama
    limpo: str = ""                                 # sem a unidade, sem o prefixo que todas têm
    unidade: str = ""                               # canônica, ou o que estava escrito
    estatistica: str = ""
    arm: str = ""
    familia: str = ""                               # a medida, mesmo quando a coluna é um de vários canais dela
    estranhas: tuple[str, ...] = ()                 # as palavras do nome que não sei o que querem dizer
    de_dentro: bool = False                         # o que o aparelho mede dele mesmo


_VAZAO = re.compile(r"(?i)discharge|stream ?flow|\bflow|d[ée]bit|vaz[ãa]o|caudal|portata|abfluss|durchfluss")
_DE_VAZAO = {"cms": "m^3/s", "cfs": "ft^3/s", "cumecs": "m^3/s", "cusecs": "ft^3/s"}          # a abreviação da hidrologia


def _parece_unidade(x: str) -> bool:
    """"kg/m2/s", "1e-6 mol", "%vol": entre colchetes, com cara de unidade, mas nenhuma que se conheça."""
    x = x.strip()
    return bool(re.fullmatch(r"\S{1,14}", x) and re.search(r"[/^*%°µμ²³Ω·⋅]|[a-z]-\d", x) and not re.search(r"\d[/:]\d", x))


def _unidade_colada(nome: str) -> tuple[str, str]:
    """('HUMIDITY Avg', '%') de "HUMIDITY%<>Avg", "CONCENTRATIONppm", "Abs_humidityg/m3", "TEMPERATURE°C": a unidade grudada no nome, sem nada no meio."""
    m = re.fullmatch(r"(.+?)\s*[<>|]+\s*(\w{2,10})", nome.strip())
    base, depois = (m[1], " " + m[2]) if m else (nome.strip(), "")
    for k in range(min(14, len(base) - 1), 0, -1):
        antes, u = base[:-k], base[-k:]
        if FF.unidade(u) not in CONHECIDAS_UNIDADES or not re.search(r"[A-Za-z]{2}", antes):
            continue
        if re.search(r"[°º%/²³^µμ‰]", u) and re.search(r"[\w)]$", antes) or re.fullmatch(r"[a-z][A-Za-z]+", u) and re.search(r"[A-Z]{3}$", antes):
            return antes.rstrip("_ ") + depois, FF.unidade(u)
    return nome, ""


def _unidade_no_nome(nome: str) -> tuple[str, str]:
    """('Temp', 'degC') de 'Temp, °C (LGR S/N: 1034)', 'Temp [°C]', 'Temp (°C)', 'Temperature_C' e 'TemperatureC'."""
    resto, achada, estranha = nome, "", ""
    if rotulo := re.search(r"\(.*\bLBL:\s*([^,)]+)[^)]*\)", nome):          # o rótulo que a pessoa deu ao sensor: "(LGR S/N: 1034, SEN S/N: 1035, LBL: Soil moisture 10cm)"
        antes, virgula, depois = nome.replace(rotulo[0], "").strip().partition(",")
        nome = resto = f"{antes} {rotulo[1].strip()}{virgula}{depois}"
    for m in BRACOS.finditer(nome):
        u = _DE_VAZAO.get(m[1].strip().lower(), "") if _VAZAO.search(nome) else ""
        u = u or FF.unidade(m[1].strip(" #"))
        if u in CONHECIDAS_UNIDADES:
            achada, resto = achada or u, resto.replace(m[0], " ")
        elif re.search(r"(?i)\bs/n\b|\bserial\b|\d{5,}\W+\w", m[1]):   # o número de série do sensor, que alguns registradores escrevem no nome
            resto = resto.replace(m[0], " ")
        elif re.fullmatch(r"(?i)\s*(?:raw|counts?|adc|bits?|scaled|bruto|contagens?|(?:[x*]\s*)?1?0+[.,]?0*1?0*\s*[x*]?\s*\S{1,8})\s*", m[1]):     # "Temp (0.1 °C)", "Temp (raw)": não é a unidade de uso
            achada, resto = achada or m[1].strip(), resto.replace(m[0], " ")
        elif _parece_unidade(m[1]):
            estranha, resto = estranha or m[1].strip(), resto.replace(m[0], " ")
    if not achada and "," in resto:
        partes = [x.strip() for x in resto.split(",")]
        for x in partes[1:]:
            if FF.unidade(x) in CONHECIDAS_UNIDADES:
                achada, resto = FF.unidade(x), ", ".join(p for p in partes if p != x)
                break
    if not achada and (m := re.match(r"^(\S*[°º*%/³²]\S*|[hk]Pa|mbar|deg[CF]|pp[mb]|(?:mm|in)(?=\s+(?:[Rr]ain|[Pp]recip|[Cc]huva)))\s+(\S.*)$", resto.strip())) and FF.unidade(m[1]) in CONHECIDAS_UNIDADES:
        achada, resto = FF.unidade(m[1]), m[2]        # "°C Temp", "m³/m³ VWC"
    if not achada and not estranha:
        resto, achada = _unidade_colada(resto)
    if not achada and not estranha:
        separado = resto.strip()
        for padrao, por in _PARTIDAS:
            separado = padrao.sub(por, separado)
        # "WindSpeedMPH" e "TemperatureF": a maiúscula separa
        for x in dict.fromkeys((separado, re.sub(r"(?<=[a-z])(?=[A-Z])", "_", separado))):
            m = re.search(r"^(.*[^\s_])[_ ]+([^\s_]+(?:_?(?:/|\^)[^\s_]+)?)$", x)
            perto = SUFIXOS.get(m[2].lower()) if m else None
            if perto is not None and (not perto or perto == "%" or re.search(rf"\b(?:{perto})\b", _simples(m[1]))):
                achada, resto = NO_SUFIXO.get(m[2].lower()) or FF.unidade(m[2]), m[1]
                if m[2].lower() == "in" and re.search(r"\b(?:pres\w*|baro\w*)\b", _simples(m[1])):       # a pressão em polegadas é de mercúrio
                    achada = "inHg"
                break
    return re.sub(r"\s+", " ", resto).strip(" ,#"), achada or estranha


def _o_que_e(simples: str, unidade: str) -> str:
    """O nome ARM da medida, pelo nome da coluna e pela unidade, que desempata."""
    palavras = simples.split()
    # as palavras da estatística, os números e as alturas não dizem o que é a medida
    miolo = " ".join(p for p in palavras if not any(p in e for e in ESTATISTICAS.values()) and not re.fullmatch(r"\d+(?:c?m|cm)?|[ds]\d", p)) or simples
    for arm, para, _, _, _, _, traz, nao_traz in MEDIDAS:
        sigla = arm in SIGLAS and re.fullmatch(rf"(?:{SIGLAS[arm]})\d*", miolo)
        if not sigla and not any(re.search(rf"(?:^| )(?:{traz})\d*(?: |$)", x) for x in (miolo, simples)) or re.search(rf"(?:^| )(?:{nao_traz})(?: |$)", simples) and not (
                arm == "temp_mean" and re.search(r"\b(?:air|ar|ambient\w*)\b", simples) and not re.search(rf"\b(?:{DE_DENTRO}|{_DE_MAQUINA})\b", simples)):
            continue
        if unidade and (unidade, para) not in FF.CONVERSOES and not (arm == "temp_mean" and unidade == "degree"):
            continue
        if arm == "precip_rate" and unidade and not unidade.endswith("/hr"):
            continue
        if not unidade and re.fullmatch(SO_COM_UNIDADE.get(arm, "$^"), miolo):       # "Global", "Speed": sem a unidade, pode ser qualquer coisa
            continue
        # um nome de uma ou duas letras, sozinho, só vale com a unidade ao lado
        if not unidade and re.fullmatch(r"[a-z]{1,2}\d*", miolo) and miolo.rstrip("0123456789") not in SEM_UNIDADE_SERVE:
            continue
        return arm
    if unidade == "degree" and re.fullmatch(rf"(?:{_VENTO})(?: \w*\d\w*)*", simples):
        return "wdir_mean"                            # "wind_deg"
    if unidade in ("mm/hr", "in/hr") and re.search(rf"(?:^| )(?:{DAS_MEDIDAS['tbrg_precip_total'][6]})(?: |$)", simples) and not re.search(r"\b(?:max|hi|high)\b", simples):
        return "precip_rate"                          # "Hourly Rain (in/hr)"
    return ""


def interpretar(nomes: list[str], unidades: list[str], sem: set[int] = frozenset(), processamento: list[str] = ()) -> list[Coluna]:
    """O que é cada coluna. `sem`: as posições do horário. `processamento`: "Avg", "Max"..., se o arquivo traz numa linha à parte."""
    uteis = [n for j, n in enumerate(nomes) if j not in sem and n and not re.fullmatch(r"c\d+", n)]
    comum = ""
    if len(uteis) >= 4:                              # "WSx-UMB ID1 " na frente de todas
        a, b = min(uteis), max(uteis)
        k = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
        comum = a[:max(a[:k].rfind(" "), a[:k].rfind("_"), a[:k].rfind(".")) + 1]
        comum = comum if len(comum) >= 3 and not any(n[len(comum):][:1].isdigit() for n in uteis) else ""       # "Port 1", "Port 2" ficam inteiros
    fora = []
    lidos = {j: _unidade_no_nome(nome[len(comum):] if comum and nome.startswith(comum) else nome) for j, nome in enumerate(nomes) if j not in sem}
    # "Temperature, *C, Telhado", "RH, %, Telhado": o que se repete no fim de quatro ou mais colunas é o lugar delas, e não a medida
    do_fim = lambda x: re.sub(r"\s*\(\d\)$", "", x.rsplit(",", 1)[1].strip()) if "," in x else ""          # noqa: E731 - "(2)" é o do nome repetido
    fins = Counter(do_fim(x) for x, _ in lidos.values() if "," in x)
    soltos = Counter(" ".join(ps[-k:]) for x, _ in lidos.values() for k in range(1, 5) if len(ps := x.split()) > k and re.search(r"[A-Za-z]", ps[0]))
    lugar = max((x for x, n in soltos.items() if n >= max(4, 0.5 * len(lidos)) and not re.search(r"(?i)^(?:avg|mean|min|max|std|act|vct|tot|total|smp|corrected|raw)$", x)), key=len, default="")
    for j, nome in enumerate(nomes):
        if j in sem:
            continue
        limpo, no_nome = lidos[j]
        ao_lado = unidades[j].strip() if j < len(unidades) else ""
        c = Coluna(j, nome, limpo, FF.unidade(ao_lado) if ao_lado else no_nome)
        simples = _simples(limpo.rsplit(",", 1)[0] if fins[do_fim(limpo)] >= 4 and "," in limpo else limpo.removesuffix(lugar) if lugar and limpo != lugar else limpo)
        if (junto := simples.replace(" ", "")) in GLOSSARIO and (not c.unidade or (c.unidade, DAS_MEDIDAS[GLOSSARIO[junto][0]][1]) in FF.CONVERSOES):
            c.arm, u = GLOSSARIO[junto]
            c.familia, c.unidade = c.arm, c.unidade or u
            fora.append(c)
            continue
        palavras = simples.split() + ([_simples(processamento[j])] if j < len(processamento) else [])
        # "Hi Temp" e "Temp Max"; mas "Low" e "Hi" sozinhos não são a estatística de nada
        c.estatistica = next((k for k, xs in ESTATISTICAS.items() if any(p in xs for p in palavras)), "") if len(palavras) > 1 else ""
        if c.unidade in ("in", "mm") and re.search(r"\b(?:pres\w*|baro\w*|bar)\b", simples):       # "Baro (in)", "Pressão (mm)": de mercúrio
            c.unidade = _DA_PRESSAO[c.unidade]
        c.arm = c.familia = _o_que_e(simples, c.unidade)
        if c.arm and (estranhas := palavras_estranhas(simples, c.arm)):
            c.arm, c.estranhas = "", tuple(estranhas)
        if c.unidade == "degree" and re.search(r"\b(?:temp\w*|t)\b", simples):   # "graus" numa coluna de temperatura
            c.unidade = "degC"
        c.de_dentro = not c.arm and bool(re.search(rf"\b(?:{DE_DENTRO})\b", simples)) and bool(re.search(r"\b(?:temp\w*|pres\w*|rh|umid\w*|humid\w*)\b", simples))
        fora.append(c)
    _canais(fora)
    return fora


_DA_PRESSAO = {"mm": "Torr", "in": "inHg", "mb": "hPa", "m": ""}      # "mm" numa pressão é mmHg


def unidade_numa_coluna(cols: list[Coluna], texto: pd.DataFrame, numeros: pd.DataFrame) -> list[Coluna]:
    """A unidade escrita numa coluna, igual em todas as linhas: "Date/Time,Unit,Value" vale para a única coluna de números, e "Temp Units", para as
    colunas de temperatura. Muda `cols` e devolve as que ganharam unidade."""
    ganharam = []
    for c in cols:
        if c.nome not in texto or not (m := re.fullmatch(r"(?:(.+) )?(?:units?|unidades?)", _simples(c.limpo))):
            continue
        valores = [v for v in texto[c.nome].astype(str).str.strip().unique() if v]
        u = FF.unidade(valores[0]) if len(valores) == 1 else ""
        outras = [x for x in cols if x is not c and not x.unidade and x.nome in numeros and (m[1] or numeros[x.nome].notna().mean() > 0.9)]
        if m[1]:                                      # "temp units", "bar units", "wind units", "rain units"
            familia = _o_que_e(m[1], "") or _o_que_e(m[1] + " speed", "")
            grupo = {"temp_mean": ("temp_mean", "dew_point_mean"), "wspd_mean": ("wspd_mean", "wspd_max")}.get(familia, (familia,))
            if familia == "atmos_pressure":
                u = _DA_PRESSAO.get(valores[0].lower() if len(valores) == 1 else "", u)
            outras = [x for x in outras if x.familia in grupo or familia == "temp_mean" and re.search(r"\btemp", _simples(x.limpo))
                      or familia == "tbrg_precip_total" and x.familia == "precip_rate"]
        elif len(outras) != 1 and len(outras := [x for x in outras if _GENERICA.fullmatch(_simples(x.limpo))]) != 1:
            continue
        if u not in CONHECIDAS_UNIDADES or m[1] and not familia:
            continue
        for x in outras:
            x.unidade = f"{u}/hr" if x.familia == "precip_rate" and u in ("mm", "in") else u
            x.arm = x.familia = _o_que_e(_simples(x.limpo), x.unidade)
            ganharam.append(x)
    return ganharam


SOLO = re.compile(r"\b(?:vwc|soil|solo|moisture|water content|water potential|matric\w*|swc|theta)\b")


def do_solo(cols: list[Coluna]) -> list[Coluna]:
    """Numa tabela com umidade ou potencial de água do solo, uma temperatura sem "ar" no nome é a do sensor enterrado. Tira o nome de `temp_mean`
    delas e as devolve."""
    if not any(c.unidade == "m^3/m^3" or SOLO.search(_simples(c.limpo)) for c in cols) or any(c.arm == "rh_mean" for c in cols):
        return []                                     # um par de temperatura e umidade é do ar
    fora = [c for c in cols if c.arm == "temp_mean" and not re.search(r"\b(?:air|ar|ambient\w*|out\w*|tair|airt\w*|atmp)\b", _simples(c.limpo))]
    for c in fora:
        c.arm = ""
    return fora


_DO_AR = re.compile(r"\b(?:air|aire|aria|ar|luft\w*|aussen\w*|ambient\w*|out|outdoor|outside|tair|airt\w*|atmp|exterieur\w*|exterior|externa|esterna)\b")


def so_a_que_diz_ar(cols: list[Coluna]) -> list[Coluna]:
    """Com "TEMPERATURA ARIA" numa coluna, a de outra coisa ("TEMPERATURA MARE") não é a do ar, mesmo numa língua que não se conheça.
    Tira o nome da medida das outras e as devolve."""
    fora = []
    for arm in ("temp_mean", "rh_mean", "dew_point_mean"):
        delas = [c for c in cols if c.arm == arm]
        ditas = [c for c in delas if _DO_AR.search(_simples(c.limpo))]
        if ditas:
            outras = [c for c in delas if c not in ditas and not re.fullmatch(r"t\d*|ta|temp\w*|rh|ur|hum\w*|umid\w*|t?dew\w*(?: point)?|td", _sem_estatistica(c.limpo))]
            for c in outras:
                c.arm = ""
            fora += outras
    return fora


def _sem_estatistica(limpo: str) -> str:
    return " ".join(p for p in _simples(limpo).split() if not any(p in e for e in ESTATISTICAS.values()))


def _canais(cols: list[Coluna]) -> None:
    """Três ou mais colunas que só diferem no número (BC 370 nm, BC 470 nm...; Temp 2 m, Temp 10 m...) são canais: cada uma fica com o seu
    nome, e nenhuma vira "a" medida."""
    grupos: dict[tuple, set[str]] = {}
    for c in cols:
        if c.arm:
            grupos.setdefault((c.arm, re.sub(r"\d+", "#", _sem_estatistica(c.limpo))), set()).add(_sem_estatistica(c.limpo))
    for c in cols:
        if c.arm and len(grupos.get((c.arm, re.sub(r"\d+", "#", _sem_estatistica(c.limpo))), ())) >= 3:
            c.arm = ""


def sem_escolha(cols: list[Coluna]) -> list[Coluna]:
    """"T_cozinha", "T_sala", "T_quarto": três da mesma medida, e nenhuma melhor que as outras. Tira o nome da medida das três e as devolve."""
    fora = []
    for arm in ("temp_mean", "rh_mean", "dew_point_mean", "co2"):
        delas = [c for c in cols if c.arm == arm and c.estatistica not in ("minimo", "maximo", "desvio")]
        if delas and len({_sem_estatistica(c.limpo) for c in delas if _ordem(c) == min(map(_ordem, delas))}) >= 3:
            for c in delas:
                c.arm = ""
            fora += delas
    return fora


def sem_vento(cols: list[Coluna]) -> list[Coluna]:
    """"Speed (km/h)" só é a do vento se a tabela fala de vento noutra coluna: pode ser a de um carro. Tira o nome da medida e as devolve."""
    fala = [c for c in cols if re.search(rf"\b(?:{_VENTO}|ws\w?|wd\w?|wspd|wdir|gust\w*|wind\w+|rajada\w*|anem\w*)\b", _simples(c.nome)) or _simples(c.nome) in GLOSSARIO or c.arm == "wdir_mean"]
    fora = [] if fala else [c for c in cols if c.arm in ("wspd_mean", "wspd_max") and not re.fullmatch(r"wv|ff|vv", _sem_estatistica(c.limpo))]
    for c in fora:
        c.arm = ""
    return fora


AGUA = re.compile(r"\b(?:water|agua|acqua|eau|wasser\w*|nivel|livello|stage|depth|profundidade|turbid\w*|conductiv\w*|condutiv\w*|dissolved|oxygen|oxigenio|salin\w*|ph|chlorophyll|clorofila|tds|orp|sensor depth)\b")


def da_agua(cols: list[Coluna]) -> list[Coluna]:
    """Numa tabela de nível, turbidez, condutividade..., sem umidade do ar, vento, chuva nem radiação, o sensor está na água: a temperatura e a pressão
    são dela. Tira o nome da medida e as devolve."""
    if not any(AGUA.search(_simples(c.nome)) for c in cols) or any(c.familia in ("rh_mean", "wspd_mean", "wspd_max", "tbrg_precip_total", "precip_rate", "down_short_hemisp") for c in cols):
        return []
    fora = [c for c in cols if c.arm in ("temp_mean", "atmos_pressure") and not _DO_AR.search(_simples(c.limpo)) and not re.search(r"\b(?:baro\w*|atmos\w*)\b", _simples(c.limpo))]
    for c in fora:
        c.arm = ""
    return fora


# de várias colunas da mesma medida, a que é a média do intervalo; a instantânea só na falta dela
PREFERENCIA = {"media": 0, "total": 0, "": 1, "instantaneo": 2}


def _ordem(c: Coluna) -> float:
    """Quanto menor, melhor: a pressão da estação antes da que pode ser a do nível do mar, W/m² antes de energia, e o sensor de fora antes de outro."""
    simples = _simples(c.limpo)
    so_o_nome = c.arm in DAS_MEDIDAS and re.fullmatch(rf"(?:{DAS_MEDIDAS[c.arm][6]})\d*", _sem_estatistica(c.limpo))      # "Temperature" antes de "temp_x_hour"
    return PREFERENCIA.get(c.estatistica, 1) - (0.3 if so_o_nome else 0) - (3 if c.arm == "atmos_pressure" and re.search(r"\b(?:station|estacao|abs\w*)\b", simples) else 0) + (0.5 if c.unidade in FF.ENERGIA else 0) - (
        2.5 if c.arm in ("temp_mean", "rh_mean", "dew_point_mean") and re.search(r"\b(?:out|outdoor|outside|ext|externa|externo|ambient\w*|air|ar|exterior\w*|aussen\w*)\b", simples) else 0)


def escolher(cols: list[Coluna]) -> tuple[dict[str, Coluna], list[Coluna], list[Coluna]]:
    """(uma coluna para cada medida, as outras estatísticas das mesmas medidas, o resto)."""
    escolhidas: dict[str, Coluna] = {}
    for c in cols:
        if not c.arm or c.arm != "logger_volt" and (c.estatistica in ("minimo", "desvio") or c.estatistica == "maximo" and c.arm != "wspd_max"):
            continue
        atual = escolhidas.get(c.arm)
        if atual is None or _ordem(c) < _ordem(atual):
            escolhidas[c.arm] = c
    usadas = {id(c) for c in escolhidas.values()}
    bases = {_sem_estatistica(c.limpo) for c in escolhidas.values()}
    repetidas = [c for c in cols if id(c) not in usadas and c.estatistica and _sem_estatistica(c.limpo) in bases]
    ja = usadas | {id(c) for c in repetidas}
    return escolhidas, repetidas, [c for c in cols if id(c) not in ja]


def nome_de_variavel(limpo: str, usados) -> str:
    """'Wind Direction Max' -> 'wind_direction_max', sem repetir."""
    n = re.sub(r"_+", "_", _simples(limpo).replace(" ", "_"))[:48].strip("_") or "column"
    n = n if n[0].isalpha() else f"v_{n}"
    base, k = n, 2
    while n in usados:
        n, k = f"{base}_{k}", k + 1
    return n


# --------------------------------------------------------------------------
# 3. o que só os números dizem
# --------------------------------------------------------------------------

def acumulada(x: pd.Series) -> bool | None:
    """Se a chuva é um contador que só cresce, e não a de cada intervalo. None: não choveu, e não dá para saber."""
    x = x.dropna()
    if len(x) < 20 or x.max() <= 0:
        return None
    if x.nunique() == 1:                             # o mesmo valor, e não zero, o tempo todo: um contador num dia sem chuva
        return True
    d = x.diff().dropna()
    sobe, desce = d > 0, d < 0
    if not sobe.any():
        return True if float((x > 0).mean()) > 0.2 else None
    # a chuva de cada intervalo desce tantas vezes quantas sobe; o contador só desce quando recomeça, e volta a quase nada
    do_zero = (x[1:][desce.to_numpy()] <= 0.5 * float(x.max())).all()
    return bool(desce.sum() <= max(1, 0.05 * sobe.sum()) and do_zero and float((x > 0).mean()) > 1.5 * float(sobe.mean()))


CODIGOS = {s * float("9" * n + c) for n in range(2, 6) for c in ("", ".9", ".99") for s in (1, -1)} | {-6999.0, -7999.0, 6999.0, 7999.0, 8888.0, -8888.0, -32768.0, 32767.0, 65535.0, 6553.5, 1e20, 1e30, -1e30}


def codigos_de_falta(x: pd.Series, vezes: int = 2) -> list[float]:
    """99, 999.0 ou -9999 que, na coluna, estão longe de todo o resto e aparecem pelo menos `vezes`."""
    x = x.dropna()
    resto = x[~x.isin(CODIGOS)]
    if len(x) < 20 or not len(resto):
        return []
    fora = []
    for v, n in x.value_counts().items():
        if v in CODIGOS and n >= vezes and (v < min(float(resto.min()), 0) - 50 or v > 1.5 * float(resto.quantile(0.999)) + 5):
            fora.append(float(v))
    return sorted(fora)


def so_falta(x: pd.Series, vmin: float | None = None, vmax: float | None = None, unidade: str = "") -> float | None:
    """O código, se a coluna não traz mais nada: um sensor que não está ligado sai como 99.0 em todas as linhas. Um número que pode ser
    medida (99 % de umidade) não é código."""
    x = x.dropna()
    if len(x) < 20 or x.nunique() != 1 or (v := float(x.iloc[0])) not in CODIGOS:
        return None
    pode_ser = (vmin is None or v >= vmin) and (vmax is None or v <= vmax) if vmin is not None or vmax is not None else unidade == "%" and 0 <= v <= 100
    return None if pode_ser else v


def pressao_na_altitude(alt: float) -> float:
    """Em kPa, na atmosfera padrão."""
    return 101.325 * (1 - 2.25577e-5 * alt) ** 5.25588


def unidade_pelo_valor(arm: str, x: pd.Series, alt: float | None = None) -> tuple[str | None, str]:
    """(unidade, por quê) de uma medida que o arquivo não diz em que unidade está. None: não dá para supor. `alt`: a altitude do aparelho, se a sabem."""
    x = x.dropna()
    para = DAS_MEDIDAS[arm][1]
    if not len(x):
        return para, "suposta"
    m = float(x.median())
    if arm == "atmos_pressure":
        for u, a, b in (("inHg", 25, 32), ("kPa", 55, 110), ("hPa", 800, 1100), ("Pa", 55000, 110000)):
            if a <= m <= b:
                return u, f"pelo valor, {m:.4g}"
        if alt is not None:
            servem = [u for u in ("hPa", "Torr", "psi", "bar", "atm") if abs(FF.CONVERSOES[(u, "kPa")](m) / pressao_na_altitude(alt) - 1) < 0.04]
            if len(servem) == 1:
                return servem[0], f"pelo valor, {m:.4g}, que é o de um lugar a {alt:g} m"
        return None, f"a pressão de {m:.4g} pode ser hPa, mmHg ou outra"
    if arm in ("temp_mean", "dew_point_mean"):
        if 230 <= m <= 330 and (x % 1 != 0).any():
            return "K", f"pelo valor, {m:.4g}"
        if m > 38 and 60 < float(x.max()) <= 134 and float(x.min()) > -80:       # o recorde de calor é 56,7 °C, e em K faria frio demais
            return "degF", f"pelo valor: {float(x.max()):.4g} não pode ser °C nem K"
        return ("degC", "suposta") if m <= 38 else (None, f"{m:.4g} pode ser " + ("K ou décimos de °C" if 230 <= m <= 330 else "°F"))
    if arm == "tbrg_precip_total":
        passos = pd.concat([x[x > 0], x.diff().abs()[lambda d: d > 1e-6]])
        menor = float(passos.min()) if len(passos) else 0.0
        if menor and abs(menor - 0.01) < 1e-4:            # nenhuma báscula tem 0,01 mm; as americanas têm 0,01 polegada
            return None, "os passos de 0,01 são os de um pluviômetro em polegadas"
        if menor and abs(menor - 0.254) < 1e-3:
            return "mm", "pelo tamanho da basculada, 0,254 mm"
        if menor and any(abs(menor - b) < 1e-3 for b in (0.1, 0.2, 0.25, 0.5)) and float((passos / menor - (passos / menor).round()).abs().max()) < 0.02:
            return "mm", f"pelo tamanho da basculada, {menor:.3g} mm".replace(".", ",")
        if menor:
            return None, "a chuva pode estar em mm ou em polegadas"
    if arm in ("down_short_hemisp", "down_short_diffuse_hemisp", "short_direct_normal"):
        return None, f"a radiação (até {float(x.max()):.4g}) pode estar em W/m², kJ/m² ou outra"
    if arm in ("wspd_mean", "wspd_max"):
        return (para, "suposta") if float(x.max()) == 0 else (None, "o vento pode estar em m/s, km/h, mph ou nós")
    if arm == "rh_mean" and float(x.max()) <= 1.05 and x.nunique() > 3:
        return "1", "pelo valor, de 0 a 1"
    return para, "suposta"


def ponto_de_orvalho(t_c, rh):
    """Magnus, em °C."""
    g = np.log(np.clip(rh, 0.1, 110) / 100.0) + 17.625 * t_c / (243.04 + t_c)
    return 243.04 * g / (17.625 - g)


def unidade_pelo_orvalho(t: pd.Series, rh: pd.Series, td: pd.Series) -> str | None:
    """A temperatura, a umidade e o ponto de orvalho só fecham a conta numa unidade: "degC", "degF" ou None."""
    d = pd.DataFrame({"t": t, "rh": rh, "td": td}).dropna()
    d = d[(d.rh > 5) & (d.rh <= 100) & (d.t - d.td > 1)]
    if len(d) < 20:
        return None
    d = d[d.t - d.td >= (d.t - d.td).median()]         # quase saturado, a conta quase fecha nas duas
    em_c = float((ponto_de_orvalho(d.t, d.rh) - d.td).abs().median())
    em_f = float((ponto_de_orvalho((d.t - 32) / 1.8, d.rh) - (d.td - 32) / 1.8).abs().median())
    if min(em_c, em_f) > 0.5 or max(em_c, em_f) < 2.5 * min(em_c, em_f) + 0.15:
        return None
    return "degC" if em_c < em_f else "degF"


def marca_pela_conta(numeros: pd.DataFrame) -> tuple[str, str, str, float] | None:
    """(marca, coluna que acumula, coluna que mede, correlação). Se uma coluna cresce, de uma linha para a outra, com o valor da linha de
    CHEGADA de outra, o valor é do intervalo que acabou ali, e o horário marca o fim; se cresce com o da linha de saída, marca o início.
    É assim com a atenuação e o carbono negro, com o contador e a taxa de chuva."""
    t = numeros[~numeros.index.duplicated()].iloc[:20000]
    t = t.loc[:, t.notna().mean() > 0.9].ffill().bfill()
    t = t.loc[:, t.nunique() > 10]
    if len(t) < 100 or t.shape[1] < 2:
        return None
    x = t.to_numpy(dtype=float)
    dt = np.diff(t.index.to_numpy()).astype("timedelta64[ms]").astype(float)
    d = np.diff(x, axis=0)
    # um recomeço do contador é um salto que não diz nada: fora as pontas de cada coluna
    normal = (dt <= 1.5 * np.median(dt))[:, None] & (np.abs(d - np.median(d, axis=0)) <= 30 * (np.quantile(np.abs(d - np.median(d, axis=0)), 0.9, axis=0) + 1e-12))
    votos = []
    for a in range(x.shape[1]):
        vale = normal[:, a]
        if vale.sum() < 100 or d[vale, a].std() == 0:
            continue
        for b in range(x.shape[1]):
            chega, sai = x[1:, b][vale], x[:-1, b][vale]
            if a == b or chega.std() == 0 or sai.std() == 0:
                continue
            fim, inicio = np.corrcoef(d[vale, a], chega)[0, 1], np.corrcoef(d[vale, a], sai)[0, 1]
            if max(fim, inicio) > 0.9 and abs(fim - inicio) > 0.2:
                votos.append(("fim" if fim > inicio else "inicio", str(t.columns[a]), str(t.columns[b]), round(float(max(fim, inicio)), 3)))
    if not votos or len({v[0] for v in votos}) > 1:
        return None
    return max(votos, key=lambda v: v[3])


def fuso_pelo_epoch(numeros: pd.DataFrame) -> tuple[str, float] | None:
    """(coluna, horas) de uma coluna de segundos desde 1970, que é sempre em UTC: quantas horas o relógio das linhas está à frente dela.
    Só vale se a diferença é a mesma em todas as linhas e é um fuso, de meia em meia hora."""
    linha = (numeros.index - pd.Timestamp(0)).total_seconds().to_numpy(dtype=float)
    for c in numeros.columns:
        x = numeros[c].to_numpy(dtype=float)
        if len(x) < 5 or not np.isfinite(x).all():
            continue
        x = x / 1000 if np.median(x) > 1e11 else x    # em milissegundos
        if not 6.3e8 < np.median(x) < 4.1e9:
            continue
        horas = (linha - x) / 3600
        meio = round(float(np.median(horas)) * 2) / 2
        if abs(meio) <= 14 and np.abs(horas - meio).max() < 0.05:
            return str(c), meio
    return None


# as siglas que aparecem escritas ao lado da hora e que são de um fuso só na prática
FUSOS = {k: f"Etc/GMT{h:+d}" for k, h in {"EST": 5, "EDT": 4, "CDT": 5, "MST": 7, "MDT": 6, "PST": 8, "PDT": 7, "HST": 10, "CET": -1, "CEST": -2, "EET": -2, "EEST": -3, "WEST": -1, "JST": -9, "KST": -9,
                                          "AEST": -10, "AEDT": -11, "NZST": -12, "BRT": 3, "BRST": 2, "ART": 3, "MSK": -3, "SAST": -2}.items()} | {"WET": "UTC", "UTC": "UTC", "GMT": "UTC"}


def meio_dia_solar_utc(dia: pd.Timestamp, lon: float) -> float:
    """A hora UTC em que o sol passa pelo meridiano, com a equação do tempo."""
    b = 2 * math.pi * (dia.day_of_year - 81) / 364
    equacao = 9.87 * math.sin(2 * b) - 7.53 * math.cos(b) - 1.5 * math.sin(b)
    return (12.0 - lon / 15.0 - equacao / 60.0) % 24


def horas_pelo_sol(radiacao: pd.Series, lon: float) -> float | None:
    """Quantas horas o relógio está adiantado em relação ao UTC, pelo centro da curva de radiação. None: sem dia que sirva.

    Uma nuvem à tarde puxa o centro para a manhã: por isso a mediana dos dias, e por isso a resposta serve para distinguir
    fusos, e não minutos. O dia é uma janela de 24 h que começa na hora mais escura, porque a noite pode cair no meio do dia do relógio."""
    x = radiacao.dropna()
    if len(x) < 40 or x.max() < 200:
        return None
    por_hora = x.groupby(x.index.hour).mean().reindex(range(24))
    if por_hora.isna().sum() > 6:
        return None
    ang = 2 * np.pi * por_hora.index.to_numpy() / 24
    w = por_hora.fillna(0).clip(lower=0).to_numpy()
    escuro = (math.atan2(float((w * np.sin(ang)).sum()), float((w * np.cos(ang)).sum())) / (2 * math.pi) * 24 + 12) % 24
    comeco = x.index.min().normalize() + pd.Timedelta(escuro - 24, "h")
    fora = []
    while comeco < x.index.max():
        dia = x[(x.index >= comeco) & (x.index < comeco + pd.Timedelta(24, "h"))]
        acima = dia[dia > 0.02 * x.max()]
        # o dia tem de estar inteiro, e não só de manhã: medida nas 24 h, ou do escuro ao escuro
        coberto = dia.index.max() - dia.index.min() if len(dia) else pd.Timedelta(0)
        do_escuro_ao_escuro = coberto > pd.Timedelta(14, "h") and max(dia.iloc[0], dia.iloc[-1]) <= 0.05 * acima.max()
        if len(acima) >= 6 and acima.max() >= 200 and (coberto > pd.Timedelta(20, "h") or do_escuro_ao_escuro):
            horas = (acima.index - comeco).total_seconds().to_numpy() / 3600
            centro = float((horas * acima.to_numpy()).sum() / acima.sum()) + escuro
            fora.append((centro - meio_dia_solar_utc(comeco + pd.Timedelta(12, "h"), lon) + 12) % 24 - 12)
        comeco += pd.Timedelta(24, "h")
    if not fora:
        return None
    a = np.deg2rad(np.array(fora) * 15)                    # +11,9 h e -11,9 h são quase a mesma resposta
    return round(math.degrees(math.atan2(np.median(np.sin(a)), np.median(np.cos(a)))) / 15, 2)


_NUM = r"([-+]?\d+(?:[.,]\d+)?)"
_BASCULA = r"(?:b[aá]scula\w*|tips?\b|tombamento\w*|puls[oe]\w*|event\w*|toque\w*|caneca\w*)"


def mm_por_evento(cabecalho: list[str], descricao: str = "") -> tuple[float, str] | None:
    """(quantos mm vale cada basculada, de onde veio): da descrição, ou de um ganho escrito no cabeçalho com "mm" ao lado."""
    for m in (re.search(rf"(?i){_BASCULA}\D{{0,20}}{_NUM}\s*(mm|in\b|pol)", descricao), re.search(rf"(?i){_NUM}\s*(mm|in\b|pol)\w*\s*(?:por|per|/|a cada|em cada)\s*{_BASCULA}", descricao)):
        if m:
            v = float(m[1].replace(",", ".")) * (1.0 if m[2].lower() == "mm" else 25.4)
            if 0.01 <= v <= 5:
                return round(v, 4), "da descrição"
    if any(re.search(r'(?i)(?:label|unit\w*|description)"?\s*[,;:=]\s*"?mm\b', x) for x in cabecalho):
        ganhos = {abs(float(m[1].replace(",", "."))) for x in cabecalho if (m := re.search(rf'(?i)(?:gain|ganho|scale|escala|multiplier|per ?tip|resolu\w+)[^,;:=]*[,;:=]\s*"?{_NUM}"?\s*$', x))}
        ganhos = {g for g in ganhos if 0.01 <= g <= 5 and g != 1}
        if len(ganhos) == 1:
            return ganhos.pop(), "do ganho escrito no cabeçalho do arquivo"
    return None


def sitio_no_cabecalho(cabecalho: list[str]) -> dict | None:
    """Latitude, longitude e altitude, se o cabeçalho diz as duas primeiras e elas fazem sentido."""
    achado = {}
    nomes = {"lat": r"lat(?:itude)?", "lon": r"lon(?:g(?:itude)?)?", "alt": r"alt(?:itude)?|elev(?:ation|a[cç][aã]o)?"}
    for x in cabecalho:                               # "Lat/Lon: -2.14, -59.00"
        m = re.search(rf'(?i)(?<![a-z])(?:{nomes["lat"]})\s*[/,;&]\s*(?:{nomes["lon"]})(?![a-z])\s*(?:\([^)]*\))?\s*[:=]\s*[(\[]?\s*([-+]?\d+\.\d+)[\s,;/]+([-+]?\d+\.\d+)', x)
        if m:
            achado = {"lat": float(m[1]), "lon": float(m[2])}
            break
    for chave, nome in nomes.items():
        for x in cabecalho if chave not in achado else ():
            m = re.search(rf'(?i)(?<![a-z])(?:{nome})(?![a-z])(?:\s*\([^)]*\))?([^\d\-+]{{0,12}}){_NUM}', x)
            # ",lat,long,11,11": entre o nome e o número há outro nome, e a linha é a dos nomes das colunas
            if m and not re.search(r"(?i)(?<![a-z])(?:lat|lon|alt|elev)", m[1]) and not re.search(rf"(?i)(?:{nomes['lat']})[\"']?\s*[,;\t|/]\s*[\"']?(?:{nomes['lon']})(?![a-z])", x):
                achado[chave] = float(m[2].replace(",", "."))
                break
    lat, lon = achado.get("lat"), achado.get("lon")
    if lat is None or lon is None or abs(lat) > 89.9 or abs(lon) >= 180 or lat == lon == 0:
        return None
    return achado


def sitio_nas_colunas(cols: list["Coluna"], numeros: pd.DataFrame) -> dict | None:
    """O lugar de um aparelho parado que escreve a latitude e a longitude em cada linha."""
    lugar = _onde(cols, numeros)
    if lugar is None or len(lugar := lugar.dropna()) < 5:
        return None
    lat, lon = float(lugar.lat.median()), float(lugar.lon.median())
    if (lugar.lat - lat).abs().quantile(0.98) > 0.003 or (lugar.lon - lon).abs().quantile(0.98) > 0.003 or lat == lon == 0 or lat == lon or abs(lat) > 89.9:
        return None
    alt = next((float(numeros[c.posicao].median()) for c in cols if c.posicao in numeros and c.unidade in ("", "m") and re.fullmatch(r"alt|altitude|elev|elevation|elevacao", _simples(c.limpo)) and -100 < numeros[c.posicao].median() < 9000), 0.0)
    return {"lat": round(lat, 5), "lon": round(lon - 360 if lon > 180 else lon, 5), "alt": alt}


# "temperatura em °F", "chuva (polegadas)", "wind speed in mph"
_NA_FRASE = {"temp_mean": r"temperatura\w*|temperature", "atmos_pressure": r"press[aã]o|pressure|bar[oô]metro|barometer", "wspd_mean": r"(?:velocidade do )?vento|velocidade|rajadas?|wind(?: speed)?|gusts?", "tbrg_precip_total": r"chuva|precipita\w+|rain\w*|rainfall",
             "down_short_hemisp": r"radia\w+|irradi\w+|solar", "rh_mean": r"umidade|humidity"}
_POR_EXTENSO = {"polegada": "in", "polegadas": "in", "graus fahrenheit": "degF", "graus celsius": "degC", "graus": "degC", "nos": "knot", "nós": "knot", "milibares": "hPa", "milimetros": "mm", "milímetros": "mm", "milhas por hora": "mph"}


def unidades_da_descricao(descricao: str) -> dict[str, str]:
    """As unidades que a pessoa disse, por medida."""
    fora = {}
    for arm, nome in _NA_FRASE.items():
        for m in re.finditer(rf"(?i)\b(?:{nome})\b[^.;,()]{{0,25}}?(?:\bem\b|\bin\b|\()\s*([^\s,;.()]+(?:\s(?:fahrenheit|celsius|por hora|hg))?)", descricao):
            for texto in (m[1], m[1].split(" ")[0]):  # "MJ/m² por hora" é MJ/m² em cada linha de uma hora
                u = _POR_EXTENSO.get(texto.lower()) or FF.unidade(texto)
                if arm not in fora and (u, DAS_MEDIDAS[arm][1]) in FF.CONVERSOES:
                    fora[arm] = u
    return fora


# "material particulado em µg/m³" vale para PM2.5 e PM10; "poluentes em ppb", para os gases também
_PARTICULAS = r"pm ?\d+(?: \d+)?(?: (?:cf|atm|env|st|std|[ab]|\d+))*"
_CLASSES = ((r"material particulado|particulados?|particulate matter|particulates?|particulas|particles|poeira|dust", _PARTICULAS),
            (r"poluentes|pollutants|contaminantes", rf"{_PARTICULAS}|no|no2|nox|o3|so2|co|nh3|ozone|ozonio"), (r"gases", r"no|no2|nox|o3|so2|co|nh3|h2s"))


# a descrição em português e as colunas em inglês: "vazão em ft³/s" é a unidade de Discharge
_MESMA_COISA = {r: k for k, v in {
    "vazao": "discharge streamflow flow caudal descarga", "oxigenio": "oxygen oxigeno", "dissolvido": "dissolved dissolvida disuelto", "condutividade": "conductivity conductance condutancia conductividad",
    "especifica": "specific especifico", "eletrica": "electrical electrica", "turbidez": "turbidity", "salinidade": "salinity salinidad", "nivel": "level stage gage gauge cota", "altura": "height",
    "profundidade": "depth profundidad", "agua": "water", "solo": "soil suelo", "umidade": "humidity moisture humedad humidade", "temperatura": "temperature temp", "ar": "air aire", "visibilidade": "visibility visibilidad",
    "luz": "light luminosidade illuminance iluminancia", "ruido": "noise", "corrente": "current corriente", "tensao": "voltage voltaje voltagem", "potencia": "power", "energia": "energy", "pressao": "pressure presion",
    "vapor": "vapour", "nuvens": "cloud clouds nubes", "neve": "snow nieve", "chuva": "rain rainfall precipitation precipitacao lluvia", "vento": "wind viento", "velocidade": "speed velocidad",
    "radiacao": "radiation radiacion irradiance irradiancia", "fluxo": "flux flujo", "calor": "heat", "metano": "methane ch4", "ozonio": "ozone ozono o3", "clorofila": "chlorophyll clorofila"}.items() for r in v.split()}


def _palavras(texto: str) -> set[str]:
    return {_MESMA_COISA.get(p, p) for p in _simples(texto).split()}


def unidade_dita_da_coluna(c: Coluna, descricao: str) -> str:
    """"umidade do solo e do ar em %" dá a unidade de Umidade_Solo, e "CO, NO e O3 em ppb", a das três: todas as palavras do nome estão antes da unidade, na
    mesma parte da frase, ou numa lista de nomes curtos que acaba nela."""
    palavras = {p for p in _palavras(c.limpo) if len(p) > 1}
    palavras = {p for p in palavras if not re.search(r"\d", p)} or palavras
    if not palavras:
        return ""
    for frase in re.split(r"[;:\n]|\.(?=\s|$)", descricao):
        antes_dela = 0
        for m in re.finditer(r"(?i)(?:\bem\b|\bin\b|\()\s*([^\s,;()]+?)\.?(?=[\s,;()]|$)", frase):
            u = _POR_EXTENSO.get(m[1].lower()) or FF.unidade(m[1])
            if u not in CONHECIDAS_UNIDADES:
                continue
            partes = frase[antes_dela:m.start()].split(",")
            antes_dela = m.end()
            lista = [partes[-1]]
            for x in reversed(partes[:-1]):
                if len(x.split()) > 2 or not x.strip():
                    break
                lista.append(x)
            if any(re.search(rf"\b(?:{classe})\b", _simples(partes[-1])) and re.fullmatch(membros, _simples(c.limpo)) for classe, membros in _CLASSES):
                return u
            if any(palavras <= _palavras(y) for x in lista for y in [x, *re.split(r"\se\s|\sand\s", x)]):
                return u
    return ""


def siglas_da_descricao(ditas: dict[str, str], cols: list[Coluna], numeros) -> list[str]:
    """Uma coluna "T" é a temperatura se a descrição fala de "temperatura em °C", ou se há uma "RH" ao lado, nenhuma outra coluna é e os números cabem numa.
    `numeros`: coluna -> valores."""
    lidas = []
    if "temp_mean" not in ditas and any(c.arm == "rh_mean" and re.fullmatch(r"rh|ur|hr", _simples(c.limpo)) for c in cols) and not any(c.arm == "temp_mean" for c in cols):
        so_t = [c for c in cols if not c.arm and not c.unidade and _simples(c.limpo) in ("t", "ta")]
        if len(so_t) == 1:
            so_t[0].arm = so_t[0].familia = "temp_mean"
            lidas.append(f"{so_t[0].nome!r}: temperatura do ar, pela sigla ao lado da umidade")
    for arm, u in ditas.items():
        if arm not in SIGLAS or any(c.arm == arm for c in cols):
            continue
        servem = [c for c in cols if not c.arm and not c.unidade and re.fullmatch(rf"(?:{SIGLAS[arm]})", _simples(c.limpo))]
        x = numeros(servem[0]) if len(servem) == 1 else None
        if x is None or len(x := x.dropna()) < 5:
            continue
        para, _, _, vmin, vmax = DAS_MEDIDAS[arm][1:6]
        if FF.CONVERSOES[(u, para)](x.quantile([0.1, 0.9])).between(vmin, vmax).all():
            servem[0].arm = servem[0].familia = arm
            servem[0].unidade, servem[0].estranhas = u, ()
            lidas.append(f"{servem[0].nome!r}: {DAS_MEDIDAS[arm][2]}, em {u}, pela sigla e pela descrição")
    return lidas


def colunas_da_descricao(descricao: str, cols: list[Coluna]) -> list[str]:
    """"T1 é a temperatura do ar em °C; P0: pressão na estação (hPa)": o que a pessoa diz de uma coluna, pelo nome dela, vale mais que o
    nome. Muda `cols` e devolve o que mudou. Só conta o que se reconhece: "chuva é acumulada" não diz que a coluna mudou de medida."""
    notas = []
    for c in cols:
        m = re.search(rf"(?<![\w]){re.escape(c.nome)}(?![\w])\s*(?:\(|:|=|\b(?:é|eh|is)\b)\s*(?:(?:a|o|the|an)\s+)?([^;\n]{{3,80}}?)(?=;|\.(?:\s|$)|\)\s*(?:[,;.]|e\b|and\b|$)|\n|$|,\s*(?:e\s+|and\s+)?\S+\s*(?:\(|:|=|\bé\b|\bis\b))", descricao)
        if not m:
            continue
        dito, u = m[1].strip(" ,"), ""
        if (fim := re.search(r"(?:,|\(|\bem\b|\bin\b)\s*([^\s,;()]+)\)?$", dito)) and (_POR_EXTENSO.get(fim[1].lower()) or FF.unidade(fim[1])) in CONHECIDAS_UNIDADES:
            u, dito = _POR_EXTENSO.get(fim[1].lower()) or FF.unidade(fim[1]), dito[:fim.start()].strip(" ,(")
        dito = dito or c.limpo
        u, simples = c.unidade or u, _simples(dito)
        arm = _o_que_e(simples, u)
        de_dentro = not arm and bool(re.search(rf"\b(?:{DE_DENTRO})\b", simples))
        if (arm or de_dentro or u and u != c.unidade) and (arm, u) != (c.arm, c.unidade):
            c.limpo, c.unidade, c.arm, c.familia, c.de_dentro, c.estatistica = dito, u, arm, arm, de_dentro, c.estatistica
            notas.append(f"{c.nome!r} é {dito}{f', em {u}' if u else ''}: da descrição")
    return notas


def da_legenda(cabecalho: list[str], cols: list[Coluna]) -> list[str]:
    """"T2M    MERRA-2 Temperature at 2 Meters (C)" no cabeçalho diz o que é a coluna T2M, e em que unidade."""
    frases, lidas = [], []
    for c in cols:
        if len(c.nome) < 2 or re.fullmatch(r"c\d+", c.nome):
            continue
        ditas = [m[1].strip() for x in cabecalho if (m := re.match(rf"[#\s\"'*;,-]*{re.escape(c.nome)}[\"']?\s*(?:[:=\t,;-]|\s{{2,}}|\s(?=[A-Z(]))\s*(.*[A-Za-z]{{3}}.*)$", x.strip()))]
        com_unidade = [(m[1].strip(), m[2].strip(" .;,")) for x in cabecalho if (m := re.match(rf"[#\s\"'*;,-]*{re.escape(c.nome)}\s*[(\[]([^()\[\]]{{1,20}})[)\]]\s*[;:,\t|-]\s*(.*[A-Za-z]{{3}}.*)$", x.strip()))
                       and FF.unidade(m[1].strip()) in CONHECIDAS_UNIDADES]
        if len(com_unidade) == 1:                     # "# Temperature (K);Temperature at 2 m above ground"
            if not c.unidade:
                c.unidade = FF.unidade(com_unidade[0][0])
                c.arm = c.familia = _o_que_e(_simples(c.limpo), c.unidade)
                c.estranhas = tuple(palavras_estranhas(_simples(c.limpo), c.arm)) if c.arm else ()
                c.arm = "" if c.estranhas else c.arm
                lidas.append(f"{c.nome!r} em {c.unidade}")
            continue
        if not ditas and re.fullmatch(r"\d+(?:_\d+)+", c.nome):
            ditas = [m[1] for x in cabecalho if (m := re.match(r"[#\s]*" + r"\s+".join(c.nome.split("_")) + r"\s+(.*[A-Za-z]{3}.*)$", x))]
        if len(ditas) == 1 and len(ditas[0]) <= 160:
            dita = ditas[0].rstrip(" .;")
            if (fim := re.search(r",\s*([^,]+)$", dita)) and FF.unidade(fim[1]) in CONHECIDAS_UNIDADES:      # "Discharge, cubic feet per second"
                dita = f"{dita[:fim.start()]} ({FF.unidade(fim[1])})"
            frases.append(f"{c.nome}: {dita}")
    da_medida = {}
    for x in cabecalho:
        m = re.match(r"[#\s\"'*;,-]*([A-Za-z][\w -]{2,40}?)\s*[(\[]([^()\[\]]{1,20})[)\]]\s*[;:,\t|-]\s*.*[A-Za-z]{3}", x)
        if m and (u := FF.unidade(m[2].strip())) in CONHECIDAS_UNIDADES and (arm := _o_que_e(_simples(m[1]), u)) and _simples(m[1]) not in {_simples(c.limpo) for c in cols}:
            da_medida.setdefault(arm, set()).add(u)
    if "down_short_hemisp" in da_medida:              # a da radiação vale para a difusa e a direta
        for outra in ("down_short_diffuse_hemisp", "short_direct_normal"):
            da_medida.setdefault(outra, da_medida["down_short_hemisp"])
    for c in cols:
        if c.arm and not c.unidade and len(da_medida.get(c.arm, ())) == 1:
            c.unidade = next(iter(da_medida[c.arm]))
            lidas.append(f"{c.nome!r} em {c.unidade}")
    notas = [n.replace(": da descrição", ": da legenda no cabeçalho do arquivo") for n in colunas_da_descricao("; ".join(frases), cols)] if frases else []
    return notas + ([f"unidades da legenda no cabeçalho do arquivo: {', '.join(lidas)}"] if lidas else [])


_DE_QUALIDADE = re.compile(r"\b(?:flags?|qc|qa|qual|quality|qualidade|calidad|valid\w*|approv\w*|cd|grade|symbol)\b")


def de_qualidade(cols: list[Coluna], texto: pd.DataFrame) -> list[str]:
    """As colunas em que o próprio arquivo marca o dado ruim: poucos códigos que mudam de uma linha para a outra."""
    return [c.nome for c in cols if c.nome in texto and _DE_QUALIDADE.search(_simples(c.nome)) and not re.search(r"\b(?:tz|time ?zone|agency|site)\b", _simples(c.nome)) and 2 <= texto[c.nome].nunique() <= 20]


def e_marca(c: Coluna, x: pd.Series | None) -> bool:
    """"resultQuality" ao lado de "water temperature": poucos números inteiros, que a unidade da linha de cima não faz virar medida."""
    x = x.dropna() if x is not None else pd.Series(dtype=float)
    return bool(_DE_QUALIDADE.search(_simples(c.nome)) and len(x) and x.nunique() <= 20 and (x == x.round()).all())


def nao_sao_numeros(texto: pd.Series, numeros: pd.Series) -> tuple[int, list[str]]:
    """(quantos, exemplos) dos valores escritos que não são número nem falta de medição: "76s", "<0.1", "T"."""
    t = texto.astype(str).str.strip()
    ruins = t[(t != "") & ~t.str.lower().isin(FALTA) & numeros.reset_index(drop=True).isna().to_numpy() & ~t.str.fullmatch(r"[-+]?[\d.,]+").to_numpy()]
    return len(ruins), list(ruins.unique()[:3])


_GENERICA = re.compile(r"value|valor|reading|leitura|measurement|medida|result|data ?value|average|mean|avg|media|concentration|concentracao")
_DO_QUE = re.compile(r"\b(?:param\w*|variable|variavel|pollutant|poluente|element|measure\w*|quantity|grandeza|metric|sensor type|type|property|indicator|analyte)\b")


def do_parametro(cols: list[Coluna], texto: pd.DataFrame) -> list[str]:
    """Uma linha por medida, com "parameter" = pm25 e "unit" = µg/m³ em todas: a coluna "value" é essa medida."""
    genericas = [c for c in cols if _GENERICA.fullmatch(_simples(c.limpo))]
    if len(genericas) != 1:
        return []
    for c in cols:
        if c.nome in texto and _DO_QUE.search(_simples(c.nome)):
            valores = [v for v in texto[c.nome].astype(str).str.strip().unique() if v]
            if len(valores) == 1 and re.search(r"[A-Za-z]{2}", valores[0]) and len(valores[0]) <= 40:
                g = genericas[0]
                g.limpo = valores[0]
                g.arm = g.familia = _o_que_e(_simples(valores[0]), g.unidade)
                return [f"{g.nome!r} é {valores[0]}: a coluna {c.nome!r} diz isso em todas as linhas"]
    return []


def unidades_nas_celulas(linhas: list[str]) -> bool:
    """Se quase toda linha de dados traz números com a unidade colada ou ao lado: "2024-01-01 00:00,23.4 °C,81 %"."""
    com_hora = [x for x in linhas[:2000] if re.search(r"\d[:h]\d{2}", x)]
    return len(com_hora) >= 20 and sum(bool(UNIDADE_NA_CELULA.search(x)) for x in com_hora) >= 0.9 * len(com_hora)


def quais_unidades(linhas: list[str], separador: str, largura: int) -> list[str]:
    """A unidade de cada coluna, das células. '' onde não há, ou onde muda de uma linha para a outra."""
    vistas = [Counter() for _ in range(largura)]
    for x in linhas[:2000]:
        campos = nomes_da_linha(x, separador)
        if len(campos) == largura:
            for c, conta in zip(campos, vistas):
                if m := UNIDADE_NA_CELULA.fullmatch(c.strip()):
                    conta[FF.unidade(m[2].replace(" ", ""))] += 1
    return [next(iter(c)) if len(c) == 1 and sum(c.values()) >= 5 else "" for c in vistas]


SIGLAS_DE_VERAO = {("EDT", "EST"): "America/New_York", ("CDT", "CST"): "America/Chicago", ("MDT", "MST"): "America/Denver", ("PDT", "PST"): "America/Los_Angeles",
                   ("CEST", "CET"): "Europe/Paris", ("EEST", "EET"): "Europe/Athens", ("BRST", "BRT"): "America/Sao_Paulo"}


def fuso_numa_coluna(texto: pd.DataFrame) -> tuple[str, str, str] | None:
    """(fuso, coluna, o que ela traz) de uma coluna que só diz o fuso de cada linha: "EST", "America/Bogota", "+02:00", "UTC-3". Fuso vazio: a sigla
    é de mais de um lugar."""
    for c in texto.columns:
        x = sorted({v for v in texto[c].astype(str).str.strip().unique() if v})
        if not x or len(x) > 2:
            continue
        if tuple(x) in SIGLAS_DE_VERAO:
            return SIGLAS_DE_VERAO[tuple(x)], c, " e ".join(x)
        if len(x) > 1:
            continue
        v = x[0]
        if v in FUSOS or v == "CST":
            return FUSOS.get(v, ""), c, v
        if v in zoneinfo.available_timezones() and "/" in v:
            return v, c, v
        if m := re.fullmatch(r"(?:UTC|GMT)?([-+])(\d{1,2})(?::?(\d{2}))?", v):
            if (v[0] in "UG" or m[3]) and int(m[2]) <= 14 and m[3] in (None, "00"):
                h = int(m[2]) * (-1 if m[1] == "-" else 1)
                return ("UTC" if not h else f"Etc/GMT{-h:+d}"), c, v
    return None


def fuso_no_cabecalho(cabecalho: list[str], horas: pd.Series) -> tuple[str, str] | None:
    """(fuso, sigla) de um horário do cabeçalho com a sigla do fuso ao lado ("Mission Start Time: Mon May 04 10:44:01 CEST 2026"), se ele é o da
    primeira ou o da última linha: é o mesmo relógio."""
    pontas = {f"{x:%H:%M}" for x in (horas.iloc[0], horas.iloc[-1])} if len(horas) else set()
    achados = {(FUSOS[m[2]], m[2]) for x in cabecalho for m in re.finditer(r"\b(\d{1,2}:\d{2})(?::\d{2})?\s+([A-Z]{3,4})\b", x) if m[2] in FUSOS and m[1].zfill(5) in pontas}
    return achados.pop() if len({f for f, _ in achados}) == 1 else None


_DE_TEMPO = re.compile(r"(?i)\b(?:date|time|timestamp|datum|zeit|uhrzeit|hora|heure|data|fecha|ora|datetime)\b")


def fuso_ao_lado(cabecalho: list[str], nomes_do_tempo: list[str]) -> tuple[str, str] | None:
    """(fuso, sigla) de "Datum + Zeit (CET)" ou "Time [EST]", numa célula do cabeçalho ou no nome da coluna do horário; ou da coluna chamada "MST"."""
    celulas = [x.strip() for linha in cabecalho for x in re.split(r"[;,\t|]", linha)]
    achados = {n.strip() for n in nomes_do_tempo if n.strip() in FUSOS}
    for x in (*nomes_do_tempo, *celulas):
        if len(x) < 60 and _DE_TEMPO.search(x):
            achados |= {m for m in re.findall(r"(?<![A-Za-z])([A-Z]{3,4})(?![A-Za-z])", x) if m in FUSOS}
    return (FUSOS[s := achados.pop()], s) if len({FUSOS[s] for s in achados}) == 1 else None


_CHAVE_DO_FUSO = r"(?:(?:utc|gmt|time|tz|zone)[ _-]*(?:offset|zone|shift|difference)|offset[ _-]*(?:from[ _-]*|to[ _-]*)?(?:utc|gmt)|time ?zone|zeitzone|fuseau(?:[ _]horaire)?|fuso(?:[ _]hor[aá]rio)?|huso(?:[ _]horario)?)"
_MEIAS_HORAS = {5.5: "Asia/Kolkata", 9.5: "Australia/Darwin", 5.75: "Asia/Kathmandu", 6.5: "Asia/Yangon", 4.5: "Asia/Kabul", 3.5: "Asia/Tehran"}      # sem horário de verão


def fuso_do_desvio(horas: float) -> str | None:
    if horas != round(horas):
        return _MEIAS_HORAS.get(horas)
    return None if abs(horas) > 14 else "UTC" if not horas else f"Etc/GMT{-int(horas):+d}"


def desvio_no_cabecalho(cabecalho: list[str]) -> tuple[str, str] | None:
    """(fuso, o que está escrito) de uma linha do cabeçalho que dá a diferença para o UTC: "Time Offset = -04:00:00", "utc_offset_seconds,-10800", "Time zone: GMT+1"."""
    achados = {}
    for x in cabecalho:
        x = x.strip().strip(",;\t")
        if m := re.search(r"(?i)\btime (?:reference|standard|system|base)(?: *\([^)]*\))?[\"']?\s*[:=,;\t]\s*[\"']?(?:utc?|gmt|universal time)\b", x):
            achados["UTC"] = m[0].strip(" ,;\t")
        if m := re.search(rf'(?i)\b{_CHAVE_DO_FUSO}(?:[ _]*\(?(s|sec\w*|seg\w*|h|hours?|horas?)\)?)?["\']?\s*[:=,;\t]\s*["\']?((?:utc|gmt)?\s*[-+]?\s*\d{{1,5}}(?:[.,]\d+)?(?::\d{{2}}){{0,2}})\s*(?:h|hours?|horas?|hrs?)?["\']?\s*(?:$|[,;\t#])', x):
            n = re.fullmatch(r"(?i)(?:utc|gmt)?\s*([-+]?)\s*(\d{1,5}(?:[.,]\d+)?)(?::(\d{2}))?(?::\d{2})?", m[2].strip())
            v = float(n[2].replace(",", ".")) + int(n[3] or 0) / 60
            v = (v / 3600 if (m[1] or "").lower().startswith("s") else v) * (-1 if n[1] == "-" else 1)
            if fuso := fuso_do_desvio(v):
                achados[fuso] = m[0].strip(" ,;\t")
    return achados.popitem() if len(achados) == 1 else None


def hora_esquecida(tab: Tabela, colunas: list[int], formato: str) -> tuple[str, str] | None:
    """(coluna, exemplo) de uma coluna com a hora e os minutos, se a leitura escolhida não tem os minutos: ela leu a data e deixou a hora para trás."""
    if re.search(r"%M", formato) or not re.search(r"%[HIYymdj]", formato):
        return None
    for j in tab.dados.columns:
        x = tab.dados[j].head(300).str.strip()
        if j not in colunas and x.str.match(r"(?:\D*\s)?\d{1,2}[:h]\d{2}").mean() > 0.9 and x.nunique() >= 3:
            return tab.nomes[j], x.iloc[0]
    return None


def fuso_no_nome(nome: str) -> tuple[str, str] | None:
    """(fuso, sigla) de um nome com a sigla logo depois da hora: "Weather_2017_10_04_18_46_22_EDT.csv". Solta no nome, "EST" pode ser estação."""
    achados = {m for m in re.findall(r"\d{2}[_\-.h:]?\d{2}[ _\-]?([A-Z]{3,4})(?![A-Za-z])", nome) if m in FUSOS}
    return (FUSOS[s := achados.pop()], s) if len(achados) == 1 else None


def decimais_partidos(tab: Tabela, linhas: list[str]) -> int:
    """Quantos números no fim de cada linha a vírgula decimal partiu em dois campos: 0, se nenhum. O cabeçalho tem esses campos a menos, e cada par é
    um inteiro e mais algarismos: "4/05/26 10:44:01,C,28,677" embaixo de "Date/Time,Unit,Value"."""
    if tab.separador != "," or tab.linha_dos_nomes is not None or not tab.primeira:
        return 0
    acima = next((c for i in range(tab.primeira - 1, -1, -1) if len(c := nomes_da_linha(linhas[i], ",")) > 1), [])
    k = tab.largura - len(acima)
    if k < 1 or len(acima) <= k or not _de_letras(acima) or _so_unidades(acima):
        return 0
    for j in range(tab.largura - 2 * k, tab.largura, 2):
        inteiro, casas = tab.dados[j].str.strip(), tab.dados[j + 1].str.strip()
        if not inteiro.str.fullmatch(r"-?\d+").all() or not casas.str.fullmatch(r"\d{1,6}").all():
            return 0
    return k


def nomes_da_lista(texto: str, largura: int, na_prosa: bool = False) -> list[str] | None:
    """Os nomes das colunas de um arquivo sem nomes: uma lista separada por vírgula, ponto e vírgula ou linha. `na_prosa`: numa descrição, só
    vale o que vem depois de "Colunas:". Em qualquer dos dois, tem de haver um nome para cada coluna."""
    m = re.search(r"(?is)\b(?:colunas|columns|campos|fields)\b[^:\n]{0,40}:\s*(.+?)(?:\.\s|\.?$)", texto)
    linhas = [] if na_prosa else [texto, *texto.splitlines()]      # um arquivo com os nomes numa das linhas também serve
    for corpo in ([m[1]] if m else []) + linhas:
        for sep in (r"\n", ";", r"\t", r",(?![^(\[]*[)\]])"):
            partes = [x.strip().strip('"').strip() for x in re.split(sep, corpo.strip().strip(",;"))]
            if len(partes) == largura - 1 and re.search(r"\s(?:e|and)\s", partes[-1]):
                partes = partes[:-1] + re.split(r"\s(?:e|and)\s", partes[-1], maxsplit=1)
            if len(partes) == largura and all(partes):
                return nomear(partes)
    return None


E_TEMPO = re.compile(r"\b(?:dat[ae]|dia|day|hora|hour|horario|time|tempo|timestamp|ano|year|mes|month|minutos?|minutes?|min|segundos?|seconds?|sec|epoch|unix|utc|doy|julian[ao]?)\b")


def tempo_fora_do_lugar(nomes: list[str], do_tempo: list[int]) -> str | None:
    """Os nomes dados à parte têm de casar com os valores: a data e a hora no lugar em que estão. Uma lista deslocada de uma coluna troca tudo."""
    errado = [j for j, n in enumerate(nomes) if bool(E_TEMPO.search(_simples(re.sub(r"\([^()]*\)|\[[^\[\]]*\]", " ", n)))) != (j in do_tempo)]
    if not errado:
        return None
    return f"pelos valores, a data e a hora estão na coluna {' e '.join(str(j + 1) for j in do_tempo)}; na lista, " + ", ".join(f"a {j + 1} é {nomes[j]!r}" for j in errado[:3])
