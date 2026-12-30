"""Detectores: propõem a ficha de leitura olhando só para os arquivos, sem modelo.

Acham o que o próprio arquivo mostra (comentários, separador, linha dos nomes,
linha de unidades, decimal, colunas e formato de data e hora, nomes das colunas) e
anotam, em `notas`, o que ficou só suposto (fuso e início/fim do intervalo, quando o
arquivo não diz). O modelo lê a descrição e corrige o que os detectores não têm como
saber; a verificação confere tudo nos dados.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from pathlib import Path

import pandas as pd

from geracao_netcdf import descricao as DE
from geracao_netcdf.ficha import FichaInvalida, Receita, _linhas_uteis, _texto

COMENTARIOS = ("#", "%", "//", "!")
CANDIDATOS_SEP = {"\t": "\t", ";": ";", ",": ",", "|": "|"}
FORMATOS_DATA = ["%Y-%m-%d", "%d/%m/%Y", "%d.%m.%Y", "%Y/%m/%d", "%d-%m-%Y", "%m/%d/%Y", "%Y%m%d"]
FORMATOS_HORA = ["%H:%M:%S", "%H:%M", "%H:%M:%S.%f", "%H%M%S", "%H%M"]
ISO = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$")
COM_FUSO = re.compile(r"(?:Z|[+-]\d{2}:?\d{2})$")
DE_TEMPO = re.compile(r"(?i)time|hora|data|date|tempo|stamp|utc|gmt")

# nomes como aparecem nos arquivos, já normalizados (ver _chave)
SINONIMOS = {
    "Interval": ["interval", "intervalo", "integration", "integracao", "duration", "duracao", "dt"],
    "Status": ["status", "estado", "flag"],
    "RI": ["ri", "rainintensity", "intensidade", "intensidadedechuva", "rainrate"],
    "RA": ["ra", "rainamount", "chuva", "precipitacao"],
    "RAT": ["rat", "rainamounttotal", "chuvaacumulada", "acumulada", "total"],
}


def _sem_acento(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def _chave(nome: str) -> str:
    """'Interval [s]' -> 'interval'; 'ri_mm_h' -> 'ri'; 'Intensidade (mm/h)' -> 'intensidade'."""
    s = _sem_acento(nome).lower()
    s = re.sub(r"[\[\(].*?[\]\)]", "", s)
    s = re.sub(r"_(s|seg|mm|mm_h|mmh|mm_hr|h)$", "", s.strip())
    return re.sub(r"[^a-z0-9]", "", s)


def _campos(linha: str, sep: str) -> list[str]:
    return re.split(r"\s+", linha.strip()) if sep == r"\s+" else linha.split(sep)


def detectar_separador(linhas: list[str]) -> tuple[str, str]:
    """Separador mais consistente: o mesmo número de campos na maioria das linhas,
    com mais campos. Devolve (nome na ficha, expressão)."""
    amostra = linhas[:40]
    melhor = None
    for nome, sep in CANDIDATOS_SEP.items():
        contagens = [len(l.split(sep)) for l in amostra]
        moda, vezes = Counter(contagens).most_common(1)[0]
        if moda >= 2 and vezes >= 0.8 * len(amostra):
            if melhor is None or moda > melhor[2]:
                melhor = (nome, sep, moda)
    if melhor:
        return melhor[0], melhor[1]
    return "espacos", r"\s+"


def _parece_numero(campo: str) -> bool:
    return bool(re.fullmatch(r"\s*[-+]?\d+([.,]\d+)?([eE][-+]?\d+)?\s*", campo))


def _tem_letra(campo: str) -> bool:
    return bool(re.search(r"[A-Za-zÀ-ÿ]", campo))


def _parece_dado(campos: list[str]) -> bool:
    """Linha de dados: maioria dos campos é número, data ou hora."""
    cheios = [c for c in campos if c.strip()]
    if not cheios:
        return False
    bons = sum(_parece_numero(c) or bool(re.fullmatch(r"\s*[\d/.:\-T Z+]+\s*", c)) for c in cheios)
    return bons >= 0.7 * len(cheios)


def detectar_decimal(linhas_dados: list[list[str]]) -> str:
    virgula = ponto = 0
    for campos in linhas_dados[:40]:
        for c in campos:
            c = c.strip()
            if re.fullmatch(r"[-+]?\d+,\d+", c):
                virgula += 1
            elif re.fullmatch(r"[-+]?\d+\.\d+", c):
                ponto += 1
    return "," if virgula > ponto else "."


def _formato_que_le(valores: list[str], formatos: list[str]) -> str | None:
    for fmt in formatos:
        try:
            pd.to_datetime(pd.Series(valores), format=fmt)
            return fmt
        except (ValueError, TypeError):
            continue
    return None


def detectar_tempo(nomes: list[str], linhas_dados: list[list[str]]) -> tuple[dict | None, list[str]]:
    """Coluna(s) e formato de data e hora."""
    notas = []
    amostra = linhas_dados[:30]
    colunas = {n: [l[i].strip() for l in amostra if i < len(l)] for i, n in enumerate(nomes)}
    for n, vals in colunas.items():                       # ISO 8601 numa coluna só
        if vals and all(ISO.match(v) for v in vals):
            return {"colunas": [n], "formato": "ISO8601"}, notas
    datas = [(n, _formato_que_le(v, FORMATOS_DATA)) for n, v in colunas.items()
             if v and not all(_parece_numero(x) and len(x) < 6 for x in v)]
    datas = [(n, f) for n, f in datas if f]
    horas = [(n, _formato_que_le(v, FORMATOS_HORA)) for n, v in colunas.items()
             if v and all(":" in x for x in v)]
    horas = [(n, f) for n, f in horas if f]
    if datas and horas:
        (nd, fd), (nh, fh) = datas[0], horas[0]
        if fd in ("%d/%m/%Y", "%m/%d/%Y"):
            dias = [int(v.split("/")[0]) for v in colunas[nd] if v.count("/") == 2]
            meses = [int(v.split("/")[1]) for v in colunas[nd] if v.count("/") == 2]
            if all(d <= 12 for d in dias) and all(m <= 12 for m in meses):
                notas.append(f"data {nd!r}: dd/mm ou mm/dd não dá para decidir pelas amostras; "
                             "suposto dd/mm/aaaa")
        return {"colunas": [nd, nh], "formato": f"{fd} {fh}"}, notas
    for n, vals in colunas.items():                       # data e hora juntas, sem ISO
        f = _formato_que_le(vals, [f"{d} {h}" for d in FORMATOS_DATA for h in FORMATOS_HORA])
        if vals and f:
            return {"colunas": [n], "formato": f}, notas
    notas.append("não achei colunas de data e hora")
    return None, notas


def mapear_colunas(nomes: list[str], rec: Receita) -> tuple[dict, list[str]]:
    """Coluna canônica -> coluna do arquivo, pelos nomes."""
    notas, mapa = [], {}
    chaves = {n: _chave(n) for n in nomes}
    # contagens: n1..n20, n01..n20, bin1.., classe1.. (o número diz a classe)
    numeradas = []
    for n, k in chaves.items():
        m = re.fullmatch(r"(n|c|bin|classe|class|cl|d)0*(\d+)", k)
        if m:
            numeradas.append((int(m.group(2)), n))
    numeradas.sort()
    por_numero = {i: n for i, n in numeradas}
    alvo = list(range(1, len(rec.contagens) + 1))
    if not rec.contagens:          # aparelho sem contagens por classe (estação, pluviômetro...)
        pass
    elif all(i in por_numero for i in alvo):
        lista = [por_numero[i] for i in alvo]
        faixa = f"{lista[0]}..{lista[-1]}"
        from geracao_netcdf.ficha import expandir_intervalo
        mapa["contagens"] = faixa if expandir_intervalo(faixa) == lista else lista
    else:
        notas.append(f"não achei as {len(rec.contagens)} colunas de contagem pelos nomes")
    usadas = set(mapa.get("contagens") if isinstance(mapa.get("contagens"), list)
                 else (expandir_lista(mapa.get("contagens"))))
    for canon, sinonimos in SINONIMOS.items():
        if canon not in rec.canonicas:
            continue
        achados = [n for n, k in chaves.items() if k in sinonimos and n not in usadas]
        if len(achados) == 1:
            mapa[canon] = achados[0]
        elif len(achados) > 1:
            notas.append(f"{canon}: mais de uma coluna possível {achados}; usei {achados[0]!r}")
            mapa[canon] = achados[0]
    return mapa, notas


def expandir_lista(faixa) -> list[str]:
    from geracao_netcdf.ficha import expandir_intervalo
    if not faixa:
        return []
    return expandir_intervalo(faixa) or []


NO_CABECALHO = {"fuso": "cabeçalho do arquivo: relógio em ", "marca": "cabeçalho do arquivo: horário no intervalo: "}


def dito_no_cabecalho(notas: list[str]) -> dict[str, str]:
    """O fuso e a marca que o próprio arquivo diz, a partir das notas de `propor_ficha`."""
    return {campo: n[len(inicio):] for campo, inicio in NO_CABECALHO.items() for n in notas if n.startswith(inicio)}


# "Hora final: 23:59", "End of period: 2020-02-01": diz quando o arquivo acaba, e não o que cada horário marca
_SO_UMA_DATA = re.compile(r"^\W*[^:=;,\t]{2,60}[:=;,\t]\s*[\"']?(?=[^A-Za-z]*\d)[\d:/.\-T Z+]{4,}(?: ?[AaPp][Mm])?(?: ?[A-Z]{3,4})?[\"',;\s]*$")


def _marca_do_cabecalho(cabecalho: list[str]) -> str | None:
    """O começo ou o fim do intervalo, se o cabeçalho diz numa linha, ou numa frase que passa de uma linha para a outra."""
    linhas = [x for x in cabecalho if not _SO_UMA_DATA.match(x)]
    if junto := DE.ler("\n".join(linhas)).get("marca"):
        return junto
    cada = {m for x in linhas if (m := DE.ler(x).get("marca"))}
    return cada.pop() if len(cada) == 1 else None


def pistas_de_tempo(cabecalho: list[str], nomes_tempo: list[str], formato: str | None,
                    com_fuso: bool = False) -> tuple[str | None, str | None, list[str]]:
    """Fuso e início/fim que o próprio arquivo diz: nas linhas de cabeçalho, com as mesmas regras da
    descrição (`descricao.ler`), no nome da coluna de tempo e no "Z" da data (`com_fuso`)."""
    notas = []
    dito = DE.ler("\n".join(cabecalho))
    dito.pop("marca", None)
    if marca := _marca_do_cabecalho(cabecalho):
        dito["marca"] = marca
    # "Hora (UTC-4)", "time_utc": cada nome é uma frase
    for nome in nomes_tempo:
        for campo, valor in DE.ler(re.sub(r"[_.]+", " ", nome)).items():
            dito.setdefault(campo, valor)
    fuso, marca = dito.get("fuso"), dito.get("marca")
    if fuso:
        notas.append(NO_CABECALHO["fuso"] + fuso)
    if marca:
        notas.append(NO_CABECALHO["marca"] + marca)
    if com_fuso or formato == "unix":
        fuso = "UTC"                                  # o deslocamento está escrito em cada linha
    nomes = " ".join(_sem_acento(n).lower() for n in nomes_tempo)
    if marca is None and re.search(r"(?<![a-z])(?:(?:end|fim|final)(?![a-z])|end(?=time|date|stamp|hour))", nomes):
        marca = "fim"
        notas.append(f"a coluna de tempo {nomes_tempo} sugere o FIM do intervalo")
    elif marca is None and re.search(r"(?<![a-z])(?:(?:start|inicio|begin)(?![a-z])|start(?=time|date|stamp|hour))", nomes):
        marca = "inicio"
        notas.append(f"a coluna de tempo {nomes_tempo} sugere o INÍCIO do intervalo")
    return fuso, marca, notas


# códigos de falta de medição que aparecem em loggers (os de texto, como NAN, já viram ausente)
CODIGOS_AUSENTES = re.compile(r"-(?:9{3,5}|99|6999|7999|8888)(?:[.,](?:0+|9+))?")


def detectar_ausentes(linhas_dados: list[list[str]]) -> list[str]:
    """Códigos como -9999 nas colunas que, fora eles, nunca são negativas."""
    if not linhas_dados:
        return []
    achados: Counter = Counter()
    for coluna in zip(*[c for c in linhas_dados if len(c) == len(linhas_dados[0])]):
        valores = [x.strip().strip('"') for x in coluna]
        codigos = [x for x in valores if CODIGOS_AUSENTES.fullmatch(x)]
        if codigos and len(codigos) < len(valores) and not any(
                x.startswith("-") for x in valores if not CODIGOS_AUSENTES.fullmatch(x)):
            achados.update(codigos)
    return sorted(achados)


def arquivo_de_amostra(arquivos: list[Path]) -> Path:
    """O primeiro arquivo com dado: um logger reiniciado deixa arquivo vazio ou só com cabeçalho."""
    for a in arquivos:
        if len([x for x in _texto(Path(a), "utf-8").splitlines() if x.strip()]) >= 5:
            return Path(a)
    return Path(arquivos[0])


_COLCHETES = re.compile(r"^\s*\[[^\]]*\d{2}:\d{2}[^\]]*\]\s*\S")
_COLADO = re.compile(r"\s-?\d+\.\d+-\d")


def detectar_limpeza(linhas: list[str]) -> tuple[list[str], list[str]]:
    """Os consertos de linha que o arquivo pede (ver `limpar` em geracao_netcdf.ficha), e as notas."""
    limpar, notas = [], []
    if linhas and sum(bool(_COLCHETES.match(x)) for x in linhas) >= 0.5 * len(linhas):
        limpar.append("prefixo_entre_colchetes")
        notas.append("cada linha começa com um horário entre colchetes, o do computador que gravou: tirado, e comparado com o do aparelho")
    if n := sum(bool(_COLADO.search(x)) for x in linhas):
        limpar.append("menos_colado")
        notas.append(f"{n} linha(s) com um valor negativo grudado no anterior: separado")
    return limpar, notas


def _larguras(linhas: list[str], sep: str) -> tuple[int, bool]:
    """(número de campos, há linhas com um contador a mais na frente?)."""
    conta = Counter(len(_campos(x, sep)) for x in linhas)
    maior = conta.most_common(1)[0][0]
    for n in (maior - 1, maior):                            # 12 e 13 campos: as de 13 têm um inteiro antes
        if conta.get(n) and conta.get(n + 1) and conta[n] + conta[n + 1] >= 0.95 * sum(conta.values()):
            largas = [_campos(x, sep)[0] for x in linhas if len(_campos(x, sep)) == n + 1]
            if all(re.fullmatch(r"\d+", c) for c in largas):
                return n, True
    return maior, False


def propor_ficha(arquivos: list[Path], rec: Receita) -> tuple[dict, list[str]]:
    """Ficha proposta só pelos arquivos, e as notas do que ficou suposto."""
    from geracao_netcdf.ficha import _limpar
    notas: list[str] = []
    primeiro = arquivo_de_amostra(arquivos)
    bruto = _texto(primeiro, "utf-8")
    todas = [l for l in bruto.splitlines() if l.strip()]
    comentario = next((p for p in COMENTARIOS if todas and todas[0].lstrip().startswith(p)), None)
    comentarios = [l for l in todas if comentario and l.lstrip().startswith(comentario)]
    linhas = _linhas_uteis(bruto, comentario)
    if not linhas:
        raise FichaInvalida(["todos os arquivos de entrada estão vazios"])
    limpar, n_limpar = detectar_limpeza(linhas)
    notas += n_limpar
    linhas, _ = _limpar(linhas, {"limpar": limpar})
    nome_sep, sep = detectar_separador(linhas)
    campos = [_campos(l, sep) for l in linhas[:60]]
    # linha dos nomes: a primeira com letras na maioria dos campos, antes do primeiro dado
    linha_dos_nomes = None
    for i, c in enumerate(campos[:10]):
        if _parece_dado(c):
            break
        if sum(_tem_letra(x) for x in c) >= 0.5 * len(c):
            linha_dos_nomes = i
            break
    if linha_dos_nomes is None:
        notas.append("o arquivo não parece ter linha de nomes; a ficha precisa da lista 'nomes'")
        largura, contador = _larguras(linhas, sep)
        if contador:
            limpar.append("campos_a_mais_na_frente")
            notas.append(f"umas linhas têm {largura} campos e outras têm um contador antes deles: valem os {largura} últimos")
        nomes = [f"c{i}" for i in range(largura)]
        campos = [c[-largura:] for c in campos]
        inicio = 0
    else:
        nomes = [x.strip().strip('"').strip("'").strip() for x in campos[linha_dos_nomes]]
        inicio = linha_dos_nomes + 1
    depois = 0
    while inicio + depois < len(campos) and not _parece_dado(campos[inicio + depois]):
        depois += 1
    if depois:
        notas.append(f"{depois} linha(s) entre os nomes e os dados (ex.: unidades) pulada(s)")
    dados = campos[inicio + depois:]
    decimal = detectar_decimal(dados) if nome_sep != "," else "."
    tempo, n_tempo = detectar_tempo(nomes, dados)
    notas += n_tempo
    mapa, n_mapa = mapear_colunas(nomes, rec)
    notas += n_mapa
    colunas_t, formato_t = (tempo or {}).get("colunas", []), (tempo or {}).get("formato")
    cabecalho = [l.lstrip()[len(comentario):] for l in comentarios] if comentario else []
    # e as linhas soltas antes dos dados, fora a dos nomes e a das unidades (que têm tantos campos quanto os dados)
    largura = Counter(len(c) for c in dados[:30]).most_common(1)[0][0] if dados else 0
    cabecalho += [l for l, c in zip(linhas[:inicio + depois], campos) if len(c) != largura]
    com_fuso = formato_t == "ISO8601" and all(COM_FUSO.search(c[nomes.index(colunas_t[0])].strip()) for c in dados[:30]
                                              if len(c) > nomes.index(colunas_t[0]))
    fuso, marca, n_pistas = pistas_de_tempo(cabecalho, colunas_t or [n for n in nomes if DE_TEMPO.search(_sem_acento(n))],
                                            formato_t, com_fuso)
    notas += n_pistas
    if fuso is None:
        notas.append("fuso: o arquivo não diz; suposto UTC (confira na descrição)")
    if marca is None:
        notas.append("início ou fim do intervalo: o arquivo não diz; suposto início "
                     "(confira na descrição)")
    leitura = {
        "codificacao": "utf-8",
        "comentario": comentario,
        "separador": nome_sep,
        "decimal": decimal,
        "linha_dos_nomes": linha_dos_nomes,
        "linhas_depois_dos_nomes": depois,
        "tempo": {**(tempo or {"colunas": [], "formato": ""}),
                  "fuso": fuso or "UTC", "marca": marca or "inicio"},
        "colunas": mapa,
    }
    if linha_dos_nomes is None:
        leitura["nomes"] = nomes
    if limpar:
        leitura["limpar"] = limpar
    ausentes = detectar_ausentes([_campos(x, sep) for x in linhas[inicio + depois:]])
    if ausentes:
        leitura["ausentes"] = ausentes
        notas.append(f"{', '.join(ausentes)}: suposto o código de falta de medição do logger")
    return {"aparelho": rec.nome, "leitura": leitura}, notas
