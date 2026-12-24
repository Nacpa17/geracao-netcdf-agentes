"""Estação meteorológica (Campbell CR800) do ATTO-Campina.

Aparelho descrito só por fichas, sem código próprio: `ficha_leitura.json` (como o
arquivo TOA5 está escrito) e `ficha_fisica.json` (de que coluna sai cada variável,
unidade, conversão e faixa válida). O esquema `netCDF_info.json` é gerado da ficha
da física: `python -m geracao_netcdf.fisica_ficha geracao_netcdf/aparelhos/met_campina`.
"""
from pathlib import Path

from geracao_netcdf.fisica_ficha import plugin as _plugin

_p = _plugin(Path(__file__).resolve().parent)
ler, dimensoes, calcular, globais = _p.ler, _p.dimensoes, _p.calcular, _p.globais
ficha_fisica, ficha_leitura = _p.ficha_fisica, _p.ficha_leitura
