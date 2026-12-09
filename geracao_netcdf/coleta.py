"""Coleta dos dados brutos do FTP do LFA/USP, com rastreabilidade.

O arquivo bruto é guardado como veio, num espelho das pastas do servidor, e
cada download entra no manifesto (uma linha JSON por arquivo):

    {"url": ..., "arquivo": ..., "bytes": ..., "sha256": ...,
     "modificado_no_servidor": ..., "baixado_em": ...}

O NetCDF gravado a partir dele traz o mesmo SHA-256 (atributo `input_sha256`):
dá para ir do NetCDF ao arquivo bruto e à URL de origem. Um arquivo já baixado
não é baixado de novo, a menos que o servidor mostre outra data de modificação.

    python -m geracao_netcdf.coleta --aparelho parsivel2 --de 2024-01-19 --ate 2024-01-21
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

BASE = "https://ftp.lfa.if.usp.br/ftp/public/ATTO/Campina/"
TEMPO_LIMITE = 120            # s por requisição

# linha do índice do Apache: <a href="NOME">...</a></td><td align="right">2026-12-03 07:47  </td><td align="right">2.2K</td>
_LINHA = re.compile(r'<a href="([^"?][^"]*)">[^<]*</a>\s*</td>\s*<td[^>]*>\s*'
                    r'(\d{4}-\d\d-\d\d \d\d:\d\d)?\s*</td>\s*<td[^>]*>\s*([^<]*?)\s*</td>')


@dataclass
class Entrada:
    nome: str
    url: str
    modificado: str       # como o servidor mostra (UTC), "AAAA-MM-DD hh:mm"
    tamanho: str          # como o servidor mostra ("2.2K", "-" para pastas)

    @property
    def pasta(self) -> bool:
        return self.nome.endswith("/")


def _abrir(url: str, tempo: float = TEMPO_LIMITE) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "geracao_netcdf (IC INPE/USP)"})
    with urllib.request.urlopen(req, timeout=tempo) as r:
        return r.read()


def ler_indice(texto: str, url_base: str) -> list[Entrada]:
    """Entradas de uma página de índice do Apache (sem a pasta-mãe)."""
    if not url_base.endswith("/"):
        url_base += "/"
    saida = []
    for nome, mod, tam in _LINHA.findall(texto):
        nome = html.unescape(nome)
        if nome.startswith("/") or nome.startswith(".."):
            continue
        saida.append(Entrada(nome=urllib.parse.unquote(nome), url=urllib.parse.urljoin(url_base, nome),
                             modificado=mod or "", tamanho=tam))
    return saida


def listar(url: str) -> list[Entrada]:
    return ler_indice(_abrir(url).decode("utf-8", errors="replace"), url)


def sha256(caminho: Path) -> str:
    h = hashlib.sha256()
    with open(caminho, "rb") as f:
        for bloco in iter(lambda: f.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


class Espelho:
    """Pasta local que espelha o FTP, com o manifesto dos downloads."""

    def __init__(self, raiz: str | Path, base: str = BASE):
        self.raiz = Path(raiz)
        self.base = base if base.endswith("/") else base + "/"
        self.manifesto = self.raiz / "manifesto.jsonl"
        self._feitos: dict[str, dict] = {}
        if self.manifesto.exists():
            for linha in self.manifesto.read_text(encoding="utf-8").splitlines():
                if linha.strip():
                    d = json.loads(linha)
                    self._feitos[d["url"]] = d       # vale o último registro de cada URL

    def local(self, url: str) -> Path:
        rel = url[len(self.base):] if url.startswith(self.base) else urllib.parse.urlparse(url).path.lstrip("/")
        return self.raiz / urllib.parse.unquote(rel)

    def registro(self, url: str) -> dict | None:
        return self._feitos.get(url)

    def baixar(self, url: str, modificado: str = "") -> tuple[Path, bool]:
        """Baixa se ainda não tem (ou se o servidor mostra outra modificação).
        Devolve (caminho local, baixou agora?)."""
        destino = self.local(url)
        anterior = self._feitos.get(url)
        if anterior and destino.exists() and (not modificado or anterior.get("modificado_no_servidor") == modificado) \
                and sha256(destino) == anterior["sha256"]:
            return destino, False
        conteudo = _abrir(url)
        destino.parent.mkdir(parents=True, exist_ok=True)
        tmp = destino.with_name(destino.name + ".parcial")
        tmp.write_bytes(conteudo)
        tmp.replace(destino)
        registro = {"url": url, "arquivo": str(destino.relative_to(self.raiz)), "bytes": len(conteudo),
                    "sha256": hashlib.sha256(conteudo).hexdigest(), "modificado_no_servidor": modificado,
                    "baixado_em": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        self.raiz.mkdir(parents=True, exist_ok=True)
        with open(self.manifesto, "a", encoding="utf-8") as f:
            f.write(json.dumps(registro, ensure_ascii=False) + "\n")
        self._feitos[url] = registro
        return destino, True


# --------------------------------------------------------------------------
# onde está o bruto de cada aparelho
# --------------------------------------------------------------------------

def dias_entre(de, ate) -> list[pd.Timestamp]:
    return list(pd.date_range(pd.Timestamp(de).normalize(), pd.Timestamp(ate).normalize(), freq="D"))


def urls_parsivel2(dias, base: str = BASE) -> list[tuple[str, str]]:
    """Arquivos diários da curadoria (o telegrama separado por dia). O dia D
    precisa também do arquivo de D+1: o registro das 00:00 marca o fim do
    último minuto de D."""
    alvo = sorted({d for dia in dias for d in (dia, dia + pd.Timedelta(1, unit="D"))})
    return [(f"{base}Curadoria_Parsivel/{d:%Y/%m/%d}/parsivel_{d:%Y%m%d}.txt", "") for d in alvo]


_RD = re.compile(r"^RD-(\d{8})-(\d{6})\.(trf|txt)$")


def urls_rd80(dias, indice: list[Entrada]) -> list[tuple[str, str]]:
    """Arquivos do RD-80 (JOSS/trf) que podem ter dado dos dias pedidos: os
    com nome do dia e do dia anterior (um arquivo pode passar da meia-noite).
    Quando há .trf e .txt com o mesmo nome, fica o .trf (o .txt é o que ainda
    está sendo gravado)."""
    datas = {f"{d:%Y%m%d}" for dia in dias for d in (dia - pd.Timedelta(1, unit="D"), dia)}
    por_nome: dict[str, Entrada] = {}
    for e in indice:
        m = _RD.match(e.nome)
        if m and m.group(1) in datas:
            chave = f"{m.group(1)}-{m.group(2)}"
            if chave not in por_nome or m.group(3) == "trf":
                por_nome[chave] = e
    return [(e.url, e.modificado) for _, e in sorted(por_nome.items())]


_MET = re.compile(r"^DADOS_ATTO_(\d{4})_(\d\d)_(\d\d)_(\d{4})\.dat$")


def urls_met(dias, indice: list[Entrada]) -> list[tuple[str, str]]:
    """Arquivos diários do logger da estação (EstacaoMet/DADOS_ATTO_AAAA_MM_DD_hhmm.dat).
    O dia D precisa também dos arquivos de D+1: o registro das 00:00 marca o fim
    do último minuto de D. Um dia pode ter mais de um arquivo (logger reiniciado)."""
    datas = {f"{d:%Y%m%d}" for dia in dias for d in (dia, dia + pd.Timedelta(1, unit="D"))}
    alvos = []
    for e in indice:
        m = _MET.match(e.nome)
        if m and "".join(m.groups()[:3]) in datas:
            alvos.append((e.url, e.modificado))
    return sorted(alvos)


INDICES = {"rd80": "JOSS/trf/", "met_campina": "EstacaoMet/"}


def coletar(aparelho: str, dias, espelho: Espelho, log=print,
            indice_rd80: list[Entrada] | None = None) -> list[Path]:
    """Baixa (ou reaproveita) os brutos do aparelho para os dias pedidos.
    Arquivo que não existe no servidor é registrado no log e pulado."""
    if aparelho == "parsivel2":
        alvos = urls_parsivel2(dias, espelho.base)
    elif aparelho == "rd80":
        indice = indice_rd80 if indice_rd80 is not None else listar(f"{espelho.base}JOSS/trf/")
        alvos = urls_rd80(dias, indice)
    elif aparelho == "met_campina":
        alvos = urls_met(dias, listar(f"{espelho.base}EstacaoMet/"))
    else:
        raise ValueError(f"não sei onde está o bruto de {aparelho!r} no FTP")
    locais = []
    for url, mod in alvos:
        try:
            caminho, novo = espelho.baixar(url, mod)
        except OSError as e:          # inclui HTTPError 404 e falha de rede
            log(f"[coleta] {aparelho}: não deu para baixar {url}: {e}")
            continue
        log(f"[coleta] {aparelho}: {'baixado' if novo else 'já tinha'} {caminho.name}")
        locais.append(caminho)
    return locais


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--aparelho", required=True, choices=["parsivel2", "rd80", "met_campina"])
    ap.add_argument("--de", required=True)
    ap.add_argument("--ate")
    ap.add_argument("--dados", default="dados_atto", help="pasta do espelho (padrão: dados_atto)")
    a = ap.parse_args(argv)
    locais = coletar(a.aparelho, dias_entre(a.de, a.ate or a.de), Espelho(a.dados))
    print(f"{len(locais)} arquivo(s) em {a.dados}; manifesto: {Path(a.dados) / 'manifesto.jsonl'}")
    return 0 if locais else 1


if __name__ == "__main__":
    raise SystemExit(main())
