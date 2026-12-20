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
  (aí `nomes` lista os nomes, na ordem).
- `linhas_depois_dos_nomes`: linhas a pular depois dos nomes (ex.: 1 para uma linha de unidades).
- `tempo.colunas`: uma coluna (data e hora juntas) ou duas (data e hora), juntadas com um espaço.
- `tempo.formato`: formato do `strftime` (ex.: "%Y-%m-%d %H:%M:%S"), "ISO8601" ou "unix"
  (segundos desde 1970-01-01 UTC).
- `tempo.fuso`: "UTC" ou um fuso da IANA (ex.: "America/Manaus"); o leitor converte para UTC.
- `tempo.marca`: "inicio" ou "fim" do intervalo; no fim, o leitor volta o horário em `Interval`.
- `colunas`: para cada coluna canônica do aparelho, o nome dela no arquivo. As contagens
  aceitam uma lista ou um intervalo como "n01..n20".
"""
from __future__ import annotations

import io
import json
import re
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pandas as pd

SEPARADORES = {"\t": "\t", "tab": "\t", "\\t": "\t", ";": ";", ",": ",", "|": "|", " ": " ",
               "espacos": r"\s+", "espaços": r"\s+"}
MARCAS = ("inicio", "fim")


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
    if ln is not None and (not isinstance(ln, int) or ln < 0):
        p.append("linha_dos_nomes deve ser um inteiro >= 0 ou null")
    if not isinstance(L.get("linhas_depois_dos_nomes"), int) or L["linhas_depois_dos_nomes"] < 0:
        p.append("linhas_depois_dos_nomes deve ser um inteiro >= 0")
    t = L.get("tempo")
    if not isinstance(t, dict):
        p.append("a leitura precisa de 'tempo' (colunas, formato, fuso, marca)")
    else:
        cols = t.get("colunas")
        if isinstance(cols, str):
            t["colunas"] = cols = [cols]
        if not cols or not all(isinstance(c, str) for c in cols) or len(cols) > 2:
            p.append("tempo.colunas deve listar 1 ou 2 colunas (data e hora)")
        if not isinstance(t.get("formato"), str) or not t["formato"].strip():
            p.append("tempo.formato deve ser um formato do strftime (ex.: \"%Y-%m-%d %H:%M:%S\"), "
                     "\"ISO8601\" ou \"unix\"")
        t.setdefault("fuso", "UTC")
        t.setdefault("marca", "inicio")
        try:
            if str(t["fuso"]).upper() != "UTC":
                pd.Timestamp("2024-01-01").tz_localize(t["fuso"])
        except Exception:
            p.append(f"fuso {t['fuso']!r} desconhecido; use \"UTC\" ou um nome da IANA, "
                     "como \"America/Manaus\"")
        if t.get("marca") not in MARCAS:
            p.append(f"tempo.marca {t.get('marca')!r} inválida; use \"inicio\" ou \"fim\"")
    cols = L.get("colunas")
    if not isinstance(cols, dict):
        p.append("a leitura precisa de 'colunas' (coluna canônica -> nome no arquivo)")
    # as contagens só são obrigatórias para aparelho que conta gotas (confere o `ler`)
    if p:
        raise FichaInvalida(p)
    return f


# --------------------------------------------------------------------------
# leitura
# --------------------------------------------------------------------------

def _texto(arquivo: Path, codificacao: str) -> str:
    dados = Path(arquivo).read_bytes()
    try:
        return dados.decode(codificacao)
    except UnicodeDecodeError:
        return dados.decode("latin-1")


def _linhas_uteis(texto: str, comentario: str | None) -> list[str]:
    linhas = []
    for l in texto.splitlines():
        if not l.strip():
            continue
        if comentario and l.lstrip().startswith(comentario):
            continue
        linhas.append(l)
    return linhas


def nomes_da_linha(linha: str, sep: str) -> list[str]:
    """Nomes das colunas de uma linha de cabeçalho, sem as aspas do CSV."""
    partes = re.split(r"\s+", linha.strip()) if sep == r"\s+" else linha.split(sep)
    return [p.strip().strip('"').strip("'").strip() for p in partes]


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


def tabela_bruta(L: dict, arquivo: Path) -> tuple[pd.DataFrame, list[str]]:
    """Lê um arquivo como texto, com os nomes das colunas da ficha. Devolve a tabela
    (tudo texto) e os nomes encontrados."""
    linhas = _linhas_uteis(_texto(arquivo, L["codificacao"]), L.get("comentario"))
    sep = SEPARADORES[L["separador"]]
    if L.get("linha_dos_nomes") is not None:
        i = L["linha_dos_nomes"]
        if i >= len(linhas):
            raise FichaInvalida([f"{arquivo.name}: linha_dos_nomes={i}, mas o arquivo só tem "
                                 f"{len(linhas)} linha(s) fora os comentários: "
                                 f"{_linhas_numeradas(linhas, sep, None, len(linhas))}"])
        nomes = nomes_da_linha(linhas[i], sep)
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
    dados = "\n".join(linhas[inicio:])
    if not dados.strip():
        return pd.DataFrame(columns=nomes, dtype=str), nomes
    kw = dict(sep=sep, header=None, dtype=str, keep_default_na=False, quotechar='"')
    if sep == r"\s+":
        kw["engine"] = "python"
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
    return df, nomes


def _numero(serie: pd.Series, decimal: str) -> pd.Series:
    s = serie.astype(str).str.strip()
    if decimal == ",":
        s = s.str.replace(".", "", regex=False).str.replace(",", ".", regex=False) \
            if s.str.contains(r"\d\.\d{3},", regex=True).any() else s.str.replace(",", ".", regex=False)
    return pd.to_numeric(s.where(s != ""), errors="coerce")


def _tempos(df: pd.DataFrame, nomes: list[str], t: dict, arquivo: Path) -> pd.DatetimeIndex:
    reais = []
    for c in t["colunas"]:
        achado = _achar(c, nomes)
        if achado is None:
            raise FichaInvalida([f"{arquivo.name}: a coluna de tempo {c!r} não existe; "
                                 f"as colunas do arquivo são {nomes}"])
        reais.append(achado)
    texto = df[reais[0]].astype(str).str.strip()
    for c in reais[1:]:
        texto = texto + " " + df[c].astype(str).str.strip()
    fmt = t["formato"]
    try:
        if fmt.lower() in ("unix", "epoch"):          # segundos desde 1970-01-01 UTC
            seg = pd.to_numeric(texto, errors="raise")
            tempos = pd.to_datetime(seg, unit="s")
            return pd.DatetimeIndex(tempos, name="time"), True
        if fmt.upper() == "ISO8601":
            tempos = pd.to_datetime(texto, format="ISO8601", utc=True)
            tempos = tempos.dt.tz_convert("UTC").dt.tz_localize(None)
            tem_fuso = texto.str.contains(r"(?:Z|[+-]\d{2}:?\d{2})$", regex=True).all()
            if tem_fuso:                           # o texto já diz o fuso: não reaplicar
                return pd.DatetimeIndex(tempos, name="time"), True
        else:
            tempos = pd.to_datetime(texto, format=fmt)
    except (ValueError, TypeError) as e:
        raise FichaInvalida([f"{arquivo.name}: o formato de tempo {fmt!r} não lê "
                             f"{texto.iloc[0]!r} (colunas {reais}): {e}"]) from e
    return pd.DatetimeIndex(tempos, name="time"), False


def ler(ficha: dict, arquivos: list[Path], rec: Receita, const: dict | None = None) -> pd.DataFrame:
    """Aplica a ficha aos arquivos e devolve a tabela canônica: índice com o INÍCIO de
    cada intervalo em UTC (sem fuso) e as colunas canônicas da receita."""
    f = normalizar(ficha)
    L, t, cols = f["leitura"], f["leitura"]["tempo"], f["leitura"]["colunas"]
    passo = float((const or {}).get("integration_time", 60))
    partes = []
    for arquivo in map(Path, arquivos):
        df, nomes = tabela_bruta(L, arquivo)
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
        tempos, ja_utc = _tempos(df, nomes, t, arquivo)
        saida = pd.DataFrame(index=tempos)
        for canon in [*rec.canonicas, *rec.contagens]:
            if canon not in mapa:
                continue
            serie = df[mapa[canon]].reset_index(drop=True)
            if canon in rec.texto:
                s = serie.astype(str).str.strip()
                saida[canon] = s.where(s != "").to_numpy()
            else:
                saida[canon] = _numero(serie, L["decimal"]).to_numpy()
        if "Interval" not in saida:
            saida["Interval"] = passo
        if not ja_utc and str(t["fuso"]).upper() != "UTC":
            idx = saida.index.tz_localize(t["fuso"], ambiguous="NaT", nonexistent="NaT")
            saida.index = idx.tz_convert("UTC").tz_localize(None)
        if t["marca"] == "fim":
            dur = pd.to_timedelta(saida["Interval"].fillna(passo).to_numpy(), unit="s")
            saida.index = saida.index - dur
        saida.index.name = "time"
        partes.append(saida)
    tabela = pd.concat(partes) if partes else pd.DataFrame()
    ordem = [c for c in ["Status", "Interval", *rec.contagens, "RI", "RA", "RAT", *rec.canonicas]
             if c in tabela.columns]
    return tabela[list(dict.fromkeys(ordem))]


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
