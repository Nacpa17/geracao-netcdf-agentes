"""As respostas do 7B treinado, gravadas no SDumont2nd (09/12/2026), refeitas sem o modelo.

Conferem o caminho inteiro (detectores, conferência, física, NetCDF e avaliação) em outra
máquina: no Windows e com outras versões de Python, numpy e pandas o resultado tem de ser o
mesmo do SDumont, formato por formato (7/7 no benchmark, 4/6 nos formatos novos).
"""
from pathlib import Path

import pytest

from geracao_netcdf import bench

RESPOSTAS = Path(__file__).resolve().parents[1] / "benchmarks" / "geracao" / "respostas_ficha-7b"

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
