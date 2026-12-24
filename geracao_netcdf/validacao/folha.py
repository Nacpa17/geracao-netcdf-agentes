"""A folha de decisões: as recomendações da validação numa planilha, para as pessoas do grupo responderem.

    atto-campina-validar --folha decisoes.xlsx               # grava a folha com o que falta decidir
    atto-campina-validar --importar-folha decisoes.xlsx      # registra o que foi preenchido

A folha não decide nada. Só entra no registro a linha com a resposta e o nome de quem decidiu, escritos por
uma pessoa; o resto continua esperando. Importar a mesma folha de novo não repete decisões.

A segunda aba traz as decisões sobre o arquivo NetCDF do RD-80 (docs/decisoes_do_grupo.md). Com elas
respondidas, a importação diz o comando que gera o esquema só com os itens aprovados.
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
COLUNAS_ITENS = ["Item", "Ponto", "Proposta", "O que muda para quem usa", RESPOSTA, QUEM, "Comentário"]
ITENS = [
    ("A1", "data_level", '"b1", só o código', "Um atributo"),
    ("A2", "doi", "Só o número, com a URL em doi_url", "Quem lia a URL em doi passa a ler em doi_url"),
    ("A3", "title", "Incluir um título em inglês (o texto é do grupo)", "Um atributo novo"),
    ("A4", "Tipo do QC e do base_time", "Inteiro de 32 bits", "Só o tipo; os valores são os mesmos"),
    ("A5", "qc_number_detected_particles", 'Manter o nome; long_name "Quality check results"', "Um atributo"),
    ("A6", "qc_calibration", "Renomear para calibration_period", "Quem lê qc_calibration troca o nome"),
    ("A7", "Formato", "NETCDF4_CLASSIC com compressão (precisa do A4)", "Python, MATLAB e ncdump abrem do mesmo jeito"),
    ("A8", "Conventions", '"ARM-1.3 CF-1.8"', "Um atributo"),
    ("O", "Trilha observation_*", "Opção 3: um arquivo a0 por dia, à parte. Senão, opção 1: deixar fora", "Escreva a opção no comentário: 1, 2 ou 3"),
    ("Q1", "Botão TEST do RD-80", 'Bit 5, "Bad", nos minutos com a cara do teste, longe de chuva', "Nenhum minuto de 2020 a 2026; se houve teste, diga as datas"),
    ("Q2", "Ruído na menor classe", 'Bit 6, "Indeterminate"', "3,8% dos minutos de quatro anos, que somam 3,6 mm"),
    ("Q3", "Tempo morto", "Manter o que foi gravado e pôr ao lado as contagens e a chuva corrigidas", "Duas variáveis novas"),
    ("Q4", "Padrão eletrônico, de falha de energia", 'Bit 7, "Bad"', "794 minutos em quatro anos, 458,5 mm de chuva que não houve"),
    ("Q5", "O que uma pessoa aceitou na outra aba", 'Bit 8, "Bad", ou bit 9, "Indeterminate", com o nome de quem decidiu em quality_decisions',
     "Dois bits e um atributo. Sem este item, o que se aceitar sobre o RD-80 não entra no arquivo dele")]
COMO = ["Preencha só as três últimas colunas. Uma linha sem resposta continua esperando decisão.",
        "Resposta: aceita (esses minutos ganham uma marca no NetCDF; o valor medido não muda) ou recusada (o dado vale como está).",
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
        antes = "" if d else PC.ja_dito(x, decisoes)
        fora.append(dict(zip(COLUNAS, [
            x["id"], _maiuscula(nomes.get(x["aparelho"], x["aparelho"])), x["de"], x["ate"], _maiuscula(x["motivo"]) + (f" ({antes}; o problema continuou)" if antes else ""),
            _maiuscula(x["o_que_fazer"]),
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
    y = livro.create_sheet("Arquivo NetCDF")
    y.append(COLUNAS_ITENS)
    for x in ITENS:
        y.append([*x, None, None, None])
    for linha in y.iter_rows():
        for c in linha:
            c.alignment = Alignment(wrap_text=True, vertical="top")
            if c.row == 1:
                c.font, c.fill = Font(bold=True), PatternFill("solid", fgColor="E6E6E6")
            elif c.column >= 5:
                c.fill = PatternFill("solid", fgColor="FFF7DB")
    for i, largura in enumerate((7, 32, 44, 44, 13, 22, 44), 1):
        y.column_dimensions[get_column_letter(i)].width = largura
    lista = DataValidation(type="list", formula1='"aprovado,recusado,conversar"', allow_blank=True, showErrorMessage=True)
    y.add_data_validation(lista)
    lista.add(f"E2:E{len(ITENS) + 1}")
    y.freeze_panes = "B2"
    Path(destino).parent.mkdir(parents=True, exist_ok=True)
    livro.save(destino)
    return len(quais)


def _abas(arquivo: Path) -> dict[str, pd.DataFrame]:
    """As abas de um .xlsx, ou as leituras possíveis de um .csv, tudo como texto."""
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
        return abas
    return pd.read_excel(arquivo, sheet_name=None, header=None, dtype=str, engine="openpyxl")


def _tabela(abas: dict[str, pd.DataFrame], chave: str) -> pd.DataFrame | None:
    """A tabela que tem a coluna `chave`, a resposta e o nome, com o cabeçalho onde ele estiver."""
    for t in abas.values():
        for i in range(min(len(t), 30)):
            nomes = [str(x).strip() for x in t.iloc[i]]
            if chave in nomes and RESPOSTA in nomes and QUEM in nomes:
                dados = t.iloc[i + 1:].set_axis(nomes, axis=1)
                return dados.loc[:, ~dados.columns.duplicated()].fillna("")
    return None


def _itens(abas: dict[str, pd.DataFrame]) -> dict[str, list[str]]:
    """As respostas sobre o arquivo NetCDF que têm nome: {resposta: itens}."""
    t = _tabela(abas, "Item")
    fora: dict[str, list[str]] = {}
    validos = {x[0] for x in ITENS}
    for _, x in (t.iterrows() if t is not None else ()):
        item, resposta = str(x["Item"]).strip().upper(), str(x[RESPOSTA]).strip().lower()
        if item in validos and resposta and str(x[QUEM]).strip():
            fora.setdefault(resposta, []).append(item)
    return fora


def importar(pasta: str | Path, arquivo: str | Path) -> dict:
    """Registra as linhas com resposta e nome. Devolve {registradas, ja_estavam, esperando, problemas, itens}."""
    pasta, arquivo = Path(pasta), Path(arquivo)
    abas = _abas(arquivo)
    t, itens = _tabela(abas, COLUNAS[0]), _itens(abas)
    if t is None and not itens:
        raise ValueError(f"{arquivo.name} não tem as colunas {COLUNAS[0]!r}, {RESPOSTA!r} e {QUEM!r}")
    recs = {r["id"]: r for r in json.loads((pasta / "recomendacoes.json").read_text(encoding="utf-8"))}
    antes = PC.ler_decisoes(pasta)
    r: dict = {"registradas": [], "ja_estavam": [], "esperando": [], "problemas": [], "itens": itens}
    for _, x in (t.iterrows() if t is not None else ()):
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
        elif (d := antes.get(id_)) and (d["resposta"], d["por"], d["nota"]) == (resposta, por, nota) and PC.decisao_de(recs[id_], antes):
            r["ja_estavam"].append(id_)
        else:
            try:
                PC.decidir(pasta, id_, resposta, por, nota)
            except ValueError as e:
                r["problemas"].append(f"{id_}: {e}")
                continue
            r["registradas"].append(id_)
    return r
