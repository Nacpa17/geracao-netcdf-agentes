"""O dado cru do RD-80: um código por gota, como o processador o manda pela porta serial.

    10:03:21:21:00:00= 48 59 38 4b 56 43 ...
    10:03:21:21:00:10= 30 3b 41 3d

Cada linha é um intervalo curto (10 s) e cada par hexadecimal é o canal da gota (1 a 127). As 20
classes do DISDRODATA são faixas de canais (guia 2.0, seção 4.2, "Output code of processor RD-80").
É assim que gravaram, por exemplo, os RD-80 de Alcântara (CHUVA, 2010) e da costa da Virgínia
(NOAA, 2004). A tabela foi conferida com os dias de Alcântara que o CPTEC publica já convertidos: as
contagens das 20 classes saem iguais, minuto a minuto.
"""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

FIM_DA_CLASSE = [13, 23, 31, 38, 44, 54, 62, 69, 75, 81, 87, 93, 98, 103, 108, 112, 117, 121, 126, 127]
LINHA = re.compile(r"\s*(\d\d:\d\d:\d\d:\d\d:\d\d:\d\d)=((?:\s*[0-9A-Fa-f]{2})*)\s*")


def e_gotas(texto: str) -> bool:
    """O arquivo é o dado cru? (quase toda linha no formato; a última pode estar cortada)"""
    linhas = [x for x in texto.splitlines()[:400] if x.strip()]
    return len(linhas) >= 3 and sum(bool(LINHA.fullmatch(x)) for x in linhas) >= 0.95 * len(linhas) - 1


def ler(textos: list[str], integracao: int = 60) -> tuple[pd.DataFrame, int]:
    """(tabela com n1..n20 e Interval, linhas que não deu para ler). O índice é o começo de cada
    intervalo de `integracao` segundos no relógio do arquivo; Interval é o tempo de fato medido, que
    é menor quando faltam linhas. O código 00 aparece de vez em quando e não é gota: os canais vão de
    1 a 127."""
    classe = np.searchsorted(FIM_DA_CLASSE, np.arange(128))      # canal -> classe, a partir de 0
    tempos, contagens, ruins = [], [], 0
    for texto in textos:
        for linha in texto.splitlines():
            if not linha.strip():
                continue
            m = LINHA.fullmatch(linha)
            if m is None:
                ruins += 1
                continue
            canais = np.array([int(x, 16) for x in m[2].split()], dtype=int)
            tempos.append(m[1])
            contagens.append(np.bincount(classe[canais[(canais >= 1) & (canais <= 127)]], minlength=20))
    if not tempos:
        return pd.DataFrame(), ruins
    df = pd.DataFrame(np.array(contagens), columns=[f"n{i}" for i in range(1, 21)],
                      index=pd.to_datetime(tempos, format="%y:%m:%d:%H:%M:%S"))
    df = df[~df.index.duplicated()].sort_index()
    d = (df.index[1:] - df.index[:-1]).total_seconds()
    curto = int(pd.Series(d).mode().iloc[0]) if len(d) else 10
    df["Interval"] = min(curto, integracao)
    return df.groupby(df.index.floor(f"{max(integracao, curto)}s")).sum(), ruins
