"""Ficha do aparelho: como ler os arquivos brutos, sem código.

Em vez de escrever um plug-in, o agente preenche uma ficha (JSON) que diz como os
arquivos estão gravados. Um leitor genérico, escrito e testado uma vez, aplica a
ficha e devolve a tabela canônica do aparelho; a física (o `calcular` do aparelho)
já existe e foi validada, e o modelo não mexe nela.

Exemplo (o formato `cabecalho_longo` do benchmark do RD-80):

    {
      "aparelho": "rd80",
      "leitura": {
        "codificacao": "utf-8",
        "comentario": "#",
        "separador": ",",
        "decimal": ".",
        "linha_dos_nomes": 0,
        "linhas_depois_dos_nomes": 1,
        "tempo": {"colunas": ["data", "hora"], "formato": "%d/%m/%Y %H:%M",
                  "fuso": "UTC", "marca": "inicio"},
        "colunas": {"Interval": "intervalo", "Status": "status", "contagens": "n1..n20",
                    "RI": "RI", "RA": "RA", "RAT": "RAT"}
      }
    }

- `comentario`: linhas que começam com esse texto são ignoradas (null: nenhuma).
- `separador`: "\\t", ";", ",", "|", " " (um espaço) ou "espacos" (um ou mais espaços).
- `linha_dos_nomes`: posição (0 = primeira), entre as linhas que sobram depois de tirar
  os comentários, da linha com os nomes das colunas; null se o arquivo não tem nomes
  (aí `nomes` lista os nomes, na ordem). Se o tamanho do cabeçalho muda de um arquivo para o outro, o
  texto com que essa linha começa, como "# Reading Number #".
- `linhas_depois_dos_nomes`: linhas a pular depois dos nomes (ex.: 1 para uma linha de unidades).
- `tempo.colunas`: uma coluna (data e hora juntas), duas (data e hora) ou uma por parte (ano, mês,
  dia, hora, minuto...), juntadas com um espaço.
- `tempo.formato`: formato do `strftime` (ex.: "%Y-%m-%d %H:%M:%S", "%Y %j %H%M"), "ISO8601", "unix"
  (segundos desde 1970-01-01 UTC), "unix_ms", "unix_us", "unix_ns", "excel" (número de série de planilha) ou "matlab"
  (datenum).
- `tempo.faixa` (opcional): true se a coluna traz o início e o fim do intervalo ("00:00-02:00");
  a duração sai daí.
- `tempo.base` (opcional): onde está a parte da data que a linha não tem. {"de": "nome"} (do arquivo)
  ou {"de": "cabecalho"}, com "padrao" (expressão regular com um grupo) e "formato" (ver `tempo`).
- `tempo.fuso`: "UTC" ou um fuso da IANA (ex.: "America/Manaus"); o leitor converte para UTC.
- `tempo.marca`: "inicio" ou "fim" do intervalo; no fim, o leitor volta o horário em `Interval`.
- `colunas`: para cada coluna canônica do aparelho, o nome dela no arquivo. As contagens
  aceitam uma lista ou um intervalo como "n01..n20".
- `ausentes` (opcional): os códigos com que o logger marca a falta de medição, como
  ["-9999", "NAN"]; viram ausentes no NetCDF. O que não é número já vira ausente sozinho.
- `integracao_s` (opcional): a duração do intervalo, quando não é a das constantes do aparelho.
- `limpar` (opcional): consertos feitos em cada linha antes de dividir em colunas, pelo nome:
  "prefixo_entre_colchetes" (o horário do computador que gravou, como em "[2026-10-08 17:08:03] ...";
  a diferença para o relógio do aparelho sai nos avisos), "menos_colado" (o valor negativo grudado no
  anterior, "0.00-0.90"), "campos_a_mais_na_frente" (linhas com um contador antes: valem os últimos campos),
  "unidade_na_celula" (o número vem com a unidade, "23.4 °C": fica só o número) e
  "virgula_decimal_2" (a vírgula separa as colunas e também as casas decimais, sem aspas: os 2 últimos números de
  cada linha estão partidos em dois campos, como 28,677).
- `serie` (opcional): "toa5" se o arquivo é da Campbell. A 1ª linha dele traz o modelo e o número de série do
  logger, que vão para o NetCDF do dia: o aparelho pode ser trocado, e o arquivo diz quando.
- `formato` (opcional): "gotas" para o dado cru do RD-80, um código por gota (ver
  `aparelhos/rd80/gotas.py`); aí só valem `codificacao`, `tempo.fuso` e `tempo.marca`.

Arquivo compactado (.gz) é lido direto.
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import re
import zlib
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pandas as pd

from geracao_netcdf import tempo as T

SEPARADORES = {"\t": "\t", "tab": "\t", "\\t": "\t", ";": ";", ",": ",", "|": "|", " ": " ",
               "espacos": r"\s+", "espaços": r"\s+"}
MARCAS = ("inicio", "fim")
LIMPEZAS = ("prefixo_entre_colchetes", "menos_colado", "campos_a_mais_na_frente", "unidade_na_celula")
_VIRGULA_DECIMAL = re.compile(r"virgula_decimal_([1-9]\d?)")
# a unidade dentro da célula, com um espaço ou nenhum antes dela; a tabulação separa colunas, e não o número da unidade
UNIDADE_NA_CELULA = re.compile(r"(?<![^\t;,|\"])( *[-+]?\d+(?:[.,]\d+)?)[ \u00a0]?(° ?[CF]|º[CF]|[CF]|° ?%|°|º|%(?: ?RH)?|hPa|mbar|mb|kPa|inHg|in|mm/hr?|mm|m/s|km/h|kph|mph|kts?|[Ww]/m²|[Ww]/m2|ppm|ppb|[µμu]g/m³|[µμu]g/m3|mV|V|mA|A|"
                               r"lux|lx|dB|cm|m) *(?=[\t;,|\"]|$)")
SERIES = ("toa5",)
_PREFIXO = re.compile(r"^\s*\[([^\]]*)\]\s*")
_MENOS_COLADO = re.compile(r"(\d\.\d+)-(?=\d)")          # só depois de casa decimal: não parte data nem expoente


class FichaInvalida(ValueError):
    """Erro na ficha ou na leitura com ela. `problemas` traz uma frase por problema, para
    devolver ao modelo (ou à pessoa) exatamente o que corrigir."""

    def __init__(self, problemas: list[str]):
        self.problemas = problemas
        super().__init__("; ".join(problemas))


@dataclass
class Receita:
    """O que o aparelho precisa da leitura e a física validada que ele usa."""
    nome: str
    contagens: list[str]                      # colunas canônicas das contagens por classe
    obrigatorias: list[str] = field(default_factory=list)
    opcionais: list[str] = field(default_factory=list)
    numericas: list[str] = field(default_factory=list)
    texto: list[str] = field(default_factory=list)
    dimensoes: Any = None
    calcular: Any = None
    descricao: str = ""

    @property
    def canonicas(self) -> list[str]:
        return [*self.obrigatorias, *self.opcionais]


def receita(nome: str, const: dict | None = None) -> Receita:
    """Receitas com física validada. Só o RD-80 por enquanto; o Parsivel² entra quando
    houver arquivos brutos do logger do ATTO."""
    if nome == "rd80":
        from geracao_netcdf.aparelhos import rd80
        contagens = list((const or {}).get("drop_col") or [f"n{i}" for i in range(1, 21)])
        return Receita(
            nome="rd80", contagens=contagens,
            obrigatorias=[], opcionais=["Interval", "Status", "RI", "RA", "RAT"],
            numericas=["Interval", "RI", "RA", "RAT", *contagens], texto=["Status"],
            dimensoes=rd80.dimensoes, calcular=rd80.calcular,
            descricao=("Disdrômetro Joss-Waldvogel RD-80 (20 classes de diâmetro). Colunas "
                       "canônicas: contagens n1..n20 (gotas por classe no intervalo), Interval "
                       "(duração do intervalo, s), Status (texto), RI (intensidade de chuva "
                       "que o aparelho calcula, mm/h), RA (chuva no intervalo, mm) e RAT "
                       "(chuva acumulada, mm). A física usa as contagens e o Interval."))
    if nome == "parsivel2":
        raise FichaInvalida(["o Parsivel² grava um telegrama (um campo por linha), não uma tabela: "
                             "ele tem leitor próprio, já com a física validada. Use "
                             "python -m geracao_netcdf.atto (ou geracao_netcdf.gerar --aparelho parsivel2)"])
    raise FichaInvalida([f"não há física validada para o aparelho {nome!r} "
                         "(conhecidos: rd80 e parsivel2); um aparelho novo precisa da física aprovada antes"])


# --------------------------------------------------------------------------
# validação da ficha
# --------------------------------------------------------------------------

def expandir_intervalo(texto: str) -> list[str] | None:
    """'n01..n20' -> ['n01', ..., 'n20'] (mantém os zeros à esquerda); None se não for intervalo."""
    m = re.fullmatch(r"\s*(.*?)(\d+)\s*\.\.\s*(.*?)(\d+)\s*", texto)
    if not m or m.group(1) != m.group(3):
        return None
    prefixo, a, b = m.group(1), m.group(2), m.group(4)
    i, j = int(a), int(b)
    if j < i:
        return None
    largura = len(a) if a.startswith("0") and len(a) > 1 else 0
    return [f"{prefixo}{k:0{largura}d}" if largura else f"{prefixo}{k}" for k in range(i, j + 1)]


def normalizar(ficha: dict) -> dict:
    """Confere a ficha e devolve uma cópia com os padrões preenchidos. Levanta
    FichaInvalida com todos os problemas de uma vez."""
    if not isinstance(ficha, dict) or not isinstance(ficha.get("leitura"), dict):
        raise FichaInvalida(["a ficha precisa de um objeto 'leitura'"])
    f = deepcopy(ficha)
    L = f["leitura"]
    p: list[str] = []
    if L.get("formato") == "gotas":                    # não é uma tabela: só o relógio fica em aberto
        L["tempo"] = {"fuso": "UTC", "marca": "inicio", **(L["tempo"] if isinstance(L.get("tempo"), dict) else {})}
        L.setdefault("codificacao", "utf-8")
        L["colunas"] = {}
        p = _problemas_do_fuso(L["tempo"])
        if p:
            raise FichaInvalida(p)
        return f
    L.setdefault("codificacao", "utf-8")
    L.setdefault("comentario", None)
    L.setdefault("linha_dos_nomes", 0)
    L.setdefault("linhas_depois_dos_nomes", 0)
    L.setdefault("nomes", None)
    sep = L.get("separador")
    if sep not in SEPARADORES:
        p.append(f"separador {sep!r} não reconhecido; use um de: \"\\t\", \";\", \",\", \"|\", "
                 "\" \" ou \"espacos\"")
    if L.get("decimal") not in (".", ","):
        p.append(f"decimal {L.get('decimal')!r} inválido; use \".\" ou \",\"")
    ln = L.get("linha_dos_nomes")
    if ln is None and not L.get("nomes"):
        p.append("sem linha_dos_nomes, a ficha precisa da lista 'nomes' das colunas")
    if ln is not None and not (isinstance(ln, int) and ln >= 0 or isinstance(ln, str) and ln.strip()):
        p.append("linha_dos_nomes deve ser um inteiro >= 0, o texto com que a linha começa ou null")
    if not isinstance(L.get("linhas_depois_dos_nomes"), int) or L["linhas_depois_dos_nomes"] < 0:
        p.append("linhas_depois_dos_nomes deve ser um inteiro >= 0")
    t = L.get("tempo")
    if not isinstance(t, dict):
        p.append("a leitura precisa de 'tempo' (colunas, formato, fuso, marca)")
    else:
        cols = t.get("colunas")
        if isinstance(cols, str):
            t["colunas"] = cols = [cols]
        if not cols or not isinstance(cols, list) or not all(isinstance(c, str) for c in cols) or len(cols) > 7:
            p.append("tempo.colunas deve listar 1 ou 2 colunas (data e hora), ou uma por parte (ano, mês, dia, "
                     "hora, minuto)")
        if not isinstance(t.get("formato"), str) or not t["formato"].strip():
            p.append("tempo.formato deve ser um formato do strftime (ex.: \"%Y-%m-%d %H:%M:%S\"), "
                     "\"ISO8601\" ou \"unix\"")
        t.setdefault("fuso", "UTC")
        t.setdefault("marca", "inicio")
        p += _problemas_do_fuso(t)
        if t.get("base") is not None:
            p += _problemas_da_base(t["base"])
        if t.get("faixa") and isinstance(cols, list) and len(cols) != 1:
            p.append("com tempo.faixa, tempo.colunas deve ter uma coluna só (a do início e fim)")
    cols = L.get("colunas")
    if not isinstance(cols, dict):
        p.append("a leitura precisa de 'colunas' (coluna canônica -> nome no arquivo)")
    if L.get("ausentes") is not None:
        aus = L["ausentes"] if isinstance(L["ausentes"], list) else [L["ausentes"]]
        if not all(isinstance(a, (str, int, float)) for a in aus):
            p.append("ausentes deve ser uma lista de códigos, como [\"-9999\", \"NAN\"]")
        L["ausentes"] = [str(a) for a in aus]
    if L.get("integracao_s") is not None:
        s = L["integracao_s"]
        if not isinstance(s, (int, float)) or isinstance(s, bool) or s < 1 or s != int(s) or 86400 % int(s):
            p.append(f"integracao_s {s!r} inválida; use os segundos do intervalo (ex.: 120)")
    limpar = L.setdefault("limpar", [])
    if not isinstance(limpar, list) or any(x not in LIMPEZAS and not _VIRGULA_DECIMAL.fullmatch(str(x)) for x in limpar):
        p.append(f"limpar {limpar!r} inválido; use uma lista com {[*LIMPEZAS, 'virgula_decimal_1']}")
    if L.get("serie") is not None and L["serie"] not in SERIES:
        p.append(f"serie {L['serie']!r} inválida; use {list(SERIES)} ou null")
    # as contagens só são obrigatórias para aparelho que conta gotas (confere o `ler`)
    if p:
        raise FichaInvalida(p)
    return f


def _problemas_do_fuso(t: dict) -> list[str]:
    p = []
    try:
        if str(t["fuso"]).upper() != "UTC":
            pd.Timestamp("2024-01-01").tz_localize(t["fuso"])
    except Exception:                                 # noqa: BLE001 - nome que não é da IANA
        p.append(f"fuso {t['fuso']!r} desconhecido; use \"UTC\" ou um nome da IANA, "
                 "como \"America/Manaus\"")
    if t.get("marca") not in MARCAS:
        p.append(f"tempo.marca {t.get('marca')!r} inválida; use \"inicio\" ou \"fim\"")
    return p


def _problemas_da_base(base) -> list[str]:
    if not isinstance(base, dict) or base.get("de") not in ("nome", "cabecalho") \
            or not all(isinstance(base.get(k), str) and base[k] for k in ("padrao", "formato")):
        return ["tempo.base precisa de \"de\" (\"nome\" ou \"cabecalho\"), \"padrao\" e \"formato\""]
    try:
        grupos = re.compile(base["padrao"]).groups
    except re.error as e:
        return [f"tempo.base.padrao não é uma expressão regular válida: {e}"]
    return [] if grupos == 1 else [f"tempo.base.padrao precisa de um grupo entre parênteses, e tem {grupos}"]


def constantes(ficha: dict, const: dict | None) -> dict:
    """As constantes do aparelho com a integração que a ficha diz, se ela diz."""
    L = ficha.get("leitura") if isinstance(ficha, dict) and isinstance(ficha.get("leitura"), dict) else {}
    s = L.get("integracao_s")
    return {**(const or {}), "integration_time": int(s)} if s else dict(const or {})


# --------------------------------------------------------------------------
# leitura
# --------------------------------------------------------------------------

def conteudo(arquivo: str | Path) -> bytes:
    """Os bytes do arquivo, descompactados se for um .gz (pelo conteúdo, não pelo nome)."""
    dados = Path(arquivo).read_bytes()
    if dados[:2] != b"\x1f\x8b":
        return dados
    try:
        return gzip.decompress(dados)
    except (EOFError, OSError, zlib.error):           # cópia interrompida: o que deu para ler
        try:
            return zlib.decompressobj(31).decompress(dados)
        except zlib.error:
            return b""


def _texto(arquivo: Path, codificacao: str) -> str:
    """O texto do arquivo, sem a marca de codificação do Windows (BOM) e sem os bytes nulos
    que a queda de energia deixa no fim dos arquivos."""
    dados = conteudo(arquivo)
    if dados[:2] in (b"\xff\xfe", b"\xfe\xff"):          # "Texto Unicode" do Windows
        codificacao = "utf-16"
    try:
        texto = dados.decode(codificacao)
    except UnicodeDecodeError:
        texto = dados.decode("latin-1")
    return texto.lstrip("\ufeff").replace("\x00", "")


_VAZIA = re.compile(r'[\s;,|"]*')                       # ";;;;;;", o resto de uma planilha, é uma linha vazia


def _linhas_uteis(texto: str, comentario: str | None) -> list[str]:
    linhas = []
    for l in texto.splitlines():
        if _VAZIA.fullmatch(l):
            continue
        if comentario and l.lstrip().startswith(comentario):
            continue
        linhas.append(l)
    return linhas


def _limpar(linhas: list[str], L: dict) -> tuple[list[str], list[str]]:
    """(linhas consertadas, prefixos): os consertos que a ficha pede, e o que estava entre colchetes."""
    prefixos = []
    if "prefixo_entre_colchetes" in (L.get("limpar") or []):
        achados = [_PREFIXO.match(x) for x in linhas]
        prefixos = [m.group(1) if m else "" for m in achados]
        linhas = [x[m.end():] if m else x for x, m in zip(linhas, achados)]
    if "menos_colado" in (L.get("limpar") or []):
        linhas = [_MENOS_COLADO.sub(r"\1 -", x) for x in linhas]
    if "campos_a_mais_na_frente" in (L.get("limpar") or []) and L.get("nomes"):
        n, sep = len(L["nomes"]), SEPARADORES[L["separador"]]
        cola = " " if sep == r"\s+" else sep
        linhas = [cola.join(c[-n:]) if n < len(c := nomes_da_linha(x, sep)) <= n + 2 else x for x in linhas]
    if "unidade_na_celula" in (L.get("limpar") or []):
        linhas = [UNIDADE_NA_CELULA.sub(r"\1", x) for x in linhas]
    for k in (int(m[1]) for x in L.get("limpar") or [] if (m := _VIRGULA_DECIMAL.fullmatch(x))):
        partidos = re.compile(r"((?:,\s*-?\d+,\d+){%d})(,*\s*)$" % k)
        linhas = [x[:m.start()] + re.sub(r"(,\s*-?\d+),(\d+)", r"\1.\2", m[1]) + m[2] if (m := partidos.search(x)) else x for x in linhas]
    return linhas, prefixos


# colunas a mais, linha a linha, para os atributos do dia: a diferença entre os relógios, e o logger que gravou
RELOGIO, SERIE = "__relogio_min", "__serie"


def _serie_do_toa5(texto: str) -> str | None:
    """"TOA5","EFM_ATTO","CR1000","75467",... -> '75467 (Campbell CR1000 logger)'."""
    c = nomes_da_linha(texto.split("\n", 1)[0].strip(), ",")
    return f"{c[3]} (Campbell {c[2]} logger)" if len(c) > 3 and c[0] == "TOA5" and c[2] and c[3] else None


def _atraso_do_computador(prefixos: list[str], horas: pd.DatetimeIndex) -> pd.Series:
    """De cada linha, quanto o relógio do aparelho está adiantado (min) em relação ao do computador que a gravou. O índice
    é a hora do computador."""
    pc = pd.to_datetime(pd.Series(prefixos, dtype=str).replace("", None), errors="coerce", format="ISO8601")
    if len(pc) != len(horas):
        return pd.Series(dtype=float)
    return pd.Series((pd.DatetimeIndex(horas) - pd.DatetimeIndex(pc)).total_seconds() / 60, index=pd.DatetimeIndex(pc))


def _relogio_do_computador(dif: pd.Series) -> dict | None:
    """No arquivo inteiro: a diferença no começo e no fim dele."""
    dif = dif.dropna()
    if len(dif) < 5:
        return None
    ponta = max(20, len(dif) // 10)
    return {"de": dif.index.min(), "ate": dif.index.max(), "comeco": float(dif.iloc[:ponta].median()),
            "fim": float(dif.iloc[-ponta:].median()), "linhas": int(len(dif))}


def nomes_da_linha(linha: str, sep: str) -> list[str]:
    """Campos de uma linha, sem as aspas do CSV (o separador dentro das aspas não divide)."""
    if sep == r"\s+":
        partes = linha.split()
    elif '"' in linha:
        partes = next(csv.reader([linha], delimiter=sep))
    else:
        partes = linha.split(sep)
    return [p.strip().strip('"').strip("'").strip() for p in partes]


def nomear(nomes: list[str]) -> list[str]:
    """Um nome para cada coluna: a sem nome (o índice do pandas, o separador que sobra no fim da
    linha) vira c0, c1...; a repetida ganha um número."""
    saida: list[str] = []
    for j, n in enumerate(nomes):
        n = n or f"c{j}"
        k, novo = 2, n
        while novo in saida:
            novo, k = f"{n} ({k})", k + 1
        saida.append(novo)
    return saida


def parece_dado(campos: list[str]) -> bool:
    """Linha de dados: quase todo campo é número, data ou hora."""
    cheios = [c for c in campos if c and c.upper() not in ("NAN", "NA", "INF", "-INF", "NULL")]
    bons = sum(bool(re.fullmatch(r"[-+]?[\d.,:/\-TZ+ ]*\d[\d.,:/\-TZ+ ]*([eE][-+]?\d+)?( ?[AaPp][Mm])?", c)
                    or re.search(r"\d", c) and T.UM_MES.search(c))          # 29 Jul 2022 05:08
               for c in cheios)
    return len(cheios) > 0 and bons >= 0.7 * len(cheios)


def poucas(fora: int, total: int) -> bool:
    """Linhas estranhas que se pode deixar de fora: o logger que perde a energia corta a
    linha, e o que reinicia escreve o cabeçalho de novo. Mais que isso é a ficha errada."""
    return fora <= max(5, total // 100) and fora < 0.2 * total


def _so_lixo(linhas: list[str], L: dict) -> bool:
    """O computador que liga no meio da transmissão às vezes grava um arquivo de uma linha estragada e recomeça
    noutro: em 01/12/2026, no MAAP, ele levava junto as 21 h boas dos arquivos vizinhos."""
    return len(linhas) <= 5 and not any(parece_dado(nomes_da_linha(x, SEPARADORES[L["separador"]])) for x in linhas)


def _resumo(nomes: list[str], n: int = 4) -> str:
    """['n1', ..., 'n20'] -> "'n1', 'n2', 'n3', 'n4' ... 'n20' (20)"."""
    if len(nomes) <= n + 1:
        return ", ".join(repr(x) for x in nomes)
    return ", ".join(repr(x) for x in nomes[:n]) + f" ... {nomes[-1]!r} ({len(nomes)})"


def _linhas_numeradas(linhas: list[str], sep: str, i_nomes: int | None, inicio: int,
                      n: int = 6) -> str:
    """As primeiras linhas fora os comentários, numeradas como na linha_dos_nomes, com
    quantos campos cada uma tem com o separador da ficha."""
    fim = min(len(linhas), max(n, inicio + 1))
    mostrar = list(range(min(fim, n))) + ([inicio] if inicio >= n and inicio < len(linhas) else [])
    partes = []
    for k in mostrar:
        papel = ("nomes, pela ficha" if k == i_nomes else
                 "1ª de dados, pela ficha" if k == inicio else "")
        partes.append(f"linha {k}{f' ({papel})' if papel else ''}: "
                      f"{len(nomes_da_linha(linhas[k], sep))} campo(s): {linhas[k][:90]!r}")
    return "; ".join(partes)


def _campos_numerados(linha: str, sep: str, nomes: list[str] | None = None, n: int = 40) -> str:
    """Os campos de uma linha, cada um com a posição (ou o nome que a ficha dá a ela)."""
    campos = nomes_da_linha(linha, sep)
    if nomes and len(nomes) == len(campos):
        partes = [f"{nome}={c!r}" for nome, c in zip(nomes, campos)]
    else:
        partes = [f"[{j}] {c!r}" for j, c in enumerate(campos)]
    resto = f" ... ({len(campos)} campos)" if len(partes) > n else ""
    return " ".join(partes[:n]) + resto


def _achar(nome: str, nomes: list[str]) -> str | None:
    """Coluna do arquivo pelo nome: exato, depois sem diferença de caixa e espaços."""
    if nome in nomes:
        return nome
    chave = re.sub(r"\s+", "", nome).lower()
    achados = [n for n in nomes if re.sub(r"\s+", "", n).lower() == chave]
    return achados[0] if len(achados) == 1 else None


def com_a_linha(L: dict, linhas: list[str], arquivo: Path) -> dict:
    """A mesma ficha, com a linha dos nomes em número: onde está, neste arquivo, a que começa com o texto da ficha."""
    texto = L.get("linha_dos_nomes")
    if not isinstance(texto, str):
        return L
    quer = " ".join(texto.split())
    for i, x in enumerate(linhas):
        if " ".join(x.split()).startswith(quer):
            return {**L, "linha_dos_nomes": i}
    if not linhas:
        return {**L, "linha_dos_nomes": 0}
    raise FichaInvalida([f"{arquivo.name}: nenhuma linha começa com {texto[:60]!r}, o começo da linha dos nomes. Linhas fora os comentários, a partir da 0: "
                         f"{_linhas_numeradas(linhas, SEPARADORES[L['separador']], None, 0)}"])


def _primeira_de_dados(L: dict) -> int:
    i = L.get("linha_dos_nomes")
    return (i + 1 if i is not None else 0) + int(L.get("linhas_depois_dos_nomes") or 0)


def tabela_bruta(L: dict, arquivo: Path, linhas: list[str] | None = None) -> tuple[pd.DataFrame, list[str]]:
    """Lê um arquivo como texto, com os nomes das colunas da ficha. Devolve a tabela
    (tudo texto) e os nomes encontrados. As poucas linhas com outro número de campos, depois
    da primeira de dados, ficam de fora (`attrs["fora"]` diz quantas)."""
    if linhas is None:
        linhas, _ = _limpar(_linhas_uteis(_texto(arquivo, L["codificacao"]), L.get("comentario")), L)
    L = com_a_linha(L, linhas, arquivo)
    sep = SEPARADORES[L["separador"]]
    if L.get("linha_dos_nomes") is not None:
        i = L["linha_dos_nomes"]
        if i >= len(linhas):
            raise FichaInvalida([f"{arquivo.name}: linha_dos_nomes={i}, mas o arquivo só tem "
                                 f"{len(linhas)} linha(s) fora os comentários: "
                                 f"{_linhas_numeradas(linhas, sep, None, len(linhas))}"])
        nomes = nomear(nomes_da_linha(linhas[i], sep))
        if len(nomes) == 1:
            vistos = [nome for nome, s in (("\\t", "\t"), (";", ";"), (",", ","), ("|", "|"))
                      if s in linhas[i]]
            raise FichaInvalida([
                f"{arquivo.name}: com o separador {L['separador']!r}, a linha dos nomes vira uma "
                f"coluna só ({linhas[i][:80]!r})"
                + (f"; a linha tem {', '.join(vistos)}: o separador deve ser um desses"
                   if vistos else "; confira o separador e a linha_dos_nomes")
                + f". Linhas fora os comentários, a partir da 0: "
                f"{_linhas_numeradas(linhas, sep, i, i + 1 + int(L.get('linhas_depois_dos_nomes') or 0))}"])
        inicio = i + 1 + int(L.get("linhas_depois_dos_nomes") or 0)
    else:
        nomes = [str(n) for n in L["nomes"]]
        inicio = int(L.get("linhas_depois_dos_nomes") or 0)
    linhas_dados = linhas[inicio:]
    if not linhas_dados:
        return pd.DataFrame(columns=nomes, dtype=str), nomes
    campos = [len(nomes_da_linha(x, sep)) if '"' in x or sep == r"\s+" else x.count(sep) + 1 for x in linhas_dados]
    # o número certo é o dos nomes; a primeira linha pode ser justamente a estragada
    certo = len(nomes) if len(nomes) in campos else campos[0]
    if sep != r"\s+" and certo + 1 in campos:          # o separador que sobra no fim de umas linhas não faz delas outra coisa
        sobra = [k == certo + 1 and x.rstrip(" ").endswith(sep) for x, k in zip(linhas_dados, campos)]
        linhas_dados = [x.rstrip(" ")[:-1] if s else x for x, s in zip(linhas_dados, sobra)]
        campos = [certo if s else k for k, s in zip(campos, sobra)]
    fim = len(campos)                                 # o texto depois da tabela (a legenda, a licença) não é dado, por mais curta que ela seja
    while fim > 1 and campos[fim - 1] != certo and re.search(r"[^\W\d_]{3}", linhas_dados[fim - 1]):
        fim -= 1
    linhas_dados, campos = linhas_dados[:fim], campos[:fim]
    fora = [j for j, k in enumerate(campos) if k != certo]
    if fora and poucas(len(fora), len(campos)):
        linhas_dados = [x for x, k in zip(linhas_dados, campos) if k == certo]
    else:
        fora = []
    dados = "\n".join(linhas_dados)
    kw = dict(sep=sep, header=None, dtype=str, keep_default_na=False, quotechar='"')
    try:
        df = pd.read_csv(io.StringIO(dados), **kw)
    except pd.errors.ParserError as e:
        raise FichaInvalida([f"{arquivo.name}: com separador {L['separador']!r}, as linhas de "
                             f"dados não têm o mesmo número de campos ({e}). Linhas fora os "
                             f"comentários, a partir da 0: "
                             f"{_linhas_numeradas(linhas, sep, L.get('linha_dos_nomes'), inicio)}"]
                            ) from e
    if df.shape[1] != len(nomes):
        i_nomes = L.get("linha_dos_nomes")
        quem = (f"o cabeçalho (linha_dos_nomes={i_nomes}) tem {len(nomes)} coluna(s)"
                if i_nomes is not None else f"a lista 'nomes' tem {len(nomes)} nome(s)")
        raise FichaInvalida([
            f"{arquivo.name}: {quem} e os dados têm {df.shape[1]} com separador "
            f"{L['separador']!r}; confira separador, linha_dos_nomes e linhas_depois_dos_nomes. "
            f"Linhas fora os comentários, a partir da 0: "
            f"{_linhas_numeradas(linhas, sep, i_nomes, inicio)}. "
            f"A 1ª linha de dados, campo a campo: {_campos_numerados(linhas[inicio], sep)}"])
    df.columns = nomes
    df.attrs["fora"] = len(fora)
    ruins = set(fora)
    df.attrs["linhas"] = [inicio + j for j in range(len(campos)) if j not in ruins] if ruins else None
    return df, nomes


def _numero(serie: pd.Series, decimal: str, ausentes: list[str] | None = None) -> pd.Series:
    s = serie.astype(str).str.strip()
    if decimal == ",":
        s = s.str.replace(".", "", regex=False).str.replace(",", ".", regex=False) \
            if s.str.contains(r"\d\.\d{3},", regex=True).any() else s.str.replace(",", ".", regex=False)
    elif s.str.contains(",", regex=False).any():       # com ponto decimal, a vírgula é a do milhar: 1,035.5
        s = s.str.replace(r"^[-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?$", lambda m: m[0].replace(",", ""), regex=True)
    x = pd.to_numeric(s.where(s != ""), errors="coerce")
    x = x.where(np.isfinite(x))                        # -Inf (o dBZ sem chuva, por exemplo) não é medida
    if ausentes:                                       # -9999, -9999.0 e -9999,00 são o mesmo código
        codigos = pd.to_numeric(pd.Series(ausentes).str.replace(",", ".", regex=False), errors="coerce").dropna()
        x = x.where(~x.isin(codigos))
    return x


def cabecalho_de(texto: str, linhas: list[str], inicio: int) -> list[str]:
    """Tudo o que vem antes da 1ª linha de dados, comentários inclusive."""
    todas = texto.splitlines()
    if inicio >= len(linhas):
        return todas
    return todas[:todas.index(linhas[inicio])] if linhas[inicio] in todas else []


def _tempos(df: pd.DataFrame, nomes: list[str], t: dict, arquivo: Path, cabecalho: list[str]
            ) -> tuple[T.Horarios, np.ndarray]:
    """(horários, linhas que ficam). Linha sem horário só fica de fora se não é dado (cabeçalho
    repetido no meio do arquivo); dado que o formato não lê é erro."""
    reais = []
    for c in t["colunas"]:
        achado = _achar(c, nomes)
        if achado is None:
            raise FichaInvalida([f"{arquivo.name}: a coluna de tempo {c!r} não existe; "
                                 f"as colunas do arquivo são {nomes}"])
        reais.append(achado)
    fica = np.ones(len(df), dtype=bool)

    def ler_linhas() -> T.Horarios:
        return T.horarios([df[c][fica].reset_index(drop=True) for c in reais], t, arquivo.name, cabecalho)

    try:
        try:
            h = ler_linhas()
        except (ValueError, TypeError, OverflowError):
            # "Average,24.1,80" no fim da tabela: sem nenhum algarismo no horário, a linha não é uma medida
            sem_hora = ~df[reais[0]].astype(str).str.contains(r"\d").to_numpy()
            ruins = [k for k in range(1, len(df)) if sem_hora[k] or not parece_dado([str(c).strip() for c in df.iloc[k]])] \
                if len(df) <= 200000 else []
            if not ruins or not poucas(len(ruins), len(df)):
                raise
            fica[ruins] = False
            h = ler_linhas()
        sem = np.asarray(h.inicio.isna())             # o horário em branco: o cabeçalho repetido de quem não dá nome à coluna da data
        if sem.any():
            if not poucas(int(sem.sum()), len(df)):
                raise ValueError(f"{int(sem.sum())} de {len(sem)} linhas estão sem horário")
            fica[np.flatnonzero(fica)[sem]] = False
            h = ler_linhas()
    except (ValueError, TypeError, OverflowError) as e:
        junto = " ".join(str(df[c].iloc[0]).strip() for c in reais)
        porque = str(e).split("\n")[0]
        if m := re.match(r'time data "(.*)" doesn\'t match format|unconverted data remains', porque):       # a mensagem do pandas, em inglês e com conselhos de programador
            junto, porque = m[1] or junto, "está na coluna do horário, e não é um"
        raise FichaInvalida([f"{arquivo.name}: o formato de tempo {t['formato']!r} não lê "
                             f"{junto[:60]!r} (colunas {reais}): {porque}"]) from e
    return h, fica


def ler(ficha: dict, arquivos: list[Path], rec: Receita, const: dict | None = None) -> pd.DataFrame:
    """Aplica a ficha aos arquivos e devolve a tabela canônica: índice com o INÍCIO de
    cada intervalo em UTC (sem fuso) e as colunas canônicas da receita."""
    f = normalizar(ficha)
    L, t, cols = f["leitura"], f["leitura"]["tempo"], f["leitura"]["colunas"]
    passo = float(constantes(f, const).get("integration_time", 60))
    if L.get("formato") == "gotas":
        return _ler_gotas(L, t, list(map(Path, arquivos)), int(passo))
    partes, vazios, sem_hora, fora, relogios = [], [], 0, {}, {}
    for arquivo in map(Path, arquivos):
        # o logger reiniciado deixa arquivo vazio ou só com o cabeçalho: um deles não pode
        # reprovar os outros
        texto = _texto(arquivo, L["codificacao"])
        linhas, prefixos = _limpar(_linhas_uteis(texto, L.get("comentario")), L)
        L = com_a_linha({**L, "linha_dos_nomes": f["leitura"]["linha_dos_nomes"]}, linhas, arquivo)
        if len(linhas) <= _primeira_de_dados(L) or (len(arquivos) > 1 and _so_lixo(linhas[_primeira_de_dados(L):], L)):
            vazios.append(arquivo)
            continue
        df, nomes = tabela_bruta(L, arquivo, linhas)
        quais = df.attrs.get("linhas") or range(_primeira_de_dados(L), len(linhas))
        problemas = []
        # contagens (só para aparelho que conta gotas por classe)
        cont = cols.get("contagens")
        if not rec.contagens:
            lista = []
        elif cont in (None, ""):
            problemas.append("faltam as 'contagens' em colunas (ex.: \"n1..n20\" ou a lista de nomes)")
            lista = []
        else:
            lista = expandir_intervalo(cont) if isinstance(cont, str) else list(cont)
        if lista is None:
            problemas.append(f"contagens {cont!r}: use uma lista de nomes ou um intervalo "
                             "como \"n01..n20\"")
            lista = []
        elif rec.contagens and cont not in (None, "") and len(lista) != len(rec.contagens):
            problemas.append(f"contagens: {len(lista)} coluna(s), mas o aparelho tem "
                             f"{len(rec.contagens)} classes")
        mapa: dict[str, str] = {}
        faltam = []
        for canon, nome in zip(rec.contagens, lista):
            achado = _achar(str(nome), nomes)
            if achado is None:
                faltam.append(str(nome))
            else:
                mapa[canon] = achado
        if faltam:
            problemas.append(f"as colunas de contagem {_resumo(faltam)} não existem")
        for canon in rec.canonicas:
            nome = cols.get(canon)
            if nome in (None, ""):
                if canon in rec.obrigatorias:
                    problemas.append(f"falta a coluna obrigatória {canon!r}")
                continue
            achado = _achar(str(nome), nomes)
            if achado is None:
                problemas.append(f"a coluna {nome!r} (para {canon}) não existe")
            else:
                mapa[canon] = achado
        desconhecidas = sorted(set(cols) - {"contagens", *rec.canonicas})
        if desconhecidas:
            problemas.append(f"colunas canônicas desconhecidas {desconhecidas}; as do aparelho "
                             f"são contagens e {rec.canonicas}")
        if problemas:
            if len(df):
                valores = ", ".join(f"{n!r}={str(df.iloc[0, j]).strip()!r}"
                                    for j, n in enumerate(nomes))
                final = f"as colunas do arquivo e o valor de cada uma na 1ª linha de dados: {valores}"
            else:
                final = f"as colunas do arquivo são {nomes}"
            raise FichaInvalida([f"{arquivo.name}: {x}" for x in problemas]
                                + [f"{arquivo.name}: {final}"])
        h, fica = _tempos(df, nomes, t, arquivo, cabecalho_de(texto, linhas, _primeira_de_dados(L))
                          if t.get("base") else [])
        if n_fora := df.attrs.get("fora", 0) + int((~fica).sum()):
            fora[arquivo.name] = n_fora
        df = df[fica]
        saida = pd.DataFrame(index=h.inicio.rename("time"))
        if L.get("serie") == "toa5":
            saida[SERIE] = _serie_do_toa5(texto)
        if any(prefixos):
            do_pc = _atraso_do_computador([prefixos[j] for j, k in zip(quais, fica) if k], h.inicio)
            if len(do_pc) == len(saida):
                saida[RELOGIO] = do_pc.to_numpy()
            if r := _relogio_do_computador(do_pc):
                relogios[arquivo.name] = r
        for canon in [*rec.canonicas, *rec.contagens]:
            if canon not in mapa:
                continue
            serie = df[mapa[canon]].reset_index(drop=True)
            if canon in rec.texto:
                s = serie.astype(str).str.strip()
                saida[canon] = s.where(s != "").to_numpy()
            else:
                saida[canon] = _numero(serie, L["decimal"], L.get("ausentes")).to_numpy()
        if "Interval" not in saida:
            saida["Interval"] = passo if h.duracao is None else h.duracao
        if not h.ja_utc and str(t["fuso"]).upper() != "UTC":
            saida.index = _para_utc(saida.index, t["fuso"])
            sem_hora += int(saida.index.isna().sum())
            saida = saida[saida.index.notna()]
        if t["marca"] == "fim" and not t.get("faixa"):     # a faixa já traz o início
            dur = pd.to_timedelta(saida["Interval"].fillna(passo).to_numpy(), unit="s")
            saida.index = saida.index - dur
        saida.index.name = "time"
        partes.append(saida)
    if not partes:
        for a in vazios:                              # a ficha pode apontar uma linha que não existe
            tabela_bruta(L, a)
        raise FichaInvalida(["os arquivos de entrada não têm nenhuma linha de dados" if vazios
                             else "nenhum arquivo de entrada"])
    tabela = pd.concat(partes)
    ordem = [c for c in ["Status", "Interval", *rec.contagens, "RI", "RA", "RAT", *rec.canonicas, RELOGIO, SERIE]
             if c in tabela.columns]
    tabela = tabela[list(dict.fromkeys(ordem))]
    tabela.attrs["avisos"] = \
        ([f"{len(vazios)} arquivo(s) sem nenhuma linha de dados, pulado(s): "
          f"{', '.join(a.name for a in vazios[:3])}"] if vazios else []) + \
        ([f"{sum(fora.values())} linha(s) cortada(s) ou que não são dado ficaram de fora: "
          + ", ".join(f"{a} ({n})" for a, n in list(fora.items())[:3])] if fora else []) + \
        ([f"{sem_hora} registro(s) na virada do horário de verão ficaram de fora: a hora se repete ou não existe"]
         if sem_hora else []) + \
        [f"{a}: o relógio do aparelho está {abs(r['fim']):.1f} min {'adiantado' if r['fim'] > 0 else 'atrasado'} em relação ao do "
         f"computador que gravou, em {r['ate']:%d/%m/%Y}" + (f" (em {r['de']:%d/%m/%Y}, {abs(r['comeco']):.1f} min "
                                                            f"{'adiantado' if r['comeco'] > 0 else 'atrasado'})"
                                                            if abs(r["fim"] - r["comeco"]) >= 0.2 else "")
         for a, r in relogios.items() if abs(r["fim"]) >= 1]
    tabela.attrs["relogios"] = relogios
    return tabela


def _ler_gotas(L: dict, t: dict, arquivos: list[Path], passo: int) -> pd.DataFrame:
    """O dado cru do RD-80 (um código por gota) somado em intervalos de `passo` segundos."""
    from geracao_netcdf.aparelhos.rd80 import gotas
    tabela, ruins = gotas.ler([_texto(a, L["codificacao"]) for a in arquivos], passo)
    if not len(tabela):
        raise FichaInvalida(["nenhuma linha do dado cru do RD-80 (aa:mm:dd:hh:mm:ss= códigos) nos arquivos"])
    if str(t["fuso"]).upper() != "UTC":
        tabela.index = _para_utc(tabela.index, t["fuso"])
        tabela = tabela[tabela.index.notna()]
    if t["marca"] == "fim":
        tabela.index = tabela.index - pd.Timedelta(passo, "s")
    tabela.index.name = "time"
    tabela = tabela[["Interval", *[c for c in tabela if c != "Interval"]]].astype(float)
    tabela.attrs["avisos"] = ["dado cru do RD-80: as 20 classes vêm da tabela de canais do fabricante"] + (
        [f"{ruins} linha(s) cortada(s) ou ilegível(is) ficaram de fora"] if ruins else [])
    return tabela


def _para_utc(local: pd.DatetimeIndex, fuso: str) -> pd.DatetimeIndex:
    """Hora local -> UTC. No fim do horário de verão uma hora se repete: a ordem dos registros
    diz qual é qual; se não der para saber, o registro fica sem horário (NaT)."""
    try:
        idx = local.tz_localize(fuso, ambiguous="infer", nonexistent="NaT")
    except Exception:                                  # noqa: BLE001 - o tipo do erro muda com a versão do pandas
        idx = local.tz_localize(fuso, ambiguous="NaT", nonexistent="NaT")
    return idx.tz_convert("UTC").tz_localize(None)


def plugin(ficha: dict, rec: Receita) -> SimpleNamespace:
    """O 'plug-in' que o núcleo (gerar.gerar) espera, montado com a ficha e a física."""
    return SimpleNamespace(
        ler=lambda arquivos, const: ler(ficha, arquivos, rec, const),
        dimensoes=rec.dimensoes, calcular=rec.calcular)


def carregar(caminho: str | Path) -> dict:
    return json.loads(Path(caminho).read_text(encoding="utf-8"))


def salvar(ficha: dict, caminho: str | Path) -> Path:
    p = Path(caminho)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(ficha, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return p
