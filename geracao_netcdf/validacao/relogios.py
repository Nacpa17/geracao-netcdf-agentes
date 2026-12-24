"""Os relógios, evento por evento: a mesma chuva tem de aparecer no mesmo minuto em todos.

A defasagem é medida par a par. Com três instrumentos, dois que batem entre si mostram qual é o
relógio errado; com dois, só dá para dizer que eles não batem.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from geracao_netcdf.validacao.dados import Serie
from geracao_netcdf.validacao.pares import concordam


def melhor_defasagem(y: np.ndarray, ref: np.ndarray, busca: int) -> tuple[int, float, float]:
    """Defasagem (min) que melhor alinha `y` com `ref` (positiva: `y` atrasado), a correlação nela e a
    correlação sem deslocar. Por convolução; as duas séries têm folga de `busca` minutos nas pontas."""
    y, ref = y - y.mean(), ref - ref.mean()
    norma = np.sqrt((y**2).sum() * (ref**2).sum())
    if norma <= 0:
        return 0, 0.0, 0.0
    n = len(y)
    f = 1 << int(np.ceil(np.log2(2 * n)))
    c = np.fft.irfft(np.fft.rfft(y, f) * np.conj(np.fft.rfft(ref, f)), f) / norma
    lags = np.arange(-busca, busca + 1)
    v = c[lags % f]
    k = int(np.argmax(v))
    return int(lags[k]), float(v[k]), float(c[0])


class Relogios:
    """`lag[a, b][i]`: quantos minutos `a` está atrasado em relação a `b` no evento i (NaN se não dá
    para medir). `fora[i]`: (instrumento, defasagem, quantos vizinhos têm a mesma), ou None."""

    def __init__(self, series: dict[str, Serie], e: pd.DataFrame, prot):
        self.c, self.e = prot["relogio"], e
        self.aps = list(series)
        self.tol = {a: self.c["tolerancia_min"].get(a, 1) for a in self.aps}
        self.pares = [(a, b) for k, a in enumerate(self.aps) for b in self.aps[k + 1:]]
        self.lag = {p: np.full(len(e), np.nan) for p in self.pares}
        self.corr = {p: np.full(len(e), np.nan) for p in self.pares}
        self.fora: list[tuple[str, int, int] | None] = [None] * len(e)
        if not len(e):
            return
        n = len(next(iter(series.values())))
        x = {a: np.nan_to_num(s.v["mm"]) for a, s in series.items()}
        busca, k = self.c["busca_min"], np.ones(5) / 5                # a báscula vem aos saltos
        for i, ev in enumerate(e.itertuples()):
            p, q = max(0, ev.a - busca), min(n, ev.b + busca)
            liso = {a: np.convolve(v[p:q], k, "same") for a, v in x.items()}
            for a, b in self.pares:
                mm = liso[a].sum(), liso[b].sum()
                if min(mm) < 1.0:
                    continue
                lag, corr, zero = melhor_defasagem(liso[a], liso[b], busca)
                if corr < self.c["correlacao_min"]:
                    continue
                if abs(lag) > self._tolerancia(a, b) and (corr - zero < self.c["ganho_min"] or not concordam(*mm, prot)):
                    continue              # não ganha o bastante, ou perdeu chuva: não é o relógio
                self.lag[a, b][i], self.corr[a, b][i] = lag, corr
        self._quem()

    def _tolerancia(self, a: str, b: str) -> int:
        return max(self.tol[a], self.tol[b])

    def _de(self, a: str, b: str, i: int) -> float:
        return self.lag[a, b][i] if (a, b) in self.lag else -self.lag[b, a][i]

    def _quem(self) -> None:
        """O instrumento que não bate com os outros dois, que batem entre si."""
        bruto: list[tuple[str, int] | None] = []
        for i in range(len(self.e)):
            achado = None
            for a in self.aps:
                outros = [b for b in self.aps if b != a]
                if len(outros) != 2:
                    continue
                d = [self._de(a, b, i) for b in outros]
                entre = self._de(outros[0], outros[1], i)
                if all(abs(v) > self._tolerancia(a, b) for v, b in zip(d, outros)) and abs(entre) <= self._tolerancia(*outros) \
                        and abs(d[0] - d[1]) <= self._tolerancia(*outros) + 1:
                    achado = (a, int(round(np.mean(d))))
            bruto.append(achado)
        t = self.e["inicio"].to_numpy()
        for i, x in enumerate(bruto):
            if x:
                perto = np.nonzero(np.abs(t - t[i]) <= np.timedelta64(self.c["vizinhos_dias"], "D"))[0]
                iguais = sum(bruto[j] is not None and bruto[j][0] == x[0] and abs(bruto[j][1] - x[1]) <= 3 for j in perto if j != i)
                self.fora[i] = (*x, iguais)

    def resumo(self) -> list[dict]:
        saida = []
        for (a, b), v in self.lag.items():
            tem = np.isfinite(v)
            if not tem.any():
                continue
            tol = self._tolerancia(a, b)
            longe = np.nonzero(tem & (np.abs(v) > tol))[0]
            saida.append({"par": [a, b], "eventos": int(tem.sum()), "mediana_min": float(np.median(v[tem])), "dentro": float((np.abs(v[tem]) <= tol).mean()),
                          "tolerancia_min": tol, "fora": [{"id": self.e["id"].iloc[i], "inicio": f"{self.e['inicio'].iloc[i]:%Y-%m-%d %H:%M}",
                                                           "defasagem_min": int(v[i]), "correlacao": round(float(self.corr[a, b][i]), 3)} for i in longe]})
        return saida
