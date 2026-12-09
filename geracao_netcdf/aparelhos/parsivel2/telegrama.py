"""Leitura do telegrama do Parsivel² (OTT) como o logger do ATTO-Campina grava.

Cada registro é um bloco de linhas `NN:valor` (o número do campo do telegrama,
dois pontos, o valor), começando pelo campo 01. Arquivos `.txt` ou `.gz`:

    01:0000.597          intensidade de chuva (mm/h)
    07:25.939            refletividade calculada pelo aparelho (dBZ; -9.999 = sem valor)
    09:00060             intervalo de amostragem (s)
    11:00102             número de partículas detectadas
    20:17:58:00          hora do sensor
    21:20.01.2024        data do sensor
    90:-9.999;...        N(d) do aparelho, log10 (32 valores; -9.999 = sem gotas)
    91:0.000;...         velocidade média por classe de tamanho (32 valores)
    93:000;000;...       espectro bruto: 1024 contagens, tamanho variando mais depressa

O espectro do campo 93 vem como [velocidade][tamanho]: com essa ordem, a
velocidade média de cada classe de tamanho segue a curva de queda (1,4 m/s a
0,3 mm até 7,9 m/s a 3,75 mm em 20/01/2024), e a soma das contagens é o campo 11.
"""
from __future__ import annotations

import gzip
from pathlib import Path

import numpy as np
import pandas as pd

N_CLASSES = 32
N_ESPECTRO = N_CLASSES * N_CLASSES

# campo do telegrama -> (coluna, tipo); "sem valor" do aparelho vira NaN
CAMPOS = {
    "01": "precip_rate",
    "02": "rain_accumulated",
    "03": "weather_code",
    "07": "radar_ott",
    "08": "mor_visibility",
    "09": "sample_interval",
    "10": "laserband_amplitude",
    "11": "number_detected_particles",
    "12": "sensor_temperature",
    "13": "serial_number",
    "16": "heating_current",
    "17": "sensor_voltage",
    "18": "sensor_status",
    "25": "error_code",
    "34": "kinetic_energy",
    "35": "snow_depth_intensity",
}
SEM_VALOR = {"radar_ott": -9.999}
COLUNAS_ESPECTRO = [f"raw_{k:04d}" for k in range(N_ESPECTRO)]
COLUNAS_ND = [f"nd_ott_{k:02d}" for k in range(N_CLASSES)]
COLUNAS_VD = [f"vd_ott_{k:02d}" for k in range(N_CLASSES)]


def _abrir(caminho: Path):
    """Texto do arquivo, .gz (até duplo, como alguns do FTP) ou não."""
    dados = Path(caminho).read_bytes()
    while dados[:2] == b"\x1f\x8b":
        dados = gzip.decompress(dados)
    return dados.decode("latin-1")


def registros(caminho: str | Path):
    """Devolve um dict {campo: texto} por registro, na ordem do arquivo."""
    atual: dict[str, str] = {}
    for linha in _abrir(Path(caminho)).splitlines():
        if len(linha) < 3 or linha[2] != ":" or not linha[:2].isdigit():
            continue
        campo, valor = linha[:2], linha[3:].strip()
        if campo == "01" and atual:
            yield atual
            atual = {}
        atual[campo] = valor
    if atual:
        yield atual


def _numero(texto: str | None) -> float:
    try:
        return float(texto) if texto not in (None, "") else np.nan
    except ValueError:
        return np.nan


def _vetor(texto: str | None, n: int, tipo=float) -> np.ndarray:
    partes = [p for p in (texto or "").split(";") if p.strip() != ""]
    if len(partes) != n:
        return np.full(n, np.nan)
    try:
        return np.array([tipo(p) for p in partes], dtype=float)
    except ValueError:
        return np.full(n, np.nan)


def ler_telegramas(arquivos, marca: str = "fim") -> tuple[pd.DataFrame, dict]:
    """Tabela com um registro por linha, indexada pelo INÍCIO do intervalo
    (horário do sensor menos o intervalo de amostragem quando `marca` = "fim"),
    sem fuso. Devolve também um resumo: registros lidos e descartados."""
    linhas, tempos = [], []
    resumo = {"registros": 0, "sem_horario": 0, "espectro_invalido": 0}
    for arq in arquivos:
        for r in registros(arq):
            resumo["registros"] += 1
            try:
                fim = pd.to_datetime(f"{r.get('21', '')} {r.get('20', '')}",
                                     format="%d.%m.%Y %H:%M:%S")
            except (ValueError, TypeError):
                resumo["sem_horario"] += 1
                continue
            valores = {col: _numero(r.get(campo)) for campo, col in CAMPOS.items()}
            for col, nada in SEM_VALOR.items():
                if valores[col] == nada:
                    valores[col] = np.nan
            espectro = _vetor(r.get("93"), N_ESPECTRO, int)
            if np.isnan(espectro).any():
                resumo["espectro_invalido"] += 1
            nd = _vetor(r.get("90"), N_CLASSES)
            nd = np.where(nd == -9.999, np.nan, nd)
            vd = _vetor(r.get("91"), N_CLASSES)
            dt = valores["sample_interval"]
            if marca == "fim":       # o horário marca o fim: o início é um intervalo antes
                inicio = fim - pd.Timedelta(dt if np.isfinite(dt) and dt > 0 else 60, unit="s")
            else:
                inicio = fim
            tempos.append(inicio)
            linhas.append(np.concatenate([[valores[c] for c in CAMPOS.values()], espectro, nd, vd]))
    colunas = list(CAMPOS.values()) + COLUNAS_ESPECTRO + COLUNAS_ND + COLUNAS_VD
    if not linhas:
        return pd.DataFrame(columns=colunas, index=pd.DatetimeIndex([], name="time")), resumo
    tabela = pd.DataFrame(np.vstack(linhas), columns=colunas,
                          index=pd.DatetimeIndex(tempos, name="time"))
    return tabela.sort_index(kind="stable"), resumo
