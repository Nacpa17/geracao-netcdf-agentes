"""De onde o auditor tira o arquivo bruto: do servidor do LFA/USP, com código dele.

O gerador guarda uma cópia do que baixou. Se o auditor lesse essa cópia, um download estragado passaria
pelos dois. Por isso ele baixa de novo, e a cópia só entra quando o servidor não responde. O parecer diz
de onde veio o bruto.

Que arquivos têm um dia, em cada aparelho:

- RD-80 (`JOSS/trf/RD-AAAAMMDD-hhmmss.trf`): o nome traz quando o arquivo começa. São os que começam no dia
  e o último que começou antes dele, de qualquer data. Enquanto o arquivo é gravado, ele se chama `.txt`, e
  uma cópia parcial com esse nome pode ficar no servidor ao lado do `.trf`: vale o `.trf`;
- estação (`EstacaoMet/DADOS_ATTO_AAAA_MM_DD_hhmm.dat`): o nome traz quando o arquivo foi fechado. São os
  fechados no dia e o primeiro fechado depois que ele acabou;
- Parsivel² (`Parsivel/Parsivel2_ATTO_Campina_AAAAMMDD.gz`): blocos de semanas, que vão até o começo do
  seguinte. Até 2026 houve também um arquivo por dia, em `Curadoria_Parsivel/`.
"""
from __future__ import annotations

import bisect
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

import pandas as pd

BASE = "https://ftp.lfa.if.usp.br/ftp/public/ATTO/Campina/"
PASTAS = {"rd80": "JOSS/trf/", "met_campina": "EstacaoMet/", "parsivel2": "Parsivel/"}
UM_DIA = pd.Timedelta(1, unit="D")

_DO_INDICE = re.compile(r'<a href="([^"?/][^"?]*)">')
_RD80 = re.compile(r"RD-(\d{8}|\d{6})-(\d{6})\.(?:trf|txt)$", re.I)
_ESTACAO = re.compile(r"DADOS_ATTO_(\d{4})_(\d\d)_(\d\d)_(\d{4})\.dat$", re.I)
_BLOCO = re.compile(r"Parsivel2_ATTO_Campina_(\d{8})(?:_(\d{8})(?:\.txt)?)?\.gz$", re.I)
_CURADORIA = re.compile(r"parsivel_(\d{4})(\d\d)(\d\d)\.txt$", re.I)


class SemServidor(OSError):
    """O servidor não respondeu, ou o arquivo não está lá."""


class Servidor:
    """O servidor do grupo. `base` pode ser file://, para os testes."""
    nome = "servidor"

    def __init__(self, base: str = BASE, tempo_s: float = 60, tentativas: int = 3, espera_s: float = 2.0):
        self.base = base if base.endswith("/") else base + "/"
        self.tempo_s, self.tentativas, self.espera_s = tempo_s, tentativas, espera_s
        self._sessao = None

    def _pegar(self, caminho: str) -> bytes:
        url = urllib.parse.urljoin(self.base, caminho)
        erro: Exception | None = None
        for vez in range(self.tentativas):
            if vez:
                time.sleep(self.espera_s * 2 ** (vez - 1))
            try:
                if url.startswith("file://"):
                    with urllib.request.urlopen(url, timeout=self.tempo_s) as r:
                        return r.read()
                import requests
                self._sessao = self._sessao or requests.Session()
                r = self._sessao.get(url, timeout=self.tempo_s, headers={"User-Agent": "geracao_netcdf, auditor (IC INPE/USP)"})
                if r.status_code in (403, 404, 410):
                    raise SemServidor(f"não está no servidor: {caminho}")
                r.raise_for_status()
                esperado = r.headers.get("Content-Length")
                if esperado and "Content-Encoding" not in r.headers and len(r.content) != int(esperado):
                    raise OSError(f"veio pela metade: {caminho}")
                return r.content
            except SemServidor:
                raise
            except OSError as e:                    # as falhas do requests e do urllib são OSError
                erro = e
        raise SemServidor(f"o servidor não respondeu ({type(erro).__name__}: {erro})")

    def listar(self, aparelho: str) -> list[str]:
        pasta = PASTAS[aparelho]
        if self.base.startswith("file://"):
            local = Path(urllib.request.url2pathname(urllib.parse.urlparse(self.base).path)) / pasta
            if not local.is_dir():
                raise SemServidor(f"não está no servidor: {pasta}")
            return sorted(p.name for p in local.iterdir() if p.is_file())
        return sorted(set(_DO_INDICE.findall(self._pegar(pasta).decode("utf-8", "replace"))))

    def ler(self, aparelho: str, nome: str) -> bytes:
        return self._pegar(caminho(aparelho, nome))


class Copia:
    """A pasta dos brutos que o gerador baixou (`dados_atto`)."""
    nome = "cópia do gerador"

    def __init__(self, pasta: str | Path):
        self.pasta = Path(pasta)

    def listar(self, aparelho: str) -> list[str]:
        p = self.pasta / PASTAS[aparelho]
        return sorted(x.name for x in p.iterdir() if x.is_file()) if p.is_dir() else []

    def ler(self, aparelho: str, nome: str) -> bytes:
        try:
            return (self.pasta / caminho(aparelho, nome)).read_bytes()
        except OSError:
            raise SemServidor(f"não está na cópia do gerador: {nome}") from None


def abrir(arquivo: str | Path):
    """Um NetCDF para leitura. No Windows, a biblioteca quer o caminho na codificação do sistema (C:\\Users\\João)."""
    import netCDF4
    return netCDF4.Dataset(arquivo, encoding="mbcs") if os.name == "nt" and not str(arquivo).isascii() else netCDF4.Dataset(arquivo)


def caminho(aparelho: str, nome: str) -> str:
    """Onde o arquivo fica, no servidor e na cópia."""
    m = _CURADORIA.match(nome)
    return f"Curadoria_Parsivel/{m[1]}/{m[2]}/{m[3]}/{nome}" if aparelho == "parsivel2" and m else PASTAS[aparelho] + nome


def _quando(aparelho: str, nome: str) -> datetime | None:
    """O momento que o nome do arquivo traz: o começo (RD-80) ou o fechamento (estação)."""
    m = (_RD80 if aparelho == "rd80" else _ESTACAO).match(nome)
    if not m:
        return None
    try:
        if aparelho == "rd80":
            return datetime.strptime(m[1][-6:] + m[2], "%y%m%d%H%M%S")
        return datetime.strptime("".join(m.groups()), "%Y%m%d%H%M")
    except ValueError:
        return None


class Indice:
    """Os arquivos de um aparelho no servidor, por data."""

    def __init__(self, aparelho: str, nomes: list[str]):
        self.aparelho = aparelho
        if aparelho == "parsivel2":
            m = sorted(((x[1], x[2], x[0]) for x in map(_BLOCO.match, nomes) if x), key=lambda x: (x[0], x[2]))
            comecos = [pd.Timestamp(a) for a, _, _ in m]
            self.blocos = [(de, pd.Timestamp(ate) if ate else (comecos[k + 1] if k + 1 < len(m) else None), nome)
                           for k, (de, (_, ate, nome)) in enumerate(zip(comecos, m))]
        else:
            datas: dict[datetime, str] = {}
            for n in sorted(nomes):
                if (t := _quando(aparelho, n)) is not None and (t not in datas or n.lower().endswith(".trf")):
                    datas[t] = n
            self.quando = sorted(datas)
            self.nomes = [datas[t] for t in self.quando]

    def do_dia(self, dia: pd.Timestamp) -> list[str]:
        if self.aparelho == "parsivel2":             # o registro das 00:00 do dia seguinte ainda é deste dia
            return [n for de, ate, n in self.blocos if de <= dia + UM_DIA and (ate is None or ate >= dia)]
        i, j = (bisect.bisect_left(self.quando, d.to_pydatetime()) for d in (dia, dia + UM_DIA))
        if self.aparelho == "rd80":
            return self.nomes[max(i - 1, 0):j]
        return self.nomes[i:j + 1]
