"""Os critérios da validação, lidos de `protocolo.json`.

O arquivo do pacote é o que vale. Quem quiser testar outro passa `--protocolo`, e o relatório
mostra o que mudou e a assinatura (SHA-256) do que foi usado.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

PADRAO = Path(__file__).with_name("protocolo.json")


@dataclass(frozen=True)
class Protocolo:
    dados: dict
    sha256: str
    diferencas: list[str] = field(default_factory=list)      # o que muda em relação ao do pacote

    def __getitem__(self, chave: str):
        return self.dados[chave]

    def nome(self, aparelho: str) -> str:
        return self.dados["instrumentos"][aparelho]["nome"]


def _assinatura(d: dict) -> str:
    return hashlib.sha256(json.dumps(d, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _folhas(d, prefixo: str = "") -> dict[str, object]:
    if isinstance(d, dict):
        return {k: v for c, x in d.items() for k, v in _folhas(x, f"{prefixo}{c}.").items()}
    return {prefixo[:-1]: d}


def carregar(caminho: str | Path | None = None) -> Protocolo:
    padrao = json.loads(PADRAO.read_text(encoding="utf-8"))
    if caminho is None:
        return Protocolo(padrao, _assinatura(padrao))
    outro = json.loads(Path(caminho).read_text(encoding="utf-8"))
    a, b = _folhas(padrao), _folhas(outro)
    faltam = sorted(k for k in set(a) - set(b) if not k.endswith("porque"))
    if faltam:
        raise ValueError(f"{caminho}: faltam no protocolo {', '.join(faltam[:5])}")
    mudou = [f"{k}: {a.get(k)} -> {b[k]}" for k in sorted(b) if a.get(k) != b[k] and not k.endswith("porque")]
    return Protocolo(outro, _assinatura(outro), mudou)
