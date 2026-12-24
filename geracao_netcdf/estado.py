"""O que a rotina do ATTO-Campina já fez: o livro dos dias, as ocorrências e a trava.

Fica em <saida>/estado.json:

    {
      "dias": {"rd80": {"2026-12-20": {"assinatura": ..., "versao": ..., "processado_em": ...,
                                       "passos_com_dado": 1440, "passos": 1440, "netcdf": ...,
                                       "resumo": {"chuva_mm": ...}, "achados": [...]}}},
      "ocorrencias": {"rd80|SEM_DADO_NOVO": {"desde": ..., "avisado_em": ..., ...}}
    }

- Livro dos dias: um registro por aparelho e dia. A assinatura vem dos SHA-256 dos brutos;
  se ela não mudou, o dia não é refeito. Se chegou mais dado (o FTP recebe em lote, no dia
  seguinte), a assinatura muda e o dia é refeito. É dele que o painel e o relatório semanal
  tiram os números, sem reabrir os NetCDFs.
- Ocorrências: um problema que continua é uma ocorrência só, com data de início, e não um
  alerta novo a cada dia (ver geracao_netcdf/aviso.py).
- Trava: duas execuções ao mesmo tempo na mesma pasta estragariam o estado e o manifesto.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

import pandas as pd


def gravar_json(caminho: Path, dados) -> None:
    """Grava de uma vez só: quem lê (o painel) nunca vê o arquivo pela metade."""
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tmp = caminho.with_name(caminho.name + ".parcial")
    tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(caminho)


def assinatura(arquivos: list[tuple[str, str]]) -> str:
    """Resume os brutos de um dia: (nome, SHA-256) de cada um."""
    return hashlib.sha256("\n".join(f"{n}:{s}" for n, s in sorted(arquivos)).encode()).hexdigest()[:16]


class Estado:
    def __init__(self, saida: str | Path):
        self.saida = Path(saida)
        self.caminho = self.saida / "estado.json"
        self.dados: dict = {}
        if self.caminho.exists():
            self.dados = json.loads(self.caminho.read_text(encoding="utf-8"))
        self.dias: dict[str, dict[str, dict]] = self.dados.setdefault("dias", {})
        self.ocorrencias: dict[str, dict] = self.dados.setdefault("ocorrencias", {})

    def salvar(self) -> None:
        gravar_json(self.caminho, self.dados)

    # ---------------------------------------------------------------- livro dos dias
    def dia(self, aparelho: str, dia: pd.Timestamp) -> dict | None:
        return self.dias.get(aparelho, {}).get(f"{dia:%Y-%m-%d}")

    def anotar(self, aparelho: str, dia: pd.Timestamp, registro: dict) -> None:
        self.dias.setdefault(aparelho, {})[f"{dia:%Y-%m-%d}"] = registro

    def feito(self, aparelho: str, dia: pd.Timestamp, assin: str, versao: str) -> dict | None:
        """O registro do dia, se ele já foi processado com os mesmos brutos e a mesma versão."""
        r = self.dia(aparelho, dia)
        if not r or r.get("assinatura") != assin or r.get("versao") != versao:
            return None
        if r.get("netcdf") and not (self.saida / r["netcdf"]).exists():
            return None
        return r

    def completo(self, aparelho: str, dia: pd.Timestamp) -> bool:
        """Uns minutos a menos são normais (o RD-80 perde alguns ao trocar de arquivo)."""
        r = self.dia(aparelho, dia)
        return bool(r and r.get("passos") and r.get("passos_com_dado", 0) >= 0.9 * r["passos"])

    def ultimo_com_dado(self, aparelho: str) -> pd.Timestamp | None:
        com = [d for d, r in self.dias.get(aparelho, {}).items() if r.get("passos_com_dado")]
        return pd.Timestamp(max(com)) if com else None

    def ultimo_registro(self, aparelho: str) -> pd.Timestamp | None:
        """O último horário com dado, de todos os dias processados."""
        com = [r["ultimo"] for r in self.dias.get(aparelho, {}).values() if r.get("ultimo")]
        return pd.Timestamp(max(com)) if com else None

    def serial_antes(self, aparelho: str, dia: pd.Timestamp) -> str | None:
        """Número de série no dia processado mais próximo antes deste: reprocessar um
        período antigo não pode parecer troca de aparelho."""
        antes = {d: r["serial"] for d, r in self.dias.get(aparelho, {}).items()
                 if r.get("serial") and d < f"{dia:%Y-%m-%d}"}
        return antes[max(antes)] if antes else None

    def tabela(self, ate: int | None = None) -> pd.DataFrame:
        """Uma linha por aparelho e dia (as colunas de figuras.resumo_diario, mais os passos
        com dado); `ate`: só os últimos dias."""
        linhas = [{"dia": d, "aparelho": a, "passos_com_dado": r.get("passos_com_dado", 0),
                   "passos": r.get("passos", 0), **(r.get("resumo") or {})}
                  for a, dias in self.dias.items() for d, r in dias.items()]
        if not linhas:
            return pd.DataFrame()
        t = pd.DataFrame(linhas).sort_values(["dia", "aparelho"], ignore_index=True)
        if ate:
            t = t[t["dia"].isin(sorted(t["dia"].unique())[-ate:])].reset_index(drop=True)
        return t


class EmUso(RuntimeError):
    """Outra execução está usando a mesma pasta de saída."""


class Trava:
    """Uma execução por vez na pasta de saída. A trava de uma execução que morreu (queda de
    energia) vence sozinha: vale pela data do arquivo, renovada enquanto a execução roda."""

    VENCE_S = 3 * 3600

    def __init__(self, saida: str | Path):
        self.caminho = Path(saida) / ".em_uso"

    def ocupada(self) -> bool:
        """Há uma execução viva nesta pasta? Só olha: não pega a trava."""
        try:
            return time.time() - self.caminho.stat().st_mtime < self.VENCE_S and not self._morreu(self.caminho.read_text(encoding="utf-8").strip())
        except OSError:
            return False

    def __enter__(self) -> "Trava":
        self.caminho.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.caminho, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                try:
                    idade = time.time() - self.caminho.stat().st_mtime
                    quem = self.caminho.read_text(encoding="utf-8").strip()
                except FileNotFoundError:            # a outra terminou agora
                    continue
                if idade < self.VENCE_S and not self._morreu(quem):
                    raise EmUso(f"outra execução está usando {self.caminho.parent} "
                                f"(processo {quem or '?'}, há {idade / 60:.0f} min)") from None
                self.caminho.unlink(missing_ok=True)
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(str(os.getpid()))
            return self
        raise EmUso(f"não consegui a trava {self.caminho}")

    @staticmethod
    def _morreu(pid: str) -> bool:
        """No Linux e no macOS dá para saber se o processo ainda existe."""
        if os.name != "posix" or not pid.isdigit():
            return False
        try:
            os.kill(int(pid), 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        return False

    def renovar(self) -> None:
        if self.caminho.exists():
            os.utime(self.caminho)

    def __exit__(self, *erro) -> None:
        self.caminho.unlink(missing_ok=True)
