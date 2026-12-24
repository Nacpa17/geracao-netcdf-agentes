"""O que os leitores do auditor têm em comum: o registro do bruto, a grade do dia e o jeito de comparar."""
from __future__ import annotations

import gzip
from dataclasses import dataclass, field

import numpy as np

DIA_S = 86400


@dataclass
class Registros:
    """O que o bruto tem de um dia: um registro por linha, por telegrama ou, no Picarro, por minuto."""
    inicio: np.ndarray                                    # s desde 00:00 UTC
    dura: np.ndarray                                      # s
    v: dict[str, np.ndarray]
    desde_o_anterior: np.ndarray | None = None            # s: entre os começos (RD-80) ou entre os fins (Parsivel²)
    serial: set[str] = field(default_factory=set)
    relogio_min: float | None = None                      # relógio do aparelho menos o do computador que gravou (MAAP)
    fixas: dict = field(default_factory=dict)             # o que não muda no dia: as alturas do ceilômetro e do radar de chuva

    def __len__(self) -> int:
        return len(self.inicio)


def texto(b: bytes) -> str:
    while b[:2] == b"\x1f\x8b":
        b = gzip.decompress(b)
    return b.decode("latin-1").replace("\0", "")


def num(t: str) -> float:
    try:
        return float(t.strip().strip('"').replace(",", "."))
    except ValueError:
        return np.nan


def na_grade(x: np.ndarray, sel: np.ndarray, vazio=np.nan) -> np.ndarray:
    """O valor do registro escolhido para cada passo da grade; `vazio` onde não há registro."""
    x = np.asarray(x, dtype=float)
    fora = np.full((len(sel), *x.shape[1:]), vazio, dtype=float)
    tem = sel >= 0
    fora[tem] = x[sel[tem]]
    return fora


def qc_da_faixa(x: np.ndarray, faixa: tuple[float, float]) -> np.ndarray:
    """Bits da ARM: 1 sem valor, 2 abaixo do mínimo, 4 acima do máximo."""
    with np.errstate(invalid="ignore"):
        return np.where(np.isnan(x), 1, np.where(x < faixa[0], 2, 0) + np.where(x > faixa[1], 4, 0))


def pt(x: float) -> str:
    return "sem valor" if not np.isfinite(x) else f"{x:.6g}".replace(".", ",")


def hora(k: int, passo_s: int = 60) -> str:
    """A hora do passo k da grade."""
    return f"{k * passo_s // 3600:02d}:{k * passo_s // 60 % 60:02d}"


def fecha(nome: str, a: np.ndarray, b: np.ndarray, tolerancia, passo: int, parte: float = 1.0, minimo: int = 5) -> tuple[bool, str, str]:
    """(a conta foi feita, o problema, o aviso). Uma coluna trocada ou uma unidade errada estraga quase todos os passos. Se a
    conta só falha em alguns, a leitura está certa, e quem não estava bem era o aparelho."""
    vale = np.isfinite(a) & np.isfinite(b)
    if vale.sum() < minimo:
        return False, "", ""
    longe = vale & (np.abs(a - b) > tolerancia)
    if longe.sum() <= (1 - parte) * vale.sum():
        return True, "", ""
    k = int(np.flatnonzero(longe)[0])
    texto = f"a conta de que {nome} não fecha em {int(longe.sum())} de {int(vale.sum())} passos (às {hora(k, passo)}: {pt(float(a[k]))} e {pt(float(b[k]))})"
    return (True, texto, "") if longe.sum() > vale.sum() / 2 else (True, "", texto)
