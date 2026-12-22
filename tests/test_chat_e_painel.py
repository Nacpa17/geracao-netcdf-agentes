"""Chat (contas em Python, com ou sem modelo) e painel, com um livro dos dias pequeno."""
import sys
from pathlib import Path

import pandas as pd
import pytest

from geracao_netcdf import chat_dados as CD
from geracao_netcdf.estado import Estado
from geracao_netcdf.llm import ClienteRoteirizado

HOJE = pd.Timestamp("2026-12-22")


def livro(saida: Path) -> None:
    """RD-80 de 28/11 a 20/12 com 2 mm nos dias pares; o Parsivel² só tem até 05/12."""
    e = Estado(saida)
    for d in pd.date_range("2026-11-28", "2026-12-20"):
        chuva = 2.0 if d.day % 2 == 0 else 0.0
        if d == pd.Timestamp("2026-12-06"):
            chuva = 24.7
        for ap, vale in (("rd80", True), ("parsivel2", d <= pd.Timestamp("2026-12-05"))):
            e.anotar(ap, d, {"passos": 1440, "passos_com_dado": 1440 if vale else 0, "achados": [], "resumo": {
                "chuva_mm": chuva, "intensidade_max_mm_h": chuva * 4, "cobertura": 1.0} if vale else None})
    e.anotar("met_campina", pd.Timestamp("2026-12-06"), {"passos": 1440, "passos_com_dado": 1440, "resumo": {
        "chuva_mm": 28.0, "intensidade_max_mm_h": 90.0, "cobertura": 1.0, "temp_media": 25.4, "temp_min": 22.1,
        "temp_max": 32.2, "umidade_media": 91.0, "pressao_media_hpa": 1003.9}})
    e.salvar()


@pytest.fixture
def ctx(tmp_path):
    livro(tmp_path)
    return CD.contexto(tmp_path, hoje=HOJE)


@pytest.mark.parametrize("pergunta,inicio,fim", [
    ("quanto choveu em 07/12?", "2026-12-07", "2026-12-07"),
    ("chuva em 2024-01-20", "2024-01-20", "2024-01-20"),
    ("choveu em 25/12?", "2025-12-25", "2025-12-25"),                  # ainda não chegou: o ano passado
    ("de 01/12 a 15/12", "2026-12-01", "2026-12-15"),
    ("entre 20/12 e 05/01/2027", "2026-12-20", "2027-01-05"),
    ("de 7 a 12 de dezembro de 2026", "2026-12-07", "2026-12-12"),
    ("no dia 3 de março", "2026-03-03", "2026-03-03"),
    ("em fevereiro de 2024", "2024-02-01", "2024-02-29"),
    ("em dezembro", "2026-12-01", "2026-12-31"),
    ("na semana 50", "2026-12-07", "2026-12-13"),
    ("na semana passada", "2026-12-14", "2026-12-20"),
    ("nos últimos 7 dias", "2026-12-15", "2026-12-21"),
    ("no mês passado", "2026-11-01", "2026-11-30"),
    ("ontem", "2026-12-21", "2026-12-21"),
    ("em 2026", "2026-01-01", "2026-12-31"),
])
def test_periodo_da_pergunta(ctx, pergunta, inicio, fim):
    p = CD.periodo(pergunta, ctx)
    assert (f"{p.inicio:%Y-%m-%d}", f"{p.fim:%Y-%m-%d}") == (inicio, fim)


def test_contas_sem_modelo(ctx):
    r = CD.regras("quanto choveu em dezembro?", ctx)
    # 2 mm em 2, 4, 8, 10, 12, 14, 16, 18 e 20/12, mais 24,7 em 06/12
    assert "RD-80: 42,7 mm em 10 dia(s) de chuva" in r and "com dado em 20 dos 21 dias" in r
    assert "Parsivel²: 4,0 mm" in r and "com dado em 5 dos 21 dias" in r         # o total incompleto diz que é
    assert "RD-80: 06/12/2026, com 24,7 mm" in CD.regras("qual foi o dia mais chuvoso de dezembro?", ctx)
    assert "RD-80: 10 de 20" in CD.regras("quantos dias choveu em dezembro?", ctx)
    assert "22,1" in CD.regras("qual a temperatura em 06/12?", ctx)
    assert "31/02/2026 não existe" in CD.regras("quanto choveu em 31/02?", ctx)
    ontem = CD.regras("choveu ontem?", ctx)
    assert "Não há dado processado em 21/12/2026" in ontem and "em lote" in ontem
    assert CD.regras("qual a cor do céu?", ctx) == CD.AJUDA
    assert CD.regras("quanto choveu?", ctx) == CD.AJUDA                          # não adivinha o período


def test_pergunta_que_continua_a_anterior(ctx):
    conversa = [("user", "quanto choveu em 06/12?"), ("assistant", "...")]
    assert "24,7" not in CD.regras("e em 08/12?", ctx, conversa) and "2,0 mm" in CD.regras("e em 08/12?", ctx, conversa)
    assert "temperatura média 25,4" in CD.regras("e a temperatura?", ctx, conversa)


def test_modelo_recebe_a_conta_e_so_o_periodo(ctx):
    cli = ClienteRoteirizado(["Foram 24,7 mm no RD-80."])
    assert CD.responder("quanto choveu em 06/12?", ctx, cli) == "Foram 24,7 mm no RD-80."
    sistema = cli.chamadas[0][0]["content"]
    assert "Conta pronta: Chuva em 06/12/2026" in sistema and "2026-12-06,rd80,24.7" in sistema
    assert "2026-12-08" not in sistema and len(sistema) < 1800
    # de um ano inteiro vão os totais por mês, e não uma linha por dia
    outubro = pd.DataFrame({"dia": [f"2026-10-{d:02d}" for d in range(1, 32)], "aparelho": "rd80",
                            "chuva_mm": 1.0, "intensidade_max_mm_h": 5.0, "cobertura": 1.0})
    ctx["resumo"] = pd.concat([outubro, ctx["resumo"]], ignore_index=True)
    longo = CD.mensagens("compare os meses de 2026", ctx)[0]["content"]
    assert "Por mês:" in longo and "2026-10,rd80,31.0,31" in longo and "2026-10-07" not in longo
    assert "nenhum dado no período" in CD.mensagens("choveu em 03/03/2025?", ctx)[0]["content"]


def test_modelo_fora_do_ar_ainda_responde(ctx):
    def cai(_):
        raise ConnectionError("recusada")
    r = CD.responder("quanto choveu em 06/12?", ctx, ClienteRoteirizado(cai))
    assert "24,7 mm" in r and "não respondeu" in r
    assert "Não consegui falar com o modelo" in CD.responder("por que chove?", ctx, ClienteRoteirizado(cai))


def test_painel_com_dados(tmp_path):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    livro(tmp_path)
    (tmp_path / "auditoria.json").write_text(
        '{"titulo": "Auditoria", "quando_utc": "2026-12-22 11:00:00", "versao": "x", "ultimo_dado_utc": '
        '{"rd80": "2026-12-22 08:00"}, "ocorrencias": [{"aparelho": "parsivel2", "codigo": "SEM_DADO_NOVO", '
        '"desde": "2026-12-10"}], "achados": [{"aparelho": "parsivel2", "nivel": "alerta", "codigo": '
        '"SEM_DADO_NOVO", "mensagem": "parou", "dia": ""}]}', encoding="utf-8")
    argv = sys.argv
    sys.argv = ["painel_atto.py", "--saida", str(tmp_path)]
    try:
        at = AppTest.from_file(str(Path(CD.__file__).with_name("painel_atto.py")), default_timeout=60).run()
        assert not at.exception
        assert [m.label for m in at.metric] == ["RD-80", "Parsivel²", "estação meteorológica"]
        assert "desde 10/12/2026" in at.error[0].value
        at.chat_input[0].set_value("quanto choveu em 06/12/2026?").run()
        assert not at.exception and any("24,7 mm" in m.value for m in at.markdown)
    finally:
        sys.argv = argv
