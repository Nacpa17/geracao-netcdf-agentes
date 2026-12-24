"""A correção publicada do tempo morto do Joss-Waldvogel. Nenhuma variável do grupo a usa: ela só entra no
NetCDF com o esquema da proposta, em duas variáveis à parte, ao lado do que o aparelho gravou. O efeito nos
dados é medido por scripts/avaliar_tempo_morto.py, e a decisão é do grupo (docs/decisoes_do_grupo.md, Q3).

Depois de uma gota de diâmetro Dk, o cone ainda balança, e o circuito só aceita outra quando o ruído cai
abaixo do sinal dela. O ruído decai com uma constante de tempo de 35 ms, e por isso as pequenas esperam
mais que as grandes. Com N(k) gotas em T segundos, a classe i ficou surda durante a soma dessas esperas:

    N*(i) = N(i) exp[ (0,035 / T) . soma em k de N(k) ln( Dk / (0,85 (Di - 0,25)) ) ],   Dk >= 0,85 Di

É a fórmula do fabricante, de A. Waldvogel, usada desde Sheppard e Joe (1994). Sauvageot e Lacaux (1995)
a publicaram com um erro de impressão no parêntese, que Maki et al. (2001) corrigem. Ela só multiplica:
classe vazia continua vazia, e é por isso que nem todos a usam (Tokay e Short, 1996).
"""
from __future__ import annotations

import numpy as np

DECAIMENTO_S = 0.035


def fator(contagens, diametros, duracao_s=60.0) -> np.ndarray:
    """Por quanto multiplicar a contagem de cada classe (minutos x classes)."""
    n = np.nan_to_num(np.atleast_2d(np.asarray(contagens, dtype=float)))
    d = np.asarray(diametros, dtype=float)
    espera = np.log(d[None, :] / (0.85 * (d[:, None] - 0.25)))               # [i, k]: em constantes de tempo
    espera[d[None, :] < 0.85 * d[:, None]] = 0.0                             # gota bem menor não atrapalha
    t = np.broadcast_to(np.asarray(duracao_s, dtype=float), n.shape[:1])[:, None]
    return np.exp(DECAIMENTO_S / t * (n @ espera.T))


def corrigir(contagens, diametros, duracao_s=60.0) -> np.ndarray:
    return np.asarray(contagens, dtype=float) * fator(contagens, diametros, duracao_s)
