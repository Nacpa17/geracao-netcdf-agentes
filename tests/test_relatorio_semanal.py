"""Relatório da semana: as datas, os números e o PDF, com o dado público de 20/01/2024."""
import shutil

import pandas as pd
import pytest

from geracao_netcdf import atto, relatorio_semanal as RS
from tests.test_atto import MET, PARSIVEL, RD80

HOJE = pd.Timestamp("2026-12-22 11:00")


def test_semana_iso():
    rotulo, dias = RS.semana(None, HOJE)                   # terça: a última completa é a anterior
    assert rotulo == "2026-W51" and [f"{dias[0]:%d/%m}", f"{dias[-1]:%d/%m}"] == ["14/12", "20/12"]
    assert RS.semana("2026w50", HOJE)[1][0] == pd.Timestamp("2026-12-07")
    rotulo, dias = RS.semana(None, pd.Timestamp("2027-01-04"))        # segunda: a que acabou ontem
    assert rotulo == "2026-W53" and RS.por_extenso(dias) == "28 de dezembro de 2026 a 3 de janeiro de 2027"
    with pytest.raises(ValueError, match="2026-W50"):
        RS.semana("50/2026", HOJE)


@pytest.fixture(scope="module")
def pastas(tmp_path_factory):
    """Só o dia 20/01/2024 (sábado da semana 3), com os trechos de dado real."""
    raiz = tmp_path_factory.mktemp("semana")
    dados = raiz / "dados"
    destino = dados / "Curadoria_Parsivel/2024/01/20/parsivel_20240120.txt"
    for origem, para in ((PARSIVEL, destino), (RD80, dados / "JOSS/trf" / RD80.name),
                         (MET, dados / "EstacaoMet" / MET.name)):
        para.parent.mkdir(parents=True)
        shutil.copy(origem, para)
    return dados, raiz / "saida"


def test_pdf_da_semana(pastas, capsys):
    dados, saida = pastas
    cod = atto.main(["--semana", "2024-W03", "--dados", str(dados), "--saida", str(saida), "--sem-baixar",
                     "--sem-figuras"])
    assert cod == 0
    texto = capsys.readouterr().out
    pdf = saida / "relatorios" / "semana_2024-W03.pdf"
    assert str(pdf) in texto and pdf.read_bytes().startswith(b"%PDF")
    assert pdf.read_bytes().count(b"/Type /Page\n") == 2 or pdf.stat().st_size > 20_000
    assert pdf.with_suffix(".png").stat().st_size > 20_000
    assert "a maior intensidade foi 68 mm/h, em 20/01 às 19:51 UTC" in texto, texto
    assert not (saida / "auditoria.json").exists()          # não troca a auditoria do dia


def test_situacao_de_cada_aparelho(pastas):
    _, saida = pastas
    _, dias = RS.semana("2024-W03", HOJE)
    achados = [atto.AU.Achado("parsivel2", atto.AU.ESPERA, "AGUARDANDO", "", f"{d:%Y-%m-%d}") for d in dias]
    s = RS.resumir(saida, "2024-W03", dias, ["rd80", "parsivel2"], achados)
    assert {a.nome: a.situacao for a in s.aparelhos.values()} == {"rd80": "falhas", "parsivel2": "espera"}
    assert s.aparelhos["rd80"].chuva_dia[0] is None and s.aparelhos["parsivel2"].cobertura[5] > 0
    assert s.aparelhos["rd80"].chuva == pytest.approx(s.aparelhos["parsivel2"].chuva, rel=0.15)
    vazia = RS.resumir(saida, "2024-W10", RS.semana("2024-W10", HOJE)[1], ["rd80"], [])
    assert vazia.aparelhos["rd80"].situacao == "sem_dado" and vazia.texto.startswith("Nenhum aparelho")
