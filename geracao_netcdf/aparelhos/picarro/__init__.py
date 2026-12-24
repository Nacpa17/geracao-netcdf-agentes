"""Analisador de isótopos de CO2 (Picarro CFGDS2402) do ATTO-Campina: aparelho descrito só por fichas (gerado por
geracao_netcdf.aparelho_novo). Copie esta pasta para geracao_netcdf/aparelhos/."""
from pathlib import Path

from geracao_netcdf.fisica_ficha import plugin as _plugin

_p = _plugin(Path(__file__).resolve().parent)
ler, dimensoes, calcular, globais = _p.ler, _p.dimensoes, _p.calcular, _p.globais
ficha_fisica, ficha_leitura = _p.ficha_fisica, _p.ficha_leitura
