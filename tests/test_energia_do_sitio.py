"""As notas do grupo são escritas à mão: o mesmo tipo de frase aparece de vários jeitos. Estas são inventadas, nos jeitos que há."""
import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

_spec = importlib.util.spec_from_file_location("energia_do_sitio", Path(__file__).resolve().parent.parent / "scripts/energia_do_sitio.py")
ES = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ES)
T = pd.Timestamp


@pytest.mark.parametrize("texto,certo", [
    ("Instrument status: OK\r\nPower outage between 2022-05-22 01 UTC and 2022-05-22 16 UTC. Radar turned on 2022-05-22 17:56 UTC.", [("2022-05-22 01:00", "2022-05-22 16:00")]),
    ("OK Power outage between 2023-03-17 08 and 12 UTC; radar turned on 2023-03-17 1250 UTC. Power outage between 2023-03-30 16 and 19 UTC.",
     [("2023-03-17 08:00", "2023-03-17 12:00"), ("2023-03-30 16:00", "2023-03-30 19:00")]),
    ("ok. Due to generator problems at Campina, radar was off 2024-07-16 between 09 and 19 UTC and between 2024-07-18 14 UTC and 2024-07-19 1640 UTC.",
     [("2024-07-16 09:00", "2024-07-16 19:00"), ("2024-07-18 14:00", "2024-07-19 16:40")]),
    ("ok. Due to generator problems (as well as a faulty no break), radar was off between 2024-05-13 1730 and 19 UTC, 2024-05-17 1730 and 2025-05-20 18 UTC.",
     [("2024-05-13 17:30", "2024-05-13 19:00"), ("2024-05-17 17:30", "2024-05-20 18:00")]),                                      # o ano saiu errado na nota
    ("OK Instrument turned off between 2022-07-05 1925 UTC and 2022-07-06 1233 UTC due to maintenance in the antenna.", []),    # não foi a energia
    ("Instrument status: OK.", [])])
def test_le_as_quedas_de_energia_de_uma_nota(texto, certo):
    assert ES.quedas(texto) == [(T(a), T(b)) for a, b in certo]


def test_o_ceilometro_parou_perto_da_hora():
    c = ES.Ceilometro.__new__(ES.Ceilometro)
    dia = T("2026-12-20")
    c.dias = {dia + pd.Timedelta(k, unit="D"): np.arange(0, 1440, 0.25) for k in (-1, 0, 1)}
    h = c.dias[dia]
    c.dias[dia] = h[(h < 600) | (h > 640)]
    assert c.falha(T("2026-12-20 10:10"), T("2026-12-20 10:10")) == pytest.approx(40.5) and c.falha(T("2026-12-20 09:50"), T("2026-12-20 09:50")) == pytest.approx(40.5)
    assert c.falha(T("2026-12-20 09:40"), T("2026-12-20 09:40")) == 0.25 and c.falha(T("2026-12-20 00:05"), T("2026-12-20 00:05")) == 0.25
    c.dias[T("2026-12-25")] = np.zeros(0)
    assert c.falha(T("2026-12-25 10:00"), T("2026-12-25 10:00")) is None
