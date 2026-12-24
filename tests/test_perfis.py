"""O ceilômetro e o radar de chuva, pelos dois agentes. Os brutos são inventados, no formato dos do servidor e com o que se
achou neles: duas cópias de um dia que se completam, registros que o aparelho não avaliou, a janela suja, um feixe inclinado,
o ruído do radar, uma altura com interferência e um receptor parado."""
import json
import shutil
from pathlib import Path

import netCDF4
import numpy as np
import pandas as pd
import pytest

from geracao_netcdf import coleta as C, figuras as F
from geracao_netcdf.aparelhos import carregar
from geracao_netcdf.aparelhos.ceilometro import NIVEIS
from geracao_netcdf.validacao import auditor as AD, fonte as FO, perfis as PF
from tests.test_auditor import desloca, global_, unidade, vezes
from tests.test_auditor_outros import auditar, gerar, mais_um, so, tira_o_bit, troca

DIAS = {"ceilometro": "2026-12-20", "mrr": "2020-10-06"}
RANGE = 14.985 * np.arange(1, NIVEIS + 1)
COS = np.cos(np.radians(25))


# ---------------------------------------------------------------- os brutos inventados

def ceu(n: int = 720, semente: int = 5) -> dict[str, np.ndarray]:
    """Um registro a cada 2 minutos: com uma nuvem, com duas, sem nuvem e sem avaliação, e a janela que vai sujando."""
    r = np.random.default_rng(semente)
    k = np.arange(n)
    cbh = np.full((n, 9), -1)
    cbh[:, 0] = np.where(k % 6 != 5, (2000 + 500 * np.sin(k / 40)).astype(int), -1)
    cbh[k % 10 == 0, 1] = 5200
    nao = (k > 300) & (k < 320)
    cbh[nao] = -2
    tem = cbh >= 0
    v = {"segundo": 4.0 + 120 * k, "cbh": cbh, "cbe": np.where(tem, 13, cbh), "cdp": np.where(tem, 95, cbh), "cde": np.where(tem, 21, cbh),
         "pbl": np.where(np.arange(9) < 1, np.where(nao[:, None], -2, 394), np.where(nao[:, None], -2, -1)), "pbs": np.where(np.arange(9) < 1, np.where(nao[:, None], -2, 3), np.where(nao[:, None], -2, 0)),
         "sci": np.where(nao, -2, np.where(k > 600, 1, 0)), "tcc": np.where(nao, -2, 5), "bcc": np.where(nao, -2, 4), "vor": np.where(nao, -2, np.where(k > 600, 380, -1)),
         "voe": np.where(nao, -2, 0), "mxd": np.where(nao, -2, 3000), "error_ext": np.where(nao, 0x04000001, 0x04000000), "life_time": 46345 + k // 30,
         "state_laser": np.full(n, 100), "state_detector": np.full(n, 100), "state_optics": np.clip(80 - k // 15, 0, 100), "temp_int": 3037 + k % 7, "temp_ext": 2998 + k % 9,
         "temp_det": 3086 + k % 11, "temp_lom": 3071 + k % 5, "laser_pulses": np.where(k % 100 == 0, 75000, 92187), "p_calc": 1347 + k % 13, "nn1": np.full(n, 4758),
         "base": 0.02 + r.random(n) / 100, "stddev": 0.0005 + r.random(n) / 1e4}
    z = RANGE * COS
    sinal = r.normal(0, 2e3, (n, NIVEIS)) + 1.5e5 * np.exp(-z / 900)
    for i in np.flatnonzero(cbh[:, 0] >= 0):                 # o sinal sobe na altura da base, e o range é maior
        sinal[i] += 3e7 * np.exp(-0.5 * ((z - cbh[i, 0] - 45) / 25) ** 2)
    return v | {"beta_raw": sinal.astype("f4")}


INTEIROS = {"cbh": "i2", "cbe": "i2", "cdp": "i2", "cde": "i2", "pbl": "i2", "pbs": "i1", "sci": "i1", "tcc": "i1", "bcc": "i1", "vor": "i2", "voe": "i2", "mxd": "i2", "error_ext": "i4",
            "life_time": "i4", "state_laser": "i1", "state_detector": "i1", "state_optics": "i1", "temp_int": "i2", "temp_ext": "i2", "temp_det": "i2", "temp_lom": "i2",
            "laser_pulses": "i4", "p_calc": "i2", "nn1": "i2", "base": "f4", "stddev": "f4", "beta_raw": "f4"}


def chm15k(caminho: Path, v: dict, dia: str, quais=slice(None), zenite: float = 25.0) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with netCDF4.Dataset(caminho, "w", format="NETCDF3_CLASSIC") as ds:
        ds.setncatts({"title": "CHM15k Nimbus", "source": "CHM160146", "serlom": "TUB170019", "software_version": "15.12.1 2.13 1.040 0", "overlap_file": "TUB170019 (2018-09-13 11:47:12)"})
        for nome, n in (("time", None), ("range", NIVEIS), ("layer", 9)):
            ds.createDimension(nome, n)
        for nome, x in (("zenith", zenite), ("azimuth", 180.0), ("range", RANGE)):
            y = ds.createVariable(nome, "f4", ("range",) if nome == "range" else ())
            y[...] = x
        t = ds.createVariable("time", "f8", ("time",))
        t.units = "seconds since 1904-01-01 00:00:00.000 00:00"
        media = ds.createVariable("average_time", "i4", ("time",))
        fim = (pd.Timestamp(dia) - pd.Timestamp("1904-01-01")).total_seconds() + v["segundo"][quais]
        for nome, tipo in INTEIROS.items():
            x = v[nome][quais]
            y = ds.createVariable(nome, tipo, ("time", *{NIVEIS: ("range",), 9: ("layer",)}.get(x.shape[1] if x.ndim > 1 else 0, ())))
            y[:] = x
        t[:], media[:] = fim, np.full(len(fim), 15000)


def telegramas(v: dict, dia: str) -> bytes:
    """O telegrama estendido, com a soma de conferência do manual."""
    def campo(x, n, nada="NODET"):
        return "-" * n if x == -2 else nada[:n] if x < 0 else f"{x:0{n}d}"
    linhas = []
    for i, s in enumerate(v["segundo"]):
        t = pd.Timestamp(dia) + pd.Timedelta(s, unit="s")
        c = ["X1TA", "8", "015", f"{t:%d.%m.%y}", f"{t:%H:%M:%S}", "9", *(campo(x, 5) for x in v["cbh"][i]), *(campo(x, 5) for x in v["cdp"][i]), campo(v["vor"][i], 5),
             campo(v["mxd"][i], 5), "+120", "m ", campo(v["sci"][i], 2), f"{v['error_ext'][i]:08X}", "16", "CHM160146", *(campo(x, 5) for x in v["cbe"][i]),
             *(campo(x, 4, "NODT") for x in v["cde"][i]), campo(v["voe"][i], 5), "0213", "1040", "OK", *(f"{v[k][i]:04d}" for k in ("temp_ext", "temp_int", "temp_det", "nn1")),
             "0135", f"{v['life_time'][i]:06d}", f"{v['state_optics'][i]:03d}", "06000", f"{v['state_detector'][i]:03d}", f"{v['state_laser'][i]:03d}",
             *(campo(x, 5) for x in v["pbl"][i, :2]), *(campo(x, 1) for x in v["pbs"][i, :2]), campo(v["bcc"][i], 1), campo(v["tcc"][i], 1), ""]
        corpo = ";".join(c).encode()
        linhas.append(corpo + b"%02X" % (-(sum(corpo) + 29) % 256))
    return b"\r\n".join(linhas) + b"\r\n"


def mrr(dia: str, n: int = 420, passo_m: int = 35, vivo: bool = True, semente: int = 7, altitude: int = 0) -> bytes:
    """Minutos seguidos desde as 07:00, com ruído em todas as alturas, interferência em duas, e chuva de 60 a 100."""
    r = np.random.default_rng(semente)
    h = passo_m * np.arange(1.0, 32)
    v = 0.1887 * np.arange(64)
    densidade = 1 + 3.68e-5 * (h + altitude) + 1.71e-9 * (h + altitude)**2
    with np.errstate(divide="ignore", invalid="ignore"):
        d = -np.log((9.65 - v / densidade[:, None]) / 10.3) / 0.6
    d[(d < 0.246) | (d > 5.8) | (v < 0.7)] = np.nan
    tf = np.minimum(1, np.r_[0.0125, 0.0471, 0.1108, np.linspace(0.19, 1, 28)])
    largura = 0.1887 / (6.18 * np.exp(-0.6 * d) * densidade[:, None])
    linha = lambda nome, x, casas, falta=False: (nome.ljust(3) + "".join(" " * 7 if not np.isfinite(y) else f"{y:7.{casas}f}" for y in x)).encode()
    tabela = [linha(f"D{k:02d}", d[:, k], 4) for k in range(64)]
    fora = []
    for i in range(n):
        t = pd.Timestamp(dia) + pd.Timedelta(7 * 60 + i + 1, unit="min") + pd.Timedelta(2, unit="s")
        nd = np.zeros((31, 64))
        if vivo and 60 <= i < 100:
            nd = 8e6 * np.exp(-2.5 * d) * (1 + 0.3 * np.sin(i / 5))
        elif vivo:
            nd[np.arange(31), 10 + r.integers(0, 3, 31)] = r.uniform(5, 40, 31) * (1 + np.arange(31) / 4)
            nd[12:14, 15] = 2e8
        nd = np.where(np.isfinite(d), nd, np.nan)
        m3, m6 = np.nansum(nd * d**3 * largura, axis=1), np.nansum(nd * d**6 * largura, axis=1)
        chuva = 3.6e-6 * np.pi / 6 * np.nansum(nd * d**3 * v * largura, axis=1)
        with np.errstate(divide="ignore", invalid="ignore"):
            dbz = np.where(m6 > 0, 10 * np.log10(m6 / 1000), np.nan)
        pia = np.minimum(0.01 * np.cumsum(chuva) / 10, 9)
        queda = np.where(np.isfinite(dbz), np.nansum(nd * d**6 * v * largura, axis=1) / np.where(m6 > 0, m6, 1), np.nan)
        fora += [f"MRR {t:%y%m%d%H%M%S} UTC AVE    60 STP {passo_m:5d} ASL {altitude:5d} SMP 125e3 SVS 6.0.0.8 DVS 6.10 DSN 0503112712 CC 1441958 MDQ 100 TYP AVE".encode(),
                 linha("H", h, 0), linha("TF", tf, 4), *(linha(f"F{k:02d}", np.where(nd[:, k] > 0, -80 + k / 10, np.nan), 2) for k in range(64)), *tabela,
                 *(linha(f"N{k:02d}", nd[:, k], 2 if np.nanmax(nd, initial=0) < 999 else 0) for k in range(64)), linha("PIA", pia, 3), linha("z", dbz - pia, 2), linha("Z", dbz, 2),
                 linha("RR", chuva, 2), linha("LWC", 1e-6 * np.pi / 6 * m3, 2), linha("W", queda, 2)]
    return b"\r\n".join(fora) + b"\r\n"


@pytest.fixture(scope="module")
def raiz(tmp_path_factory):
    r = tmp_path_factory.mktemp("perfis")
    s = r / "servidor"
    v = ceu()
    pasta = s / "Ceilometer/2026/12"
    # a cópia do computador perdeu um pedaço da tarde, e a da memória do aparelho, o começo do dia
    chm15k(pasta / "20261220_ATTO_CHM160146.nc", v, DIAS["ceilometro"], np.r_[0:400, 500:720])
    chm15k(pasta / "20261220_ATTO_CHM160146_000.nc", v, DIAS["ceilometro"], np.r_[100:720])
    (pasta / "CHM160146_2026-12-20.dat").write_bytes(telegramas(v, DIAS["ceilometro"]))
    (s / "MRR/AveData/202010").mkdir(parents=True)
    (s / "MRR/AveData/202010/1006.ave").write_bytes(mrr(DIAS["mrr"]))
    for ap, dia in DIAS.items():
        gerar(s, r / "nc", ap, dia)
    return r


@pytest.fixture
def pasta(raiz, tmp_path):
    shutil.copytree(raiz / "nc", tmp_path / "nc")
    return tmp_path / "nc"


def valores(nc: Path, *nomes):
    with netCDF4.Dataset(nc) as ds:
        ds.set_auto_mask(False)
        fora = [ds[n][...] for n in nomes]
    return fora if len(fora) > 1 else fora[0]


def anotado(saida: Path, ap: str) -> list[dict]:
    return json.loads((saida / "estado.json").read_text(encoding="utf-8"))["dias"][ap][DIAS[ap]]["achados"]


# ---------------------------------------------------------------- o arquivo certo passa inteiro

@pytest.mark.parametrize("ap", DIAS)
def test_os_dois_agentes_concordam(raiz, pasta, ap):
    p, = auditar(pasta, raiz, ap, DIAS[ap])
    assert p["parecer"] == "confere" and p["avisos"] == [], p
    with netCDF4.Dataset(so(pasta, ap)) as ds:
        assert p["variaveis"] == len(ds.variables)
    assert (p["minutos"], p["contas"], p["bruto"]["arquivos"]) == {"ceilometro": (719, 2, 3), "mrr": (420, 3, 1)}[ap]      # o 1º registro começa na véspera
    assert ("registros de 15 s" in AD.frase(p)) == (ap == "ceilometro")
    assert not [a for a in anotado(pasta, ap) if a["nivel"] == "alerta"], anotado(pasta, ap)


def test_as_duas_copias_do_dia_se_completam(raiz, pasta):
    """Em 01/12/2026, a do computador tinha 31 registros que faltam na do aparelho, e a do aparelho, 281 que faltam na outra."""
    estado = valores(so(pasta, "ceilometro"), "service_code")
    assert (estado != -9999).sum() == 719
    with netCDF4.Dataset(so(pasta, "ceilometro")) as ds:
        assert ds.input_source == "20261220_ATTO_CHM160146.nc, 20261220_ATTO_CHM160146_000.nc"
        limites = ds["time_bounds"][:]
        assert list(limites[7]) == [109.0, 124.0] and ds["time"][7] == 105        # o registro das 00:02:04 é o que começou às 00:01:49


def test_sem_nuvem_nao_e_sem_dado(pasta):
    camadas, base, qc = valores(so(pasta, "ceilometro"), "number_cloud_layers", "cloud_base_height", "qc_cloud_base_height")
    com = valores(so(pasta, "ceilometro"), "service_code") != -9999
    sem_nuvem, nao_olhou = com & (camadas == 0), com & (camadas == -9999)
    assert sem_nuvem.sum() > 90 and nao_olhou.sum() == 19 and (camadas == 2).sum() > 60
    assert (base[sem_nuvem] == -9999).all() and (base[nao_olhou] == -9999).all()
    assert set(np.unique(qc[sem_nuvem][:, 0])) <= {0, 8, 16, 24} and (qc[nao_olhou] == 1).all()


def test_janela_suja_e_chuva_ganham_marca(pasta):
    janela, ceu_, qc, qc_ceu = valores(so(pasta, "ceilometro"), "window_transmission", "sky_condition", "qc_cloud_base_height", "qc_sky_condition")
    olhou = ceu_ != -9999
    suja = olhou & (janela < 50)
    assert suja.sum() > 200 and np.array_equal(qc[:, 0] & 16 > 0, suja) and np.array_equal(qc_ceu & 2 > 0, suja)
    assert np.array_equal(qc[:, 0] & 8 > 0, olhou & (ceu_ > 0)) and (qc[:, 0] & 8 > 0).sum() == 119


def test_a_altura_do_perfil_nao_e_a_distancia(pasta):
    altura, distancia, sinal, base = valores(so(pasta, "ceilometro"), "height", "range", "range_corrected_signal", "cloud_base_height")
    assert altura == pytest.approx(distancia * COS, rel=1e-6) and distancia[-1] - altura[-1] > 1400
    i = np.flatnonzero(base[:, 0] > 0)[::20]
    pico = sinal[i].argmax(axis=1)
    assert np.abs(altura[pico] - base[i, 0]).max() < 90 and np.abs(distancia[pico] - base[i, 0]).min() > 150


def test_o_que_o_ceilometro_avisa(pasta, raiz, tmp_path):
    ditos = [a["mensagem"] for a in anotado(pasta, "ceilometro") if a["codigo"] == "MANUTENCAO"]
    assert any("o detector está fora da temperatura em 100% do dia, de 35 a 36 °C" in x for x in ditos)
    assert any("sinal de desgaste: tem 46368 h" in x for x in ditos) and not any("a janela só" in x for x in ditos)               # a mediana ainda passa de 50%
    with netCDF4.Dataset(so(pasta, "ceilometro")) as ds:
        assert "detector temperature out of range 100% (detector from 35 to 36 degC, set point 25 degC)" in ds.instrument_condition
        assert ds.serial_number.startswith("CHM160146 (") and "TUB170019" in ds.serial_number


def test_ruido_e_interferencia_nao_sao_chuva(pasta):
    chuva, dbz, qc, altura = valores(so(pasta, "mrr"), "rain_rate", "radar_reflectivity", "qc_rain_rate", "range")
    com = np.flatnonzero(qc[:, 0] & 1 == 0)
    choveu = np.zeros(1440, dtype=bool)
    choveu[com[60:100]] = True
    assert len(com) == 420 and not (qc[choveu] & 16).any() and (qc[com][:, :2] & 8 > 0).all() and not (qc[:, 2:] & 8).any()
    seco = np.isin(np.arange(1440), com) & ~choveu
    assert (qc[seco][:, 12:14] & 16 > 0).all() and dbz[seco][:, 12].min() > 25                   # um sinal forte e parado, que não é chuva
    assert (chuva[seco] * (qc[seco] & 48 == 0)).sum() < 0.01 * chuva[choveu].sum()
    assert any("interferência" in a["mensagem"] and "em 2 das 31 alturas (de 455 a 490 m)" in a["mensagem"] for a in anotado(pasta, "mrr"))


def test_radar_parado(raiz, tmp_path):
    """De 09/10/2020 em diante o radar gravou chuva zero todos os dias. Em 08/11/2020 o RD-80 mediu 20 mm."""
    s = tmp_path / "servidor/MRR/AveData/202010"
    s.mkdir(parents=True)
    (s / "1006.ave").write_bytes(mrr(DIAS["mrr"], vivo=False))
    nc = gerar(tmp_path / "servidor", tmp_path / "nc", "mrr", DIAS["mrr"])
    qc, chuva = valores(so(nc, "mrr"), "qc_rain_rate", "rain_rate")
    com = chuva[:, 0] == 0
    assert com.sum() == 420 and (qc[com] & 32 > 0).all()
    assert any("o radar não está medindo" in a["mensagem"] for a in anotado(nc, "mrr"))
    assert auditar(nc, tmp_path, "mrr", DIAS["mrr"])[0]["parecer"] == "confere"


def test_arquivos_sem_a_linha_da_chuva(tmp_path):
    """Os de março de 2020 não trazem RR nem LWC: sem chuva no arquivo não é o mesmo que chuva zero."""
    s = tmp_path / "servidor/MRR/AveData/202003"
    s.mkdir(parents=True)
    (s / "0314.ave").write_bytes(b"\r\n".join(x for x in mrr("2020-03-14", passo_m=200).split(b"\r\n") if x[:3] not in (b"RR ", b"LWC")))
    nc = gerar(tmp_path / "servidor", tmp_path / "nc", "mrr", "2020-03-14")
    qc, qz, chuva, qual = valores(so(nc, "mrr"), "qc_rain_rate", "qc_radar_reflectivity", "rain_rate", "valid_spectra_fraction")
    com = qual > 0
    assert (chuva == -9999).all() and (qc & 1).all() and not (qz[com] & 1).any()
    livro = json.loads((nc / "estado.json").read_text(encoding="utf-8"))["dias"]["mrr"]["2020-03-14"]["achados"]
    assert any("não trazem a chuva" in a["mensagem"] for a in livro)
    assert auditar(nc, tmp_path, "mrr", "2020-03-14")[0]["parecer"] == "confere"


def test_passo_das_alturas_que_muda_no_dia(raiz, tmp_path):
    s = tmp_path / "servidor/MRR/AveData/202010"
    s.mkdir(parents=True)
    de_antes = mrr(DIAS["mrr"], n=60, passo_m=200).replace(b"MRR 20100607", b"MRR 20100605").replace(b"MRR 20100608", b"MRR 20100606")
    (s / "1006.ave").write_bytes(de_antes + mrr(DIAS["mrr"]))
    nc = gerar(tmp_path / "servidor", tmp_path / "nc", "mrr", DIAS["mrr"])
    assert valores(so(nc, "mrr"), "range")[1] == 70 and any("60 registros com o outro passo" in a["mensagem"] for a in anotado(nc, "mrr"))
    assert auditar(nc, tmp_path, "mrr", DIAS["mrr"])[0]["parecer"] == "confere"


def test_tabela_de_diametros_que_muda_no_dia(raiz, tmp_path):
    """Em 13/09/2018 o radar foi ligado com altitude 0, e um minuto depois ela virou 123 m: vale a tabela que durou mais."""
    s = tmp_path / "servidor/MRR/AveData/202010"
    s.mkdir(parents=True)
    a_0, a_123 = mrr(DIAS["mrr"], n=200), mrr(DIAS["mrr"], n=200, altitude=123)
    (s / "1006.ave").write_bytes(b"MRR " + a_0.split(b"MRR ")[1] + b"MRR " + a_123.split(b"MRR ", 2)[2])
    nc = gerar(tmp_path / "servidor", tmp_path / "nc", "mrr", DIAS["mrr"])
    d = valores(so(nc, "mrr"), "drop_diameter")
    com_123 = [float(x) for x in next(x for x in a_123.split(b"\r\n") if x[:3] == b"D20")[3:].split()]
    assert np.allclose(d[:, 20], com_123, atol=1e-6) and not np.allclose(d[:, 20], valores(so(raiz / "nc", "mrr"), "drop_diameter")[:, 20], atol=1e-3)
    avisos = [a["mensagem"] for a in anotado(nc, "mrr")]
    assert any("1 registros usaram outra" in a for a in avisos)
    # a conta do diâmetro precisa da altitude: sem ela, só fechava em 43% das linhas
    assert any("o diâmetro de cada linha é o da velocidade de queda: fecha em 100%" in a for a in avisos)
    assert auditar(nc, tmp_path, "mrr", DIAS["mrr"])[0]["parecer"] == "confere"
    with netCDF4.Dataset(so(nc, "mrr"), "a") as ds:          # no Windows, o auditor não abre um arquivo que ainda está aberto aqui
        assert ds.configured_altitude.startswith("123 m ")
        ds.configured_altitude = ds.configured_altitude.replace("123", "0")
    p, = auditar(nc, tmp_path, "mrr", DIAS["mrr"])
    assert p["parecer"] != "confere" and any("configured_altitude diz 0 m" in x for x in p["problemas"]), p


# ---------------------------------------------------------------- erros postos no arquivo

def base_ao_longo_do_feixe(ds):
    x = ds["cloud_base_height"][:]
    ds["cloud_base_height"][:] = x / COS


def sem_corrigir_a_altura(ds):
    ds["height"][:] = ds["range"][:]


def perfil_um_nivel_acima(ds):
    x = ds["range_corrected_signal"][:]
    ds["range_corrected_signal"][:] = np.roll(x, 1, axis=1)


ERROS = {
    "base ao longo do feixe": ("ceilometro", base_ao_longo_do_feixe, "cloud_base_height difere"),
    "altura sem a inclinação": ("ceilometro", sem_corrigir_a_altura, "a tabela height"),
    "perfil um nível acima": ("ceilometro", perfil_um_nivel_acima, "range_corrected_signal difere"),
    "fim do registro no lugar do começo": ("ceilometro", desloca(1), "difere"),
    "inclinação esquecida": ("ceilometro", lambda ds: ds["zenith_angle"].assignValue(0), "a tabela zenith_angle"),
    "temperaturas trocadas": ("ceilometro", troca("detector_temperature", "external_temperature"), "detector_temperature"),
    "temperatura em kelvin no rótulo": ("ceilometro", unidade("detector_temperature", "K"), "unidade de detector_temperature"),
    "sem a marca da janela": ("ceilometro", tira_o_bit("qc_cloud_base_height", 5), "qc_cloud_base_height"),
    "sem a marca do que não foi avaliado": ("ceilometro", tira_o_bit("qc_aerosol_layer_height", 1), "qc_aerosol_layer_height"),
    "número de camadas": ("ceilometro", mais_um("number_cloud_layers"), "number_cloud_layers"),
    "palavra de estado": ("ceilometro", mais_um("service_code"), "service_code"),
    "outro aparelho": ("ceilometro", global_("serial_number", "CHM999999 (Lufft CHM 15k ceilometer)"), "número de série"),
    "de quanto em quanto tempo": ("ceilometro", global_("sampling_interval", "1 minute"), "sampling_interval"),
    "gotas por metro": ("mrr", vezes("number_density_drops", 1000), "number_density_drops"),
    "gotas por metro, na conta": ("mrr", vezes("number_density_drops", 1000), "a chuva sai do número de gotas"),
    "alturas trocadas": ("mrr", vezes("range", 1.1), "a tabela range"),
    "chuva de outra altura": ("mrr", lambda ds: ds["rain_rate"].__setitem__(slice(None), np.roll(ds["rain_rate"][:], 1, axis=1)), "rain_rate"),
    "sem a marca do ruído": ("mrr", tira_o_bit("qc_radar_reflectivity", 5), "qc_radar_reflectivity"),
    "as duas refletividades trocadas": ("mrr", troca("radar_reflectivity", "radar_reflectivity_attenuated"), "radar_reflectivity"),
    "velocidade de cada linha": ("mrr", vezes("doppler_velocity", 0.95), "a tabela doppler_velocity"),
    "diâmetro de cada linha": ("mrr", vezes("drop_diameter", 1.02), "a tabela drop_diameter"),
    "de quanto é a média": ("mrr", global_("averaging_interval", "10 seconds"), "averaging_interval"),
}


@pytest.mark.parametrize("nome", ERROS)
def test_acha_o_erro_posto_no_arquivo(raiz, pasta, nome):
    ap, estraga, onde = ERROS[nome]
    with netCDF4.Dataset(so(pasta, ap), "a") as ds:
        estraga(ds)
    p, = auditar(pasta, raiz, ap, DIAS[ap])
    assert p["parecer"] == "não confere" and any(onde in x for x in p["problemas"]), p


# ---------------------------------------------------------------- erros postos no programa que gera

def _inicio(m):                                              # tomar a hora do aparelho como a do começo
    M = carregar("ceilometro")
    antes = M._um_arquivo
    m.setattr(M, "_um_arquivo", lambda p: (d := antes(p)) | {"inicio": d["inicio"] + pd.Timedelta(15, unit="s")})


@pytest.mark.parametrize("ap,erro,onde", [
    ("ceilometro", _inicio, "têm dado no arquivo e não no bruto"), ("ceilometro", lambda m: m.setattr(carregar("ceilometro"), "ZERO_C", 0.0) or m.setitem(
        carregar("ceilometro").ESCALARES, "detector_temperature", ("temp_det", 0.1, -273.0)), "detector_temperature"),
    ("mrr", lambda m: m.setattr(carregar("mrr"), "POR_METRO", 1.0), "number_density_drops"), ("mrr", lambda m: m.setattr(carregar("mrr"), "limite_do_ruido", lambda x, *_: np.full(31, -np.inf)), "qc_rain_rate")])
def test_acha_o_erro_posto_no_programa(raiz, tmp_path, monkeypatch, ap, erro, onde):
    with monkeypatch.context() as m:
        erro(m)
        gerar(raiz / "servidor", tmp_path / "nc", ap, DIAS[ap])
    p, = auditar(tmp_path / "nc", raiz, ap, DIAS[ap])
    assert p["parecer"] == "não confere" and any(onde in x for x in p["problemas"]), p


def test_o_mesmo_engano_nos_dois_agentes(raiz, tmp_path):
    """Se os dois lessem a variável errada, refazer daria igual. O telegrama vem por outro caminho, e acusa. Aqui o engano é posto
    no arquivo do aparelho, que os dois leem, e não no telegrama."""
    s = tmp_path / "servidor"
    shutil.copytree(raiz / "servidor/Ceilometer", s / "Ceilometer")
    for p in (s / "Ceilometer/2026/12").glob("*.nc"):
        with netCDF4.Dataset(p, "a") as ds:
            ds.set_auto_maskandscale(False)
            ds["temp_det"][:], ds["temp_ext"][:] = ds["temp_ext"][:], ds["temp_det"][:]
    nc = gerar(s, tmp_path / "nc", "ceilometro", DIAS["ceilometro"])
    p, = auditar(nc, tmp_path, "ceilometro", DIAS["ceilometro"])
    assert p["parecer"] == "não confere" and len(p["problemas"]) == 1 and "o telegrama do próprio aparelho não diz o mesmo" in p["problemas"][0], p


def test_um_telegrama_estragado_nao_conta(raiz):
    linhas = (raiz / "servidor/Ceilometer/2026/12/CHM160146_2026-12-20.dat").read_bytes().split(b"\r\n")
    dia = pd.Timestamp(DIAS["ceilometro"])
    assert len(PF._telegramas(b"\n".join(linhas), dia)) == 720
    linhas[5] = linhas[5].replace(b"3086", b"3096").replace(b"3087", b"3097").replace(b"309", b"319")
    linhas[6] = linhas[6][:80]
    assert len(PF._telegramas(b"\n".join(linhas), dia)) == 718


# ---------------------------------------------------------------- onde estão os arquivos

def test_leitor_de_netcdf_classico(raiz):
    """O auditor lê o arquivo do aparelho byte a byte. Tem de dar o mesmo que a biblioteca."""
    p = raiz / "servidor/Ceilometer/2026/12/20261220_ATTO_CHM160146_000.nc"
    g, v = PF.ler_netcdf3(p.read_bytes())
    with netCDF4.Dataset(p) as ds:
        ds.set_auto_maskandscale(False)
        assert g["source"] == ds.source and set(v) == set(ds.variables)
        assert all(np.array_equal(v[k], ds[k][...]) for k in v)
    with pytest.raises(ValueError):
        PF.ler_netcdf3(b"\x89HDF\r\n")
    g, cortado = PF.ler_netcdf3(p.read_bytes()[:-1000])       # o envio parou no meio do último registro
    assert len(cortado["time"]) == len(v["time"]) - 1


def test_que_arquivos_tem_cada_dia(raiz):
    s = FO.Servidor((raiz / "servidor").as_uri(), tentativas=1)
    dia = pd.Timestamp(DIAS["ceilometro"])
    assert FO.Indice("ceilometro", s.listar("ceilometro", dia)).do_dia(dia) == [
        "2026/12/20261220_ATTO_CHM160146.nc", "2026/12/20261220_ATTO_CHM160146_000.nc", "2026/12/CHM160146_2026-12-20.dat"]
    assert FO.Indice("ceilometro", s.listar("ceilometro", dia)).do_dia(dia - FO.UM_DIA) == []
    # no radar de chuva, o ano só está na pasta
    e = [C.Entrada(n, f"http://x/MRR/AveData/202010/{n}", "", "") for n in ("1005.ave", "1006.ave", "1006_1.ave", "1006.zip", "1007.ave")]
    cfg = C.fonte("mrr")
    assert [x.nome for x in C._escolher(cfg, e, pd.Timestamp("2020-10-06"))] == ["1006.ave", "1006_1.ave"] and not C._escolher(cfg, e, pd.Timestamp("2021-10-06"))
    m = FO.Indice("mrr", ["202010/1005.ave", "202010/1006.ave", "202010/1006_1.ave", "202010/0906.ave"])
    assert m.do_dia(pd.Timestamp("2020-10-06")) == ["202010/1006.ave", "202010/1006_1.ave"]


def test_painel_do_perfil_na_figura(pasta):
    for ap, dia in DIAS.items():
        f = F.dia(pasta, pd.Timestamp(dia), [])
        assert f is not None and f.stat().st_size > 20000


def test_arquivo_que_nao_e_do_ceilometro(tmp_path):
    with netCDF4.Dataset(tmp_path / "x.nc", "w") as ds:
        ds.createDimension("time", 1)
        ds.createVariable("time", "f8", ("time",))
    with pytest.raises(ValueError, match="não é um arquivo do CHM 15k"):
        carregar("ceilometro").ler([tmp_path / "x.nc"], {})
    with pytest.raises(ValueError, match="nenhum .nc"):
        carregar("ceilometro").ler([], {})


# ---------------------------------------------------------------- o relógio do ceilômetro em 2021

@pytest.fixture(scope="module")
def ano_2021(tmp_path_factory):
    r = tmp_path_factory.mktemp("relogio")
    pasta = r / "servidor/Ceilometer/2021/09"
    v = ceu()
    chm15k(pasta / "20210911_ATTO_CHM160146_000.nc", v, "2021-09-11", np.r_[0:420])
    depois = ceu(semente=9) | {"life_time": v["life_time"] + 14}
    chm15k(pasta / "20210911_ATTO_CHM160146_001.nc", depois, "2021-09-11")
    chm15k(pasta / "20210912_ATTO_CHM160146_000.nc", depois | {"life_time": v["life_time"] + 60}, "2021-09-12")
    gerar(r / "servidor", r / "nc", "ceilometro", "2021-09-11", "2021-09-12")
    return r


def test_dia_em_que_o_relogio_voltou(ano_2021):
    """Em 11/09/2021 um arquivo vai até as 13:58 e o outro começa de novo às 00:00, com 14 h a mais no horímetro do laser."""
    f = next((ano_2021 / "nc/ceilometro").glob("*20210911*"))
    assert (valores(f, "service_code") != -9999).sum() == 419 and valores(f, "laser_life_time").max() < 46345 + 14
    livro = json.loads((ano_2021 / "nc/estado.json").read_text(encoding="utf-8"))["dias"]["ceilometro"]["2021-09-11"]["achados"]
    assert any("o relógio do aparelho voltou" in a["mensagem"] for a in livro)


def test_relogio_que_salta(tmp_path):
    """Em setembro e outubro de 2021, antes do acerto pela rede, os registros vinham com 1, 21 ou 27 s entre eles: dois disputam o
    mesmo passo, e o primeiro fica no passo em que começou."""
    v = ceu(400)
    v["segundo"] = 3615.0 + np.r_[0, np.cumsum(np.tile([26, 5, 14], 133))]
    chm15k(tmp_path / "servidor/Ceilometer/2021/12/20211220_ATTO_CHM160146.nc", v, "2021-12-20")
    nc = gerar(tmp_path / "servidor", tmp_path / "nc", "ceilometro", "2021-12-20")
    estado, limites, hora = valores(so(nc, "ceilometro"), "service_code", "time_bounds", "time")
    atraso = (limites[:, 0] - hora)[estado != -9999]
    assert (estado != -9999).sum() == 400 and (atraso == 11).sum() == 133      # até o fim do próprio passo, e não só até a metade
    p, = auditar(nc, tmp_path, "ceilometro", "2021-12-20")
    assert p["parecer"] == "confere", p


def test_as_36_horas_estao_ditas_no_arquivo(ano_2021):
    with netCDF4.Dataset(next((ano_2021 / "nc/ceilometro").glob("*20210912*"))) as ds:
        assert ds.clock_offset.startswith("-2160.0 minutes: instrument clock minus UTC") and ds["time"][0] == 0
    assert [p["parecer"] for p in auditar(ano_2021 / "nc", ano_2021, "ceilometro", "2021-09-11", "2021-09-12")] == ["confere", "confere"]
    with netCDF4.Dataset(next((ano_2021 / "nc/ceilometro").glob("*20210912*")), "a") as ds:
        ds.clock_offset = "Not known"
    p = auditar(ano_2021 / "nc", ano_2021, "ceilometro", "2021-09-12")[0]
    assert p["parecer"] == "não confere" and "clock_offset" in p["problemas"][0]
