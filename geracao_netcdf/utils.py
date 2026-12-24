"""Utilitários compartilhados pelos módulos do pacote."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Any

import yaml


def setup_logger(name: str = "geracao_netcdf", level: str = "INFO") -> logging.Logger:
    """Configura um logger simples com formatação consistente."""
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        logging.Formatter("%(asctime)s | %(levelname)-7s | %(name)s | %(message)s")
    )
    logger.addHandler(handler)
    logger.propagate = False
    return logger


def load_yaml(path: str | Path) -> dict[str, Any]:
    """Lê um arquivo YAML (UTF-8)."""
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


class Perfis(dict):
    """O que não cabe numa coluna da tabela que o `ler` devolve (um perfil por registro). Vai em `attrs`, e o pandas
    copia o `attrs` a cada passo: este não se copia, porque são dezenas de MB."""

    def __deepcopy__(self, memo) -> Perfis:
        return self


def abrir_nc(caminho: str | Path, modo: str = "r", **opcoes):
    """Abre ou cria um NetCDF. No Windows, a biblioteca espera o caminho na codificação do sistema, e não em
    UTF-8: sem isso, ela não acha um arquivo em C:\\Users\\João."""
    import netCDF4
    if os.name == "nt" and not str(caminho).isascii():
        opcoes["encoding"] = "mbcs"
    return netCDF4.Dataset(caminho, modo, **opcoes)
