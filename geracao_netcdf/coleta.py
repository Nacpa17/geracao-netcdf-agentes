"""Coleta dos dados brutos do FTP do LFA/USP, com rastreabilidade.

O arquivo bruto é guardado como veio, num espelho das pastas do servidor, e
cada download entra no manifesto (uma linha JSON por arquivo):

    {"url": ..., "arquivo": ..., "bytes": ..., "sha256": ...,
     "modificado_no_servidor": ..., "etag": ..., "last_modified": ..., "baixado_em": ...}

O NetCDF gravado a partir dele traz o mesmo SHA-256 (atributo `input_sha256`):
dá para ir do NetCDF ao arquivo bruto e à URL de origem (`atto-campina --rastrear`).

Um arquivo já baixado não é baixado de novo, a menos que tenha mudado no servidor: pela
data do índice ou, quando não há índice, por um pedido condicional (HTTP 304). Falha de
rede: tenta de novo algumas vezes e, se o servidor continuar fora, fica com a cópia local,
anotando a falha em `Espelho.falhas`.

O Parsivel² tem duas fontes no FTP: a curadoria (um arquivo por dia) e os blocos brutos do
logger (semanas de telegramas num .gz). A curadoria parou em 26/08/2026; para os dias que
ela não tem, o bloco é dividido por dia aqui, numa passada só, sem carregá-lo na memória.

    python -m geracao_netcdf.coleta --aparelho parsivel2 --de 2024-01-19 --ate 2024-01-21
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path

import pandas as pd

BASE = "https://ftp.lfa.if.usp.br/ftp/public/ATTO/Campina/"
TEMPO_LIMITE = 120            # s por requisição
TENTATIVAS = 4                # por requisição, com espera crescente entre elas
ESPERA_S = 2.0                # 2, 4, 8 s entre as tentativas
CONEXOES = 4                  # downloads ao mesmo tempo (os do RD-80 são uns 60 arquivos por dia)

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


class ArquivoNaoExiste(OSError):
    """O servidor respondeu que o arquivo (ou a pasta) não existe: não adianta repetir."""


@dataclass
class Resposta:
    conteudo: bytes
    etag: str = ""
    last_modified: str = ""


_sessoes = threading.local()


def _sessao():
    """Uma sessão HTTP por linha de execução: a conexão é reaproveitada entre os arquivos
    (abrir uma nova a cada um levava 2,6 vezes mais tempo)."""
    import requests
    if getattr(_sessoes, "s", None) is None:
        _sessoes.s = requests.Session()
        _sessoes.s.headers["User-Agent"] = "geracao_netcdf (IC INPE/USP)"
    return _sessoes.s


def _pedir(url: str, condicao: dict[str, str], tempo: float) -> Resposta | None:
    """Uma requisição. None: o arquivo não mudou desde a cópia local (HTTP 304)."""
    if not url.lower().startswith(("http://", "https://")):          # file:// (testes)
        try:
            with urllib.request.urlopen(url, timeout=tempo) as r:
                return Resposta(r.read())
        except urllib.error.URLError as e:
            if isinstance(e.reason, FileNotFoundError):
                raise ArquivoNaoExiste(f"não existe: {url}") from None
            raise
    r = _sessao().get(url, headers=condicao, timeout=tempo)
    if r.status_code == 304:
        return None
    if r.status_code in (403, 404, 410):
        raise ArquivoNaoExiste(f"HTTP {r.status_code}: {url}")
    if r.status_code != 200:
        raise OSError(f"HTTP {r.status_code}: {url}")
    esperado = r.headers.get("Content-Length")
    if esperado and "Content-Encoding" not in r.headers and len(r.content) != int(esperado):
        raise OSError(f"download incompleto ({len(r.content)} de {esperado} bytes): {url}")
    return Resposta(r.content, r.headers.get("ETag", ""), r.headers.get("Last-Modified", ""))


def _abrir(url: str, condicao: dict[str, str] | None = None, tempo: float = TEMPO_LIMITE,
           tentativas: int = TENTATIVAS, espera_s: float | None = None) -> Resposta | None:
    """Baixa, repetindo quando a falha é de rede ou do servidor (não quando o arquivo não
    existe). None: não mudou, pela condição pedida."""
    espera = ESPERA_S if espera_s is None else espera_s
    for i in range(tentativas):
        try:
            return _pedir(url, condicao or {}, tempo)
        except ArquivoNaoExiste:
            raise
        except OSError:                   # inclui as exceções do requests
            if i == tentativas - 1:
                raise
            time.sleep(espera * 2 ** i)
    raise AssertionError("sem tentativas")          # pragma: no cover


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
    return ler_indice(_abrir(url).conteudo.decode("utf-8", errors="replace"), url)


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
        self.falhas: list[tuple[str, str]] = []      # (URL, motivo) desta execução
        self._trava = threading.Lock()
        self._shas: dict[tuple, str] = {}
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

    def sha(self, caminho: Path) -> str:
        """SHA-256 de um arquivo local, calculado uma vez por execução."""
        s = caminho.stat()
        chave = (str(caminho), s.st_size, s.st_mtime_ns)
        if chave not in self._shas:
            self._shas[chave] = sha256(caminho)
        return self._shas[chave]

    def registros(self) -> list[dict]:
        """Todos os downloads anotados, inclusive as versões antigas de um arquivo que mudou."""
        if not self.manifesto.exists():
            return []
        return [json.loads(x) for x in self.manifesto.read_text(encoding="utf-8").splitlines() if x.strip()]

    @staticmethod
    def _condicao(anterior: dict) -> dict[str, str]:
        """Cabeçalhos do pedido condicional: o servidor só manda o arquivo se ele mudou."""
        if anterior.get("etag"):
            return {"If-None-Match": anterior["etag"]}
        if anterior.get("last_modified"):
            return {"If-Modified-Since": anterior["last_modified"]}
        baixado = datetime.strptime(anterior["baixado_em"], "%Y-%m-%dT%H:%M:%SZ")
        return {"If-Modified-Since": format_datetime(baixado.replace(tzinfo=timezone.utc), usegmt=True)}

    def baixar(self, url: str, modificado: str = "") -> tuple[Path, bool]:
        """Baixa se ainda não tem ou se mudou no servidor. `modificado`: a data que o índice
        mostra; sem ela, pergunta ao servidor (um arquivo do dia, que ainda está crescendo,
        não pode ficar pela metade). Devolve (caminho local, baixou agora?). Com o servidor
        fora do ar, devolve a cópia local e anota a falha."""
        destino = self.local(url)
        anterior = self._feitos.get(url)
        tem = bool(anterior) and destino.exists() and self.sha(destino) == anterior["sha256"]
        if tem and modificado and anterior.get("modificado_no_servidor") == modificado:
            return destino, False
        # com outra data no índice, baixa sem perguntar: o índice já disse que mudou
        condicao = self._condicao(anterior) if tem and not modificado else {}
        try:
            r = _abrir(url, condicao)
        except ArquivoNaoExiste:
            raise
        except OSError as e:
            with self._trava:
                self.falhas.append((url, str(e)))
            if destino.exists():
                return destino, False
            raise
        if r is None:                              # não mudou
            return destino, False
        destino.parent.mkdir(parents=True, exist_ok=True)
        tmp = destino.with_name(destino.name + ".parcial")
        tmp.write_bytes(r.conteudo)
        tmp.replace(destino)
        registro = {"url": url, "arquivo": destino.relative_to(self.raiz).as_posix(),
                    "bytes": len(r.conteudo), "sha256": hashlib.sha256(r.conteudo).hexdigest(),
                    "modificado_no_servidor": modificado, "etag": r.etag,
                    "last_modified": r.last_modified,
                    "baixado_em": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        with self._trava:
            self.raiz.mkdir(parents=True, exist_ok=True)
            with open(self.manifesto, "a", encoding="utf-8") as f:
                f.write(json.dumps(registro, ensure_ascii=False) + "\n")
            self._feitos[url] = registro
        return destino, not (tem and registro["sha256"] == anterior["sha256"])

    def baixar_varios(self, alvos: list[tuple[str, str]]) -> list[tuple[Path | None, bool]]:
        """Vários arquivos, alguns ao mesmo tempo. None no lugar do que não deu para ter."""
        def um(alvo):
            try:
                return self.baixar(*alvo)
            except ArquivoNaoExiste as e:
                return None, str(e)
            except OSError:                        # já está em self.falhas
                return None, False
        if len(alvos) <= 1:
            return [um(a) for a in alvos]
        with ThreadPoolExecutor(max_workers=min(CONEXOES, len(alvos))) as ex:
            return list(ex.map(um, alvos))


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
    """Arquivos do RD-80 (JOSS/trf) dos dias pedidos: os do próprio dia e o último da véspera,
    que passa da meia-noite. Quando há .trf e .txt com o mesmo nome, fica o .trf (o .txt é o
    que ainda está sendo gravado)."""
    datas = {f"{d:%Y%m%d}" for dia in dias for d in (dia - pd.Timedelta(1, unit="D"), dia)}
    por_dia: dict[str, dict[str, Entrada]] = {}
    for e in indice:
        m = _RD.match(e.nome)
        if m and m.group(1) in datas:
            do_dia = por_dia.setdefault(m.group(1), {})
            if m.group(2) not in do_dia or m.group(3) == "trf":
                do_dia[m.group(2)] = e
    alvos = {}
    for dia in dias:
        vespera = sorted(por_dia.get(f"{dia - pd.Timedelta(1, unit='D'):%Y%m%d}", {}).items())[-1:]
        for _, e in vespera + sorted(por_dia.get(f"{dia:%Y%m%d}", {}).items()):
            alvos[e.url] = e.modificado
    return sorted(alvos.items())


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

UM_DIA = pd.Timedelta(1, unit="D")


@dataclass
class Brutos:
    """Os brutos de um dia: `origem` é o que veio do FTP (vai para o input_sha256 do
    NetCDF) e `leitura` é o que o plug-in lê. Só diferem no Parsivel² tirado de um bloco:
    a origem é o bloco inteiro, e a leitura, o dia recortado dele."""
    origem: list[Path]
    leitura: list[Path]

    def __bool__(self) -> bool:
        return bool(self.leitura)


# --------------------------------------------------------------------------
# Parsivel²: a curadoria (um arquivo por dia) ou os blocos brutos do logger
# --------------------------------------------------------------------------

PASTA_BLOCOS = "Parsivel/"
# Parsivel2_ATTO_Campina_20261112.gz ou ..._20231123_20240229.txt.gz; ficam de fora as
# cópias do mesmo bloco em .7z.gz e .gz.gz e a descomprimida, de 900 MB
_BLOCO = re.compile(r"^Parsivel2_ATTO_Campina_(\d{8})(?:_(\d{8}))?(?:\.txt)?\.gz$")


@dataclass
class Bloco:
    nome: str
    url: str
    modificado: str
    inicio: pd.Timestamp          # a data do nome
    fim: pd.Timestamp             # a 2ª data do nome ou a data do arquivo no servidor

    def pode_ter(self, dia: pd.Timestamp) -> bool:
        return self.inicio <= dia <= self.fim


def blocos_parsivel2(indice: list[Entrada]) -> list[Bloco]:
    """Blocos do logger no índice da pasta Parsivel/, do mais antigo para o mais novo."""
    blocos = []
    for e in indice:
        m = _BLOCO.match(e.nome)
        if not m:
            continue
        inicio = pd.Timestamp(m.group(1))
        fim = pd.Timestamp(m.group(2) or e.modificado or pd.Timestamp.now()).normalize()
        blocos.append(Bloco(e.nome, e.url, e.modificado, inicio, max(inicio, fim)))
    return sorted(blocos, key=lambda b: (b.inicio, b.nome))


def _na_curadoria(datas: list[pd.Timestamp], espelho: Espelho) -> set[pd.Timestamp]:
    """Dias que a curadoria tem, pelo índice de cada mês (um pedido por mês, e não por dia)."""
    tem = set()
    for ano, mes in sorted({(d.year, d.month) for d in datas}):
        try:
            entradas = listar(f"{espelho.base}Curadoria_Parsivel/{ano}/{mes:02d}/")
        except ArquivoNaoExiste:
            continue
        tem |= {pd.Timestamp(ano, mes, int(e.nome[:-1])) for e in entradas
                if e.pasta and e.nome[:-1].isdigit()}
    return tem & set(datas)


def recortar_bloco(bloco: Path, datas: list[pd.Timestamp],
                   espelho: Espelho) -> dict[pd.Timestamp, tuple[Path, int]]:
    """Os dias pedidos que o bloco tem, cada um no seu arquivo (Parsivel_por_dia/<bloco>/),
    com o número de registros. O inventário do bloco evita passar por ele de novo."""
    from geracao_netcdf.aparelhos.parsivel2.telegrama import dividir_por_dia
    pasta = espelho.raiz / "Parsivel_por_dia" / bloco.name.split(".")[0]
    inv_p = pasta / "inventario.json"
    marca = espelho.sha(bloco)
    inv = json.loads(inv_p.read_text(encoding="utf-8")) if inv_p.exists() else {}
    if inv.get("sha256") != marca:                    # bloco novo, ou o mesmo nome com mais dados
        inv = {"bloco": bloco.name, "sha256": marca, "dias": None, "recortados": []}
    pedidos = {f"{d:%Y%m%d}": d for d in datas}
    tem = pedidos if inv["dias"] is None else {k: d for k, d in pedidos.items() if k in inv["dias"]}
    faltam = {k for k in tem if k not in inv["recortados"] or not (pasta / f"parsivel_{k}.txt.gz").exists()}
    if faltam:
        inv["dias"] = dividir_por_dia(bloco, pasta, faltam)
        inv["recortados"] = sorted((set(inv["recortados"]) | faltam) & set(inv["dias"]))
        inv_p.write_text(json.dumps(inv, ensure_ascii=False, indent=1), encoding="utf-8")
    return {d: (pasta / f"parsivel_{k}.txt.gz", inv["dias"][k])
            for k, d in pedidos.items() if k in inv["dias"]}


def _registros_no_arquivo(caminho: Path) -> int:
    from geracao_netcdf.aparelhos.parsivel2.telegrama import abrir
    with abrir(caminho) as f:
        return sum(linha.startswith(b"01:") for linha in f)


def _da_curadoria(datas, espelho: Espelho, baixar: bool, log) -> dict[pd.Timestamp, tuple[list, int]]:
    """Dos arquivos diários da curadoria: {data: ([(origem, leitura)], registros)}."""
    curados = _na_curadoria(datas, espelho) if baixar else set(datas)
    alvos = [(d, f"{espelho.base}Curadoria_Parsivel/{d:%Y/%m/%d}/parsivel_{d:%Y%m%d}.txt")
             for d in datas if d in curados]
    achados = {}
    if baixar:
        for (d, _), (caminho, novo) in zip(alvos, espelho.baixar_varios([(u, "") for _, u in alvos])):
            if caminho is not None:
                achados[d] = caminho
                if novo:
                    log(f"[coleta] parsivel2: baixado {caminho.name}")
    else:
        achados = {d: espelho.local(url) for d, url in alvos if espelho.local(url).exists()}
    return {d: ([(p, p)], _registros_no_arquivo(p)) for d, p in achados.items()}


def _dos_blocos(datas, espelho: Espelho, baixar: bool, log) -> dict[pd.Timestamp, tuple[list, int]]:
    """Dos blocos do logger: {data: ([(bloco, recorte)], registros)}."""
    if baixar:
        blocos = blocos_parsivel2(listar(espelho.base + PASTA_BLOCOS))
    else:
        blocos = blocos_parsivel2([
            Entrada(p.name, espelho.base + PASTA_BLOCOS + p.name,
                    f"{datetime.fromtimestamp(p.stat().st_mtime, timezone.utc):%Y-%m-%d %H:%M}", "")
            for p in sorted((espelho.raiz / PASTA_BLOCOS).glob("*.gz"))])
    saida: dict[pd.Timestamp, tuple[list, int]] = {}
    for b in blocos:
        datas_b = [d for d in datas if b.pode_ter(d)]
        if not datas_b:
            continue
        caminho = espelho.local(b.url)
        if baixar:
            try:
                caminho, novo = espelho.baixar(b.url, b.modificado)
            except OSError as e:
                log(f"[coleta] parsivel2: não deu para baixar {b.nome}: {e}")
                continue
            if novo:
                log(f"[coleta] parsivel2: baixado o bloco {b.nome}")
        for d, (recorte, n) in recortar_bloco(caminho, datas_b, espelho).items():
            pares, total = saida.get(d, ([], 0))
            saida[d] = (pares + [(caminho, recorte)], total + n)
    return saida


# a partir de quantos dias os blocos vêm antes da curadoria: um bloco de quatro meses tem 9 MB, e os
# mesmos dias na curadoria passam de 1 GB
DIAS_PARA_BLOCOS = 45


def brutos_parsivel2(dias, espelho: Espelho, baixar: bool = True, log=print,
                     blocos_antes: bool | None = None) -> dict[pd.Timestamp, Brutos]:
    """Os brutos de cada dia pedido. O dia D precisa também do arquivo de D+1: o registro
    das 00:00 marca o fim do último minuto de D.

    A curadoria vem primeiro, e os blocos completam os dias que ela não tem ou tem pela metade (o
    último dela, 26/08/2026, para às 08:00). Num período longo é o contrário (`blocos_antes`): o
    conteúdo é o mesmo, e os blocos são compactados."""
    dias = list(dias)
    datas = sorted({d for dia in dias for d in (dia, dia + UM_DIA)})
    if blocos_antes is None:
        blocos_antes = len(dias) > DIAS_PARA_BLOCOS
    primeira, segunda = (_dos_blocos, _da_curadoria) if blocos_antes else (_da_curadoria, _dos_blocos)
    fontes = primeira(datas, espelho, baixar, log)
    faltam = [d for d in datas if fontes.get(d, ([], 0))[1] < 1440]
    if faltam:
        for d, (pares, n) in segunda(faltam, espelho, baixar, log).items():
            if n > fontes.get(d, ([], 0))[1]:
                fontes[d] = (pares, n)
    saida = {}
    for dia in dias:
        do_dia = fontes.get(dia, ([], 0))[0]
        pares = do_dia + (fontes.get(dia + UM_DIA, ([], 0))[0] if do_dia else [])
        saida[dia] = Brutos(list(dict.fromkeys(o for o, _ in pares)), [r for _, r in pares])
    return saida


# --------------------------------------------------------------------------
# os aparelhos descritos por fichas: o lugar deles no FTP também é uma ficha
# --------------------------------------------------------------------------

def fonte(aparelho: str) -> dict | None:
    """A seção `ftp` das constantes do aparelho (variables_info.json), se houver:

        {"pasta": "Picarro/%Y/%m/%d/", "nome": "CFGDS2402-(\\d{8}-\\d{6})Z-.*", "formato": "%Y%m%d-%H%M%S",
         "cobre_h": 2, "atraso_h": 40}

    `pasta` pode ter a data; o grupo de `nome` é a data do arquivo, lida com `formato`; `cobre_h` é quantas
    horas ele cobre a partir dela, e "ate_o_proximo" vale para o que vai até o arquivo seguinte. Sem grupo,
    é um arquivo só, com o período todo. Se `nome` começa com uma barra, ele vale para o fim do caminho, e os
    grupos se juntam: no MRR, o ano está na pasta, e o mês e o dia, no nome."""
    from geracao_netcdf.aparelhos import caminho_do_aparelho
    p = caminho_do_aparelho(aparelho) / "variables_info.json"
    return json.loads(p.read_text(encoding="utf-8")).get("ftp") if p.exists() else None


def _escolher(cfg: dict, entradas: list[Entrada], dia: pd.Timestamp) -> list[Entrada]:
    """Os arquivos com algum minuto do dia, pela data do nome."""
    padrao = re.compile(cfg["nome"])
    if cfg["nome"].startswith("/"):
        com = [(m, e) for e in entradas if (m := padrao.search(e.url.replace("\\", "/")))]
    else:
        com = [(m, e) for e in entradas if (m := padrao.fullmatch(e.nome))]
    if not padrao.groups:
        return [e for _, e in com]
    datados = sorted(((pd.to_datetime("".join(m.groups()), format=cfg["formato"]), e) for m, e in com), key=lambda x: (x[0], x[1].nome))
    escolhidos = []
    for i, (inicio, e) in enumerate(datados):
        if cfg.get("cobre_h") == "ate_o_proximo":
            seguinte = next((t for t, _ in datados[i + 1:] if t > inicio), pd.Timestamp.max)
            fim = seguinte + UM_DIA if seguinte < pd.Timestamp.max - UM_DIA else seguinte     # o último dia fica nos dois
        else:
            fim = inicio + pd.Timedelta(float(cfg.get("cobre_h", 24)), unit="h")
        if inicio < dia + UM_DIA and fim > dia:
            escolhidos.append(e)
    return escolhidos


def brutos_da_ficha(aparelho: str, dias, espelho: Espelho, baixar: bool = True, log=print) -> dict[pd.Timestamp, Brutos]:
    """Os brutos de cada dia de um aparelho com a seção `ftp`. Sem `baixar`, só o que já está no espelho."""
    cfg = fonte(aparelho)
    if not cfg:
        raise ValueError(f"não sei onde está o bruto de {aparelho!r} no FTP")
    pastas: dict[str, list[Entrada]] = {}

    def listar_pasta(p: str) -> list[Entrada]:
        if p not in pastas:
            if baixar:
                try:
                    pastas[p] = [e for e in listar(espelho.base + p) if not e.pasta]
                except ArquivoNaoExiste:                       # o dia ainda não tem pasta
                    pastas[p] = []
            else:
                aqui = espelho.raiz / p
                pastas[p] = [Entrada(x.name, str(x), "", "") for x in sorted(aqui.glob("*")) if x.is_file()] if aqui.is_dir() else []
        return pastas[p]
    por_dia = {}
    for d in dias:
        nomes = dict.fromkeys(f"{x:{cfg['pasta']}}" for x in (d - UM_DIA, d, d + UM_DIA))
        por_dia[d] = _escolher(cfg, [e for p in nomes for e in listar_pasta(p)], d)
    if not baixar:
        return {d: Brutos([Path(e.url) for e in x], [Path(e.url) for e in x]) for d, x in por_dia.items()}
    alvos = list(dict.fromkeys((e.url, e.modificado) for x in por_dia.values() for e in x))
    feitos = dict(zip((u for u, _ in alvos), espelho.baixar_varios(alvos)))
    if novos := [c.name for c, novo in feitos.values() if c is not None and novo]:
        log(f"[coleta] {aparelho}: {len(novos)} arquivo(s) novo(s), de {novos[0]} a {novos[-1]}")
    saida = {}
    for d, x in por_dia.items():
        arquivos = [feitos[e.url][0] for e in x if feitos[e.url][0] is not None]
        saida[d] = Brutos(arquivos, arquivos)
    return saida


def coletar(aparelho: str, dias, espelho: Espelho, log=print,
            indice_rd80: list[Entrada] | None = None) -> list[Path]:
    """Baixa (ou reaproveita) os brutos do aparelho para os dias pedidos.
    Arquivo que não existe no servidor é registrado no log e pulado."""
    if aparelho == "parsivel2":
        brutos = brutos_parsivel2(dias, espelho, log=log)
        return list(dict.fromkeys(p for b in brutos.values() for p in b.origem))
    if aparelho == "rd80":
        indice = indice_rd80 if indice_rd80 is not None else listar(f"{espelho.base}JOSS/trf/")
        alvos = urls_rd80(dias, indice)
    elif aparelho == "met_campina":
        alvos = urls_met(dias, listar(f"{espelho.base}EstacaoMet/"))
    else:
        brutos = brutos_da_ficha(aparelho, dias, espelho, log=log)
        return list(dict.fromkeys(p for b in brutos.values() for p in b.origem))
    locais = []
    for (url, _), (caminho, novo) in zip(alvos, espelho.baixar_varios(alvos)):
        if caminho is None:
            log(f"[coleta] {aparelho}: não deu para baixar {url}")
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
