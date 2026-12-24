"""A falsa chuva do RD-80 é falta de energia no sítio? Pergunta a duas testemunhas que não entraram no ajuste do validador:

- as notas que o grupo escreve toda semana no servidor (`Relatorio/AAAA/Wnn/Status_MIRA35C.txt`), em inglês e à mão, com a
  hora das quedas de energia que desligaram o radar de nuvens;
- o ceilômetro, que manda um telegrama a cada 15 s: quando a energia cai, ele para.

    python scripts/energia_do_sitio.py --saida netcdf_atto --guardar /tmp/energia

`--saida` é a pasta dos NetCDFs (o padrão eletrônico sai do RD-80), e `--guardar`, onde ficam os arquivos baixados. O resultado
de dezembro de 2026 está em docs/validacao.md. Os dados são do grupo, e não ficam no repositório.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

import numpy as np
import pandas as pd

from geracao_netcdf.validacao import fonte as FO, protocolo as PR
from geracao_netcdf.validacao.dados import arquivos_do_periodo
from geracao_netcdf.validacao.investigacao import tem_padrao_eletronico
from geracao_netcdf.validacao.perfis import _telegramas, ler_netcdf3

PERTO_MIN, FALHA_MIN, CURTO_MIN = 15, 2, 5
_DATA, _HORA = r"(20\d\d-\d\d-\d\d)", r"(\d\d:\d\d|\d{4}|\d\d)"
_JEITOS = [re.compile(p) for p in (rf"{_DATA} {_HORA}(?: UTC)? and {_DATA} {_HORA}(?: UTC)?", rf"{_DATA} {_HORA}(?: UTC)? and {_HORA} UTC",
                                   rf"{_DATA} between {_HORA} and {_HORA} UTC")]


def quedas(texto: str) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """As quedas de energia de uma nota: "Power outage between 2023-03-17 08 and 12 UTC". Fica de fora o que foi desligado por
    outro motivo."""
    def quando(dia: str, hora: str) -> pd.Timestamp:
        h = hora.replace(":", "").ljust(4, "0")
        return pd.Timestamp(dia) + pd.Timedelta(int(h[:2]) * 60 + int(h[2:]), unit="min")
    fora = []
    for frase in re.split(r"(?<=[a-zA-Z0-9)])\. (?=[A-Z])|; ", " ".join(texto.split())):
        if not re.search(r"power|generator", frase, re.I):
            continue
        for i, jeito in enumerate(_JEITOS):
            for m in jeito.finditer(frase):
                g = m.groups()
                a, b = quando(g[0], g[1]), quando(g[2], g[3]) if i == 0 else quando(g[0], g[2])
                if b - a > pd.Timedelta(300, unit="D"):          # "2024-05-17 1730 and 2025-05-20": o ano saiu errado
                    b -= pd.DateOffset(years=1)
                fora.append((a, b))
            frase = jeito.sub(" ", frase)
    return sorted(set(fora))


def episodios(saida: Path, de, ate, prot) -> pd.DataFrame:
    """Os minutos em que o RD-80 gravou o padrão eletrônico, juntos quando há menos de uma hora entre eles."""
    t, mm = [], []
    for dia, arq in arquivos_do_periodo(saida, "rd80", de, ate):
        with FO.abrir(arq) as ds:
            n = np.ma.filled(ds["num_drop"][:].astype(float), 0.0)
            k = np.flatnonzero(tem_padrao_eletronico(n, prot["falsa_chuva"]["surto"]))
            t += [dia + pd.Timedelta(int(i), unit="min") for i in k]
            mm += list(np.ma.filled(ds["rain_rate"][:].astype(float), 0.0)[k] / 60)
    x = pd.DataFrame({"t": pd.DatetimeIndex(t), "mm": mm})
    x["qual"] = (x.t.diff() > pd.Timedelta(1, unit="h")).cumsum()
    return x.groupby("qual").agg(de=("t", "min"), ate=("t", "max"), minutos=("t", "size"), mm=("mm", "sum")).reset_index(drop=True)


class Ceilometro:
    """A hora de cada registro, baixada do servidor uma vez: do telegrama e, se ele não cobre o dia, da memória do aparelho."""

    def __init__(self, pasta: Path):
        self.pasta, self.servidor, self.dias = pasta, FO.Servidor(), {}

    def _arquivo(self, nome: str) -> bytes:
        p = self.pasta / nome.replace("/", "_")
        if not p.exists():
            try:
                p.write_bytes(self.servidor.ler("ceilometro", nome))
            except FO.SemServidor:
                p.write_bytes(b"")
        return p.read_bytes()

    def horas(self, dia: pd.Timestamp) -> np.ndarray:
        """Minutos desde 00:00 do dia em que ele gravou; vazio se não há arquivo."""
        if dia not in self.dias:
            s = {x for x, _ in _telegramas(self._arquivo(f"{dia:%Y/%m}/CHM160146_{dia:%Y-%m-%d}.dat"), dia)}
            if len(s) < 5700 and (b := self._arquivo(f"{dia:%Y/%m}/{dia:%Y%m%d}_ATTO_CHM160146_000.nc")):
                _, v = ler_netcdf3(b)
                s |= set(np.round(v["time"].astype(float)) - v["average_time"] / 1000 - (dia - pd.Timestamp("1904-01-01")).total_seconds())
            self.dias[dia] = np.sort(list(s)) / 60
        return self.dias[dia]

    def falha(self, de: pd.Timestamp, ate: pd.Timestamp) -> float | None:
        """A maior falha, em minutos, que toca a janela. None: não há arquivo do dia."""
        dia = de.normalize()
        if not len(self.horas(dia)):
            return None
        h = np.concatenate([self.horas(dia + pd.Timedelta(k, unit="D")) + 1440 * k for k in (-1, 0, 1)])
        a, b = ((x - dia).total_seconds() / 60 + s * PERTO_MIN for x, s in ((de, -1), (ate, 1)))
        i, j = max(int(np.searchsorted(h, a)) - 1, 0), int(np.searchsorted(h, b)) + 1
        return float(np.diff(h[i:j]).max(initial=0))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--saida", required=True)
    ap.add_argument("--guardar", required=True)
    ap.add_argument("--de", default="2022-12-04")
    ap.add_argument("--ate", default="2026-12-22")
    a = ap.parse_args(argv)
    pasta, de, ate = Path(a.guardar), pd.Timestamp(a.de), pd.Timestamp(a.ate)
    pasta.mkdir(parents=True, exist_ok=True)
    s, anotadas = FO.Servidor(), set()
    for ano in range(de.year, ate.year + 1):
        for semana in range(1, 54):
            p = pasta / f"nota_{ano}_{semana:02d}.txt"
            if not p.exists():
                try:
                    p.write_bytes(s._pegar(f"Relatorio/{ano}/W{semana:02d}/Status_MIRA35C.txt"))
                except FO.SemServidor:
                    p.write_bytes(b"")
            anotadas |= {q for q in quedas(p.read_text(encoding="utf-8", errors="replace")) if q[0] >= de}
    e, ceil = episodios(Path(a.saida), de, ate, PR.carregar()), Ceilometro(pasta)
    e["ceilometro"] = [ceil.falha(x.de, x.ate) for x in e.itertuples()]
    folga = pd.Timedelta(1, unit="h")
    e["anotada"] = [any(q[0] - folga <= x.ate and x.de <= q[1] + folga for q in anotadas) for x in e.itertuples()]
    print(e.to_string(formatters={"mm": "{:.1f}".format}))
    com = e[e.ceilometro.notna()]
    for nome, x in (("curtos", com[com.minutos <= CURTO_MIN]), ("longos", com[com.minutos > CURTO_MIN])):
        print(f"{nome}: {len(x)} episódios, {x.minutos.sum()} min, {x.mm.sum():.1f} mm; em {(x.ceilometro > FALHA_MIN).sum()} o ceilômetro também parou")
    # ao acaso: um dia a cada três semanas
    perto = vistos = 0
    for dia in pd.date_range(de + pd.Timedelta(6, unit="D"), ate, freq="21D"):
        h = ceil.horas(dia)
        if len(h):
            m = np.zeros(1440, dtype=bool)
            for i in np.flatnonzero(np.diff(h) > FALHA_MIN):
                m[max(int(h[i]) - PERTO_MIN, 0):max(int(h[i + 1]) + PERTO_MIN + 1, 0)] = True
            perto, vistos = perto + int(m.sum()), vistos + 1440
    print(f"ao acaso, {perto / max(vistos, 1):.1%} dos minutos estão tão perto de uma falha dele")
    print(f"{len(anotadas)} quedas anotadas pelo grupo no período; em {sum(any(q[0] - folga <= x.ate and x.de <= q[1] + folga for x in e.itertuples()) for q in anotadas)} há o padrão")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
