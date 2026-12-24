"""Confere o produto com o arquivo bruto, numa amostra de dias sorteada.

Os três leitores daqui foram escritos à parte, só com o que o manual de cada aparelho diz do arquivo,
e não usam nada do gerador. Para cada dia: o SHA-256 dos brutos é o que o NetCDF gravou? Cada minuto
do bruto está no NetCDF com os mesmos valores? Sobrou no NetCDF algum minuto que o bruto não tem?

Cada leitor devolve {(minutos em que o registro pode estar, duração em s): [valores]}. Um registro de 60 s
só pode estar no minuto em que começou. O Parsivel² às vezes grava um intervalo mais curto ou mais longo,
ao acertar o relógio ou ao ligar. O registro certo é o que o NetCDF diz que começa no mesmo segundo
(time_bounds); se nenhum começa, vale o minuto em que ele começou ou o mais próximo.
"""
from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from geracao_netcdf.validacao import fonte as FO
from geracao_netcdf.validacao.dados import MIN_DIA, _minutos, _var, arquivos_do_periodo


def _linhas(p: Path) -> list[str]:
    abrir = gzip.open if p.suffix == ".gz" else open
    with abrir(p, "rb") as f:
        return f.read().decode("latin-1").replace("\0", "").splitlines()


def _num(t: str) -> float:
    try:
        return float(t.replace(",", "."))
    except ValueError:
        return np.nan


def _rd80(arquivos: list[Path], dia: pd.Timestamp) -> dict[tuple, list]:
    """Início do minuto -> 20 contagens e a intensidade que o aparelho calculou."""
    fora: dict[tuple, list] = {}
    for p in arquivos:
        for linha in _linhas(p)[1:]:
            c = linha.split("\t")
            if len(c) < 27 or not c[0].startswith(f"{dia:%Y-%m-%d}"):
                continue
            h, m, _ = (int(x) for x in c[1].split(":"))
            fora.setdefault(((h * 60 + m,), 60), []).append([_num(x) for x in c[4:25]])
    return fora


def _met(arquivos: list[Path], dia: pd.Timestamp) -> dict[tuple, list]:
    """TOA5 da Campbell: o horário marca o fim do minuto. Chuva e vento."""
    fora: dict[tuple, list] = {}
    antes = f"{dia:%Y-%m-%d}", f"{dia + pd.Timedelta(1, unit='D'):%Y-%m-%d} 00:00"
    for p in arquivos:
        linhas = _linhas(p)
        nomes = [x.strip('"') for x in linhas[1].split(",")]
        i, j = nomes.index("Chuva_Tot"), nomes.index("Wind_Speed")
        for linha in linhas[4:]:
            c = [x.strip('"') for x in linha.split(",")]
            if len(c) != len(nomes) or not c[0].startswith(antes):
                continue
            t = pd.Timestamp(c[0]) - pd.Timedelta(1, unit="min")
            if t.normalize() == dia:
                fora.setdefault(((t.hour * 60 + t.minute,), 60), []).append([_num(c[i]), _num(c[j])])
    return fora


def _parsivel2(arquivos: list[Path], dia: pd.Timestamp) -> dict[tuple, list]:
    """Telegrama da OTT, um campo por linha: 01 intensidade, 09 duração, 11 partículas, 20 hora, 21 data,
    93 espectro bruto. O horário marca o fim do intervalo."""
    fora: dict[tuple, list] = {}
    reg: dict[str, str] = {}

    def fechar():
        if {"01", "09", "11", "20", "21", "93"} <= set(reg):
            try:
                dura = int(reg["09"])
                s = (pd.to_datetime(f"{reg['21']} {reg['20'][:8]}", format="%d.%m.%Y %H:%M:%S") - dia).total_seconds() - dura
            except ValueError:
                return
            if dura == 0:                                      # acabou de ligar, e não mediu nada
                return
            onde = (int(s // 60),) if dura == 60 else tuple(dict.fromkeys(
                [int((s + 30) // 60), int(s // 60), *([int((s + dura) // 60)] if dura < 60 else [])]))
            if any(0 <= k < MIN_DIA for k in onde):
                try:
                    e = np.array(reg["93"].strip(";").split(";"), dtype=float)
                except ValueError:                             # telegrama com lixo no meio
                    e = np.array([_num(x) for x in reg["93"].strip(";").split(";")])
                por_tamanho = e.reshape(32, 32).sum(axis=0) if e.size == 1024 else np.full(32, np.nan)
                chave = (onde, dura) if dura == 60 else (onde, dura, len(fora), int(s))  # cada pedaço é um
                fora.setdefault(chave, []).append([_num(reg["01"]), _num(reg["11"]), *por_tamanho])
    for p in arquivos:
        for linha in _linhas(p):
            if len(linha) > 2 and linha[2] == ":" and linha[:2].isdigit():
                if linha[:2] == "01":
                    fechar()
                    reg.clear()
                reg[linha[:2]] = linha[3:].strip()
    fechar()
    return fora


def _comecos(ds, dia: pd.Timestamp) -> dict[int, int]:
    """O segundo do dia em que começa cada intervalo, pelos limites gravados -> o minuto dele na grade."""
    base = pd.Timestamp(int(np.asarray(ds["base_time"][...])), unit="s")
    s = _var(ds, "time_bounds")[:, 0] + (base - dia).total_seconds()
    return {int(round(a)): int(m) for a, m in zip(s, _minutos(ds, dia)) if np.isfinite(a)}


def _do_netcdf(aparelho: str, ds) -> np.ndarray:
    if aparelho == "rd80":
        return np.c_[_var(ds, "num_drop"), _var(ds, "rain_rate")]
    if aparelho == "met_campina":
        return np.c_[_var(ds, "tbrg_precip_total"), _var(ds, "wspd_mean")]
    e = _var(ds, "raw_spectrum")
    return np.c_[_var(ds, "precip_rate"), _var(ds, "number_detected_particles"), e.sum(axis=1)]


LEITORES = {"rd80": _rd80, "parsivel2": _parsivel2, "met_campina": _met}


def _iguais(aparelho: str, a: np.ndarray, b: np.ndarray) -> bool:
    """O RI do RD-80 é impresso com quatro casas, e o NetCDF guarda a conta: basta bater no arredondamento."""
    if aparelho == "rd80":
        return bool(np.array_equal(a[:20], b[:20]) and (abs(a[20] - b[20]) <= max(2e-4, 0.002 * a[20])))
    return bool(np.allclose(a, b, rtol=1e-5, atol=1e-6, equal_nan=True))


def conferir(saida: str | Path, dados: str | Path, aparelho: str, de, ate, quantos: int, semente: int) -> dict:
    """Sorteia `quantos` dias com NetCDF e confere cada um com os brutos do espelho."""
    dias = arquivos_do_periodo(saida, aparelho, pd.Timestamp(de), pd.Timestamp(ate))
    r = {"aparelho": aparelho, "dias": 0, "minutos": 0, "iguais": 0, "diferentes": 0, "so_no_bruto": 0, "so_no_netcdf": 0, "curtos_sem_lugar": 0,
         "sha_ok": 0, "sha_ruim": 0, "sem_bruto": 0, "exemplos": [], "sorteados": []}
    if not dias:
        return r
    onde: dict[str, Path] = {}
    for p in Path(dados).rglob("*"):
        if p.is_file():
            onde.setdefault(p.name, p)
    sorteio = np.random.default_rng(semente)
    for k in sorted(sorteio.choice(len(dias), size=min(quantos, len(dias)), replace=False)):
        dia, arq = dias[k]
        with FO.abrir(arq) as ds:
            shas = json.loads(ds.input_sha256)
            x, m = _do_netcdf(aparelho, ds), _minutos(ds, dia)
            comecos = _comecos(ds, dia) if aparelho == "parsivel2" else {}
        origem = [onde[n] for n in shas if n in onde]
        if len(origem) < len(shas):
            r["sem_bruto"] += 1
            continue
        for p in origem:
            certo = hashlib.sha256(p.read_bytes()).hexdigest() == shas[p.name]
            r["sha_ok" if certo else "sha_ruim"] += 1
        if aparelho == "parsivel2":                    # do bloco, só os dias que interessam, já recortados
            alvos = {f"parsivel_{d:%Y%m%d}.txt.gz" for d in (dia, dia + pd.Timedelta(1, unit="D"))}
            blocos = [p for p in origem if p.suffix == ".gz"]
            origem = [p for p in origem if p.suffix != ".gz"] + \
                [q for b in blocos for q in sorted((Path(dados) / "Parsivel_por_dia" / b.name.split(".")[0]).glob("*.gz")) if q.name in alvos]
        bruto = LEITORES[aparelho](origem, dia)
        r["dias"] += 1
        r["sorteados"].append(f"{dia:%Y-%m-%d}")
        tem = dict(zip(m[(m >= 0) & (m < MIN_DIA)], np.nonzero((m >= 0) & (m < MIN_DIA))[0]))
        com = {t for t, i in tem.items() if np.isfinite(x[i]).any()}
        vistos: set[int] = set()
        for (onde_pode, dura, *pedaco), valores in sorted(bruto.items()):
            if pedaco and pedaco[-1] in comecos:
                onde_pode = (comecos[pedaco[-1]],)
            la = [t for t in onde_pode if t in com]
            iguais = [t for t in la if any(_iguais(aparelho, np.array(v), x[tem[t]]) for v in valores)]
            certo = next((t for t in iguais if t not in vistos), iguais[0] if iguais else None)
            vistos.update(la if certo is None else [certo])
            if certo is None and dura < 60:                    # dois pedaços no mesmo minuto: a grade guarda um
                r["curtos_sem_lugar"] += 1
            elif not la:
                r["so_no_bruto"] += any(0 <= t < MIN_DIA for t in onde_pode) and dura == 60
            else:
                r["minutos"] += 1
                r["iguais" if certo is not None else "diferentes"] += 1
                if certo is None and len(r["exemplos"]) < 5:
                    r["exemplos"].append(f"{dia + pd.Timedelta(int(la[0]), unit='min'):%Y-%m-%d %H:%M}")
        r["so_no_netcdf"] += len(com - vistos)
    return r
