"""A correção do tempo morto do RD-80: a conta, uma simulação em que a verdade é conhecida, e o NetCDF."""
import math
import shutil

import netCDF4
import numpy as np
import pytest

from geracao_netcdf.aparelhos import caminho_do_aparelho, carregar
from geracao_netcdf.aparelhos.rd80.tempo_morto import DECAIMENTO_S, corrigir, fator
from geracao_netcdf.esquema import carregar_constantes, carregar_esquema
from geracao_netcdf.gerar import gerar
from tests.test_qualidade_rd80 import BRUTO, PASTA, PROPOSTA

D = np.array(carregar_constantes(PASTA / "variables_info.json")["drop_mean_diam"])


def test_a_conta_de_um_minuto_feita_a_mao():
    """300 gotas de 2,259 mm (classe 12) num minuto: por quanto tempo a classe 3 (0,551 mm) ficou surda?"""
    n = np.zeros(20)
    n[11], n[2] = 300, 40
    espera = 0.035 * math.log(2.259 / (0.85 * (0.551 - 0.25)))            # s por gota grande
    propria = 0.035 * math.log(0.551 / (0.85 * (0.551 - 0.25)))           # e por gota da mesma classe
    assert corrigir(n, D)[0, 2] == pytest.approx(40 * math.exp((300 * espera + 40 * propria) / 60))
    assert 0.07 < espera < 0.08


def test_so_multiplica_e_so_para_cima():
    n = np.random.default_rng(1).poisson(30, size=(50, 20)).astype(float)
    n[:, 3] = 0
    f = fator(n, D)
    assert (f >= 1).all() and (np.diff(f[:, :18], axis=1) <= 1e-12).all()        # as menores são as que mais perdem
    assert (corrigir(n, D)[:, 3] == 0).all()                                       # classe vazia continua vazia
    assert np.allclose(fator(np.zeros((2, 20)), D), 1)
    assert fator(n[:1], D, 30.0)[0, 0] == pytest.approx(fator(n[:1], D, 60.0)[0, 0] ** 2)
    n[0] = np.nan
    assert np.isnan(corrigir(n, D)[0]).all() and np.isfinite(corrigir(n, D)[1:]).all()


def simular(taxas, segundos, semente=0):
    """O aparelho por dentro: gotas ao acaso, e cada uma só é contada se o ruído deixado pelas contadas antes
    já caiu abaixo do sinal dela. Devolve as que caíram e as que foram contadas."""
    sorteio = np.random.default_rng(semente)
    total = sorteio.poisson(taxas.sum() * segundos)
    t = np.sort(sorteio.uniform(0, segundos, total))
    k = sorteio.choice(20, size=total, p=taxas / taxas.sum())
    contadas = np.zeros(20)
    livre = np.zeros(20)                                                  # até quando cada classe está surda
    for ti, ki in zip(t, k):
        if ti >= livre[ki]:
            contadas[ki] += 1
            espera = np.where(D[ki] >= 0.85 * D, DECAIMENTO_S * np.log(np.maximum(D[ki] / (0.85 * (D - 0.25)), 1)), 0)
            livre = np.maximum(livre, ti + espera)
    return np.bincount(k, minlength=20), contadas


@pytest.mark.parametrize("chuva,ate", [(5.0, 0.03), (30.0, 0.06)])
def test_devolve_as_gotas_de_uma_chuva_simulada(chuva, ate):
    """Espectro de Marshall e Palmer (1948), com meia hora de chuva: a correção chega perto da verdade."""
    c = carregar_constantes(PASTA / "variables_info.json")
    v, largura = np.array(c["fall_vell"]), np.array(c["delta_diam"])
    por_segundo = 0.005 * v * largura * 8000 * np.exp(-4.1 * chuva**-0.21 * D)
    cairam, contadas = simular(por_segundo, 1800)
    minuto = contadas / 30
    volume = lambda x: float((x * D**3).sum())                            # noqa: E731
    antes, depois = volume(minuto * 30) / volume(cairam), volume(corrigir(minuto, D)[0] * 30) / volume(cairam)
    assert antes < 0.98 and abs(depois - 1) < min(ate, abs(antes - 1)), (antes, depois)
    pequenas = corrigir(minuto, D)[0, :6].sum() * 30 / cairam[:6].sum()
    assert minuto[:6].sum() * 30 / cairam[:6].sum() < pequenas < 1.1


def test_vai_ao_lado_do_que_o_aparelho_gravou(tmp_path):
    shutil.copy(BRUTO, tmp_path)
    r, = gerar(carregar("rd80"), [tmp_path / BRUTO.name], carregar_esquema(PROPOSTA),
               carregar_constantes(PASTA / "variables_info.json"), tmp_path / "nc", linha_de_comando="pytest")
    with netCDF4.Dataset(r["arquivo"]) as ds:
        n, novo = ds["num_drop"][:].filled(np.nan), ds["num_drop_dead_time_corrected"][:].filled(np.nan)
        r1, r2 = ds["rain_rate"][:].filled(np.nan), ds["rain_rate_dead_time_corrected"][:].filled(np.nan)
        assert "0.035" in ds["num_drop_dead_time_corrected"].comment
    tem = np.isfinite(r1)
    assert (np.isfinite(r2) == tem).all() and np.allclose(novo[tem], corrigir(n[tem], D), rtol=1e-5)
    assert 1.05 < r2[tem].sum() / r1[tem].sum() < 1.25                    # pancada de 68 mm/h
    assert caminho_do_aparelho("rd80") == PASTA and "dead_time" not in (PASTA / "netCDF_info.json").read_text(encoding="utf-8")
