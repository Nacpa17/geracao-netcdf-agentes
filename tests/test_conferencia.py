"""Detectores e conferência da ficha (sem modelo de linguagem)."""
from pathlib import Path

import pandas as pd
import pytest

from geracao_netcdf import bench
from geracao_netcdf import conferencia as C
from geracao_netcdf import deteccao as D
from geracao_netcdf import ficha as F
from geracao_netcdf.agente import PontoControle
from geracao_netcdf.esquema import carregar_constantes, carregar_esquema

FICHAS = Path(__file__).resolve().parents[1] / "benchmarks" / "geracao" / "fichas"


@pytest.fixture(scope="module")
def prep(tmp_path_factory):
    return bench.preparar(tmp_path_factory.mktemp("bench"), n_minutos=2880,
                          minutos_por_arquivo=1440)


def _arqs(prep, v):
    return [Path(a) for a in prep["dados"][v]]


@pytest.mark.parametrize("variante", list(bench.VARIANTES))
def test_detectores_acham_o_que_o_arquivo_mostra(prep, variante):
    const = carregar_constantes(prep["constantes"][variante])
    prop, notas = D.propor_ficha(_arqs(prep, variante), F.receita("rd80", const))
    certa = F.carregar(FICHAS / f"{variante}.json")["leitura"]
    achada = prop["leitura"]
    if variante == "hora_local":
        # o fuso só está na descrição: os detectores supõem UTC e avisam
        assert achada["tempo"]["fuso"] == "UTC"
        assert any("fuso" in n for n in notas)
        achada["tempo"]["fuso"] = certa["tempo"]["fuso"]
    assert {k: achada.get(k) for k in certa} == certa


@pytest.mark.parametrize("variante", list(bench.VARIANTES))
def test_sem_modelo_com_pontos_de_controle_acerta_os_7(prep, variante, tmp_path):
    const = carregar_constantes(prep["constantes"][variante])
    rec = F.receita("rd80", const)
    prop, _ = D.propor_ficha(_arqs(prep, variante), rec)
    pontos = [PontoControle(**p) for p in prep["pontos_de_controle"]]
    fi, res, ajustes = C.conferir_e_ajustar(prop, _arqs(prep, variante), rec,
                                            carregar_esquema(bench.ESQUEMA_RD80), const,
                                            tmp_path, pontos, log=lambda *a: None)
    assert res.ok, res.texto()
    assert bench.avaliar(res.arquivos, Path(prep["gabarito"]))["correto"]
    assert bool(ajustes) == (variante == "hora_local")


@pytest.mark.parametrize("fuso,desloc,esperado,marca", [
    ("UTC", "-4h", "Etc/GMT+4", "inicio"),          # relógio em hora de Manaus lido como UTC
    ("America/Manaus", "4h", "UTC", "inicio"),       # o contrário
    ("UTC", "60s", "UTC", "fim"),                    # horário do fim lido como início
    ("UTC", "-3h 59min", "Etc/GMT+4", "fim"),        # os dois juntos
])
def test_corrigir_tempo(fuso, desloc, esperado, marca):
    base = {"leitura": {"tempo": {"fuso": fuso, "marca": "inicio"}}}
    nova, motivo = C.corrigir_tempo(base, pd.Timedelta(desloc), 60)
    assert nova["leitura"]["tempo"]["fuso"] == esperado
    assert nova["leitura"]["tempo"]["marca"] == marca and motivo


def test_deslocamento_que_nao_e_fuso_nem_intervalo_nao_vira_ajuste():
    nova, motivo = C.corrigir_tempo({"leitura": {"tempo": {"fuso": "UTC", "marca": "inicio"}}},
                                    pd.Timedelta("7min"), 60)
    assert nova is None and "não" in motivo


def test_coerencia_pega_contagens_trocadas(prep, tmp_path):
    # contagens deslocadas uma classe (n2..n20 + RI no lugar de n1..n20): a prévia pode
    # até passar, mas a taxa de chuva deixa de bater com o RI do aparelho
    const = carregar_constantes(prep["constantes"]["original"])
    fi = F.carregar(FICHAS / "original.json")
    fi["leitura"]["colunas"]["contagens"] = ["n2", "n3", "n4", "n5", "n6", "n7", "n8", "n9",
                                             "n10", "n11", "n12", "n13", "n14", "n15", "n16",
                                             "n17", "n18", "n19", "n20", "n1"]
    res = C.conferir(fi, _arqs(prep, "original"), F.receita("rd80", const),
                     carregar_esquema(bench.ESQUEMA_RD80), const, tmp_path)
    assert not res.ok and res.etapa == "coerencia" and "RI" in res.problemas[0]


def test_previa_pega_dia_e_mes_trocados(prep, tmp_path):
    const = carregar_constantes(prep["constantes"]["cabecalho_longo"])
    fi = F.carregar(FICHAS / "cabecalho_longo.json")
    fi["leitura"]["tempo"]["formato"] = "%m/%d/%Y %H:%M"      # 15/12 vira mês 15: falha
    res = C.conferir(fi, _arqs(prep, "cabecalho_longo"), F.receita("rd80", const),
                     carregar_esquema(bench.ESQUEMA_RD80), const, tmp_path)
    assert not res.ok and res.etapa == "leitura"


def test_sem_pontos_de_controle_avisa_que_fuso_nao_foi_conferido(prep, tmp_path):
    const = carregar_constantes(prep["constantes"]["original"])
    res = C.conferir(F.carregar(FICHAS / "original.json"), _arqs(prep, "original"),
                     F.receita("rd80", const), carregar_esquema(bench.ESQUEMA_RD80), const,
                     tmp_path)
    assert res.ok and any("pontos de controle" in a for a in res.avisos)
