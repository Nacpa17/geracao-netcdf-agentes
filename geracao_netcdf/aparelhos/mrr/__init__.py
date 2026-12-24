"""Plug-in do radar de chuva METEK MRR-2 do ATTO-Campina: os arquivos .ave do programa do fabricante -> NetCDF.

Um .ave tem um bloco por minuto: um cabeçalho e 200 linhas de 31 colunas de sete letras, uma por altura. As linhas são
a altura (H), a função de transferência (TF), o espectro (F00 a F63, em dB), o diâmetro da gota de cada linha dele
(D00 a D63), o número de gotas (N00 a N63), a atenuação (PIA), a refletividade sem e com a correção dela (z e Z), a
chuva (RR), a água (LWC) e a velocidade de queda (W).

- O horário do cabeçalho é o FIM do minuto: assim, a chuva a 105 m acompanha a do RD-80 sem atraso.
- N vem por metro de diâmetro, e não por milímetro: aqui é dividido por mil. Com isso, a chuva, a água e a
  refletividade saem do espectro com menos de 1% de diferença (`contas`).
- O receptor tem ruído, que vira uma refletividade fraca em todas as alturas e, no alto, uma chuva que não existe.
  O qc marca o que não passa do ruído do dia. Quando nem o ruído aparece, o radar não está medindo, e a chuva zero
  não quer dizer nada: é o caso de 09/10/2020 em diante.
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd

from geracao_netcdf.utils import Perfis

NIVEIS, LINHAS, LARGURA = 31, 64, 7
_CABECA = re.compile(rb"MRR (\d{12}) UTC AVE +(\d+) STP +(\d+) ASL +(-?\d+) SMP \S+ SVS (\S+) DVS (\S+) DSN (\S+) CC (\d+) MDQ +(\d+)")
SIMPLES = {"RR ": "rain_rate", "LWC": "liquid_water_content", "Z  ": "radar_reflectivity", "z  ": "radar_reflectivity_attenuated", "W  ": "fall_velocity",
           "PIA": "path_integrated_attenuation", "H  ": "altura", "TF ": "transferencia"}
ESPECTROS = {"F": "spectral_reflectivity", "D": "diametro", "N": "number_density_drops"}
POR_METRO = 1000.0


def _numeros(linhas: list[bytes]) -> np.ndarray:
    """(linhas, 31) a partir do texto de largura fixa. Em branco é sem valor."""
    a = np.frombuffer(b"".join(x.ljust(NIVEIS * LARGURA)[:NIVEIS * LARGURA] for x in linhas), dtype=f"S{LARGURA}").copy()
    a[a == b" " * LARGURA] = b"nan"
    try:
        x = a.astype(float)
    except ValueError:                                     # uma linha estragada: só ela se perde
        def um(v: bytes) -> float:
            try:
                return float(v)
            except ValueError:
                return np.nan
        x = np.array([um(v) for v in a])
    return x.reshape(len(linhas), NIVEIS)


def _um_arquivo(p: Path) -> dict:
    linhas = p.read_bytes().replace(b"\r\n", b"\n").split(b"\n")
    comecos = [(i, m) for i, x in enumerate(linhas) if x.startswith(b"MRR ") and (m := _CABECA.match(x))]
    fim, dura, qual, texto, altitude, onde = [], [], [], [], [], {**{v: ([], []) for v in SIMPLES.values()}, **{v: ([], []) for v in ESPECTROS.values()}}
    for k, (i, m) in enumerate(comecos):
        fim.append(pd.to_datetime(m[1].decode(), format="%y%m%d%H%M%S"))
        dura.append(float(m[2]))
        qual.append(float(m[9]))
        altitude.append(float(m[4]))
        texto.append((m[7].decode(), m[8].decode(), m[5].decode()))
        for x in linhas[i + 1:comecos[k + 1][0] if k + 1 < len(comecos) else len(linhas)]:
            if not (corpo := x[3:]).strip():
                continue
            chave = x[:3].decode("latin-1")
            if chave in SIMPLES:
                quem = onde[SIMPLES[chave]]
                quem[0].append((k,))
            elif chave[0] in ESPECTROS and chave[1:].isdigit():
                quem = onde[ESPECTROS[chave[0]]]
                quem[0].append((k, int(chave[1:])))
            else:
                continue
            quem[1].append(corpo)
    n = len(fim)
    d = {}
    for nome, (posicoes, corpos) in onde.items():
        x = np.full((n, NIVEIS) if nome in SIMPLES.values() else (n, LINHAS, NIVEIS), np.nan, dtype=np.float32)
        if corpos:
            x[tuple(np.array(posicoes).T)] = _numeros(corpos)
        d[nome] = x if x.ndim == 2 else x.transpose(0, 2, 1)       # (tempo, altura, linha do espectro)
    return d | {"fim": pd.DatetimeIndex(fim), "dura": np.array(dura), "qualidade": np.array(qual), "texto": np.array(texto, dtype=object).reshape(n, 3),
                "altitude": np.array(altitude)}


def ler(arquivos, const) -> pd.DataFrame:
    partes = [x for x in (_um_arquivo(Path(p)) for p in arquivos) if len(x["fim"])]
    vazio = pd.DataFrame({"Interval": [], "valid_spectra_fraction": [], "linha": []}, index=pd.DatetimeIndex([]), dtype=float)
    if not partes:
        return vazio
    d = {k: np.concatenate([x[k] for x in partes]) for k in partes[0] if k != "fim"}
    inicio = partes[0]["fim"].append([x["fim"] for x in partes[1:]]) - pd.to_timedelta(d["dura"], unit="s")
    mediu = np.flatnonzero(np.isfinite(d["altura"]).all(axis=1) & (d["qualidade"] > 0))   # sem medida, o bloco vem em branco
    if not len(mediu):
        return vazio
    # a grade de alturas pode mudar no meio do dia: fica a que durou mais
    grades = pd.Series([tuple(x) for x in d["altura"][mediu]])
    mediu = mediu[(grades == grades.mode()[0]).to_numpy()]
    ordem = mediu[np.argsort(inicio[mediu].to_numpy(), kind="stable")]
    t = pd.DataFrame({"Interval": d["dura"][ordem], "valid_spectra_fraction": d["qualidade"][ordem], "linha": np.arange(len(ordem), dtype=float)}, index=inicio[ordem])
    # a tabela de diâmetros sai da altitude configurada, que também pode mudar no meio do dia: fica a que durou mais
    tabelas = pd.Series([x.tobytes() for x in d["diametro"][ordem]])
    dela = int(tabelas.map(tabelas.value_counts()).to_numpy().argmax())
    d["number_density_drops"] /= POR_METRO
    perfis = Perfis({k: v[ordem] for k, v in d.items() if k not in ("dura", "qualidade", "altura", "transferencia", "diametro", "altitude")},
                    altura=d["altura"][ordem[0]].astype(float), transferencia=d["transferencia"][ordem[0]].astype(float), diametro=d["diametro"][ordem[dela]].astype(float), altitude=float(d["altitude"][ordem[dela]]),
                    outras_grades=len(grades) - len(ordem))
    longe = np.nanmax(np.abs(d["diametro"][ordem] - perfis["diametro"]), axis=(1, 2), initial=0)
    perfis["outros_diametros"] = int((longe > 0.002).sum())           # em mm; menos que isso é só arredondamento
    t.attrs = {"perfis": perfis, "conferencias": contas(perfis, const)}
    return t


def queda(d_mm: np.ndarray, altura_m: np.ndarray) -> np.ndarray:
    """Velocidade de queda (Atlas et al., 1973) com a correção da densidade do ar do manual da METEK."""
    return (9.65 - 10.3 * np.exp(-0.6 * d_mm)) * (1 + 3.68e-5 * altura_m + 1.71e-9 * altura_m**2)


def contas(p, const) -> list[dict]:
    """O que tem de fechar entre as linhas do arquivo, onde há sinal de verdade. No ruído não fecha: o bloco é a média de blocos de
    10 s, o aparelho não deixa a chuva de 10 s ser negativa, e o número de gotas, sim. A média da atenuação em dB também só é a
    atenuação da média quando ela é pequena."""
    # o aparelho soma a altitude configurada nele à altura: com ela, a conta do diâmetro fecha em 0,003 m/s, e sem ela, não
    d, z, passo_v = p["diametro"], p["altura"][:, None] + p["altitude"], float(const["velocity_step"])
    v = passo_v * np.arange(LINHAS)
    largura = passo_v / (6.18 * np.exp(-0.6 * d) * (1 + 3.68e-5 * z + 1.71e-9 * z**2))
    n = np.nan_to_num(p["number_density_drops"])
    chuva = 3.6e-3 * np.pi / 6 * np.nansum(n * d**3 * v * largura, axis=2)
    with np.errstate(divide="ignore", invalid="ignore"):          # o aparelho desconta o ruído, e aí N pode ser negativo
        dbz = 10 * np.log10(np.nansum(n * d**6 * largura, axis=2))
    def fecha(nome, a, b, folga, vale) -> dict:
        ok = vale & np.isfinite(a) & np.isfinite(b)
        f = float(np.mean(np.abs(a - b)[ok] <= (folga[ok] if np.ndim(folga) else folga))) if ok.any() else 0.0
        return {"nome": nome, "linhas": int(ok.sum()), "fracao": f, "ok": f >= 0.7}      # uma coluna trocada estraga quase tudo
    rr, dada, pia = (p[k].astype(float) for k in ("rain_rate", "radar_reflectivity", "path_integrated_attenuation"))
    com_d = np.isfinite(d)
    with np.errstate(invalid="ignore"):
        chove = (rr >= 0.3) & ~no_ruido(dada, limite_do_ruido(dada, const))
    return [fecha("a chuva sai do número de gotas", chuva, rr, 0.05 * rr + 0.01, chove),
            fecha("a refletividade sai do número de gotas", dbz, dada, 1.0, chove),
            fecha("a atenuação é a diferença entre as duas refletividades", dada - p["radar_reflectivity_attenuated"], pia, 0.06, np.nan_to_num(pia, nan=9) < 0.5),
            fecha("o diâmetro de cada linha é o da velocidade de queda", queda(d, z), np.broadcast_to(v, d.shape), 0.02, com_d)]


def limite_do_ruido(dbz: np.ndarray, const, passo_s: int = 60) -> np.ndarray:
    """De cada altura, a refletividade que se confunde com o ruído do dia: a mediana e mais três vezes a distância dela ao
    percentil 16 (pelo menos 1 dB). Se há eco na maior parte dos minutos, a mediana é o ruído, porque aqui não chove mais de 12 h num dia."""
    eco = np.isfinite(dbz)
    lim = np.full(dbz.shape[1], -np.inf)
    if len(dbz) * passo_s < const["noise_minimum_hours"] * 3600:
        return lim
    for k in np.flatnonzero(eco.mean(axis=0) > 0.5):
        baixo, meio = np.percentile(dbz[eco[:, k], k], (16, 50))
        lim[k] = round(meio + 3 * max(meio - baixo, 1.0), 2)              # o arquivo traz duas casas
    return lim


def no_ruido(dbz: np.ndarray, lim: np.ndarray) -> np.ndarray:
    with np.errstate(invalid="ignore"):
        return dbz < lim + 0.005


def sem_receptor(dbz: np.ndarray) -> bool:
    """O receptor sempre mostra algum ruído. Se na maioria das alturas não há eco nem em 20% dos minutos, ele não está medindo."""
    return bool(np.mean(np.isfinite(dbz).mean(axis=0) > 0.2) < 0.5)


def estado(do_dia: pd.DataFrame, const) -> list[str]:
    fora = []
    if not len(do_dia) or "perfis" not in do_dia.attrs:
        return fora
    p, qual = do_dia.attrs["perfis"], do_dia["linha"].astype(int).to_numpy()
    dbz = p["radar_reflectivity"][qual]
    if sem_receptor(dbz):
        fora.append("o receptor não mostra nem o ruído dele: o radar não está medindo, e a chuva zero não quer dizer que não choveu")
    else:
        lim = limite_do_ruido(dbz, const)
        fortes = np.flatnonzero(lim > 15)
        if len(fortes):
            fora.append(f"há um sinal parado o dia todo em {len(fortes)} das {NIVEIS} alturas (de {p['altura'][fortes[0]]:.0f} a {p['altura'][fortes[-1]]:.0f} m): é interferência, e não chuva")
    if not np.isfinite(p["rain_rate"][qual]).any():
        fora.append("os arquivos deste dia não trazem a chuva nem a água: elas saem do número de gotas, que está no arquivo")
    if p["outras_grades"]:
        fora.append(f"o passo das alturas mudou no meio dos arquivos: {p['outras_grades']} registros com o outro passo ficaram de fora")
    if p["outros_diametros"]:
        fora.append(f"a tabela de diâmetros mudou no meio dos arquivos: o NetCDF guarda a que durou mais, e {p['outros_diametros']} registros usaram outra")
    return fora


def dimensoes(const) -> dict[str, np.ndarray]:
    return {"range": np.arange(NIVEIS, dtype=float), "spectral_line": np.arange(LINHAS)}


def globais(grade, const) -> dict:
    p, tem = grade.dados.attrs["perfis"], grade.presente
    linhas = grade.dados["linha"].to_numpy(dtype=float)[tem].astype(int)
    texto = sorted({tuple(x) for x in p["texto"][linhas]})
    dbz = p["radar_reflectivity"][linhas]
    return {"serial_number": ", ".join(sorted({x[0] for x in texto})) + " (METEK MRR-2)", "calibration_constant": ", ".join(sorted({x[1] for x in texto})),
            "firmware_version": ", ".join(sorted({x[2] for x in texto})),
            "configured_altitude": f"{p['altitude']:.0f} m above sea level. The instrument adds it to the height to convert the fall velocity into drop size.",
            "instrument_condition": "The receiver shows no noise at most heights: the radar was not working in this day." if sem_receptor(dbz) else "The receiver was working."}


def calcular(grade, const) -> dict[str, np.ndarray]:
    d, tem = grade.dados, grade.presente
    p, linhas = d.attrs["perfis"], d["linha"].to_numpy(dtype=float)
    def no_dia(x: np.ndarray) -> np.ndarray:
        y = np.full((len(grade), *x.shape[1:]), np.nan, dtype=np.float32)
        y[tem] = x[linhas[tem].astype(int)]
        return y
    fora = {k: no_dia(p[k]) for k in (*(v for v in SIMPLES.values() if v not in ("altura", "transferencia")), "spectral_reflectivity", "number_density_drops")}
    fora |= {"time_bounds": grade.limites(d["Interval"].to_numpy(dtype=float)), "range": p["altura"], "spectral_line": np.arange(LINHAS),
             "doppler_velocity": float(const["velocity_step"]) * np.arange(LINHAS), "drop_diameter": p["diametro"], "transfer_function": p["transferencia"],
             "valid_spectra_fraction": d["valid_spectra_fraction"].to_numpy(dtype=float)}
    dbz = fora["radar_reflectivity"]
    lim = limite_do_ruido(dbz[tem], const, grade.passo_s)
    with np.errstate(invalid="ignore"):
        marca = np.where(tem, 0, 1)[:, None] + np.where(p["transferencia"] < const["minimum_transfer_function"], 8, 0) * tem[:, None] + np.where(no_ruido(dbz, lim), 16, 0)
        marca = marca + (32 * tem[:, None] if tem.any() and sem_receptor(dbz[tem]) else 0)
        for nome, (a, b) in {"rain_rate": (0, 400), "radar_reflectivity": (-100, 70)}.items():
            fora[f"qc_{nome}"] = marca + np.where(fora[nome] < a, 2, 0) + np.where(fora[nome] > b, 4, 0)
    fora["qc_rain_rate"] = fora["qc_rain_rate"] | np.where(np.isnan(fora["rain_rate"]), 1, 0)         # sem eco a chuva é zero, e não vazia
    return fora
