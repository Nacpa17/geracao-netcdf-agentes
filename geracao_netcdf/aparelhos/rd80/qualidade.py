"""Testes de qualidade das contagens do RD-80, propostos em docs/decisoes_do_grupo.md (Q1, Q2 e Q4).

São três coisas que o aparelho conta sem que caia uma gota: o botão TEST do processador, a vibração
do cone pelo vento e o padrão que ele grava quando a energia do sítio oscila. Os testes marcam o
minuto em `qc_number_detected_particles` e não mexem em valor nenhum: a chuva continua como o aparelho
a contou, e quem usa o arquivo decide.

Só entram no NetCDF com um esquema que descreva os bits (a seção `constantes` dele traz os limites em
`count_tests`). O esquema padrão, o do grupo, não os tem.

O agente validador tem a regra dele para o padrão eletrônico, escrita à parte de propósito: um confere
o outro.
"""
from __future__ import annotations

import numpy as np

BITS = {"test_button": 16, "noise": 32, "electronic_pattern": 64}        # bits 5, 6 e 7
# limites usados também pela conferência diária do gerador, com qualquer esquema
RUIDO = {"min_fraction": 1.0, "rain_rate_mm_h": 0.1, "dry_minutes": 5}
PADRAO = {"class_20_min": 25, "ratio_to_18_and_19": 5, "class_20_per_burst": 29.5, "class_6_per_burst": 11}


def _limpas(n) -> np.ndarray:
    n = np.asarray(n, dtype=float)
    return np.where(np.isfinite(n) & (n > 0), n, 0.0)


def _perto_de(marca: np.ndarray, minutos: int) -> np.ndarray:
    """Se há algum minuto marcado a até `minutos` de cada um, para trás ou para a frente."""
    soma = np.concatenate([[0], np.cumsum(marca)])
    i = np.arange(len(marca))
    return soma[np.minimum(i + minutos + 1, len(marca))] - soma[np.maximum(i - minutos, 0)] > 0


def botao_de_teste(n, chuva, c: dict) -> np.ndarray:
    """O botão TEST manda um trem de pulsos iguais: centenas de gotas na classe 7, às vezes algumas na
    6, e quase nenhuma nas outras. Uma garoa de gotas de tamanho parecido também faz isso, por um
    minuto ou dois, mas no meio de outros minutos de chuva: em 2020 a 2026 foram 9 casos, todos assim."""
    n = _limpas(n)
    total = n.sum(axis=1)
    parece = (total >= c["min_drops"]) & (n[:, 6] >= 0.5 * total) & (n[:, 5] + n[:, 6] >= c["min_fraction"] * total)
    choveu = (np.nan_to_num(np.asarray(chuva, dtype=float)) >= c["rain_rate_mm_h"]) & ~parece
    return parece & ~_perto_de(choveu, int(c["dry_minutes"]))


def ruido(n, chuva, c: dict) -> np.ndarray:
    """Gotas só na menor classe, longe de qualquer chuva: é o que a vibração do cone deixa. A garoa do
    começo e do fim de uma chuva também conta só gotas pequenas, e por isso os vizinhos importam."""
    n = _limpas(n)
    total = n.sum(axis=1)
    choveu = np.nan_to_num(np.asarray(chuva, dtype=float)) >= c["rain_rate_mm_h"]
    return (total > 0) & (n[:, 0] >= c["min_fraction"] * total) & ~_perto_de(choveu, int(c["dry_minutes"]))


def padrao_eletronico(n, c: dict | None = None) -> np.ndarray:
    """O minuto traz as contagens que o processador grava quando a energia oscila: perto de 29 gotas na
    classe 20, nada nas duas anteriores, 13 na classe 6, 2 na 5 e 1 na 4, uma ou mais vezes."""
    c = c or PADRAO
    n = _limpas(n)
    ultima, antes, sexta = n[:, 19], n[:, 17] + n[:, 18], n[:, 5]
    vezes = np.maximum(np.round(ultima / c["class_20_per_burst"]), 1)
    return (ultima >= c["class_20_min"]) & (ultima >= c["ratio_to_18_and_19"] * antes) & (sexta >= c["class_6_per_burst"] * vezes)


def marcar(n, chuva, testes: dict | None) -> np.ndarray:
    """Os bits de cada minuto, para somar ao qc das contagens. `testes`: só os que o esquema descreve."""
    q = np.zeros(len(n), dtype=np.int64)
    regras = {"test_button": lambda c: botao_de_teste(n, chuva, c), "noise": lambda c: ruido(n, chuva, c),
              "electronic_pattern": lambda c: padrao_eletronico(n, c)}
    for nome, limites in (testes or {}).items():
        if nome not in regras:
            raise ValueError(f"teste de contagem desconhecido: {nome!r}; os que existem são {sorted(regras)}")
        q[regras[nome](limites)] |= BITS[nome]
    return q
