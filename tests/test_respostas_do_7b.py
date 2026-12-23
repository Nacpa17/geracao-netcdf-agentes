"""As respostas do 7B treinado, gravadas no SDumont2nd (09/12/2026), refeitas sem o modelo.

Conferem o caminho inteiro (detectores, conferência, física, NetCDF e avaliação) em outra
máquina: no Windows e com outras versões de Python, numpy e pandas o resultado tem de ser o
mesmo do SDumont, formato por formato (7/7 no benchmark, 4/6 nos formatos novos).
"""
import importlib.util
import json
from pathlib import Path

import pytest

from geracao_netcdf import agente_ficha as A, bench, ficha as F
from geracao_netcdf.esquema import carregar_constantes, carregar_esquema
from geracao_netcdf.llm import ClienteRoteirizado

RAIZ = Path(__file__).resolve().parents[1]
RESPOSTAS = RAIZ / "benchmarks" / "geracao" / "respostas_ficha-7b"
RODADA_2 = RAIZ / "benchmarks" / "results" / "sdumont_treino_2026-12-20"

# formato -> (correto, tentativas), como no SDumont
ESPERADO = {
    "benchmark": {v: (True, 1) for v in ("original", "ponto_e_virgula", "iso_utc", "hora_local",
                                          "fim_do_intervalo", "colunas_trocadas",
                                          "cabecalho_longo")},
    "novos": {"toa5_campbell": (False, 3), "espacos_sem_cabecalho": (False, 3),
              "epoca_unix": (True, 1), "latin1_acentos": (True, 1),
              "fim_hora_local": (True, 1), "brasilia_ingles": (True, 1)},
}


@pytest.mark.parametrize("conjunto", ["benchmark", "novos"])
def test_respostas_gravadas_do_7b_dao_o_resultado_do_sdumont(conjunto, tmp_path):
    r = bench.rodar(f"roteiro:{RESPOSTAS / conjunto}", "ficha", pasta=tmp_path,
                    max_iteracoes=3, controle=True, conjunto=conjunto, log=lambda *a: None)
    obtido = {x["variante"]: (x["correto"], x["iteracoes"]) for x in r["linhas"]}
    assert obtido == ESPERADO[conjunto], [(x["variante"], x["etapa_final"]) for x in r["linhas"]]


@pytest.fixture(scope="module")
def rodada_2(tmp_path_factory):
    """As respostas da 2ª rodada (20/12/2026), por (modelo, conjunto)."""
    spec = importlib.util.spec_from_file_location("refazer_respostas", RAIZ / "scripts" / "refazer_respostas.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo.extrair(RODADA_2 / "tentativas.tar.gz", tmp_path_factory.mktemp("rodada_2"))


def test_2a_rodada_o_agente_completo_conserta_o_que_o_modelo_errou(rodada_2, tmp_path):
    # sozinho, o modelo da 2ª rodada acerta 2 dos 5 inéditos, como no SDumont
    respostas = rodada_2["ficha-7b-r2", "ineditos"]
    r = bench.rodar(f"roteiro:{respostas}", "ficha", pasta=tmp_path / "so", max_iteracoes=3, conjunto="ineditos",
                    n_minutos=1440, log=lambda *a: None)
    gravado = json.loads((RODADA_2 / "ficha-7b-r2_ineditos_com_controle" / "resumo.json").read_text(encoding="utf-8"))
    assert {x["variante"]: x["correto"] for x in r["linhas"]} == {x["variante"]: x["correto"] for x in gravado["linhas"]}
    assert r["corretas"] == 2
    # no agente completo ele só diz o fuso e a marca, e a leitura do arquivo é do programa: os cinco, já na
    # 1ª tentativa e sem pontos de controle. Só um deles os detectores leem sem a correção pela física
    r = bench.rodar(f"roteiro:{respostas}", "ficha", pasta=tmp_path / "completo", max_iteracoes=3, controle=False,
                    conjunto="ineditos", n_minutos=1440, agente_completo=True, log=lambda *a: None)
    assert [(x["correto"], x["iteracoes"]) for x in r["linhas"]] == [(True, 1)] * 5
    assert sum(x["corrigida_pela_fisica"] for x in r["linhas"]) == 4


def test_o_erro_que_o_7b_base_aprovou_e_corrigido_pela_descricao(rodada_2, tmp_path):
    # sem pontos de controle, ele leu "FIM do minuto" como início: valem as regras, com aviso
    prep = bench.preparar(tmp_path / "p", n_minutos=720, minutos_por_arquivo=720)
    v = "fim_hora_local"
    const = carregar_constantes(prep["constantes"][v])
    respostas = [p.read_text(encoding="utf-8") for p in sorted((rodada_2["7b-base", "novos"] / v).glob("resposta_*.md"))]
    r = A.rodar([Path(a) for a in prep["dados"][v]], F.receita("rd80", const), carregar_esquema(bench.ESQUEMA_RD80),
                const, tmp_path / "s", descricao=bench.VARIANTES_NOVAS[v].descricao,
                cliente=ClienteRoteirizado(respostas), log=lambda *a: None, reparo=True, ler_descricao=True)
    assert r.sucesso and r.iteracoes == 1 and r.ficha["leitura"]["tempo"]["marca"] == "fim"
    assert any("as regras leram fim na descrição, e o modelo leu inicio: valeram as regras" in a for a in r.avisos)
