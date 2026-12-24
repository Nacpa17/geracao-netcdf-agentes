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
  seguinte. Até 2026 houve também um arquivo por dia, em `Curadoria_Parsivel/`;
- Picarro (`Picarro/AAAA/MM/DD/CFGDS2402-AAAAMMDD-hhmmssZ-DataLog_User.dat`), MAAP
  (`MAAP/MAAP_Campina/campina_maap_AAAAMMDD`) e campo elétrico (`FieldMill/manual/EFM_ATTO_slow_AAAA_MM_DD_hhmm.dat`):
  o nome traz quando o arquivo começa, como no RD-80;
- GNSS (`GNSS/timeSeries.ATTO.txt`): a série inteira num arquivo só;
- ceilômetro (`Ceilometer/AAAA/MM/AAAAMMDD_ATTO_CHM160146.nc`, às vezes também `_000.nc`, e o telegrama em
  `CHM160146_AAAA-MM-DD.dat`) e radar de chuva (`MRR/AveData/AAAAMM/MMDD.ave`): um dia por arquivo, numa pasta por mês.
  O nome deles aqui leva a pasta do mês, porque no radar de chuva o ano só está nela.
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
PASTAS = {"rd80": "JOSS/trf/", "met_campina": "EstacaoMet/", "parsivel2": "Parsivel/", "picarro": "Picarro/", "maap": "MAAP/MAAP_Campina/",
          "efm": "FieldMill/manual/", "gnss": "GNSS/", "ceilometro": "Ceilometer/", "mrr": "MRR/AveData/"}
POR_MES = {"ceilometro": "%Y/%m/", "mrr": "%Y%m/"}
UM_DIA = pd.Timedelta(1, unit="D")

_DO_INDICE = re.compile(r'<a href="([^"?/][^"?]*)">')
_RD80 = re.compile(r"RD-(\d{8}|\d{6})-(\d{6})\.(?:trf|txt)$", re.I)
_ESTACAO = re.compile(r"DADOS_ATTO_(\d{4})_(\d\d)_(\d\d)_(\d{4})\.dat$", re.I)
_BLOCO = re.compile(r"Parsivel2_ATTO_Campina_(\d{8})(?:_(\d{8})(?:\.txt)?)?\.gz$", re.I)
_CURADORIA = re.compile(r"parsivel_(\d{4})(\d\d)(\d\d)\.txt$", re.I)
_PICARRO = re.compile(r"CFGDS\d+-(\d{4})(\d\d)(\d\d)-(\d{6})Z-DataLog_User\.dat$", re.I)
_MAAP = re.compile(r"campina_maap_(\d{8})(?:\.txt)?$", re.I)
_CAMPO = re.compile(r"EFM_ATTO_slow_(\d{4})_(\d\d)_(\d\d)_(\d{4})\.dat$", re.I)
_GNSS = "timeSeries.ATTO.txt"
_CEILOMETRO = re.compile(r"\d{4}/\d\d/(?:(\d{8})_ATTO_CHM160146(?:_\d{3})?\.nc|CHM160146_(\d{4})-(\d\d)-(\d\d)\.dat)$")
_MRR = re.compile(r"(\d{4})(\d\d)/\2(\d\d)(?:_\d)?\.ave$")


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

    def listar(self, aparelho: str, dia: pd.Timestamp | None = None) -> list[str]:
        """Os arquivos do aparelho. O Picarro tem uma pasta por dia: são as da véspera e a do `dia`."""
        if aparelho in POR_MES:
            mes = f"{dia:{POR_MES[aparelho]}}"
            return [mes + n for n in self._listar(PASTAS[aparelho] + mes)]
        if aparelho != "picarro":
            return self._listar(PASTAS[aparelho])
        nomes = []
        for d in (dia - UM_DIA, dia):
            try:
                nomes += self._listar(f"{PASTAS[aparelho]}{d:%Y/%m/%d}/")
            except SemServidor as e:
                if "não está no servidor" not in str(e):      # sem pasta, não houve medida nesse dia
                    raise
        return nomes

    def _listar(self, pasta: str) -> list[str]:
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

    def listar(self, aparelho: str, dia: pd.Timestamp | None = None) -> list[str]:
        if aparelho in POR_MES:
            mes = f"{dia:{POR_MES[aparelho]}}"
            p = self.pasta / PASTAS[aparelho] / mes
            return sorted(mes + x.name for x in p.iterdir() if x.is_file()) if p.is_dir() else []
        onde = [PASTAS[aparelho]] if aparelho != "picarro" else [f"{PASTAS[aparelho]}{d:%Y/%m/%d}" for d in (dia - UM_DIA, dia)]
        return sorted(x.name for p in onde if (self.pasta / p).is_dir() for x in (self.pasta / p).iterdir() if x.is_file())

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
    if aparelho == "parsivel2" and (m := _CURADORIA.match(nome)):
        return f"Curadoria_Parsivel/{m[1]}/{m[2]}/{m[3]}/{nome}"
    if aparelho == "picarro" and (m := _PICARRO.match(nome)):
        return f"{PASTAS[aparelho]}{m[1]}/{m[2]}/{m[3]}/{nome}"
    return PASTAS[aparelho] + nome


# de cada aparelho com data no nome: como é o nome, e como ler a data que ele traz
_DO_NOME = {"rd80": (_RD80, "%y%m%d%H%M%S"), "met_campina": (_ESTACAO, "%Y%m%d%H%M"), "picarro": (_PICARRO, "%Y%m%d%H%M%S"), "maap": (_MAAP, "%Y%m%d"),
            "efm": (_CAMPO, "%Y%m%d%H%M")}


def _quando(aparelho: str, nome: str) -> datetime | None:
    """O momento que o nome do arquivo traz: o fechamento na estação, o começo nos outros."""
    padrao, formato = _DO_NOME[aparelho]
    m = padrao.match(nome)
    if not m:
        return None
    try:
        return datetime.strptime("".join(m.groups())[-12:] if aparelho == "rd80" else "".join(m.groups()), formato)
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
        elif aparelho == "gnss":
            self.nomes = [n for n in nomes if n == _GNSS]
        elif aparelho in POR_MES:
            padrao = _CEILOMETRO if aparelho == "ceilometro" else _MRR
            self.por_data: dict[str, list[str]] = {}
            for n in sorted(nomes):
                if m := padrao.match(n):
                    self.por_data.setdefault("".join(x for x in m.groups() if x), []).append(n)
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
        if self.aparelho == "gnss":
            return self.nomes
        if self.aparelho in POR_MES:
            return self.por_data.get(f"{dia:%Y%m%d}", [])
        i, j = (bisect.bisect_left(self.quando, d.to_pydatetime()) for d in (dia, dia + UM_DIA))
        if self.aparelho == "met_campina":
            return self.nomes[i:j + 1]
        return self.nomes[max(i - 1, 0):j]
