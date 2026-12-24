"""Esquema do RD-80 com as propostas para o padrão ARM (docs/decisoes_do_grupo.md),
formato de saída e blocos (chunks) de um dia."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

netCDF4 = pytest.importorskip("netCDF4")

from geracao_netcdf.aparelhos import caminho_do_aparelho, carregar  # noqa: E402
from geracao_netcdf.esquema import carregar_constantes, carregar_esquema  # noqa: E402
from geracao_netcdf.gerar import gerar  # noqa: E402
from geracao_netcdf.validador import validar  # noqa: E402

RAIZ = Path(__file__).resolve().parents[1]
PASTA = caminho_do_aparelho("rd80")
PROPOSTA = PASTA / "netCDF_info_proposta_arm.json"
RENOMEADAS = {"qc_calibration": "calibration_period"}
NOVAS = {"num_drop_dead_time_corrected", "rain_rate_dead_time_corrected"}


@pytest.fixture(scope="module")
def nc_proposta(rd80_brutos, tmp_path_factory) -> list[Path]:
    rel = gerar(carregar("rd80"), rd80_brutos, carregar_esquema(PROPOSTA),
                carregar_constantes(PASTA / "variables_info.json"),
                tmp_path_factory.mktemp("rd80_proposta"), linha_de_comando="pytest")
    return [Path(r["arquivo"]) for r in rel]


def test_proposta_passa_no_padrao_arm_sem_avisos(nc_proposta):
    for arq in nc_proposta:
        res = validar(arq, PROPOSTA, padrao="arm")
        assert not res.erros, res.texto()
        assert not res.avisos, res.texto()


def test_esquema_atual_tem_os_11_avisos_que_a_proposta_resolve(rd80_netcdf):
    res = validar(rd80_netcdf[0], PASTA / "netCDF_info.json", padrao="arm")
    assert not res.erros and len(res.avisos) == 11, res.texto()


def test_proposta_nao_muda_nenhum_valor(nc_proposta, rd80_netcdf):
    assert [p.name for p in nc_proposta] == [p.name for p in rd80_netcdf]
    for novo, atual in zip(nc_proposta, rd80_netcdf):
        with netCDF4.Dataset(atual) as a, netCDF4.Dataset(novo) as b:
            a.set_auto_mask(False)
            b.set_auto_mask(False)
            assert b.data_model == "NETCDF4_CLASSIC"
            assert set(b.variables) == {RENOMEADAS.get(n, n) for n in a.variables} | NOVAS
            for n in a.variables:
                antes, depois = a[n][:], b[RENOMEADAS.get(n, n)][:]
                if n == "qc_number_detected_particles":            # só ganha os bits 5 a 7
                    depois = depois & 15
                assert np.array_equal(antes, depois, equal_nan=True), n
            assert b.data_level == "b1" and b.datastream == "attrd80CA.b1"
            assert b.doi_url.endswith(b.doi) and not b.doi.startswith("http")
            assert b["qc_time"].dtype == np.int32 and b["base_time"].dtype == np.int32


def test_proposta_em_dia_com_o_script(tmp_path):
    saida = tmp_path / "proposta.json"
    subprocess.run([sys.executable, "-I", str(RAIZ / "scripts/esquema_rd80_proposta_arm.py"),
                    str(PASTA / "netCDF_info.json"), str(saida)], check=True,
                   capture_output=True)
    assert json.loads(saida.read_text(encoding="utf-8")) == \
        json.loads(PROPOSTA.read_text(encoding="utf-8"))


def _com_itens(tmp_path, *itens) -> subprocess.CompletedProcess:
    # -X utf8: com -I, o Python do Windows ignora PYTHONUTF8 e escreve os acentos na página de código dele
    return subprocess.run([sys.executable, "-I", "-X", "utf8", str(RAIZ / "scripts/esquema_rd80_proposta_arm.py"), str(PASTA / "netCDF_info.json"),
                           str(tmp_path / "parte.json"), "--itens", *itens], capture_output=True, text=True, encoding="utf-8", check=False)


def test_so_os_itens_aprovados(rd80_brutos, tmp_path):
    """O grupo aprova uma parte: o esquema sai só com ela, e o gerador o usa sem mais nada."""
    assert _com_itens(tmp_path, "A1", "A4", "A5", "A7", "Q4").returncode == 0
    esq = carregar_esquema(tmp_path / "parte.json")
    r = gerar(carregar("rd80"), rd80_brutos, esq, carregar_constantes(PASTA / "variables_info.json"), tmp_path / "nc", linha_de_comando="pytest")
    with netCDF4.Dataset(r[0]["arquivo"]) as ds:
        q = ds["qc_number_detected_particles"]
        assert ds.data_level == "b1" and ds.doi.startswith("https://") and "qc_calibration" in ds.variables and not NOVAS & set(ds.variables)
        assert q.bit_5_description == q.bit_6_description == "Not used." and "power fluctuates" in q.bit_7_description and q.valid_max == 127
    assert not validar(r[0]["arquivo"], tmp_path / "parte.json", padrao="arm").erros
    nada = _com_itens(tmp_path, "A2")
    assert nada.returncode == 0 and not carregar_esquema(tmp_path / "parte.json").constantes
    for itens, motivo in ((["A7"], "depende do A4"), (["Q4"], "precisam do A5"), (["A9"], "invalid choice")):
        r = _com_itens(tmp_path, *itens)
        assert r.returncode == 2 and motivo in r.stderr


def test_formato_classico_recusa_int64(rd80_brutos, tmp_path):
    r = subprocess.run([sys.executable, "-m", "geracao_netcdf.gerar", "--aparelho", "rd80",
                        "--entrada", str(rd80_brutos[0].parent), "--saida", str(tmp_path),
                        "--formato", "NETCDF4_CLASSIC"],
                       cwd=RAIZ, capture_output=True, text=True, timeout=300, check=False)
    assert r.returncode == 2 and "int64" in r.stderr and not list(tmp_path.glob("*.nc"))


def test_proposta_tambem_em_netcdf3(rd80_brutos, tmp_path):
    r = subprocess.run([sys.executable, "-m", "geracao_netcdf.gerar", "--aparelho", "rd80",
                        "--esquema", str(PROPOSTA), "--formato", "NETCDF3_64BIT_OFFSET",
                        "--entrada", str(rd80_brutos[0].parent), "--saida", str(tmp_path)],
                       cwd=RAIZ, capture_output=True, text=True, timeout=300, check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    for arq in tmp_path.glob("*.nc"):
        with netCDF4.Dataset(arq) as nc:
            assert nc.data_model == "NETCDF3_64BIT_OFFSET"
        assert not validar(arq, PROPOSTA, padrao="arm").problemas


def test_um_bloco_por_dia(rd80_netcdf):
    with netCDF4.Dataset(rd80_netcdf[0]) as nc:
        n = len(nc.dimensions["time"])
        assert nc["num_drop"].chunking() == [n, len(nc.dimensions["drop_avg_class"])]
        assert nc["rain_rate"].chunking() == [n]
        assert nc["rain_rate"].filters()["zlib"]
