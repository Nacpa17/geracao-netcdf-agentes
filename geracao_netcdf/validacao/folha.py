"""A folha de decisões: as recomendações da validação numa planilha, para as pessoas do grupo responderem.

    atto-campina-validar --folha decisoes.xlsx               # grava a folha com o que falta decidir
    atto-campina-validar --importar-folha decisoes.xlsx      # registra o que foi preenchido

A folha não decide nada. Só entra no registro a linha com a resposta e o nome de quem decidiu, escritos por
uma pessoa; o resto continua esperando. Importar a mesma folha de novo não repete decisões.
"""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path

import pandas as pd

from geracao_netcdf.validacao import parecer as PC

COLUNAS = ["Número", "Instrumento", "De (UTC)", "Até (UTC)", "O que o agente viu", "O que ele propõe",
           "Chuva dele (mm)", "Chuva dos outros (mm)", "Resposta", "Quem decidiu", "Por quê, ou o que diz o caderno de campo"]
RESPOSTA, QUEM, NOTA = COLUNAS[-3:]
LARGURAS = [11, 24, 17, 17, 48, 48, 12, 12, 13, 22, 48]
COMO = ["Preencha só as três últimas colunas. Uma linha sem resposta continua esperando decisão.",
        "Resposta: aceita (o período sai das contas ou ganha a marca proposta) ou recusada (o dado vale como está).",
        "Quem decidiu: nome e sobrenome. Sem o nome, a resposta não é registrada.",
        "Depois: atto-campina-validar --importar-folha com este arquivo."]


def _maiuscula(t: str) -> str:
    return t[:1].upper() + t[1:]


def linhas(pasta: str | Path, nomes: dict[str, str] | None = None) -> list[dict]:
    """Uma linha por recomendação da última validação, com a decisão que já houver."""
    pasta = Path(pasta)
    recs = json.loads((pasta / "recomendacoes.json").read_text(encoding="utf-8"))
    decisoes = PC.ler_decisoes(pasta)
    if nomes is None:
        r = json.loads((pasta / "validacao.json").read_text(encoding="utf-8"))
        nomes = {a: x["nome"] for a, x in r["inventario"]["instrumentos"].items()}
    fora = []
    for x in recs:
        d = PC.decisao_de(x, decisoes)
        fora.append(dict(zip(COLUNAS, [
            x["id"], _maiuscula(nomes.get(x["aparelho"], x["aparelho"])), x["de"], x["ate"], _maiuscula(x["motivo"]), _maiuscula(x["o_que_fazer"]),
            x["mm"], x["mm_dos_outros"] if x["eventos"] else None, d["resposta"] if d else None, d["por"] if d else None, (d["nota"] or None) if d else None])))
    return fora


def gravar(pasta: str | Path, destino: str | Path, so_pendentes: bool = True) -> int:
    """Grava a planilha. Devolve quantas recomendações ela tem."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation
    quais = [x for x in linhas(pasta) if not (so_pendentes and x[RESPOSTA])]
    livro = Workbook()
    w = livro.active
    w.title = "Recomendações"
    for t in COMO:
        w.append([t])
        w.cell(w.max_row, 1).font = Font(italic=True, color="555555")
    w.append([])
    w.append(COLUNAS)
    topo = w.max_row
    for c in w[topo]:
        c.font, c.fill = Font(bold=True), PatternFill("solid", fgColor="E6E6E6")
        c.alignment = Alignment(wrap_text=True, vertical="center")
    for x in quais:
        w.append([x[c] for c in COLUNAS])
        for c in w[w.max_row]:
            c.alignment = Alignment(wrap_text=True, vertical="top")
        for c in w[w.max_row][-3:]:
            c.fill = PatternFill("solid", fgColor="FFF7DB")
    for i, largura in enumerate(LARGURAS, 1):
        w.column_dimensions[get_column_letter(i)].width = largura
    if quais:
        lista = DataValidation(type="list", formula1='"aceita,recusada"', allow_blank=True, showErrorMessage=True)
        w.add_data_validation(lista)
        letra = get_column_letter(COLUNAS.index(RESPOSTA) + 1)
        lista.add(f"{letra}{topo + 1}:{letra}{topo + len(quais)}")
    w.freeze_panes = w.cell(topo + 1, 2)
    w.page_setup.orientation, w.page_setup.fitToWidth, w.page_setup.fitToHeight = "landscape", 1, 0
    w.sheet_properties.pageSetUpPr.fitToPage = True
    w.print_title_rows = f"{topo}:{topo}"
    Path(destino).parent.mkdir(parents=True, exist_ok=True)
    livro.save(destino)
    return len(quais)


def _ler(arquivo: Path) -> pd.DataFrame:
    """A tabela da folha, em .xlsx (de qualquer aba) ou .csv, com o cabeçalho onde ele estiver."""
    if arquivo.suffix.lower() in (".csv", ".txt"):
        dados = arquivo.read_bytes()
        try:
            texto = dados.decode("utf-8-sig")
        except UnicodeDecodeError:                             # o Excel daqui grava em latin-1
            texto = dados.decode("latin-1")
        abas = {}
        for s in (";", ",", "\t"):
            linhas_ = list(csv.reader(io.StringIO(texto), delimiter=s))
            n = max((len(x) for x in linhas_), default=0)
            abas[s] = pd.DataFrame([x + [""] * (n - len(x)) for x in linhas_], dtype=object)
    else:
        abas = pd.read_excel(arquivo, sheet_name=None, header=None, dtype=str, engine="openpyxl")
    for t in abas.values():
        for i in range(min(len(t), 30)):
            nomes = [str(x).strip() for x in t.iloc[i]]
            if COLUNAS[0] in nomes and RESPOSTA in nomes and QUEM in nomes:
                dados = t.iloc[i + 1:].set_axis(nomes, axis=1)
                return dados.loc[:, ~dados.columns.duplicated()].fillna("")
    raise ValueError(f"{arquivo.name} não tem as colunas {COLUNAS[0]!r}, {RESPOSTA!r} e {QUEM!r}")


def importar(pasta: str | Path, arquivo: str | Path) -> dict:
    """Registra as linhas com resposta e nome. Devolve {registradas, ja_estavam, esperando, problemas}."""
    pasta, arquivo = Path(pasta), Path(arquivo)
    t = _ler(arquivo)
    recs = {r["id"]: r for r in json.loads((pasta / "recomendacoes.json").read_text(encoding="utf-8"))}
    antes = PC.ler_decisoes(pasta)
    r: dict = {"registradas": [], "ja_estavam": [], "esperando": [], "problemas": []}
    for _, x in t.iterrows():
        id_, resposta, por = str(x[COLUNAS[0]]).strip().upper(), str(x[RESPOSTA]).strip().lower(), str(x[QUEM]).strip()
        nota = str(x.get(NOTA, "")).strip()
        if not id_:
            continue
        if not resposta and not por:
            r["esperando"].append(id_)
        elif id_ not in recs:
            r["problemas"].append(f"{id_}: não é uma recomendação da última validação")
        elif not resposta:
            r["problemas"].append(f"{id_}: tem o nome de {por}, mas não a resposta")
        elif resposta not in ("aceita", "recusada"):
            r["problemas"].append(f"{id_}: a resposta {resposta!r} não é aceita nem recusada")
        elif not por:
            r["problemas"].append(f"{id_}: falta o nome de quem decidiu")
        elif (d := antes.get(id_)) and (d["resposta"], d["por"], d["nota"]) == (resposta, por, nota):
            r["ja_estavam"].append(id_)
        else:
            PC.decidir(pasta, id_, resposta, por, nota)
            r["registradas"].append(id_)
    return r
