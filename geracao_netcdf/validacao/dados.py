"""Lê os NetCDFs entregues, minuto a minuto, sem usar nada do programa que os gerou.

Cada instrumento vira uma série contínua no período pedido, com um valor por minuto UTC (início
do intervalo) e NaN onde não há medida. O que dá para refazer é refeito com fórmulas e constantes
próprias: a chuva do RD-80 sai das contagens e da tabela de classes do protocolo; a do Parsivel²,
do espectro bruto, com o filtro de velocidade usado pela ARM.

As contagens só interessam nos minutos com gotas, e são guardadas só neles. Cada mês lido fica em
cache (`<saida>/validacao/cache/`), e é relido se algum arquivo mudar.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from geracao_netcdf.validacao import fonte as FO

APARELHOS = ("rd80", "parsivel2", "met_campina")
MIN_DIA = 1440
FORMATO_DO_CACHE = 5

# Parsivel²: limites das 32 classes de tamanho (mm) e de velocidade (m/s) do manual da OTT
LARGURA_D = np.r_[[0.125] * 10, [0.25] * 5, [0.5] * 5, [1.0] * 5, [2.0] * 5, [3.0] * 2]
BORDAS_D = np.r_[0.0, np.cumsum(LARGURA_D)]
MEIO_D = (BORDAS_D[1:] + BORDAS_D[:-1]) / 2
LARGURA_V = np.r_[[0.1] * 10, [0.2] * 5, [0.4] * 5, [0.8] * 5, [1.6] * 5, [3.2] * 2]
MEIO_V = np.r_[0.0, np.cumsum(LARGURA_V)][:-1] + LARGURA_V / 2


def velocidade_de_queda(d_mm):
    """Curva de Atlas et al. (1973), em m/s."""
    return 9.65 - 10.3 * np.exp(-0.6 * np.asarray(d_mm, dtype=float))


def area_efetiva_m2(d_mm):
    """Parsivel²: a gota que cruza a borda do feixe de 180 x 30 mm não conta inteira."""
    return 180e-3 * (30.0 - np.asarray(d_mm, dtype=float) / 2) * 1e-3


@dataclass
class Serie:
    """Um instrumento no período. `n` são as contagens por classe dos minutos `onde`."""
    aparelho: str
    inicio: pd.Timestamp
    v: dict[str, np.ndarray]                       # uma lista por grandeza, um valor por minuto
    onde: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    n: np.ndarray | None = None
    dias: dict[str, dict] = field(default_factory=dict)          # metadados de cada dia lido

    def __len__(self) -> int:
        return len(self.v["mm"])

    def tem(self) -> np.ndarray:
        return np.isfinite(self.v["mm"])

    def contagens(self, i0: int, i1: int) -> tuple[np.ndarray, np.ndarray]:
        """(minutos, contagens) entre i0 e i1, só dos minutos com gotas."""
        a, b = np.searchsorted(self.onde, [i0, i1])
        return self.onde[a:b], self.n[a:b]


def _var(ds, nome: str) -> np.ndarray:
    v = ds[nome]
    v.set_auto_maskandscale(False)
    x = np.asarray(v[...], dtype=float)
    ausente = getattr(v, "missing_value", None)
    if ausente is not None:
        x = np.where(x == float(np.asarray(ausente)), np.nan, x)
    return x


def _minutos(ds, dia: pd.Timestamp) -> np.ndarray:
    base = pd.Timestamp(int(np.asarray(ds["base_time"][...])), unit="s")
    s = np.asarray(ds["time"][:], dtype=float) + (base - dia).total_seconds()
    return np.floor(s / 60 + 1e-6).astype(int)


def _duracao(ds) -> np.ndarray:
    """Segundos de cada intervalo, pelos limites gravados."""
    b = _var(ds, "time_bounds")
    return b[:, 1] - b[:, 0]


def _rd80(ds, prot) -> tuple[dict, np.ndarray, list]:
    classes = np.array(prot["instrumentos"]["rd80"]["classes"])
    area = prot["instrumentos"]["rd80"]["area_m2"]
    n = _var(ds, "num_drop")
    dt = _duracao(ds)
    r = _var(ds, "rain_rate")
    with np.errstate(invalid="ignore", divide="ignore"):
        calc = np.pi / 6 * 3.6e-3 / (area * dt) * (n * classes[:, 0] ** 3).sum(axis=1)
    v = {"r": r, "r_calc": calc, "mm": r * dt / 3600, "gotas": n.sum(axis=1), "marca_tempo": _var(ds, "qc_time")}
    q = ds.variables.get("qc_number_detected_particles")
    if q is not None and hasattr(q, "bit_7_description"):       # o esquema da proposta já marca o padrão eletrônico
        v["marca_padrao"] = (np.nan_to_num(_var(ds, "qc_number_detected_particles")).astype(np.int64) >> 6 & 1).astype(float)
    return v, np.nan_to_num(n), []


def _parsivel2(ds, prot) -> tuple[dict, np.ndarray, list]:
    r = _var(ds, "precip_rate")
    dt = _duracao(ds)
    total = _var(ds, "number_detected_particles")
    com = np.nonzero(np.nan_to_num(total) > 0)[0]
    n = np.zeros((len(r), 32))
    calc = np.where(np.isfinite(r), 0.0, np.nan)
    fora = np.where(np.isfinite(r), 0.0, np.nan)
    if com.size:
        c = _var(ds, "raw_spectrum")[com]                       # (minuto, velocidade, tamanho)
        c = np.nan_to_num(np.where(c < 0, 0, c))
        esperada = velocidade_de_queda(MEIO_D)
        vale = np.abs(MEIO_V[:, None] - esperada[None, :]) <= prot["espectro"]["velocidade_tolerancia"] * esperada
        vale[:, :2] = False                                     # as duas primeiras classes não são usadas
        n[com] = (c * vale).sum(axis=1)
        soma = c[:, :, 2:].sum(axis=(1, 2))
        with np.errstate(invalid="ignore", divide="ignore"):
            fora[com] = np.where(soma > 0, 1 - n[com].sum(axis=1) / soma, 0.0)
            calc[com] = np.pi / 6 * 3.6e-3 / dt[com] * (n[com] * MEIO_D**3 / area_efetiva_m2(MEIO_D)).sum(axis=1)
    v = {"r": r, "r_calc": calc, "mm": r * dt / 3600, "gotas": n.sum(axis=1), "fora_da_curva": fora, "laser": _var(ds, "laserband_amplitude")}
    return v, n, _intervalos_longos(v, n, dt, prot["registros_longos"]["espalha_ate_s"])


def _intervalos_longos(v: dict, n: np.ndarray, dt: np.ndarray, ate_s: float) -> list[dict]:
    """O Parsivel² que perde a comunicação continua medindo, e o primeiro telegrama depois traz a média do
    tempo todo. Se foram poucos minutos, a média é repartida entre eles. Se foram horas, não diz em que
    minuto choveu: sai da série e fica à parte, para ser comparada com o total dos outros."""
    longos = []
    for i in np.nonzero(np.isfinite(v["r"]) & (dt > 90))[0]:
        k = int(round(dt[i] / 60))
        if dt[i] <= ate_s:
            quais = np.array([i, *[j for j in range(i + 1, min(i + k, len(dt))) if not np.isfinite(v["r"][j])]])
            partes = n[i] // len(quais) + (np.arange(len(quais))[:, None] < n[i] % len(quais))         # nenhuma gota a mais ou a menos
            for nome in ("r", "r_calc", "fora_da_curva", "laser"):
                v[nome][quais] = v[nome][i]
            v["mm"][quais] = v["r"][i] / 60
            n[quais], v["gotas"][quais] = partes, partes.sum(axis=1)
        else:
            longos.append({"minuto": int(i), "minutos": k, "mm": float(v["mm"][i])})
            for x in v.values():
                x[i] = np.nan
            n[i] = 0
    return longos


def _met(ds, prot) -> tuple[dict, None, list]:
    mm = _var(ds, "tbrg_precip_total")
    vento, direcao = _var(ds, "wspd_mean"), _var(ds, "wdir_mean")
    fora_da_faixa = np.nan_to_num(_var(ds, "qc_wspd_mean")).astype(np.int64) & 7      # picos do sensor; o que uma pessoa marcou não conta
    vento = np.where(fora_da_faixa == 0, vento, np.nan)
    return {"mm": mm, "r": mm * 60, "vento": vento, "direcao": direcao, "temp": _var(ds, "temp_mean")}, None, []


LEITORES = {"rd80": _rd80, "parsivel2": _parsivel2, "met_campina": _met}


def _ler_mes(aparelho: str, arquivos: list[tuple[pd.Timestamp, Path]], prot) -> dict:
    inicio = arquivos[0][0].replace(day=1)
    dias_no_mes = inicio.days_in_month
    v: dict[str, np.ndarray] = {}
    onde, contagens, dias = [], [], {}
    for dia, arq in arquivos:
        with FO.abrir(arq) as ds:
            valores, n, longos = LEITORES[aparelho](ds, prot)
            m = _minutos(ds, dia)
            meta = {k: str(getattr(ds, a)) for k, a in (("versao", "process_version"), ("serial", "serial_number"))
                    if hasattr(ds, a)}
            if aparelho == "parsivel2":
                meta["classes_ok"] = bool(np.allclose(_var(ds, "particle_size"), MEIO_D, atol=2e-3))
            if longos:
                meta["longos"] = longos
        ok = (m >= 0) & (m < MIN_DIA)
        base = (dia - inicio).days * MIN_DIA
        for k, x in valores.items():
            if k not in v:
                v[k] = np.full(dias_no_mes * MIN_DIA, np.nan, dtype=np.float32)
            v[k][base + m[ok]] = x[ok]
        if n is not None:
            com = np.nonzero(ok & (n.sum(axis=1) > 0))[0]
            onde.append(base + m[com])
            contagens.append(np.clip(n[com], 0, 65535).astype(np.uint16))
        dias[f"{dia:%Y-%m-%d}"] = meta | {"arquivo": Path(arq).name, "sha256": hashlib.sha256(Path(arq).read_bytes()).hexdigest()}
    out = {"v": v, "dias": dias, "onde": np.concatenate(onde) if onde else np.zeros(0, dtype=np.int64),
           "n": np.concatenate(contagens) if contagens else None}
    return out


def _chave(arquivos, prot) -> str:
    h = hashlib.sha256(f"{FORMATO_DO_CACHE}|{prot.sha256}".encode())
    for dia, arq in arquivos:
        s = Path(arq).stat()
        h.update(f"{Path(arq).name}|{s.st_size}|{s.st_mtime_ns}".encode())
    return h.hexdigest()


def _mes_com_cache(aparelho, arquivos, prot, cache: Path | None) -> dict:
    if cache is None:
        return _ler_mes(aparelho, arquivos, prot)
    import json
    alvo = cache / f"{aparelho}_{arquivos[0][0]:%Y%m}.npz"
    chave = _chave(arquivos, prot)
    if alvo.exists():
        try:
            with np.load(alvo, allow_pickle=False) as z:
                if str(z["chave"]) == chave:
                    return {"v": {k[2:]: z[k] for k in z.files if k.startswith("v_")},
                            "dias": json.loads(str(z["dias"])), "onde": z["onde"],
                            "n": z["n"] if "n" in z.files else None}
        except (OSError, ValueError, KeyError):                 # cache estragado: lê de novo
            pass
    m = _ler_mes(aparelho, arquivos, prot)
    cache.mkdir(parents=True, exist_ok=True)
    (cache / ".gitignore").write_text("*\n", encoding="utf-8")      # num repositório de dados, não vale guardar: refaz-se em segundos
    extra = {"n": m["n"]} if m["n"] is not None else {}
    tmp = alvo.with_suffix(".parcial.npz")
    np.savez_compressed(tmp, chave=chave, dias=json.dumps(m["dias"], ensure_ascii=False), onde=m["onde"],
                        **{f"v_{k}": x for k, x in m["v"].items()}, **extra)
    tmp.replace(alvo)
    return m


def arquivos_do_periodo(saida: str | Path, aparelho: str, de: pd.Timestamp, ate: pd.Timestamp):
    achados = []
    for p in sorted((Path(saida) / aparelho).glob("*.nc")):
        partes = p.name.split(".")
        data = next((x for x in partes if len(x) == 8 and x.isdigit()), None)
        if data and de <= pd.Timestamp(data) <= ate:
            achados.append((pd.Timestamp(data), p))
    return achados


def ler(saida: str | Path, aparelho: str, de, ate, prot, cache: Path | None = None) -> Serie:
    """A série de um instrumento, do início de `de` ao fim de `ate` (UTC)."""
    de, ate = pd.Timestamp(de).normalize(), pd.Timestamp(ate).normalize()
    total = ((ate - de).days + 1) * MIN_DIA
    s = Serie(aparelho, de, {"mm": np.full(total, np.nan, dtype=np.float32)})
    por_mes: dict[pd.Timestamp, list] = {}
    for dia, arq in arquivos_do_periodo(saida, aparelho, de, ate):
        por_mes.setdefault(dia.replace(day=1), []).append((dia, arq))
    onde, contagens = [], []
    for mes, arquivos in sorted(por_mes.items()):
        m = _mes_com_cache(aparelho, arquivos, prot, cache)
        desloca = (mes - de).days * MIN_DIA
        tam = len(next(iter(m["v"].values())))
        a, b = max(0, desloca), min(total, desloca + tam)
        for k, x in m["v"].items():
            if k not in s.v:
                s.v[k] = np.full(total, np.nan, dtype=np.float32)
            s.v[k][a:b] = x[a - desloca: b - desloca]
        if m["n"] is not None:
            i = m["onde"] + desloca
            ok = (i >= 0) & (i < total)
            onde.append(i[ok])
            contagens.append(m["n"][ok])
        s.dias.update(m["dias"])
    if onde:
        s.onde, s.n = np.concatenate(onde), np.concatenate(contagens)
    return s


def tempo(inicio: pd.Timestamp, i) -> pd.Timestamp:
    return inicio + pd.Timedelta(int(i), unit="min")
