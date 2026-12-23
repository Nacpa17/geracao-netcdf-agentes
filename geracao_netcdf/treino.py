"""Dados de treino para o modelo que preenche a ficha de leitura.

Gera formatos de arquivo ALEATÓRIOS do RD-80, cada um com a ficha certa, que se sabe
por construção: separador (inclusive colunas alinhadas com espaços), decimal, aspas,
comentários, linhas de identificação antes dos nomes, linhas de unidades depois deles,
arquivo sem linha de nomes, nomes das colunas, colunas a mais, data e hora (ou segundos
desde 1970), fuso, início ou fim do minuto, codificação. Cada exemplo é o mesmo pedido
que o agente da ficha faz ao modelo (`agente_ficha.montar_pedido`, com a ficha proposta
pelos detectores e as notas) e a resposta certa num bloco ```json.

Parte dos exemplos é de CORREÇÃO, como na 2ª tentativa do agente: uma ficha errada (um
erro comum, como a linha dos nomes ou uma coluna deslocada), o retorno que a conferência
daria a ela e, então, a ficha certa. A perda do treino fica só na resposta certa.

Os formatos da avaliação NÃO entram no treino: os 7 do benchmark, os 6 novos e os 5
inéditos (`sintetico_ineditos`), estes com o que o gerador nunca faz: dia do ano,
mês por extenso, comentário com '%', hora antes da data, deslocamento de fuso no texto
ISO e contagens com o diâmetro no nome. Todo exemplo é conferido antes de ir para o
arquivo: a ficha certa, aplicada pelo leitor genérico, tem de devolver exatamente a
tabela que gerou o arquivo, e a ficha errada tem de ser reprovada pela conferência.

    python -m geracao_netcdf.treino --n 3000 --correcoes 0.35 --saida treino/fichas-r2.jsonl

A 3ª rodada (`--rodada r3`) mistura três tipos de exemplo:

- a pergunta curta (`pergunta`): só a descrição, e a resposta com o trecho que a diz. É o que o
  agente pede ao modelo desde a versão 1.11.0;
- a ficha inteira, nos formatos acima, com poucos exemplos de correção (10%);
- a ficha inteira nos formatos de campo (`sintetico_campo`), com o gabarito achado pela correção
  pela física e conferido registro por registro contra a tabela que gerou o arquivo.

A validação (`--validacao`) sai de frases e de formatos de data que não estão no treino: é nela que o
`scripts/treinar_lora.py` escolhe onde parar.

    python -m geracao_netcdf.treino --rodada r3 --saida treino/fichas-r3.jsonl --validacao treino/validacao-r3.jsonl
"""
from __future__ import annotations

import argparse
import json
import shutil
import tempfile
from copy import deepcopy
from pathlib import Path

import numpy as np
import pandas as pd

from geracao_netcdf import (agente_ficha as A, conferencia as C, deteccao, descricoes_treino as DT, ficha as F,
                            pergunta as PE, reparo as R, sintetico_campo as SC)
from geracao_netcdf.sintetico import CONTAGENS, constantes_rd80, simular_minutos

FUSOS = [("UTC", "em UTC", "in UTC"), ("America/Manaus", "em hora local de Manaus (UTC-4)",
         "in Manaus local time (UTC-4)"), ("America/Sao_Paulo", "na hora de Brasília",
         "in Brasília time"), ("Etc/GMT+4", "em UTC-4", "in UTC-4"), ("Etc/GMT+5", "em UTC-5", "in UTC-5")]
CONTAGEM_NOMES = ["n{i}", "n{i:02d}", "Classe {i}", "bin{i}", "N_{i}", "c{i:02d}", "drop_{i}", "RD80_n({i})"]
OUTROS = {"Interval": ["Interval", "Intervalo [s]", "dt", "Interval [s]", "duration", "RD80_Interval"],
          "RI": ["RI", "RI [mm/h]", "RainRate", "intensidade", "rain_intensity", "RD80_RI"],
          "RA": ["RA", "RA [mm]", "rain_amount", "chuva", "RD80_RA"],
          "RAT": ["RAT", "RAT [mm]", "rain_total", "acumulado", "RD80_RAT"]}
UNIDADES = {"Interval": "s", "RI": "mm/h", "RA": "mm", "RAT": "mm", "RECORD": "RN", "Bat_V": "V"}
PROCESSAMENTO = {"Interval": "Smp", "RI": "Smp", "RA": "Tot", "RAT": "Smp", "Bat_V": "Avg"}
SEPARADORES = [(",", ","), (";", ";"), ("\t", "tab"), ("|", "|"), ("espacos", "espacos")]
PESOS_SEP = [0.22, 0.2, 0.2, 0.16, 0.22]
DATAS = ["%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d", "%d.%m.%Y", "%m/%d/%Y", "%Y%m%d"]
HORAS = ["%H:%M:%S", "%H:%M"]
EXEMPLO_DATA = {"%Y": "2024", "%m": "12", "%d": "15", "%H": "13", "%M": "53", "%S": "00"}
ESTACOES = ["ATTO_TORRE", "CAMPINA", "EST_01", "SITIO_B", "MANAUS_T3"]
PREAMBULOS = ("logger", "texto", "chave_valor")
ERROS = ("linha_dos_nomes", "linhas_depois", "nomes_a_menos", "colunas_deslocadas", "separador",
         "contagens_deslocadas", "coluna_de_tempo", "formato_de_tempo", "ri_e_ra_trocados")


def _tabela(rng, n_minutos: int) -> pd.DataFrame:
    inicio = pd.Timestamp("2023-01-01") + pd.Timedelta(int(rng.integers(0, 600 * 1440)), unit="min")
    return simular_minutos(f"{inicio:%Y-%m-%d %H:%M:00}", n_minutos=n_minutos,
                           semente=int(rng.integers(1, 1_000_000)))


def _escolha(rng, opcoes, pesos=None):
    return opcoes[int(rng.choice(len(opcoes), p=pesos))]


def formato(rng) -> dict:
    sep, nome_sep = _escolha(rng, SEPARADORES, PESOS_SEP)
    espacos = nome_sep == "espacos"
    virgula = sep not in (",", "espacos") and rng.random() < 0.4
    tempo = _escolha(rng, ["separadas", "juntas", "iso", "unix"], [0.45, 0.27, 0.2, 0.08])
    if espacos and tempo == "juntas":                # um espaço entre data e hora viraria 2 colunas
        tempo = "separadas"
    sem_cabecalho = rng.random() < 0.15
    nomes_cont = [n for n in CONTAGEM_NOMES if not (espacos and " " in n)]
    outros = {k: _escolha(rng, [n for n in v if not (espacos and " " in n)]) for k, v in OUTROS.items()}
    preambulo = None if sem_cabecalho or rng.random() >= 0.25 else _escolha(rng, PREAMBULOS)
    return {
        "sep": sep, "nome_sep": nome_sep, "decimal": "," if virgula else ".",
        "tempo": tempo, "iso": tempo == "iso", "juntas": tempo == "juntas",
        "data": _escolha(rng, DATAS), "hora": _escolha(rng, HORAS),
        "fuso": FUSOS[0] if tempo in ("iso", "unix") else _escolha(rng, FUSOS),
        "marca": "fim" if rng.random() < 0.4 else "inicio",
        "contagem": _escolha(rng, nomes_cont), "outros": outros,
        "sem_interval": rng.random() < 0.25,
        "comentarios": int(rng.integers(1, 3)) if rng.random() < 0.25 else 0,
        "sem_cabecalho": sem_cabecalho,
        "preambulo": preambulo,
        "linhas_preambulo": {"logger": 1, "texto": int(rng.integers(1, 4)),
                             "chave_valor": int(rng.integers(2, 5))}.get(preambulo, 0),
        "depois": 0 if sem_cabecalho else _escolha(rng, [0, 1, 2], [0.7, 0.2, 0.1]),
        "aspas": not espacos and rng.random() < 0.2,
        "extras": [e for e in ("RECORD", "Bat_V") if rng.random() < 0.18],
        "latin1": rng.random() < 0.15,
        "ordem_trocada": rng.random() < 0.3,
        "ingles": rng.random() < 0.4,
        "conta_preambulo": rng.random() < 0.5,
    }


def _preambulo(fmt: dict, rng_texto: np.random.Generator, juntar) -> list[str]:
    est = ESTACOES[int(rng_texto.integers(len(ESTACOES)))]
    if fmt["preambulo"] == "logger":
        campos = ["TOA5", est, "CR1000", str(int(rng_texto.integers(1000, 99999))), "CR1000.Std.32",
                  "CPU:rd80.CR1", str(int(rng_texto.integers(1000, 9999))), "Tabela1min"]
        return [juntar(campos, True)]
    if fmt["preambulo"] == "texto":
        linhas = [f"Disdrometro RD-80 - estacao {est}", "Arquivo exportado pelo software do logger",
                  "Registros de 1 minuto"]
        return linhas[:fmt["linhas_preambulo"]]
    pares = [("Estacao", est), ("Instrumento", "RD-80"), ("Latitude", "-2.1434"),
             ("Longitude", "-59.0006")]
    marca = ": " if rng_texto.random() < 0.6 else "="
    return [f"{k}{marca}{v}" for k, v in pares[:fmt["linhas_preambulo"]]]


def escrever(df: pd.DataFrame, pasta: Path, fmt: dict, nome: str = "dados.txt") -> tuple[Path, dict, str]:
    """Grava o arquivo no formato `fmt`; devolve (arquivo, ficha certa, descrição)."""
    sep, dec, espacos = fmt["sep"], fmt["decimal"], fmt["nome_sep"] == "espacos"
    fuso, fuso_pt, fuso_en = fmt["fuso"]
    tempos = df.index + (pd.Timedelta(60, unit="s") if fmt["marca"] == "fim" else pd.Timedelta(0))
    locais = tempos.tz_localize("UTC").tz_convert(fuso).tz_localize(None) if fuso != "UTC" else tempos

    def num(x, casas):
        s = f"{x:.{casas}f}"
        return s.replace(".", ",") if dec == "," else s

    # colunas: (nome no arquivo, papel na ficha, unidade, valores)
    colunas: list[tuple[str, str, str, list[str]]] = []
    if fmt["tempo"] == "iso":
        colunas.append(("time_utc", "tempo", "TS", [f"{t:%Y-%m-%dT%H:%M:%S}Z" for t in tempos]))
        fmt_t = "ISO8601"
    elif fmt["tempo"] == "unix":
        colunas.append(("epoch_s", "tempo", "s",
                        [str(int(t.tz_localize("UTC").timestamp())) for t in tempos]))
        fmt_t = "unix"
    elif fmt["tempo"] == "juntas":
        fmt_t = f"{fmt['data']} {fmt['hora']}"
        colunas.append(("datahora", "tempo", "TS", [t.strftime(fmt_t) for t in locais]))
    else:
        fmt_t = f"{fmt['data']} {fmt['hora']}"
        colunas.append(("data", "tempo", "-", [t.strftime(fmt["data"]) for t in locais]))
        colunas.append(("hora", "tempo", "-", [t.strftime(fmt["hora"]) for t in locais]))
    if "RECORD" in fmt["extras"]:
        colunas.append(("RECORD", "extra", UNIDADES["RECORD"], [str(i) for i in range(len(df))]))
    blocos = [[(fmt["contagem"].format(i=i), f"n{i}", "-", [str(int(v)) for v in df[f"n{i}"]])
               for i in range(1, 21)],
              [(fmt["outros"][k], k, UNIDADES[k],
                [str(int(v)) for v in df[k]] if k == "Interval" else [num(v, 4) for v in df[k]])
               for k in OUTROS if not (k == "Interval" and fmt["sem_interval"])]]
    if fmt["ordem_trocada"]:
        blocos.reverse()
    colunas += [c for b in blocos for c in b]
    if "Bat_V" in fmt["extras"]:
        colunas.append(("Bat_V", "extra", UNIDADES["Bat_V"],
                        [num(12.6 - 0.0004 * i, 2) for i in range(len(df))]))

    if fmt["sem_cabecalho"]:                         # os nomes que os detectores dão: c0, c1, ...
        colunas = [(f"c{j}", papel, u, v) for j, (_, papel, u, v) in enumerate(colunas)]
    nomes = [c[0] for c in colunas]
    larg = [max(len(c[0]), max(len(x) for x in c[3])) for c in colunas] if espacos else None

    def juntar(campos: list[str], texto: bool = False, aspas_dados: bool = False) -> str:
        if espacos:
            if larg is None or len(campos) != len(larg):
                return "  ".join(campos)
            return "  ".join(c.rjust(w) if j else c.ljust(w) for j, (c, w) in enumerate(zip(campos, larg))).rstrip()
        if fmt["aspas"] and (texto or aspas_dados):
            campos = [f'"{c}"' for c in campos]
        return sep.join(campos)

    rng_texto = np.random.default_rng(len(df) + len(nomes))
    linhas = [f"# comentário {i + 1}: registro do disdrômetro" for i in range(fmt["comentarios"])]
    if not fmt["sem_cabecalho"]:
        linhas += _preambulo(fmt, rng_texto, juntar) if fmt["preambulo"] else []
        linhas.append(juntar(nomes, texto=True))
        if fmt["depois"] >= 1:
            linhas.append(juntar([c[2] if (c[2] or espacos) else "" for c in colunas], texto=True))
        if fmt["depois"] >= 2:
            linhas.append(juntar([PROCESSAMENTO.get(c[1], "Tot" if c[1].startswith("n") else "-")
                                  for c in colunas], texto=True))
    for i in range(len(df)):
        campos = []
        for _, papel, _, valores in colunas:
            v = valores[i]
            campos.append(f'"{v}"' if fmt["aspas"] and papel == "tempo" else v)
        linhas.append(juntar(campos))
    caminho = pasta / nome
    caminho.write_bytes(("\n".join(linhas) + "\n").encode("latin-1" if fmt["latin1"] else "utf-8"))

    col_t = [c[0] for c in colunas if c[1] == "tempo"]
    cont = [c[0] for c in colunas if c[1].startswith("n") and c[1][1:].isdigit()]
    mapa = {c[1]: c[0] for c in colunas if c[1] in OUTROS}
    intervalo = F.expandir_intervalo(f"{cont[0]}..{cont[-1]}") == cont
    leitura = {
        "codificacao": "latin-1" if fmt["latin1"] else "utf-8",
        "comentario": "#" if fmt["comentarios"] else None,
        "separador": fmt["nome_sep"], "decimal": dec,
        "linha_dos_nomes": None if fmt["sem_cabecalho"] else fmt["linhas_preambulo"],
        "linhas_depois_dos_nomes": fmt["depois"],
        "tempo": {"colunas": col_t, "formato": fmt_t,
                  "fuso": "UTC" if fmt["tempo"] in ("iso", "unix") else fuso, "marca": fmt["marca"]},
        "colunas": {"contagens": f"{cont[0]}..{cont[-1]}" if intervalo else cont, **mapa}}
    if fmt["sem_cabecalho"]:
        leitura["nomes"] = nomes
    ficha = {"aparelho": "rd80", "leitura": leitura}
    return caminho, ficha, _descricao(fmt, colunas, fuso_pt, fuso_en)


def _descricao(fmt: dict, colunas, fuso_pt: str, fuso_en: str) -> str:
    en = fmt["ingles"]
    if fmt["tempo"] == "unix":
        relogio = ("time in seconds since 1970-01-01 UTC" if en
                   else "tempo em segundos desde 1970-01-01 UTC")
    else:
        relogio = f"clock {fuso_en}" if en else f"relógio {fuso_pt}"
    if en:
        marca = "at the END of each minute" if fmt["marca"] == "fim" else "at the start of each minute"
        partes = [f"RD-80 one-minute records; {relogio}, timestamps {marca}."]
    else:
        marca = "no FIM do minuto" if fmt["marca"] == "fim" else "no início do minuto"
        partes = [f"Registros de 1 minuto do RD-80; {relogio}, horário {marca}."]
    if fmt["preambulo"] and fmt["conta_preambulo"]:
        n = fmt["linhas_preambulo"]
        partes.append(f"The file starts with {n} identification line(s) before the column names."
                      if en else f"O arquivo começa com {n} linha(s) de identificação antes dos "
                      "nomes das colunas.")
    if fmt["sem_cabecalho"]:
        nomes = {"Interval": ("integration interval (s)", "intervalo de integração (s)"),
                 "RI": ("RI (mm/h)", "RI (mm/h)"), "RA": ("RA (mm)", "RA (mm)"),
                 "RAT": ("RAT (mm)", "RAT (mm)"), "extra": ("an extra column", "uma coluna a mais")}
        itens, contou = [], False
        n_tempo = sum(c[1] == "tempo" for c in colunas)
        rotulos = (["date", "time"] if en else ["data", "hora"]) if n_tempo == 2 else \
            (["date and time"] if en else ["data e hora"])
        for _, papel, _, valores in colunas:
            if papel == "tempo":
                itens.append(f"{rotulos.pop(0)} (ex.: {valores[0]})")
            elif papel.startswith("n") and papel[1:].isdigit():
                if not contou:
                    itens.append("the 20 class counts" if en else "as 20 contagens das classes")
                    contou = True
            else:
                itens.append(nomes.get(papel, nomes["extra"])[0 if en else 1])
        partes.append(("No header line; columns, in order: " if en
                       else "Sem linha de nomes; colunas, nesta ordem: ") + ", ".join(itens) + ".")
    return " ".join(partes)


def confere(ficha: dict, arquivo: Path, df: pd.DataFrame, rec, const) -> bool:
    """A ficha certa tem de devolver a tabela que gerou o arquivo (tempos e contagens)."""
    try:
        t = F.ler(ficha, [arquivo], rec, const)
    except Exception:
        return False
    if len(t) != len(df) or not (t.index == df.index).all():
        return False
    return bool((t[CONTAGENS].to_numpy() == df[CONTAGENS].to_numpy()).all()
                and np.allclose(t["RI"].to_numpy(float), df["RI"].to_numpy(float)))


def errar(certa: dict, fmt: dict, erro: str) -> dict | None:
    """Um erro comum de modelo na ficha certa; None se o erro não cabe neste formato."""
    f = deepcopy(certa)
    L = f["leitura"]
    cols, t = L["colunas"], L["tempo"]
    nomes = L.get("nomes")
    if erro == "linha_dos_nomes":                    # o erro do 7B no TOA5: a 1ª linha
        if not L["linha_dos_nomes"]:
            return None
        L["linhas_depois_dos_nomes"] += L["linha_dos_nomes"]
        L["linha_dos_nomes"] = 0
    elif erro == "linhas_depois":
        if L["linha_dos_nomes"] is None:
            return None
        L["linhas_depois_dos_nomes"] = 1 if L["linhas_depois_dos_nomes"] == 0 else 0
    elif erro == "nomes_a_menos":                    # sem cabeçalho: uma coluna esquecida
        if not nomes:
            return None
        L["nomes"] = nomes[:-1]
    elif erro == "colunas_deslocadas":               # o erro do 7B no arquivo por espaços
        if not nomes:
            return None
        pos = {n: j for j, n in enumerate(nomes)}
        for k in ("Interval", "RI", "RA", "RAT"):
            if k in cols:
                cols[k] = nomes[(pos[cols[k]] - 1) % len(nomes)]
        lista = F.expandir_intervalo(cols["contagens"]) or cols["contagens"]
        cols["contagens"] = [nomes[pos[n] - 1] for n in lista]
    elif erro == "separador":
        L["separador"] = {",": ";", ";": ",", "tab": ",", "|": ",", "espacos": "\t"}[L["separador"]]
    elif erro == "contagens_deslocadas":
        lista = F.expandir_intervalo(cols["contagens"]) if isinstance(cols["contagens"], str) \
            else list(cols["contagens"])
        cols["contagens"] = lista[:-1]
    elif erro == "coluna_de_tempo":
        t["colunas"] = ["time"] if len(t["colunas"]) == 1 else ["date", "time"]
    elif erro == "formato_de_tempo":
        if t["formato"] in ("ISO8601", "unix"):
            return None
        trocas = [("%d/%m/%Y", "%m/%d/%Y"), ("%m/%d/%Y", "%d/%m/%Y"), ("%Y-%m-%d", "%d-%m-%Y"),
                  ("%Y/%m/%d", "%d/%m/%Y"), ("%d.%m.%Y", "%m.%d.%Y"), ("%Y%m%d", "%Y-%m-%d"),
                  ("%H:%M:%S", "%H:%M"), ("%H:%M", "%H:%M:%S")]
        for a, b in trocas:
            if a in t["formato"]:
                t["formato"] = t["formato"].replace(a, b, 1)
                break
    elif erro == "ri_e_ra_trocados":
        cols["RI"], cols["RA"] = cols["RA"], cols["RI"]
    return f if f != certa else None


def _ordem_dos_erros(rng, fmt: dict) -> list[str]:
    """Os erros a tentar, em ordem. Na maior parte das vezes vêm antes os do próprio formato
    (a linha dos nomes depois das linhas de identificação, as colunas de um arquivo sem
    nomes), que são os que o 7B não corrigia sozinho."""
    proprios = (["linha_dos_nomes"] if fmt["preambulo"] else []) + \
        (["colunas_deslocadas", "nomes_a_menos"] if fmt["sem_cabecalho"] else [])
    outros = [e for e in ERROS if e not in proprios]
    proprios = [proprios[int(i)] for i in rng.permutation(len(proprios))]
    outros = [outros[int(i)] for i in rng.permutation(len(outros))]
    return proprios + outros if proprios and rng.random() < 0.6 else outros + proprios


def _resposta(ficha: dict) -> str:
    return f"```json\n{json.dumps(ficha, ensure_ascii=False, indent=2)}\n```"


def exemplos(n: int, semente: int = 2026, n_minutos: int = 240, correcoes: float = 0.0, log=print):
    """`n` exemplos; uma fração `correcoes` deles com uma ficha errada e o retorno antes."""
    rng = np.random.default_rng(semente)
    const = constantes_rd80()
    rec = F.receita("rd80", const)
    feitos = descartados = n_correcoes = 0
    with tempfile.TemporaryDirectory() as tmp:
        while feitos < n:
            pasta = Path(tmp) / f"x{feitos}_{descartados}"
            pasta.mkdir()
            df = _tabela(rng, n_minutos)
            fmt = formato(rng)
            arquivo, certa, desc = escrever(df, pasta, fmt)
            if not confere(certa, arquivo, df, rec, const):
                descartados += 1
                shutil.rmtree(pasta, ignore_errors=True)
                continue
            proposta, notas = deteccao.propor_ficha([arquivo], rec)
            pedido = A.montar_pedido(desc, [arquivo], rec, proposta, notas)
            mensagens = [{"role": "user", "content": pedido}]
            erro = None
            if rng.random() < correcoes:
                for tentativa in _ordem_dos_erros(rng, fmt):
                    errada = errar(certa, fmt, tentativa)
                    if errada is None:
                        continue
                    reprovada, _, _ = C.conferir_leitura(errada, [arquivo], rec, const)
                    if reprovada is None:              # a conferência não pegaria: não ensina
                        continue
                    erro = tentativa
                    mensagens += [{"role": "assistant", "content": _resposta(errada)},
                                  {"role": "user", "content": A.montar_retorno(reprovada)}]
                    n_correcoes += 1
                    break
            mensagens.append({"role": "assistant", "content": _resposta(certa)})
            shutil.rmtree(pasta, ignore_errors=True)
            feitos += 1
            resumo = {k: v for k, v in fmt.items() if k not in ("fuso", "outros")}
            yield {"messages": mensagens, "correcao": erro,
                   "formato": resumo | {"fuso": fmt["fuso"][0]}}
    log(f"[treino] {feitos} exemplo(s), {n_correcoes} de correção; {descartados} formato(s) "
        "descartado(s) na conferência")


def _valor_do_fuso(fuso: str) -> str:
    """"Etc/GMT+4" -> "UTC-4", que é como se pede ao modelo (na IANA o sinal é ao contrário)."""
    if not fuso.startswith("Etc/GMT"):
        return fuso
    n = int(fuso[len("Etc/GMT"):])
    return f"UTC{'-' if n > 0 else '+'}{abs(n)}"


def resposta_da_pergunta(d: DT.Descricao) -> str:
    itens = {}
    for campo in PE.CAMPOS:
        valor = getattr(d, campo)
        itens[campo] = None if valor is None else {"valor": _valor_do_fuso(valor) if campo == "fuso" else valor,
                                                   "trecho": d.trechos[campo]}
    return f"```json\n{json.dumps(itens, ensure_ascii=False)}\n```"


def _pergunta_errada(rng, certa: str) -> str:
    """Um erro que a conferência da resposta pega: o trecho mudado, um fuso que não existe, o sinal trocado."""
    itens = json.loads(certa.strip("`").removeprefix("json"))
    ditos = [k for k in PE.CAMPOS if itens[k]]
    if not ditos:
        return certa
    alvo = itens[ditos[int(rng.integers(len(ditos)))]]
    erro = int(rng.integers(3))
    if erro == 0 and itens["fuso"]:
        itens["fuso"]["valor"] = "America/Brasilia" if "/" in itens["fuso"]["valor"] else "hora local"
    elif erro == 1 and itens["fuso"] and "UTC-" in itens["fuso"]["valor"]:
        itens["fuso"]["valor"] = itens["fuso"]["valor"].replace("-", "+")
    else:                                             # palavras trocadas em vez de copiadas
        alvo["trecho"] = "o texto diz que " + alvo["trecho"].lower()
    return f"```json\n{json.dumps(itens, ensure_ascii=False)}\n```"


def perguntas(n: int, semente: int, correcoes: float = 0.1, parte: str = "treino", proibidas: frozenset = frozenset()):
    """`n` exemplos da pergunta curta, todos conferidos pelo mesmo código que confere a resposta do modelo."""
    rng, feitos = np.random.default_rng(semente), 0
    while feitos < n:
        d = DT.sortear(rng, parte=parte)
        if PE._plano(d.texto) in proibidas:
            continue
        certa = resposta_da_pergunta(d)
        lido = PE.interpretar(certa, d.texto)
        if lido.problemas and all("em dúvida" in p for p in lido.problemas):
            continue                                  # a dúvida de uma frase pegou a vizinha
        if lido.problemas or any(not PE.iguais(k, lido.dito.get(k), getattr(d, k)) for k in PE.CAMPOS):
            raise ValueError(f"resposta certa recusada: {lido.problemas} | {certa} | {d.texto}")
        mensagens = [{"role": "user", "content": PE.montar(d.texto)}]
        if rng.random() < correcoes:
            errada = _pergunta_errada(rng, certa)
            recusa = PE.interpretar(errada, d.texto)
            if recusa.problemas:
                mensagens += [{"role": "assistant", "content": errada}, {"role": "user", "content": PE.montar_retorno(recusa)}]
        mensagens.append({"role": "assistant", "content": certa})
        feitos += 1
        yield {"messages": mensagens, "tipo": "pergunta", "correcao": len(mensagens) > 2}


# formatos de data que só a validação vê: o treino não pode decorá-los
RESERVADOS = ("matlab", "mes_escrito", "data_e_partes")
RAROS = {"leitura": ("integracao_s", "formato"), "tempo": ("base", "faixa")}      # A.CAMPOS_RAROS


def ficha_de_campo(rng, pasta: Path, rec, const, reservados: bool = False, minutos: int = 240) -> dict | None:
    """Um exemplo de ficha inteira num formato de campo; None se ele não serve para ensinar.

    O gabarito é a ficha que a correção pela física acha, com o fuso e a marca sorteados, e só vale se
    ler exatamente a tabela que gerou os arquivos. Ficam de fora as fichas com campos que o pedido só
    explica quando a proposta já os traz."""
    c = SC.sortear(rng, pasta, minutos=minutos)
    if (c.escolhas["tempo"] in RESERVADOS) != reservados:
        return None
    proposta, notas = deteccao.propor_ficha(c.arquivos, rec)
    ordem = {"dmy": "dia", "mdy": "mes"}.get(c.escolhas["ordem_partes"]) if c.escolhas["tempo"] == "partes" else \
        ("mes" if c.escolhas["data"].startswith("%m") else "dia" if c.escolhas["data"].startswith("%d") else None)
    achada = R.reparar(proposta, c.arquivos, rec, const, ordem=ordem)
    certa = deepcopy(achada[0] if achada else proposta)
    L = certa.get("leitura") or {}
    if any(k in L for k in RAROS["leitura"]) or any(k in (L.get("tempo") or {}) for k in RAROS["tempo"]):
        return None
    L["tempo"].update(fuso=c.fuso, marca=c.marca)
    try:
        t = F.ler(certa, c.arquivos, rec, const)
    except Exception:                                 # noqa: BLE001 - não serve de gabarito
        return None
    if len(t) != len(c.certo) or not (t.index == c.certo.index).all() or not np.allclose(
            t[CONTAGENS].to_numpy(float), c.certo[CONTAGENS].to_numpy(float), equal_nan=True):
        return None
    texto = c.descricao
    if rng.random() < 0.6:                            # o mesmo formato, descrito com outras palavras
        d = DT.sortear(rng, c.fuso, c.marca, com_armadilhas=False, parte="validacao" if reservados else "treino",
                       colunas=c.descricao.split(". ", 1)[-1])
        if d.ordem in (None, ordem):
            texto = d.texto
    pedido = A.montar_pedido(texto, c.arquivos, rec, proposta, notas)
    return {"messages": [{"role": "user", "content": pedido}, {"role": "assistant", "content": _resposta(certa)}],
            "tipo": "campo", "correcao": None, "formato": {"tempo": c.escolhas["tempo"], "sep": c.escolhas["sep"]}}


def _lote_de_campo(args: tuple[int, int, bool]) -> list[dict]:
    n, semente, reservados = args
    rng, const = np.random.default_rng(semente), constantes_rd80()
    rec, feitos = F.receita("rd80", const), []
    with tempfile.TemporaryDirectory() as tmp:
        i = 0
        while len(feitos) < n:
            i += 1
            if i > 60 * n:                            # um defeito no gerador não pode virar laço sem fim
                raise RuntimeError(f"só {len(feitos)} de {n} formatos serviram, em {i - 1} sorteios")
            pasta = Path(tmp) / f"c{i}"
            ex = ficha_de_campo(rng, pasta, rec, const, reservados)
            shutil.rmtree(pasta, ignore_errors=True)
            if ex:
                feitos.append(ex)
    return feitos


def fichas_de_campo(n: int, semente: int, reservados: bool = False, processos: int = 1) -> list[dict]:
    """`n` exemplos, em lotes de sementes próprias: o resultado não depende de quantos processos há."""
    lotes = [(min(20, n - i), semente * 1000 + k, reservados) for k, i in enumerate(range(0, n, 20))]
    if processos <= 1:
        return [ex for lote in lotes for ex in _lote_de_campo(lote)]
    from concurrent.futures import ProcessPoolExecutor
    with ProcessPoolExecutor(processos) as ex:
        return [e for lote in ex.map(_lote_de_campo, lotes) for e in lote]


def frases_da_prova() -> frozenset:
    """As descrições da avaliação, que não podem entrar no treino."""
    arq = Path(__file__).resolve().parents[1] / "benchmarks" / "geracao" / "descricoes.json"
    return frozenset(PE._plano(x["texto"]) for x in json.loads(arq.read_text(encoding="utf-8"))) if arq.exists() else frozenset()


def rodada_3(semente: int = 2027, n_perguntas: int = 2000, n_fichas: int = 500, n_campo: int = 500,
             processos: int = 1, log=print) -> tuple[list[dict], list[dict]]:
    """Os exemplos de treino e os de validação da 3ª rodada."""
    prova = frases_da_prova()
    treino = [*perguntas(n_perguntas, semente, proibidas=prova),
              *({**e, "tipo": "ficha"} for e in exemplos(n_fichas, semente + 1, correcoes=0.1, log=log)),
              *fichas_de_campo(n_campo, semente + 2, processos=processos)]
    validacao = [*perguntas(max(8, n_perguntas // 20), semente + 3, correcoes=0.0, parte="validacao", proibidas=prova),
                 *fichas_de_campo(max(4, n_campo // 12), semente + 4, reservados=True, processos=processos)]
    log(f"[treino] 3ª rodada: {n_perguntas} perguntas curtas, {n_fichas} fichas, {n_campo} fichas de campo; "
        f"{len(validacao)} de validação")
    return treino, validacao


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--n", type=int, default=3000)
    ap.add_argument("--correcoes", type=float, default=0.35,
                    help="fração de exemplos de correção (ficha errada, retorno, ficha certa)")
    ap.add_argument("--semente", type=int, default=2026)
    ap.add_argument("--saida", default="treino/fichas-r2.jsonl")
    ap.add_argument("--rodada", choices=["r2", "r3"], default="r2")
    ap.add_argument("--validacao", default="treino/validacao-r3.jsonl", help="onde gravar a validação (só na r3)")
    ap.add_argument("--perguntas", type=int, default=2000, help="r3: quantas perguntas curtas")
    ap.add_argument("--fichas", type=int, default=500, help="r3: quantas fichas dos formatos simples")
    ap.add_argument("--campo", type=int, default=500, help="r3: quantas fichas dos formatos de campo")
    ap.add_argument("--processos", type=int, default=1, help="r3: processos para as fichas de campo")
    a = ap.parse_args(argv)
    destino = Path(a.saida)
    destino.parent.mkdir(parents=True, exist_ok=True)
    if a.rodada == "r3":
        for arquivo, lista in zip((destino, Path(a.validacao)),
                                  rodada_3(a.semente, a.perguntas, a.fichas, a.campo, a.processos)):
            arquivo.parent.mkdir(parents=True, exist_ok=True)
            arquivo.write_text("".join(json.dumps(ex, ensure_ascii=False) + "\n" for ex in lista), encoding="utf-8")
            print(f"{len(lista)} exemplos em {arquivo}")
        return 0
    with open(destino, "w", encoding="utf-8") as f:
        for ex in exemplos(a.n, a.semente, correcoes=a.correcoes):
            f.write(json.dumps(ex, ensure_ascii=False) + "\n")
    print(f"{a.n} exemplos em {destino}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
