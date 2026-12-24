"""A folha de decisões: vai para as pessoas numa planilha e volta. Nada é decidido por elas."""
import argparse
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

openpyxl = pytest.importorskip("openpyxl")

from geracao_netcdf import painel_atto as PN  # noqa: E402
from geracao_netcdf.validacao import agente as AG, folha as FO, parecer as PC  # noqa: E402

RECS = [{"id": "R000001", "aparelho": "rd80", "de": "2023-09-09 09:35", "ate": "2023-09-18 19:36", "causa": "surto", "eventos": 0, "minutos": 644,
         "mm": 366.11, "mm_dos_outros": 0.0, "o_que_fazer": "marcar os minutos", "motivo": "644 minutos com o padrão eletrônico", "dias": ["2023-09-09"],
         "trechos": [["2023-09-09 09:35", "2023-09-09 10:35"], ["2023-09-18 09:52", "2023-09-18 19:36"]]},
        {"id": "R000002", "aparelho": "met_campina", "de": "2023-12-22 10:01", "ate": "2024-09-13 19:57", "causa": "entupido", "eventos": 153,
         "mm": 24.4, "mm_dos_outros": 1040.5, "o_que_fazer": "não usar", "motivo": "foi o suspeito em 153 eventos"},
        {"id": "R000003", "aparelho": "met_campina", "de": "2024-11-12 15:00", "ate": "2024-11-12 15:01", "causa": "basculadas_sem_chuva", "eventos": 1,
         "mm": 9.4, "mm_dos_outros": 0.0, "o_que_fazer": "marcar as basculadas", "motivo": "registrou 9,4 mm com os disdrômetros secos",
         "trechos": [["2024-11-12 15:00", "2024-11-12 15:01"]]}]


@pytest.fixture
def pasta(tmp_path) -> Path:
    p = tmp_path / "netcdf" / "validacao"
    p.mkdir(parents=True)
    (p / "recomendacoes.json").write_text(json.dumps(RECS), encoding="utf-8")
    meses = [{"aparelho": a, "mes": "2024-01", "parecer": "apto"} for a in ("rd80", "met_campina")]
    (p / "validacao.json").write_text(json.dumps({
        "inventario": {"instrumentos": {"rd80": {"nome": "RD-80"}, "met_campina": {"nome": "pluviômetro da estação"}}}, "periodo": ["2022-12-01", "2026-12-22"],
        "quando_utc": "2026-12-24", "protocolo": {"versao": "1.6"}, "resumo": {"texto": "Foram"}, "parecer": {"meses": meses}}), encoding="utf-8")
    return p


def preencher(arquivo: Path, linhas: dict[str, tuple]) -> None:
    """Como uma pessoa faria no Excel: as três últimas colunas da linha de cada recomendação."""
    livro = openpyxl.load_workbook(arquivo)
    w = livro.active
    topo = next(r for r in range(1, 20) if w.cell(r, 1).value == "Número")
    for r in range(topo + 1, w.max_row + 1):
        for k, v in enumerate(linhas.get(w.cell(r, 1).value, ())):
            w.cell(r, len(FO.COLUNAS) - 2 + k).value = v
    livro.save(arquivo)


def test_ida_e_volta(pasta, tmp_path, capsys):
    saida, x = str(pasta.parent), tmp_path / "folha.xlsx"
    assert AG.main(["--saida", saida, "--folha", str(x)]) == 0
    assert "3 recomendação(ões)" in capsys.readouterr().out
    w = openpyxl.load_workbook(x).active
    assert w.data_validations.dataValidation[0].formula1 == '"aceita,recusada"' and w.freeze_panes == "B7"
    # em branco, não registra nada
    assert AG.main(["--saida", saida, "--importar-folha", str(x)]) == 0
    assert not (pasta / "decisoes.jsonl").exists() and "3 continuam esperando" in capsys.readouterr().out

    preencher(x, {"R000001": ("Aceita", "Fulana de Tal", "energia caiu dia 9"), "R000002": ("aceita", None, None), "R000003": (None, "Beltrano", None)})
    assert AG.main(["--saida", saida, "--importar-folha", str(x)]) == 1           # duas linhas pela metade
    texto = capsys.readouterr()
    assert "1 decisão(ões) registrada(s): R000001" in texto.out
    assert "R000002: falta o nome" in texto.err and "R000003: tem o nome de Beltrano, mas não a resposta" in texto.err
    d = PC.ler_decisoes(pasta)
    assert set(d) == {"R000001"} and (d["R000001"]["resposta"], d["R000001"]["por"], d["R000001"]["nota"]) == ("aceita", "Fulana de Tal", "energia caiu dia 9")

    preencher(x, {"R000002": ("recusada", "Fulana de Tal", ""), "R000003": ("talvez", "Beltrano", None)})
    r = FO.importar(pasta, x)
    assert (r["registradas"], r["ja_estavam"]) == (["R000002"], ["R000001"]) and "talvez" in r["problemas"][0]
    assert len((pasta / "decisoes.jsonl").read_text(encoding="utf-8").splitlines()) == 2        # a repetida não entra de novo
    assert FO.gravar(pasta, x) == 1                                                             # só falta uma


def test_itens_do_arquivo_netcdf(pasta, tmp_path, capsys):
    """A segunda aba não mexe no registro: diz o comando do esquema com os itens que alguém aprovou."""
    x = tmp_path / "folha.xlsx"
    FO.gravar(pasta, x)
    livro = openpyxl.load_workbook(x)
    w = livro["Arquivo NetCDF"]
    assert [w.cell(r, 1).value for r in range(2, w.max_row + 1)] == [i[0] for i in FO.ITENS]
    for r, (resposta, quem) in zip(range(2, 6), (("aprovado", "Fulana"), ("aprovado", None), ("recusado", "Fulana"), ("Aprovado", "Fulana"))):
        w.cell(r, 5).value, w.cell(r, 6).value = resposta, quem
    livro.save(x)
    assert AG.main(["--saida", str(pasta.parent), "--importar-folha", str(x)]) == 0
    texto = capsys.readouterr().out
    assert "aprovados A1, A4" in texto and "--itens A1 A4" in texto and not (pasta / "decisoes.jsonl").exists()


def test_itens_da_folha_sao_os_do_script():
    texto = (Path(__file__).resolve().parents[1] / "scripts" / "esquema_rd80_proposta_arm.py").read_text(encoding="utf-8")
    linha = next(x for x in texto.splitlines() if x.startswith("ITENS = "))
    assert [i[0] for i in FO.ITENS if i[0] != "O"] == json.loads(linha.removeprefix("ITENS = "))


def test_csv_exportado_de_outra_planilha(pasta, tmp_path):
    t = pd.DataFrame(FO.linhas(pasta))
    t.loc[t["Número"] == "R000003", ["Resposta", "Quem decidiu"]] = ["aceita", "Fulana"]
    t.to_csv(tmp_path / "f.csv", index=False, sep=";", encoding="utf-8-sig")
    assert FO.importar(pasta, tmp_path / "f.csv")["registradas"] == ["R000003"]
    (tmp_path / "outra.csv").write_text("a;b\n1;2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="não tem as colunas"):
        FO.importar(pasta, tmp_path / "outra.csv")


def test_recomendacao_que_nao_existe_mais(pasta, tmp_path):
    x = tmp_path / "f.xlsx"
    FO.gravar(pasta, x)
    preencher(x, {"R000001": ("aceita", "Fulana", "")})
    (pasta / "recomendacoes.json").write_text(json.dumps(RECS[1:]), encoding="utf-8")
    r = FO.importar(pasta, x)
    assert not r["registradas"] and "não é uma recomendação da última validação" in r["problemas"][0]


def test_validacao_antiga_nao_diz_os_minutos(pasta, tmp_path):
    """As recomendações de antes da 1.16 só trazem o primeiro e o último minuto. Aceitar uma delas marcaria o que há no meio."""
    (pasta / "recomendacoes.json").write_text(json.dumps([{k: v for k, v in x.items() if k != "trechos"} for x in RECS]), encoding="utf-8")
    x = tmp_path / "f.xlsx"
    FO.gravar(pasta, x)
    preencher(x, {"R000001": ("aceita", "Fulana", ""), "R000002": ("aceita", "Fulana", "")})
    r = FO.importar(pasta, x)
    assert r["registradas"] == ["R000002"] and "não diz os minutos exatos" in r["problemas"][0]          # o entupimento é o período inteiro
    assert PC.ler_decisoes(pasta)["R000002"]["recomendacao"]["trechos"] == [["2023-12-22 10:01", "2024-09-13 19:57"]]


def test_sem_validacao_explica(tmp_path, capsys):
    assert AG.main(["--saida", str(tmp_path), "--folha", str(tmp_path / "f.xlsx")]) == 2
    assert "rode antes o atto-campina-validar" in capsys.readouterr().err


# ---------------------------------------------------------------- o painel só nesta máquina

@pytest.mark.parametrize("argv,ambiente,esperado", [
    ([], {}, ["--server.address", "127.0.0.1"]),
    (["--rede"], {}, ["--server.address", "0.0.0.0"]),
    ([], {"STREAMLIT_SERVER_ADDRESS": "10.0.0.5"}, []),
    (["--porta", "8600"], {}, ["--server.address", "127.0.0.1", "--server.port", "8600"])])
def test_painel_so_nesta_maquina_por_padrao(argv, ambiente, esperado):
    assert PN.opcoes_do_servidor(PN._args(argv), ambiente) == esperado


def test_comando_do_painel_passa_o_endereco(monkeypatch):
    cli = pytest.importorskip("streamlit.web.cli")
    vistos = {}
    monkeypatch.setattr(cli, "main", lambda: vistos.update(argv=list(sys.argv)) or 0)
    monkeypatch.setattr(sys, "argv", ["atto-campina-painel", "--saida", "x"])
    monkeypatch.delenv("STREAMLIT_SERVER_ADDRESS", raising=False)
    with pytest.raises(SystemExit):
        PN.main()
    i = vistos["argv"].index("--server.address")
    assert vistos["argv"][i + 1] == "127.0.0.1" and vistos["argv"][-3:] == ["--", "--saida", "x"] and i < vistos["argv"].index("--")


def test_painel_oferece_a_folha(pasta):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    codigo = f"""
import streamlit as st
from pathlib import Path
from geracao_netcdf import painel_atto as PN
PN._validacao(st, Path({str(pasta.parent)!r}))
"""
    at = AppTest.from_string(codigo, default_timeout=60).run()
    assert not at.exception, at.exception
    assert sum("esperando decisão" in x.label for x in at.expander) == 3
    assert isinstance(PN._args([]), argparse.Namespace)
