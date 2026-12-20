"""Dados da 2ª rodada de treino do modelo da ficha e os formatos inéditos da avaliação."""
import json
from collections import Counter
from pathlib import Path

import pytest

from geracao_netcdf import bench, treino

FICHAS_INEDITOS = Path(__file__).resolve().parents[1] / "benchmarks" / "geracao" / "fichas_ineditos"


@pytest.fixture(scope="module")
def exemplos():
    return list(treino.exemplos(160, semente=3, n_minutos=90, correcoes=0.4, log=lambda *a: None))


def _ficha(texto):
    return json.loads(texto.strip().removeprefix("```json").removesuffix("```"))


def test_gerador_faz_o_que_o_7b_errava(exemplos):
    # o que derrubou o 7B nos formatos novos: nomes fora da 1ª linha (TOA5), colunas
    # alinhadas com espaços e arquivo sem linha de nomes
    conta = Counter()
    for e in exemplos:
        f, L = e["formato"], _ficha(e["messages"][-1]["content"])["leitura"]
        conta["espacos"] += L["separador"] == "espacos"
        conta["sem_nomes"] += L["linha_dos_nomes"] is None
        conta["nomes_depois"] += bool(L["linha_dos_nomes"])
        conta["unidades"] += L["linhas_depois_dos_nomes"] > 0
        conta["aspas"] += f["aspas"]
        if L["linha_dos_nomes"] is None:            # os nomes que os detectores dão
            assert L["nomes"] == [f"c{i}" for i in range(len(L["nomes"]))]
    assert all(conta[k] >= 8 for k in ("espacos", "sem_nomes", "nomes_depois", "unidades", "aspas")), conta


def test_exemplos_de_correcao(exemplos):
    corr = [e for e in exemplos if e["correcao"]]
    assert 40 <= len(corr) <= 80
    assert {"linha_dos_nomes", "colunas_deslocadas"} <= {e["correcao"] for e in corr}
    for e in corr:
        m = e["messages"]
        assert [x["role"] for x in m] == ["user", "assistant", "user", "assistant"]
        assert m[2]["content"].startswith("A ficha não passou na conferência")
        assert _ficha(m[1]["content"]) != _ficha(m[3]["content"])
    for e in exemplos:
        if not e["correcao"]:
            assert len(e["messages"]) == 2


def test_gerador_nunca_faz_o_que_os_ineditos_tem(exemplos):
    for e in exemplos:
        L = _ficha(e["messages"][-1]["content"])["leitura"]
        assert not any(d in L["tempo"]["formato"] for d in ("%j", "%b", "%y", "%I", "%p"))
        assert L["comentario"] in (None, "#")
        cont = L["colunas"]["contagens"]                      # nunca o diâmetro no nome
        assert not any(n.startswith("D_") for n in ([cont] if isinstance(cont, str) else cont))
        if len(L["tempo"]["colunas"]) == 2:                   # a data sempre antes da hora
            assert L["tempo"]["formato"].index("%d") < L["tempo"]["formato"].index("%H")
        assert "time_utc" not in L["tempo"]["colunas"] or L["tempo"]["formato"] == "ISO8601"
        pedido = e["messages"][0]["content"]
        assert "-04:00" not in pedido and "D_0.359" not in pedido


def test_formatos_ineditos(tmp_path):
    # a ficha certa de cada um dá o gabarito; só os detectores não bastam (precisa do modelo)
    r = bench.rodar(f"roteiro:{FICHAS_INEDITOS}", "ficha", pasta=tmp_path / "a", conjunto="ineditos",
                    max_iteracoes=1, log=lambda *a: None)
    assert r["corretas"] == len(bench.VARIANTES_INEDITAS) == 5
    r = bench.rodar("nenhum", "ficha_sem_modelo", pasta=tmp_path / "b", conjunto="ineditos",
                    log=lambda *a: None)
    certos = {x["variante"] for x in r["linhas"] if x["correto"]}
    assert certos == {"hora_antes_da_data"}, certos
