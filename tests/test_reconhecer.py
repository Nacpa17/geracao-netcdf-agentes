"""Aparelhos que o agente nunca viu: formatos inventados aqui, com a física conhecida, para conferir o que sai no NetCDF e não só a ficha."""
import json
from pathlib import Path

import netCDF4
import numpy as np
import pandas as pd
import pytest

from geracao_netcdf import aparelho_novo as AN, ficha as F, fisica_ficha as FF, pergunta_colunas as PC, reconhecer as R, tempo as T
from geracao_netcdf.llm import ClienteRoteirizado

LON = -59.0
QUIETO = dict(log=lambda *_: None)


def clima(passo_s=60, horas=48, inicio="2026-03-02", semente=1):
    """Uma estação num lugar a 59° O, com o relógio em UTC e o horário no FIM do intervalo. T, UR e orvalho fecham a conta."""
    n = int(horas * 3600 / passo_s)
    t = pd.date_range(inicio, periods=n, freq=f"{passo_s}s") + pd.Timedelta(passo_s, "s")
    r = np.random.default_rng(semente)
    dia = np.array([(x.hour + x.minute / 60 + x.second / 3600 - R.meio_dia_solar_utc(x, LON) + 12) % 24 - 12 for x in t])
    sol = np.clip(np.cos(dia / 12 * np.pi), 0, None) ** 1.2
    temp = np.round(24 + 7 * sol + r.normal(0, 0.1, n), 2)
    ur = np.round(np.clip(96 - 38 * sol + r.normal(0, 0.5, n), 5, 100), 1)
    chove = (np.arange(n) % (n // 3) > n // 6) & (r.random(n) < 0.06)
    return pd.DataFrame({"temp": temp, "ur": ur, "orvalho": np.round(R.ponto_de_orvalho(temp, ur), 2), "pres": np.round(1003 + 2 * np.sin(np.arange(n) / 200), 1),
                         "vento": np.round(np.abs(r.normal(2, 0.6, n)), 1), "dir": np.round(r.uniform(0, 359, n)), "chuva": np.where(chove, 0.2, 0.0),
                         "rad": np.round(980 * sol, 1)}, index=t)


def gravar(pasta: Path, nome: str, linhas, codificacao="utf-8") -> Path:
    p = pasta / nome
    p.write_bytes(("\r\n".join(linhas) + "\r\n").encode(codificacao))
    return p


def lido(rel: dict, var: str) -> pd.Series:
    """A variável de todos os NetCDFs, pelo horário."""
    partes = []
    for nc in sorted(rel["netcdfs"]):
        with netCDF4.Dataset(nc) as ds:
            h = pd.Timestamp(int(ds["base_time"][...]), unit="s") + pd.to_timedelta(np.asarray(ds["time"][:], float), unit="s")
            partes.append(pd.Series(np.ma.filled(ds[var][:].astype(float), np.nan), index=h))
    return pd.concat(partes)


def confere(rel: dict, var: str, certo: pd.Series, folga=1e-3, passo_s=60):
    """O que está no NetCDF é o que se pôs no arquivo, no começo de cada intervalo."""
    x = lido(rel, var).reindex(certo.index - pd.Timedelta(passo_s, "s"))
    assert np.nanmax(np.abs(x.to_numpy() - certo.to_numpy())) <= folga, (var, x.head(), certo.head())
    assert np.isfinite(x.to_numpy()).mean() > 0.95


def fichas(pasta: Path) -> tuple[dict, dict]:
    p = next(pasta.glob("aparelho/*"))
    return [json.loads((p / f"ficha_{x}.json").read_text(encoding="utf-8")) for x in ("leitura", "fisica")]


# ---------------------------------------------------------------- o que dá para entregar

def test_estacao_com_estatisticas_e_chuva_acumulada(tmp_path):
    d = clima()
    cab = ";" + ";".join(f"EST ID7 {x}" for x in ("air temperature [°C] Act", "air temperature [°C] Min", "air temperature [°C] Avg", "relative humidity [%] Act", "relative humidity [%] Avg",
                                                  "abs. air pressure [hPa] Avg", "wind speed [m/s] Max", "wind speed [m/s] Avg", "wind direction [°] Act", "wind direction [°] Vct",
                                                  "precipitation absol. [mm] Act", "global radiation [W/m²] Avg"))
    contador = 131.4 + d.chuva.cumsum()
    linhas = [";".join([f"{t:%Y-%m-%d %H:%M:%S}", f"{x.temp + 1}", f"{x.temp - 1}", f"{x.temp}", f"{x.ur - 3}", f"{x.ur}", f"{x.pres}", f"{x.vento + 2}", f"{x.vento}", f"{(x.dir + 40) % 360}", f"{x.dir}", f"{c:.1f}", f"{x.rad}"])
              for (t, x), c in zip(d.iterrows(), contador)]
    linhas[700] = linhas[700].split(";")[0] + ";No answer" * 12
    arq = [gravar(tmp_path, "a.txt", ["WARNING: SOMETHING IS LOCAL ;;;;;;;;;;;;", cab, *linhas[:1000], cab, *linhas[1000:1440]], "latin-1"), gravar(tmp_path, "b.txt", [cab, *linhas[1440:]], "latin-1")]
    rel = AN.rodar("est", arq, tmp_path / "x", **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    L, f = fichas(tmp_path / "x")
    assert L["leitura"]["tempo"]["marca"] == "fim" and isinstance(L["leitura"]["linha_dos_nomes"], str)      # o cabeçalho tem 2 linhas num arquivo e 1 no outro
    d.iloc[700] = np.nan
    for var, col, k in (("temp_mean", "temp", 1), ("rh_mean", "ur", 1), ("atmos_pressure", "pres", 0.1), ("wspd_mean", "vento", 1), ("wdir_mean", "dir", 1), ("down_short_hemisp", "rad", 1)):
        confere(rel, var, d[col] * k)
    assert f["variaveis"]["tbrg_precip_total"]["acumulada"] and lido(rel, "tbrg_precip_total").sum() == pytest.approx(d.chuva.iloc[1:].sum(), abs=0.25)
    assert (lido(rel, "tbrg_precip_rate").sum() / 60) == pytest.approx(lido(rel, "tbrg_precip_total").sum(), rel=1e-4)
    assert any("está certo em UTC" in a for t in rel["tentativas"] for a in t["avisos"])
    assert any("outras estatísticas" in n and "Act" in n for n in rel["notas"])


@pytest.mark.parametrize("cabecalho,valor,descricao", [
    (["%EXPORT Data", "%BEGIN", "# Number #, # Date and Time (UTC) #, # Events (mm) #, # Note #"], '"+0,2"', ""),
    (['"[Unit]"', '"Label","mm"', '"Gain","+0.2"', '"Offset","+0"', '"[Reading]"', "# ID #,# Date and Time #,# Events (State) #,# Note #"], '"+1"', ""),
    (["# ID #,# Date and Time #,# Events (State) #,# Note #"], '"+1"', "uma linha por basculada de 0,2 mm")])
def test_registrador_de_eventos_soma_por_minuto(tmp_path, cabecalho, valor, descricao):
    r = np.random.default_rng(3)
    t = pd.DatetimeIndex(sorted(pd.Timestamp("2026-01-10 03:00") + pd.to_timedelta(r.integers(0, 5 * 86400 // 7, 400) * 7, unit="s")))
    p = gravar(tmp_path, "ev.csv", [*cabecalho, *[f'"{k}","{x:%Y-%m-%d %H:%M:%S}",{valor},""' for k, x in enumerate(t)], '"[End]"'])
    rel = AN.rodar("ev", [p], tmp_path / "x", descricao, **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    x, quer = lido(rel, "tbrg_precip_total"), pd.Series(0.2, index=t.floor("min")).groupby(level=0).sum()
    assert np.allclose(x.reindex(quer.index), quer) and x.sum() == pytest.approx(80.0, rel=1e-5)
    dentro = x[(x.index >= quer.index[0]) & (x.index <= quer.index[-1])]
    assert dentro.notna().all() and (dentro == 0).sum() == len(dentro) - len(quer) and x.drop(dentro.index).isna().all()
    with netCDF4.Dataset(rel["netcdfs"][1]) as ds:
        assert ds["tbrg_precip_total"].cell_methods == "time: sum" and "tbrg_precip_total_std" not in ds.variables and "events" in ds["number_samples"].long_name


def test_evento_sem_o_tamanho_da_bascula_pergunta(tmp_path):
    t = pd.date_range("2026-01-10", periods=60, freq="137s")
    p = gravar(tmp_path, "ev.csv", ["# ID #,# Date and Time #,# Events (State) #", *[f"{k},{x + pd.Timedelta(k % 11, 's'):%Y-%m-%d %H:%M:%S},1" for k, x in enumerate(t)]])
    rel = AN.rodar("ev", [p], tmp_path / "x", **QUIETO)
    assert not rel["aprovado"] and "quantos mm vale cada um" in rel["tentativas"][0]["problemas"][0]


def test_registrador_americano_em_fahrenheit_e_polegadas(tmp_path):
    d = clima(600, 72)
    local = d.index - pd.Timedelta(7, "h")
    sn = "(LGR S/N: 1034, SEN S/N: 88)"
    cab = ['"Plot Title: quintal"', f'"#","Date Time, GMT-07:00","Temp, °F {sn}","RH, % {sn}","Rain, in {sn}","Coupler Attached {sn}","End Of File {sn}"']
    linhas = [f'{k},{t:%m/%d/%y %I:%M:%S %p},{x.temp * 1.8 + 32:.3f},{x.ur},{x.chuva / 25.4:.6f},,' for k, (t, (_, x)) in enumerate(zip(local, d.iterrows()))]
    linhas.append(f"{len(d)},{local[-1] + pd.Timedelta(131, 's'):%m/%d/%y %I:%M:%S %p},,,,Logged,Logged")
    rel = AN.rodar("quintal", [gravar(tmp_path, "h.csv", ["\ufeff" + cab[0], cab[1], *linhas])], tmp_path / "x", "o horário marca o fim do intervalo", **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    L, f = fichas(tmp_path / "x")
    assert L["leitura"]["tempo"]["fuso"] == "Etc/GMT+7" and f["variaveis"]["temp_mean"]["de"] == "degF" and f["passo_s"] == 600
    confere(rel, "temp_mean", d.temp, 0.01, 600)
    confere(rel, "tbrg_precip_total", d.chuva, 0.001, 600)


def test_nomes_em_duas_linhas_rumo_e_hora_com_a_e_p(tmp_path):
    d = clima(1800, 24 * 20)
    rosa = [r for r in FF.RUMOS if "O" not in r]
    d["dir"] = (d.dir // 22.5 * 22.5) % 360
    cab = ["\t".join(["", "", "Temp", "Hi", "Low", "Out", "Wind", "Wind", "Hi", "", "", ""]), "\t".join(["Date", "Time", "Out", "Temp", "Temp", "Hum", "Speed", "Dir", "Speed", "Bar", "Rain", "Rain Rate"])]
    def hora(t):
        return f"{(t.hour % 12) or 12}:{t.minute:02d}{'p' if t.hour >= 12 else 'a'}"
    linhas = ["\t".join([f"{t.month}/{t.day}/{t:%y}", hora(t), f"{x.temp}", f"{x.temp + 1}", f"{x.temp - 1}", f"{x.ur:.0f}", f"{x.vento}", "---" if x.vento < 0.9 else rosa[int(x.dir / 22.5)], f"{x.vento + 3}", f"{x.pres}", f"{x.chuva}",
                         f"{x.chuva * 2}"]) for t, x in d.iterrows()]
    rel = AN.rodar("duas", [gravar(tmp_path, "d.txt", [*cab, *linhas])], tmp_path / "x", "relógio em UTC; o horário marca o fim do intervalo", **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    L, f = fichas(tmp_path / "x")
    v = f["variaveis"]
    assert v["temp_mean"]["coluna"] == "Temp Out" and v["rh_mean"]["coluna"] == "Out Hum" and v["wdir_mean"]["operacao"] == "rumo", v
    confere(rel, "temp_mean", d.temp, 1e-3, 1800)
    confere(rel, "atmos_pressure", d.pres * 0.1, 1e-3, 1800)
    com_vento = d.vento >= 0.9
    confere(rel, "wdir_mean", d.dir[com_vento], 1e-3, 1800)
    assert any(n.startswith("UNIDADE SUPOSTA") and "temp_mean em degC" in n for n in rel["notas"])
    with netCDF4.Dataset(rel["netcdfs"][0]) as ds:
        assert "degC assumed" in ds["temp_mean"].comment


def test_horaria_com_energia_virgula_e_lugar_no_cabecalho(tmp_path):
    d = clima(3600, 24 * 12)
    cab = ["REGIAO:;N", "ESTACAO:;INVENTADA", "LATITUDE:;-3,1", "LONGITUDE:;-59,0", "ALTITUDE:;61,25",
           "Data;Hora UTC;PRECIPITAÇÃO TOTAL, HORÁRIO (mm);PRESSAO ATMOSFERICA AO NIVEL DA ESTACAO, HORARIA (mB);RADIACAO GLOBAL (Kj/m²);TEMPERATURA DO AR - BULBO SECO, HORARIA (°C);"
           "TEMPERATURA DO PONTO DE ORVALHO (°C);TEMPERATURA MÁXIMA NA HORA ANT. (AUT) (°C);UMIDADE RELATIVA DO AR, HORARIA (%);VENTO, DIREÇÃO HORARIA (gr) (° (gr));VENTO, VELOCIDADE HORARIA (m/s);"]
    br = lambda x: f"{x:g}".replace(".", ",")
    linhas = [";".join([f"{t:%Y/%m/%d}", f"{t:%H%M} UTC", br(x.chuva), br(x.pres), br(x.rad * 3.6) if x.rad else "-9999", br(x.temp), br(x.orvalho), br(x.temp + 1), br(x.ur), br(x.dir), br(x.vento), ""]) for t, x in d.iterrows()]
    rel = AN.rodar("horaria", [gravar(tmp_path, "INV_2026.CSV", [*cab, *linhas], "latin-1")], tmp_path / "x", "o horário marca o fim da hora", **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    _, f = fichas(tmp_path / "x")
    assert f["variaveis"]["down_short_hemisp"]["operacao"] == "taxa" and f["variaveis"]["down_short_hemisp"]["de"] == "kJ/m^2"
    assert "temperatura_maxima_na_hora_ant_aut" in f["variaveis"]
    for var, col, k in (("temp_mean", "temp", 1), ("dew_point_mean", "orvalho", 1), ("atmos_pressure", "pres", 0.1), ("wdir_mean", "dir", 1), ("tbrg_precip_total", "chuva", 1)):
        confere(rel, var, d[col] * k, 1e-2, 3600)
    confere(rel, "down_short_hemisp", d.rad[d.rad > 0], 0.05, 3600)
    with netCDF4.Dataset(rel["netcdfs"][0]) as ds:
        assert float(ds["lat"][...]) == pytest.approx(-3.1) and float(ds["alt"][...]) == pytest.approx(61.25)
        assert ds.getncattr("sampling_interval") == "60 minutes"


def test_codigos_de_falta_por_coluna_e_data_em_cinco_colunas(tmp_path):
    d = clima(600, 72)
    d["ur"] = np.where(np.arange(len(d)) % 7 == 0, 99.0, d.ur)
    cab = ["#YY  MM DD hh mm WDIR WSPD GST  PRES  ATMP   RH", "#yr  mo dy hr mn degT m/s  m/s   hPa   degC    %"]
    falta = np.arange(len(d)) % 40 == 5
    linhas = [f"{t:%Y %m %d %H %M} {999 if g else int(x.dir):3d} {99.0 if g else x.vento:4.1f} 99.0 {9999.0 if g else x.pres:6.1f} {999.0 if g else x.temp:5.1f} {x.ur:5.1f}" for (t, x), g in zip(d.iterrows(), falta)]
    rel = AN.rodar("boia", [gravar(tmp_path, "b.txt", [*cab, *linhas])], tmp_path / "x", "UTC, fim do intervalo", **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    _, f = fichas(tmp_path / "x")
    v = f["variaveis"]
    assert v["temp_mean"]["ausentes"] == [999.0] and v["wspd_mean"]["ausentes"] == [99.0] and "ausentes" not in v["rh_mean"]          # 99 % é umidade
    d.loc[falta, ["dir", "vento", "pres", "temp"]] = np.nan
    confere(rel, "rh_mean", d.ur, 1e-3, 600)
    confere(rel, "temp_mean", d.temp[~falta].map(lambda x: float(f"{x:.1f}")), 1e-3, 600)
    assert lido(rel, "wspd_mean").reindex(d.index[falta] - pd.Timedelta(600, "s")).isna().all()


@pytest.mark.parametrize("nome,cab,frente,atras", [("sobra", "time;temp (°C);rh (%)", "", ";"), ("contador", "time;temp (°C);rh (%)", "{k};", ""), ("sobra_nos_nomes", "time;temp (°C);rh (%);", "", "")])
def test_cabecalho_com_um_campo_a_menos_ou_a_mais(tmp_path, nome, cab, frente, atras):
    d = clima(300, 30)
    linhas = [f"{frente.format(k=k)}{t:%Y-%m-%d %H:%M:%S};{x.temp};{x.ur}{atras}" for k, (t, x) in enumerate(d.iterrows(), 1)]
    rel = AN.rodar(nome, [gravar(tmp_path, "s.csv", [cab, *linhas])], tmp_path / "x", "UTC; marca o fim do intervalo", **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    confere(rel, "temp_mean", d.temp, 1e-3, 300)
    confere(rel, "rh_mean", d.ur, 1e-3, 300)


def test_calor_latente_e_onda_longa_nao_sao_lugar(tmp_path):
    d = clima(1800, 72)
    p = gravar(tmp_path, "f.csv", ["time,temp (°C),Latent heat,Long wave,Boundary layer height (m)", *[f"{t:%Y-%m-%d %H:%M:%S},{x.temp},{x.rad / 3:.1f},{300 + x.vento},{200 + x.rad}" for t, x in d.iterrows()]])
    rel = AN.rodar("fluxo", [p], tmp_path / "x", "UTC; marca o fim do intervalo", **QUIETO)
    assert rel["aprovado"] and "boundary_layer_height" in fichas(tmp_path / "x")[1]["variaveis"]


def test_do_mais_novo_para_o_mais_velho(tmp_path):
    d = clima(300, 30)
    linhas = [f"{t:%Y-%m-%d %H:%M:%S},{x.temp},{x.ur}" for t, x in d[::-1].iterrows()]
    rel = AN.rodar("volta", [gravar(tmp_path, "v.csv", ["time,Temperature_C,Humidity_%", *linhas])], tmp_path / "x", "UTC; marca o fim", **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    confere(rel, "temp_mean", d.temp, 1e-3, 300)


def test_segundos_desde_1970_dizem_o_fuso(tmp_path):
    d = clima(300, 30)
    linhas = [f"{t - pd.Timedelta(4, 'h'):%Y-%m-%d %H:%M:%S},{int(t.timestamp())},{x.temp}" for t, x in d.iterrows()]
    rel = AN.rodar("epoca", [gravar(tmp_path, "e.csv", ["local,created,temperature (°C)", *linhas])], tmp_path / "x", "marca o fim", **QUIETO)
    L, _ = fichas(tmp_path / "x")
    assert rel["aprovado"] and L["leitura"]["tempo"]["fuso"] == "Etc/GMT+4" and any("1970" in n for n in rel["notas"])
    confere(rel, "temp_mean", d.temp, 1e-3, 300)


@pytest.mark.parametrize("atraso,fuso", [(0, "UTC"), (-4, "Etc/GMT+4"), (3, "Etc/GMT-3")])
def test_o_sol_diz_o_fuso(tmp_path, atraso, fuso):
    d = clima(300, 72)
    linhas = [f"{t + pd.Timedelta(atraso, 'h'):%Y-%m-%d %H:%M:%S},{x.temp},{x.rad}" for t, x in d.iterrows()]
    p = gravar(tmp_path, "s.csv", ["time,temperature (°C),solar radiation (W/m2)", *linhas])
    rel = AN.rodar("sol", [p], tmp_path / "x", **QUIETO)
    L, _ = fichas(tmp_path / "x")
    assert rel["aprovado"] and L["leitura"]["tempo"]["fuso"] == fuso
    # dito o contrário do que o sol mostra, reprova em vez de escolher
    rel = AN.rodar("sol", [p], tmp_path / "y", descricao=f"relógio em UTC{(atraso + 6):+d}", **QUIETO)
    assert not rel["aprovado"] and "pelo sol" in rel["tentativas"][0]["problemas"][0]


def test_sem_unidade_o_orvalho_diz_que_e_fahrenheit(tmp_path):
    d = clima(300, 30)
    p = gravar(tmp_path, "f.csv", ["time,Temp,RH,Dew Point", *[f"{t:%Y-%m-%d %H:%M:%S},{x.temp * 1.8 + 32:.2f},{x.ur},{x.orvalho * 1.8 + 32:.2f}" for t, x in d.iterrows()]])
    rel = AN.rodar("orv", [p], tmp_path / "x", "UTC; fim do intervalo", **QUIETO)
    assert rel["aprovado"] and any("ponto de orvalho" in n for n in rel["notas"]), rel["notas"]
    confere(rel, "temp_mean", d.temp, 0.01, 300)
    # sem o orvalho para tirar a dúvida, 75 graus não viram Celsius: pergunta
    p = gravar(tmp_path, "g.csv", ["time,Temp,RH", *[f"{t:%Y-%m-%d %H:%M:%S},{x.temp * 1.8 + 32:.2f},{x.ur}" for t, x in d.iterrows()]])
    rel = AN.rodar("orv", [p], tmp_path / "y", "UTC; fim do intervalo", **QUIETO)
    assert "temp_mean" not in fichas(tmp_path / "y")[1]["variaveis"] and any("pode ser °F" in n for n in rel["notas"])
    rel = AN.rodar("orv", [p], tmp_path / "z", "UTC; fim do intervalo; temperatura em °F", **QUIETO)
    confere(rel, "temp_mean", d.temp, 0.01, 300)


def test_dez_segundos_a_chuva_soma_e_a_temperatura_faz_media(tmp_path):
    d = clima(10, 6)
    p = gravar(tmp_path, "r.csv", ["time,temperature (°C),rain (mm)", *[f"{t:%Y-%m-%d %H:%M:%S},{x.temp},{x.chuva}" for t, x in d.iterrows()]])
    rel = AN.rodar("rapido", [p], tmp_path / "x", "UTC; marca o fim", **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    minuto = (d.index - pd.Timedelta(10, "s")).floor("min")
    assert np.allclose(lido(rel, "tbrg_precip_total").dropna(), d.chuva.groupby(minuto).sum(), atol=1e-5)
    assert np.allclose(lido(rel, "tbrg_precip_rate").dropna(), d.chuva.groupby(minuto).sum() * 60, atol=1e-3)
    assert np.allclose(lido(rel, "temp_mean").dropna(), d.temp.groupby(minuto).mean(), atol=1e-4)


def test_arquivo_sem_nomes_pede_e_aceita_os_nomes(tmp_path):
    d = clima(120, 48)
    canais = [int(1000 + 10 * k) for k in range(4)]
    linhas = [f'"{t:%d-%b-%y}","{t:%H:%M}",' + ", ".join(f"{c + x.dir:.0f}" for c in canais) + f", {x.vento:.1f}, .5937" for t, x in d.iterrows()]
    p = gravar(tmp_path, "BC.CSV", [x.lower() for x in linhas])
    rel = AN.rodar("etal", [p], tmp_path / "x", **QUIETO)
    assert not rel["aprovado"] and "--nomes" in rel["tentativas"][0]["problemas"][0]
    nomes = "data, hora, BC 370 nm (ng/m3), BC 470 nm (ng/m3), BC 660 nm (ng/m3), BC 880 nm (ng/m3), vazao (L/min), sz"
    for k, args in enumerate((dict(nomes=nomes), dict(descricao=f"Etalômetro. Relógio em UTC. Colunas: {nomes}."))):
        rel = AN.rodar("etal", [p], tmp_path / f"y{k}", **args, **QUIETO)
        assert rel["aprovado"], rel["tentativas"]
        v = fichas(tmp_path / f"y{k}")[1]["variaveis"]
        assert list(v) == ["bc_370_nm", "bc_470_nm", "bc_660_nm", "bc_880_nm", "vazao"] and v["bc_880_nm"]["para"] == "ng/m^3"
        x = lido(rel, "bc_880_nm")
        assert np.allclose(x.dropna().to_numpy(), canais[3] + d.dir.to_numpy(), atol=0.51)


def test_o_modelo_faz_a_lista_dos_nomes_e_o_programa_confere(tmp_path):
    d = clima(120, 48)
    linhas = [f'"{t:%d-%b-%y}","{t:%H:%M}", {1000 + x.dir:.0f}, {2000 + x.dir:.0f}, {3000 + x.dir:.0f}, {x.vento:.1f}, .5937, .4000, .3000' for t, x in d.iterrows()]
    p = gravar(tmp_path, "BC.CSV", [x.lower() for x in linhas])
    descricao = "Etalômetro, uma linha a cada 2 minutos, com a data, a hora, o carbono negro em 370, 520 e 880 nm (ng/m3), a vazão (L/min) e, para cada um, a atenuação. Relógio em UTC."
    certa = ["data", "hora", "carbono negro 370 nm (ng/m3)", "carbono negro 520 nm (ng/m3)", "carbono negro 880 nm (ng/m3)", "vazão (L/min)", "atenuação 370 nm", "atenuação 520 nm", "atenuação 880 nm"]
    horario = '```json\n{"fuso": null, "marca": null, "ordem": null}\n```'
    def diz(nomes):
        return "```json\n" + json.dumps({"nomes": nomes}, ensure_ascii=False) + "\n```"
    cli = ClienteRoteirizado([diz(certa[:3] + certa[4:]), diz(certa), horario])
    rel = AN.rodar("etal", [p], tmp_path / "x", descricao, cliente=cli, **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    assert "a lista tem 8 nomes, e o arquivo tem 9 colunas: faltam 1" in cli.chamadas[1][-1]["content"]
    assert list(fichas(tmp_path / "x")[1]["variaveis"]) == ["carbono_negro_370_nm", "carbono_negro_520_nm", "carbono_negro_880_nm", "vazao"]
    assert np.allclose(lido(rel, "carbono_negro_880_nm").dropna().to_numpy(), 3000 + d.dir.to_numpy(), atol=0.51)
    # o que ele inventa não passa: uma palavra ou uma unidade de fora da descrição, os canais trocados, a data fora do lugar
    ruins = {"palavras que a descrição não tem": [*certa[:5], "pressão (hPa)", *certa[6:]], "não estão na ordem": [*certa[:2], certa[3], certa[2], *certa[4:]], "pelos valores, a data e a hora": [certa[2], *certa[:2], *certa[3:]],
             "repetidos": [*certa[:8], certa[7]], "uma lista de textos": "data, hora"}
    for motivo, lista in ruins.items():
        assert any(motivo in x for x in PC.conferir(lista, descricao, 9, [0, 1])), motivo
    rel = AN.rodar("etal", [p], tmp_path / "y", descricao, cliente=ClienteRoteirizado([diz(ruins["não estão na ordem"])] * 3 + [horario]), **QUIETO)
    assert not rel["aprovado"] and "--nomes" in rel["tentativas"][0]["problemas"][0] and any("não conseguiu tirar os nomes" in n for n in rel["notas"])


def test_a_descricao_diz_o_que_e_a_coluna(tmp_path):
    d = clima(300, 30)
    p = gravar(tmp_path, "t.csv", ["time,T1,Temp,H,P0", *[f"{t:%Y-%m-%d %H:%M:%S},{x.temp},{x.temp + 9},{x.ur},{x.pres}" for t, x in d.iterrows()]])
    rel = AN.rodar("siglas", [p], tmp_path / "x", "UTC; marca o fim do intervalo. T1 é a temperatura do ar em °C; Temp é a temperatura interna da caixa; H: umidade relativa (%); P0 = pressão na estação (hPa).", **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    v = fichas(tmp_path / "x")[1]["variaveis"]
    assert {n: x["coluna"] for n, x in v.items()} == {"temp_mean": "T1", "rh_mean": "H", "atmos_pressure": "P0"}
    confere(rel, "temp_mean", d.temp, 1e-3, 300)


def test_unidade_numa_coluna_a_parte(tmp_path):
    d = clima(600, 30)
    p = gravar(tmp_path, "u.csv", ["Part Number: X1", "Sample Rate: Every 10 minute(s)", "", "Date/Time,Unit,Value", *[f"{t:%m/%d/%y %I:%M:%S %p},F,{x.temp * 1.8 + 32:.3f}" for t, x in d.iterrows()]])
    rel = AN.rodar("botao", [p], tmp_path / "x", "UTC; marca o fim do intervalo", **QUIETO)
    v = fichas(tmp_path / "x")[1]["variaveis"]
    assert rel["aprovado"] and list(v) == ["temperature"] and v["temperature"]["de"] == "degF"         # é uma temperatura, mas não se sabe de quê
    confere(rel, "temperature", d.temp * 1.8 + 32, 0.01, 600)


def test_nomes_em_tres_linhas_com_a_unidade_na_frente(tmp_path):
    d = clima(1800, 72)
    cab = ["logger,Port 1,Port 1,Port 2,Port 2,Port 3", "99 records,GX3 Moisture/Temp,GX3 Moisture/Temp,GX3 Moisture/Temp,GX3 Moisture/Temp,Rain", "Measurement Time,m³/m³ VWC,°C Temp,m³/m³ VWC,°C Temp,mm Precip"]
    linhas = [f"{t:%m/%d/%Y %I:%M %p},{0.2 + x.vento / 100:.3f},{x.temp},{0.3 + x.vento / 100:.3f},{x.temp - 2:.2f},{x.chuva}" for t, x in d.iterrows()]
    rel = AN.rodar("solo", [gravar(tmp_path, "s.csv", [*cab, *linhas])], tmp_path / "x", "UTC; marca o fim do intervalo", **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    v = fichas(tmp_path / "x")[1]["variaveis"]
    assert "temp_mean" not in v and v["port_2_gx3_moisture_temp_temp"]["para"] == "degC" and v["port_1_gx3_moisture_temp_vwc"]["para"] == "m^3/m^3"      # a do solo não é a do ar
    confere(rel, "port_2_gx3_moisture_temp_temp", (d.temp - 2).round(2), 1e-2, 1800)
    confere(rel, "tbrg_precip_total", d.chuva, 1e-3, 1800)


def test_sigla_do_fuso_em_cada_linha(tmp_path):
    d = clima(300, 30)
    for sigla, horas in (("EDT", 4), ("CST", None)):
        linhas = [f"{t - pd.Timedelta(horas or 6, 'h'):%Y-%m-%d %H:%M:%S} {sigla},{x.temp}" for t, x in d.iterrows()]
        rel = AN.rodar("s", [gravar(tmp_path, f"{sigla}.csv", ["time,temp (°C)", *linhas])], tmp_path / sigla, "marca o fim do intervalo", **QUIETO)
        if horas:
            confere(rel, "temp_mean", d.temp, 1e-3, 300)
        else:                                         # a do centro dos Estados Unidos e a da China são a mesma sigla
            assert not rel["aprovado"] and "'CST'" in rel["tentativas"][0]["problemas"][0]


def test_hora_local_sem_dizer_de_onde_nao_vira_utc(tmp_path):
    d = clima(300, 30)
    p = gravar(tmp_path, "l.csv", ["WARNING: TIME INFORMATION IS LOCALTIME", "time,temp (°C)", *[f"{t - pd.Timedelta(4, 'h'):%Y-%m-%d %H:%M:%S},{x.temp}" for t, x in d.iterrows()]])
    rel = AN.rodar("loc", [p], tmp_path / "x", **QUIETO)
    assert not rel["aprovado"] and "a hora é local" in rel["tentativas"][0]["problemas"][0]
    rel = AN.rodar("loc", [p], tmp_path / "y", "hora de Manaus; marca o fim do intervalo", **QUIETO)
    confere(rel, "temp_mean", d.temp, 1e-3, 300)


def test_relogio_sem_passo_fica_no_minuto(tmp_path):
    d = clima(600, 40)
    t = d.index + pd.to_timedelta(np.random.default_rng(1).integers(-140, 140, len(d)), unit="s")
    rel = AN.rodar("i", [gravar(tmp_path, "i.csv", ["time,temp (°C)", *[f"{a:%Y-%m-%d %H:%M:%S},{x}" for a, x in zip(t, d.temp)]])], tmp_path / "x", "UTC", **QUIETO)
    assert rel["aprovado"] and any("não tem um passo" in n for n in rel["notas"])
    x = lido(rel, "temp_mean").dropna()
    assert len(x) == len(d) and np.allclose(x, d.temp, atol=1e-4) and np.abs((x.index - t).total_seconds()).max() <= 60


# ---------------------------------------------------------------- o que não dá, e por quê

def _tab(d, cab, linha):
    return [cab, *[linha(t, x) for t, x in d.iterrows()]]


def recusas():
    d = clima(300, 24)
    h = lambda t: f"{t:%Y-%m-%d %H:%M:%S}"
    yield "sensores", [("time;Name;Unit;Mean"), *[f"{h(t)};{n};{u};{v}" for t, x in d.iterrows() for n, u, v in (("cpu temp", "°C", x.temp), ("inside rh", "%", x.ur), ("volt", "V", 12.1))]], "origens diferentes"
    yield "estacoes", ["valid,station,tmpc", *[f"{h(t)},{s},{x.temp}" for s in ("AAA", "BBB") for t, x in d.iterrows()]], "origens diferentes"
    yield "espectro", _tab(d, "Start\t" + "\t".join(f"{9.4 * 1.1**k:.3f} nm" for k in range(20)) + "\tCell P [hPa]", lambda t, x: h(t) + "".join(f"\t{x.vento * k:.2f}" for k in range(20)) + f"\t{x.pres}"), "espectro"
    yield "misturado", [y for k, (t, x) in enumerate(d.iterrows()) for y in (f"{k},{h(t)},201,{x.temp},{x.ur}", f"{k},{h(t)},301,{x.pres},{x.vento},{x.dir},{x.rad},1")], "tipos diferentes"
    p = np.linspace(1000, 100, 200)
    yield "perfil", ["   PRES   HGHT   TEMP   DWPT", "    hPa      m      C      C", *[f"{a:7.1f}{(1000 - a) * 15:7.0f}{25 - k * 0.4:7.1f}{20 - k * 0.4:7.1f}" for k, a in enumerate(p)]], "perfil"
    t = pd.date_range("2026-01-01 12:00", periods=600, freq="s")
    yield "balao", ["time,P [hPa],T [°C],Hu [%]", *[f"{h(a)},{1009 - k * 1.4:.1f},{27 - k * 0.1:.1f},{80 - k * 0.1:.1f}" for k, a in enumerate(t)]], "se move"
    yield "navio", ["time,latitude,longitude,temp (°C)", *[f"{h(a)},{-3 + k * 0.001:.4f},{-60 + k * 0.001:.4f},27.1" for k, a in enumerate(t)]], "se move"
    yield "blocos", ["time,height (m),wspd (m/s)", *[f"{h(a)},{z},{x.vento}" for a, x in d.iterrows() for z in range(100, 1100, 100)]], "perfil"
    yield "sem_unidade", _tab(d, "time,alpha,beta", lambda t, x: f"{h(t)},{x.temp},{x.ur}"), "nenhuma coluna é uma medida"
    yield "sem_hora", ["temp (°C),rh (%)", *[f"{x.temp},{x.ur}" for _, x in d.iterrows()]], "não achei a data e a hora"
    yield "prosa", ["isto não é um arquivo de dados,", "é um texto qualquer", *["linha sem nada de número"] * 20], "não achei uma tabela"


@pytest.mark.parametrize("nome,linhas,motivo", list(recusas()), ids=lambda x: x if isinstance(x, str) and len(x) < 14 else "")
def test_recusa_e_diz_por_que(tmp_path, nome, linhas, motivo):
    rel = AN.rodar("x", [gravar(tmp_path, f"{nome}.txt", linhas)], tmp_path / "x", **QUIETO)
    assert not rel["aprovado"] and not rel["netcdfs"]
    assert motivo in rel["tentativas"][0]["problemas"][0]
    assert motivo in (tmp_path / "x" / "RELATORIO.md").read_text(encoding="utf-8")


def test_binario_nem_comeca(tmp_path):
    for conteudo, tipo in ((b"\x89HDF\r\n\x1a\n" + bytes(200), "NetCDF-4 ou HDF5"), (b"PK\x03\x04" + bytes(range(256)) * 4, "Excel"), (bytes(range(1, 27)) * 60, "formato binário")):
        p = tmp_path / "a.dat"
        p.write_bytes(conteudo)
        rel = AN.rodar("x", [p], tmp_path / "x", **QUIETO)
        assert not rel["aprovado"] and tipo in rel["tentativas"][0]["problemas"][0]


# ---------------------------------------------------------------- as peças

def test_unidade_e_medida_pelo_nome():
    casos = {"Temp, °C (LGR S/N: 10, SEN S/N: 2)": ("temp_mean", "degC"), "Temperature_F": ("temp_mean", "degF"), "Humidity_%": ("rh_mean", "%"), "Wind Speed (mph)": ("wspd_mean", "mph"),
             "wind direction [°]": ("wdir_mean", "degree"), "Gust Speed (km/h)": ("wspd_max", "km/h"), "T [°C]": ("temp_mean", "degC"), "P [hPa]": ("atmos_pressure", "hPa"), "P (mm)": ("tbrg_precip_total", "mm"),
             "Rain Rate (mm/h)": ("precip_rate", "mm/hr"), "Soil Temperature (°C)": ("", "degC"), "Heat Index (°F)": ("", "degF"), "Cell P [hPa]": ("", "hPa"), "Ext. RH [%]": ("", "%"), "Wind Chill, °C": ("", "degC"),
             "Sea Level Pressure (hPa)": ("", "hPa"), "Temp In (°C)": ("", "degC"), "PM2.5 (µg/m³)": ("", "ug/m^3"), "leakage_cur": ("", ""), "x_in": ("", ""), "T": ("", ""), "BC (ng/m3)": ("equivalent_black_carbon", "ng/m^3"),
             "Net Radiation (W/m2)": ("", "W/m^2"), "Water Vapor Pressure (kPa)": ("", "kPa"), "Extinction [Mm-1]": ("", "1/Mm"), "Pressure [db]": ("", "dbar")}
    for nome, quer in casos.items():
        c, = R.interpretar([nome], [""])
        assert (c.arm, c.unidade) == quer, nome


def test_chuva_acumulada_ou_do_intervalo():
    r = np.random.default_rng(0)
    por = pd.Series(np.where(r.random(600) < 0.1, 0.2, 0.0))
    assert R.acumulada(por) is False and R.acumulada(por.cumsum()) is True and R.acumulada(por * 0) is None and R.acumulada(por * 0 + 31.2) is True
    recomeca = por.cumsum() % 5
    assert R.acumulada(recomeca) is True
    d = FF.diferenca(pd.Series([1.0, 1.2, 0.2, 0.2, 5.0, 5.0], index=pd.to_datetime(["2026-01-01 00:00", "2026-01-01 00:01", "2026-01-01 00:02", "2026-01-01 00:03", "2026-01-01 03:00", "2026-01-01 05:00"])), 60)
    assert np.isnan(d[0]) and d[1] == pytest.approx(0.2) and d[2] == pytest.approx(0.2) and d[3] == 0 and np.isnan(d[4]) and d[5] == 0      # 4,8 mm em 3 h não caíram num minuto


def test_cabecalho_achado_pelo_texto(tmp_path):
    L = {"leitura": {"separador": ",", "decimal": ".", "linha_dos_nomes": "time,a", "tempo": {"colunas": ["time"], "formato": "ISO8601"}, "colunas": {"a": "a"}}}
    rec = F.Receita(nome="x", contagens=[], opcionais=["a"], numericas=["a"])
    corpo = ["time,a", "2026-01-01 00:00:00,1", "2026-01-01 00:01:00,2"]
    a, b = gravar(tmp_path, "a.csv", ["um", *corpo]), gravar(tmp_path, "b.csv", ["um", "dois", "três", *[x.replace("01-01", "01-02") for x in corpo]])
    assert F.ler(L, [a, b], rec, {}).a.tolist() == [1, 2, 1, 2]
    with pytest.raises(F.FichaInvalida, match="nenhuma linha começa com"):
        F.ler({"leitura": {**L["leitura"], "linha_dos_nomes": "hora,"}}, [a], rec, {})


@pytest.mark.parametrize("marca", ["fim", "inicio"])
def test_a_conta_diz_se_o_horario_e_o_fim_ou_o_comeco(tmp_path, marca):
    r = np.random.default_rng(5)
    n = 900
    bc = np.round(r.normal(600, 250, n))                           # ruído maior que o sinal, com valores negativos, como no ar limpo
    atn = 10 + np.cumsum(bc if marca == "fim" else np.r_[0, bc[:-1]]) * 2e-5
    atn[500:] -= atn[500] - 10                                      # a fita andou
    t = pd.date_range("2026-04-01", periods=n, freq="2min")
    p = gravar(tmp_path, "c.csv", ["time,BC (ng/m3),flow (L/min),ATN", *[f"{a:%Y-%m-%d %H:%M:%S},{b:.0f},{4.5 + 0.01 * (k % 3):.2f},{c:.4f}" for k, (a, b, c) in enumerate(zip(t, bc, atn))]])
    rel = AN.rodar("bc", [p], tmp_path / "x", "relógio em UTC", **QUIETO)
    assert fichas(tmp_path / "x")[0]["leitura"]["tempo"]["marca"] == marca and any("pela conta" in n for n in rel["notas"])
    assert R.marca_pela_conta(pd.DataFrame({"a": r.normal(size=n), "b": r.normal(size=n)}, index=t)) is None


def test_hora_curta_com_a_e_p():
    h, _ = T.ler_texto(pd.Series(["1/2/26 1:05a", "1/2/26 12:30 PM", "1/2/26 11:59 p.m."]), "%m/%d/%y %I:%M %p")
    assert [f"{x:%H:%M}" for x in h] == ["01:05", "12:30", "23:59"]
