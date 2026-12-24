"""O que o grupo decidiu entra no NetCDF: a recomendação que uma pessoa aceitou vira uma marca no arquivo.

O segundo agente só recomenda. Quando alguém aceita, com nome, a decisão fica em
<saida>/validacao/decisoes.jsonl com os minutos exatos de que ela fala. Aqui o gerador lê essas linhas e liga um
bit no qc das variáveis do aparelho, nesses minutos e em mais nenhum. O valor medido não muda, e o atributo global
`quality_decisions` diz qual foi a decisão, de quem e quando. Quem usa o arquivo escolhe o que fazer com a marca:

    chuva = ds["tbrg_precip_rate"][:]
    ruim = ds["qc_tbrg_precip_rate"][:] & 8 > 0          # bit 4: alguém disse que não é para usar

São dois bits: um para o que não serve (pluviômetro entupido, chuva que não caiu, sensor parado) e outro para o que
pede cuidado (relógio, calibração, laser fraco). Quais, e em que variáveis, está na seção `constantes` do esquema,
em `decision_bits`. O esquema que o grupo usa no RD-80 não os tem, e por isso sai como sempre: lá as marcas só
entram com o da proposta (`--proposta`).

Vale a última decisão de cada recomendação, e uma recusa posterior sobre os mesmos minutos tira a marca.

O segundo agente confere as marcas com código dele (validacao/auditor.py).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

NENHUMA = "none"
# causa -> (não serve?, o que o atributo do arquivo diz)
CAUSAS = {
    "surto": (True, "counts recorded at power failures, not rain"),
    "falsa_chuva": (True, "drops seen only by this instrument, not rain"),
    "botao_de_teste": (True, "processor test button"),
    "mudo": (True, "zeros recorded while the sensor was not responding, not dry weather"),
    "entupido": (True, "clogged rain gauge"),
    "basculadas_sem_chuva": (True, "bucket tips without rain, cleaning or test"),
    "relogio": (False, "wrong clock"),
    "escala": (False, "calibration"),
    "laser_fraco": (False, "weak laser signal"),
    "incoerencia_interna": (False, "reported rain does not match the spectrum"),
}
DO_PERIODO = {"entupido", "mudo", "relogio", "escala", "laser_fraco"}        # falam de um período inteiro, e não de minutos soltos dentro dele


@dataclass(frozen=True)
class Decisao:
    id: str
    causa: str
    trechos: tuple[tuple[pd.Timestamp, pd.Timestamp], ...]       # [começo, fim), em UTC
    por: str
    quando: str

    @property
    def ruim(self) -> bool:
        return CAUSAS.get(self.causa, (False, ""))[0]


def _sem(trechos, tirar) -> tuple:
    """Os trechos sem as partes que estão em `tirar`."""
    for a, b in tirar:
        novos = []
        for i, j in trechos:
            novos += [(x, y) for x, y in ((i, min(j, a)), (max(i, b), j)) if x < y]
        trechos = novos
    return tuple(trechos)


def ler(saida: str | Path) -> tuple[list[dict], int]:
    """(as respostas, na ordem; quantas linhas não deu para ler). Uma linha cortada por falta de energia não pode
    parar a rotina nem apagar as marcas das outras."""
    p = Path(saida) / "validacao" / "decisoes.jsonl"
    linhas, ruins = [], 0
    for x in filter(str.strip, p.read_text(encoding="utf-8", errors="replace").splitlines() if p.exists() else []):
        try:
            linhas.append(json.loads(x))
        except ValueError:
            ruins += 1
    return linhas, ruins


def aceitas(saida: str | Path, aparelho: str) -> list[Decisao]:
    """As decisões que valem para o aparelho, da mais antiga para a mais nova."""
    linhas, _ = ler(saida)
    ultima = {d["id"]: n for n, d in enumerate(linhas)}
    valem: list[Decisao] = []
    for n, d in enumerate(linhas):
        r = d["recomendacao"]
        if ultima[d["id"]] != n or r["aparelho"] != aparelho:
            continue
        trechos = tuple((pd.Timestamp(a), pd.Timestamp(b)) for a, b in r.get("trechos") or ([[r["de"], r["ate"]]] if r["causa"] in DO_PERIODO else []))
        if d["resposta"] == "aceita":
            valem.append(Decisao(d["id"], r["causa"], trechos, d["por"], d["quando_utc"]))
        else:
            valem = [Decisao(x.id, x.causa, _sem(x.trechos, trechos), x.por, x.quando) if x.causa == r["causa"] else x for x in valem]
    return [x for x in valem if x.trechos]


def do_dia(decisoes: list[Decisao], dia: pd.Timestamp) -> list[Decisao]:
    """As que tocam no dia, só com os trechos dele."""
    fim = dia + pd.Timedelta(1, unit="D")
    fora = []
    for x in decisoes:
        t = tuple((max(a, dia), min(b, fim)) for a, b in x.trechos if a < fim and b > dia)
        if t:
            fora.append(Decisao(x.id, x.causa, t, x.por, x.quando))
    return fora


def dias(decisoes: list[Decisao]) -> set[str]:
    """Todos os dias em que alguma delas toca (AAAA-MM-DD)."""
    um_minuto = pd.Timedelta(1, unit="min")
    return {f"{d:%Y-%m-%d}" for x in decisoes for a, b in x.trechos for d in pd.date_range(a.normalize(), (b - um_minuto).normalize(), freq="D")}


def assinatura(do_dia_: list[Decisao]) -> str:
    """Resume o que marca o dia: se mudar, o arquivo é refeito. Vazia se nada marca."""
    if not do_dia_:
        return ""
    return hashlib.sha256("\n".join(f"{x.id}|{x.causa}|{x.trechos}|{x.por}|{x.quando}" for x in do_dia_).encode()).hexdigest()[:12]


def marcar(variaveis: dict, bits: dict, tempos: pd.DatetimeIndex, do_dia_: list[Decisao]) -> None:
    """Liga os bits, no lugar. `bits`: a seção `decision_bits` do esquema."""
    for x in do_dia_:
        minutos = np.zeros(len(tempos), dtype=bool)
        for a, b in x.trechos:
            minutos |= np.asarray((tempos >= a) & (tempos < b))
        bit = 1 << (int(bits["bad" if x.ruim else "suspect"]) - 1)
        for nome in bits["variables"].get(x.causa, bits["variables"]["default"]):
            q = np.asarray(variaveis[nome])
            variaveis[nome] = np.where(minutos, q | bit, q)


def texto(do_dia_: list[Decisao]) -> str:
    """O atributo `quality_decisions`: uma decisão por linha."""
    linhas = []
    for x in do_dia_:
        o_que = CAUSAS.get(x.causa, (False, x.causa))[1]
        vai = f"{len(x.trechos)} parts between {x.trechos[0][0]:%H:%M} and " if len(x.trechos) > 1 else f"{x.trechos[0][0]:%H:%M} to "
        fim = "24:00" if x.trechos[-1][1].normalize() > x.trechos[0][0].normalize() else f"{x.trechos[-1][1]:%H:%M}"
        linhas.append(f"{x.id}: {o_que}; {vai}{fim} UTC; {'bad' if x.ruim else 'suspect'}; accepted by {x.por} on {x.quando[:10]}")
    return "\n".join(linhas) or NENHUMA
