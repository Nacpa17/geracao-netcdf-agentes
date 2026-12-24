"""As marcas das contagens do RD-80: botão de teste, ruído e padrão eletrônico. Da regra até o NetCDF, a
rotina, o rastreio, o validador e o que as pessoas leem."""
import gzip
import shutil
import subprocess
import sys
from pathlib import Path

import netCDF4
import numpy as np
import pandas as pd
import pytest

from geracao_netcdf import atto, autoconferencia as AC, chat_dados as CD, relatorio_semanal as RS
from geracao_netcdf.aparelhos import caminho_do_aparelho, carregar
from geracao_netcdf.aparelhos.rd80 import qualidade as Q
from geracao_netcdf.esquema import carregar_constantes, carregar_esquema
from geracao_netcdf.estado import Estado
from geracao_netcdf.gerar import gerar
from geracao_netcdf.validador import validar

PASTA = caminho_do_aparelho("rd80")
PROPOSTA = PASTA / "netCDF_info_proposta_arm.json"
TESTES = carregar_esquema(PROPOSTA).constantes["count_tests"]
PADRAO = [1, 0, 0, 1, 2, 13, 1] + [0] * 12 + [30]
BOTAO = [0, 1, 0, 0, 1, 40, 420, 2] + [0] * 12
GAROA = [80, 3] + [0] * 18


def minutos(**quais) -> np.ndarray:
    """Uma hora seca, com as linhas pedidas: m10=[...] põe a lista no minuto 10."""
    n = np.zeros((60, 20))
    for k, linha in quais.items():
        n[int(k[1:])] = linha
    return n


def chuva(n) -> np.ndarray:
    D = np.array(carregar_constantes(PASTA / "variables_info.json")["drop_mean_diam"])
    return np.pi / 6 * 3.6e-3 / (0.005 * 60) * (n * D**3).sum(axis=1)


def marcas(n) -> dict[str, list[int]]:
    q = Q.marcar(n, chuva(n), TESTES)
    return {k: np.nonzero(q & b)[0].tolist() for k, b in Q.BITS.items()}


def test_cada_marca_no_seu_minuto():
    so_ruido = [4] + [0] * 19
    n = minutos(m5=so_ruido, m20=PADRAO, m21=np.array(PADRAO) * 2, m40=BOTAO, m41=BOTAO)
    assert marcas(n) == {"test_button": [40, 41], "noise": [5], "electronic_pattern": [20, 21]}


def test_chuva_por_perto_muda_a_leitura():
    """A mesma linha, no meio da chuva, é garoa de gotas parecidas (botão) ou fim de chuva (ruído)."""
    chove = [30, 60, 80, 90, 80, 60, 40, 20, 5] + [0] * 11
    assert marcas(minutos(m40=BOTAO, m44=chove))["test_button"] == []
    assert marcas(minutos(m40=BOTAO, m46=chove))["test_button"] == [40]          # a 6 minutos já não conta
    assert marcas(minutos(m30=chove, m33=[9] + [0] * 19))["noise"] == []
    assert marcas(minutos(m30=GAROA))["noise"] == []                                # também há gotas da classe 2


def test_minuto_sem_dado_nao_ganha_marca_e_teste_estranho_e_recusado():
    n = minutos()
    n[7] = np.nan
    assert Q.marcar(n, chuva(n), TESTES).sum() == 0
    assert Q.marcar(n, chuva(n), None).sum() == 0                                   # o esquema do grupo não pede
    with pytest.raises(ValueError, match="outro_teste"):
        Q.marcar(n, chuva(n), {"outro_teste": {}})


def test_o_esquema_descreve_os_bits_que_o_codigo_liga():
    v = carregar_esquema(PROPOSTA).variaveis["qc_number_detected_particles"]
    assert set(TESTES) == set(Q.BITS)
    for nome, bit in Q.BITS.items():
        k = int(np.log2(bit)) + 1
        assert v.atributos[f"bit_{k}_assessment"] in ("Bad", "Indeterminate"), nome
    decisoes = carregar_esquema(PROPOSTA).constantes["decision_bits"]                      # e os dois do que uma pessoa aceitou
    assert (decisoes["bad"], decisoes["suspect"]) == (8, 9) and v.atributos["valid_max"] == 2**9 - 1 and bit == 2**6
    assert [v.atributos[f"bit_{decisoes[k]}_assessment"] for k in ("bad", "suspect")] == ["Bad", "Indeterminate"]


# ---------------------------------------------------------------- no arquivo e na rotina

BRUTO = Path(__file__).resolve().parent / "dados" / "atto" / "RD-20240120-193000.trf"


@pytest.fixture(scope="module")
def com_defeito(tmp_path_factory) -> Path:
    """O trecho real de 20/01/2024, com o padrão eletrônico posto em dois minutos secos."""
    raiz = tmp_path_factory.mktemp("marcas")
    pasta = raiz / "dados" / "JOSS" / "trf"
    pasta.mkdir(parents=True)
    linhas = BRUTO.read_bytes().decode("latin-1").splitlines()
    secos = [i for i, x in enumerate(linhas) if i and x and x.split("\t")[4:24] == ["0"] * 20]
    assert len(secos) >= 2
    for i in secos[:2]:
        c = linhas[i].split("\t")
        c[4:24] = [str(x) for x in PADRAO]
        linhas[i] = "\t".join(c)
    (pasta / BRUTO.name).write_bytes(("\n".join(linhas) + "\n").encode("latin-1"))
    return raiz


def rodar(raiz: Path, saida: Path, *mais) -> int:
    return atto.main(["--de", "2024-01-20", "--aparelhos", "rd80", "--dados", str(raiz / "dados"), "--saida", str(saida),
                      "--sem-baixar", "--sem-figuras", *mais])


def test_rotina_com_a_proposta(com_defeito, tmp_path):
    saida = tmp_path / "saida"
    rodar(com_defeito, saida)
    nc, = (saida / "rd80").glob("*.nc")
    with netCDF4.Dataset(nc) as ds:
        assert ds["qc_number_detected_particles"][:].max() < 16 and "qc_calibration" in ds.variables
        antes = ds["rain_rate"][:].filled(np.nan)
    velho = nc.stat().st_mtime_ns
    rodar(com_defeito, saida)                                          # nada mudou: não refaz
    assert nc.stat().st_mtime_ns == velho
    rodar(com_defeito, saida, "--proposta")                            # trocou de esquema: refaz
    assert nc.stat().st_mtime_ns != velho
    with netCDF4.Dataset(nc) as ds:
        q = ds["qc_number_detected_particles"][:].filled(0)
        assert (q & Q.BITS["electronic_pattern"] > 0).sum() == 2 and "calibration_period" in ds.variables
        assert np.array_equal(antes, ds["rain_rate"][:].filled(np.nan), equal_nan=True)        # a chuva não muda
    assert not validar(nc, PROPOSTA, padrao="arm").problemas

    novo = nc.stat().st_mtime_ns
    rodar(com_defeito, saida, "--proposta")
    assert nc.stat().st_mtime_ns == novo


def test_total_com_e_sem_a_chuva_falsa(com_defeito, tmp_path):
    saida = tmp_path / "saida"
    rodar(com_defeito, saida)
    d = pd.Timestamp("2024-01-20")
    r = Estado(saida).dia("rd80", d)["resumo"]
    assert r["chuva_falsa_mm"] == pytest.approx(2 * 0.485, abs=0.02) and r["chuva_mm"] > r["chuva_falsa_mm"]
    texto = CD.regras("quanto choveu em 20/01/2024?", CD.contexto(saida, hoje=pd.Timestamp("2024-01-22")))
    assert "1,0 mm são falsos, do padrão eletrônico" in texto
    rotulo, dias = RS.semana("2024-W03", pd.Timestamp("2024-01-22"))
    s = RS.resumir(saida, rotulo, dias, ["rd80"], [])
    assert s.chuva_falsa == pytest.approx(0.97, abs=0.03) and "1,0 mm são falsos" in s.texto


def test_o_validador_confere_as_marcas_do_arquivo(com_defeito, tmp_path):
    """Duas regras escritas à parte, a do gerador e a do validador, têm de achar os mesmos minutos."""
    from geracao_netcdf.validacao import agente as AG
    dados, saida = tmp_path / "dados", tmp_path / "saida"
    shutil.copytree(com_defeito / "dados", dados)
    alvo = dados / "Curadoria_Parsivel" / "2024" / "01" / "20" / "parsivel_20240120.txt"
    alvo.parent.mkdir(parents=True)
    alvo.write_bytes(gzip.decompress((BRUTO.parent / "parsivel_20240120_trecho.txt.gz").read_bytes()))
    assert atto.main(["--de", "2024-01-20", "--aparelhos", "rd80", "parsivel2", "--dados", str(dados), "--saida", str(saida),
                      "--sem-baixar", "--sem-figuras", "--proposta"]) == 0
    v = AG.validar(saida, "2024-01-20", "2024-01-20", log=lambda *_: None)
    assert v["produto"]["marcas"] == {"no_arquivo": 2, "so_no_arquivo": 0, "so_no_validador": 0}
    nc, = (saida / "rd80").glob("*.nc")
    with netCDF4.Dataset(nc, "a") as ds:
        q = ds["qc_number_detected_particles"]
        i = int(np.nonzero(q[:].filled(0) & 64)[0][0])
        q[i] = q[i] & ~64
    v = AG.validar(saida, "2024-01-20", "2024-01-20", log=lambda *_: None)
    assert v["produto"]["marcas"] == {"no_arquivo": 1, "so_no_arquivo": 0, "so_no_validador": 1}


def test_aviso_de_ruido_persistente():
    c = carregar_constantes(PASTA / "variables_info.json")
    t = pd.DataFrame(0, index=pd.date_range("2026-05-08", periods=1440, freq="min"), columns=c["drop_col"])
    t.iloc[100:219, 0] = 40
    assert AC.ruido_persistente(t, c) == []                            # 119 minutos: ainda não
    t.iloc[219, 0] = 40
    a, = AC.ruido_persistente(t, c, "2026-05-08")
    assert (a.nivel, a.codigo, a.detalhes["minutos"]) == ("aviso", "RUIDO", 120)
    t.iloc[100:400, 0] = 4                                             # vento: poucas gotas por minuto
    assert AC.ruido_persistente(t, c) == []


def test_instalador_liga_a_proposta_so_na_rotina():
    texto = (Path(__file__).resolve().parents[1] / "implantacao" / "instalar.sh").read_text(encoding="utf-8")
    assert '"--ontem$PROPOSTA"' in texto and '"--semana$PROPOSTA"' in texto
    if shutil.which("bash") and sys.platform != "win32":          # no Windows, "bash" pode ser o WSL sem nada instalado
        subprocess.run(["bash", "-n", str(Path(__file__).resolve().parents[1] / "implantacao" / "instalar.sh")], check=True)


def test_gerar_com_o_esquema_do_grupo_nao_marca_nada(com_defeito, tmp_path):
    bruto = next((com_defeito / "dados").rglob("*.trf"))
    r, = gerar(carregar("rd80"), [bruto], carregar_esquema(PASTA / "netCDF_info.json"),
               carregar_constantes(PASTA / "variables_info.json"), tmp_path, linha_de_comando="pytest")
    with netCDF4.Dataset(r["arquivo"]) as ds:
        assert ds["qc_number_detected_particles"][:].max() < 16
