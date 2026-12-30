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
    # sem o orvalho, mais de 60 graus não pode ser °C nem K: só resta °F
    p = gravar(tmp_path, "g.csv", ["time,Temp,RH", *[f"{t:%Y-%m-%d %H:%M:%S},{x.temp * 1.8 + 32:.2f},{x.ur}" for t, x in d.iterrows()]])
    rel = AN.rodar("orv", [p], tmp_path / "y", "UTC; fim do intervalo", **QUIETO)
    confere(rel, "temp_mean", d.temp, 0.01, 300)
    # de 40 a 55, pode ser um inverno em °F: pergunta
    p = gravar(tmp_path, "h.csv", ["time,Temp,RH", *[f"{t:%Y-%m-%d %H:%M:%S},{x.temp * 1.8:.2f},{x.ur}" for t, x in d.iterrows()]])
    rel = AN.rodar("orv", [p], tmp_path / "z", "UTC; fim do intervalo", **QUIETO)
    assert "temp_mean" not in fichas(tmp_path / "z")[1]["variaveis"] and "°F" in rel["perguntas"][0]
    rel = AN.rodar("orv", [p], tmp_path / "w", "UTC; fim do intervalo; temperatura em °F", **QUIETO)
    confere(rel, "temp_mean", d.temp - 32 / 1.8, 0.01, 300)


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


@pytest.mark.parametrize("inicio", ["2025-10-25", "2026-03-05"])
@pytest.mark.parametrize("passo", [900, 3600])
def test_o_relogio_que_nao_segue_o_horario_de_verao(tmp_path, inicio, passo):
    """Dizer "hora de Nova York" não basta: muitos registradores ficam na hora padrão o ano todo, e o arquivo mostra."""
    d = clima(passo, 24 * 14, inicio)
    fixa, segue = d.index - pd.Timedelta(5, "h"), d.index.tz_localize("UTC").tz_convert("America/New_York").tz_localize(None)
    for nome, local in (("fixa", fixa), ("segue", segue)):
        p = gravar(tmp_path, f"{nome}.csv", ["time,temp (°C)", *[f"{t:%Y-%m-%d %H:%M:%S},{x}" for t, x in zip(local, d.temp)]])
        rel = AN.rodar(nome, [p], tmp_path / nome, "hora local de Nova York; marca o fim do intervalo", **QUIETO)
        assert rel["aprovado"], rel["tentativas"]
        confere(rel, "temp_mean", d.temp, 1e-3, passo)
        assert any("a hora padrão de America/New_York o ano todo" in n for n in rel["notas"]) == (nome == "fixa")


def test_relogio_sem_passo_fica_no_minuto(tmp_path):
    d = clima(600, 40)
    t = d.index + pd.to_timedelta(np.random.default_rng(1).integers(-140, 140, len(d)), unit="s")
    rel = AN.rodar("i", [gravar(tmp_path, "i.csv", ["time,temp (°C)", *[f"{a:%Y-%m-%d %H:%M:%S},{x}" for a, x in zip(t, d.temp)]])], tmp_path / "x", "UTC", **QUIETO)
    assert rel["aprovado"] and any("não tem um passo" in n for n in rel["notas"])
    x = lido(rel, "temp_mean").dropna()
    assert len(x) == len(d) and np.allclose(x, d.temp, atol=1e-4) and np.abs((x.index - t).total_seconds()).max() <= 60


def test_unidade_na_coluna_ao_lado_e_coluna_de_texto_que_parece_medida(tmp_path):
    d = clima(900, 72)
    cab = "Date\tTime\tTemp Units\tTemp Out\tOut Hum\tWind Units\tWind Speed\tHigh Speed\tBar Units\tBAR\tRain Units\tRain\tUV Index"
    linhas = [f"{t:%d:%m:%Y}\t{t:%H:%M}\tF\t{x.temp * 1.8 + 32:.2f}\t{x.ur}\tkm/h\t{x.vento * 3.6:.2f}\t{(x.vento + 2) * 3.6:.2f}\tmm\t{x.pres * 0.750062:.2f}\tmm\t{x.chuva}\t---" for t, x in d.iterrows()]
    rel = AN.rodar("lado", [gravar(tmp_path, "l.txt", [cab, *linhas])], tmp_path / "x", "UTC; marca o fim do intervalo", **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    v = fichas(tmp_path / "x")[1]["variaveis"]
    assert v["temp_mean"]["coluna"] == "Temp Out" and v["wspd_max"]["coluna"] == "High Speed" and v["atmos_pressure"]["de"] == "Torr"       # "mm" numa pressão é mmHg
    for var, certo, folga in (("temp_mean", d.temp, 0.01), ("wspd_mean", d.vento, 0.01), ("wspd_max", d.vento + 2, 0.01), ("atmos_pressure", d.pres / 10, 0.01), ("tbrg_precip_total", d.chuva, 1e-3)):
        confere(rel, var, certo, folga, 900)
    assert any("deixadas de fora" in n and "'Temp Units'" in n and "'UV Index'" in n for n in rel["notas"])


@pytest.mark.parametrize("sep", ["\t", ";"])
def test_toa5_regravado_por_outro_programa(tmp_path, sep):
    d = clima(300, 24 * 14)
    cab = [sep.join(x + [""] * (5 - len(x))) for x in (["TOA5", "Torre", "CR1000", "1234", "Std"], ["TIMESTAMP", "RECORD", "AirT_Avg", "RH", "PAR_Avg"], ["TS", "RN", "Deg C", "%", "umol/s/m^2"], ["", "", "Avg", "Smp", "Avg"])]
    linhas = [sep.join([f"{t:%d/%m/%Y %H:%M}", str(k), f"{x.temp}", f"{x.ur}", f"{x.rad * 2:.1f}"]) for k, (t, x) in enumerate(d.iterrows())]
    rel = AN.rodar("toa", [gravar(tmp_path, "t.dat", [*cab, *linhas])], tmp_path / "x", "relógio em UTC", **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    L, f = fichas(tmp_path / "x")
    assert L["leitura"]["tempo"]["marca"] == "fim" and f["variaveis"]["temp_mean"]["coluna"] == "AirT_Avg"
    confere(rel, "temp_mean", d.temp, 1e-3, 300)
    confere(rel, "rh_mean", d.ur, 1e-3, 300)


def test_cabecalho_com_linhas_que_parecem_dado(tmp_path):
    d = clima(600, 48)
    linhas = [f"{t:%b %d, %Y / %I:%M:%S %p},{x.temp * 1.8 + 32:.2f},{x.ur}" for t, x in d.iterrows()]
    linhas = [f'"{a.rsplit(",", 2)[0]}",{a.rsplit(",", 2)[1]},{a.rsplit(",", 2)[2]}' for a in linhas]
    rel = AN.rodar("gota", [gravar(tmp_path, "g.csv", ["Device Name,GOTA - 12,", "Serial Number,2635257,", "Start,3,1", "FORMATTED DATE_TIME,Temperature,Relative Humidity", "YYYY-MM-DD HH:MM:SS,°F,%", *linhas])],
                   tmp_path / "x", "hora local da Califórnia; marca o fim do intervalo", **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    L, _ = fichas(tmp_path / "x")
    assert L["leitura"]["tempo"]["fuso"] == "America/Los_Angeles" and L["leitura"]["tempo"]["formato"] == "%b %d, %Y / %I:%M:%S %p"
    local = d.temp.copy()
    local.index = d.index.tz_localize("America/Los_Angeles").tz_convert("UTC").tz_localize(None)
    confere(rel, "temp_mean", local, 0.01, 600)


def test_a_virgula_separa_as_colunas_e_as_casas_decimais(tmp_path):
    d = clima(600, 30, "2026-03-04")
    local = d.index + pd.Timedelta(2, "h")
    br = lambda x: f"{x:.3f}".rstrip("0").replace(".", ",")
    cab = ["Registration Number: 43000000", f"Mission Start Time:  {local[0]:%a %b %d %H:%M:%S} CEST 2026", "", "Date/Time,Unit,Value"]
    linhas = [f"{t.day}/{t:%m/%y %H:%M:%S},C,{br(x) if x % 1 else f'{x:.0f},0'}" for t, x in zip(local, d.temp)]
    rel = AN.rodar("botao", [gravar(tmp_path, "b.csv", [*cab, *linhas])], tmp_path / "x", "marca o fim do intervalo", **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    L, f = fichas(tmp_path / "x")
    assert L["leitura"]["limpar"] == ["virgula_decimal_1"] and list(f["variaveis"]) == ["temperature"]
    assert L["leitura"]["tempo"]["fuso"] == "Etc/GMT-2" and L["leitura"]["tempo"]["formato"].startswith("%d/%m")        # o cabeçalho diz o mês por extenso e a sigla do fuso
    confere(rel, "temperature", d.temp, 1e-3, 600)
    # dois números inteiros de verdade, com os nomes certos, ficam como estão
    p = gravar(tmp_path, "c.csv", ["time,temp (°C),Conta (%)", *[f"{t:%Y-%m-%d %H:%M:%S},{20 + k % 5},{k % 90}" for k, t in enumerate(d.index)]])
    AN.rodar("dois", [p], tmp_path / "y", "UTC", **QUIETO)
    assert fichas(tmp_path / "y")[0]["leitura"].get("limpar") in (None, [])


def test_separador_que_sobra_em_umas_linhas_e_linha_estragada_no_comeco(tmp_path):
    d = clima(300, 30)
    linhas = [f"{t:%Y-%m-%d %H:%M:%S},{x.temp},{x.ur}{',' if k % 3 == 1 else ''}" for k, (t, x) in enumerate(d.iterrows())]
    rel = AN.rodar("sobra", [gravar(tmp_path, "s.csv", ["created_at,Temperature_C,Humidity_%,", linhas[0], "logger restarted", *linhas[1:]])], tmp_path / "x", "UTC; marca o fim", **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    confere(rel, "temp_mean", d.temp, 1e-3, 300)
    assert lido(rel, "temp_mean").notna().sum() == len(d)                  # nenhuma linha se perdeu


def test_a_temperatura_do_solo_nao_e_a_do_ar(tmp_path):
    d = clima(1800, 72)
    p = gravar(tmp_path, "s.csv", ["time,Water Potential (kPa),Temp (°C),AirTemp (°C)", *[f"{t:%Y-%m-%d %H:%M:%S},{-30 - x.vento:.1f},{x.temp - 4:.2f},{x.temp}" for t, x in d.iterrows()]])
    rel = AN.rodar("solo", [p], tmp_path / "x", "UTC; marca o fim do intervalo", **QUIETO)
    v = fichas(tmp_path / "x")[1]["variaveis"]
    assert rel["aprovado"] and v["temp_mean"]["coluna"] == "AirTemp (°C)" and v["temp"]["coluna"] == "Temp (°C)" and any("sensor enterrado" in n for n in rel["notas"])
    confere(rel, "temp_mean", d.temp, 1e-3, 1800)


def test_codigo_de_falta_sozinho_e_coluna_so_com_ele(tmp_path):
    d = clima(3600, 24 * 40)
    t = d.index - pd.Timedelta(10, "min")                                  # sempre aos 50 minutos
    linhas = [f"{a:%Y-%m-%d %H:%M},{x.temp},{9999.0 if k in (5, 900) else x.pres},{999.0 if k % 9 == 0 else x.dir},99.0" for k, (a, (_, x)) in enumerate(zip(t, d.iterrows()))]
    rel = AN.rodar("boia", [gravar(tmp_path, "b.csv", ["time,temp (°C),PRES (hPa),WDIR (deg),VIS (nmi)", *linhas])], tmp_path / "x", "UTC; marca o começo do intervalo", **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    x = lido(rel, "atmos_pressure")
    assert np.nanmax(x) < 101 and x.reindex(t[[5, 900]]).isna().all() and any("'VIS (nmi)'" in n and "código de falta" in n for n in rel["notas"])
    # e o passo de uma hora começa aos 50 minutos, em vez de ir para a hora seguinte
    assert Path(sorted(rel["netcdfs"])[1]).name.endswith(".20260303.005000.nc") and set(x.index.minute) == {50}
    certo = d.temp.set_axis(t)
    assert np.allclose(lido(rel, "temp_mean").reindex(certo.index), certo, atol=1e-3)
    with netCDF4.Dataset(sorted(rel["netcdfs"])[1]) as ds:
        assert (ds["time_bounds"][0] - ds["time"][0]).tolist() == [0, 3600] and ds["time"][0] == 3000 and len(ds["time"]) == 24


def test_erro_inesperado_vira_recusa_e_nao_queda(tmp_path, monkeypatch):
    monkeypatch.setattr(AN, "propor_fisica", lambda *_, **__: 1 / 0)
    rel = AN.rodar("x", [gravar(tmp_path, "a.csv", ["time,temp (°C)", *[f"2026-01-01 00:{k:02d}:00,{k}" for k in range(50)]])], tmp_path / "x", **QUIETO)
    assert not rel["aprovado"] and "não consegui ler este arquivo" in rel["tentativas"][0]["problemas"][0]
    assert "ZeroDivisionError" in (tmp_path / "x" / "erro.txt").read_text(encoding="utf-8")


# ---------------------------------------------------------------- o que os arquivos sorteados mostraram (3ª medida), em arquivos inventados

def test_mastro_com_sete_linhas_de_cabecalho_e_planilha_vazia_no_fim(tmp_path):
    """Os nomes na segunda linha, as unidades na terceira, e entre elas e os dados o lugar, a altura, o método e a hora com a sigla do fuso."""
    d = clima(600, 72)
    br = lambda x: f"{x:g}".replace(".", ",")
    cab = ["Mastro;;;;;;;", "Parameter;Temperatur ;relative Luftfeuchtigkeit;Windgeschwindigkeit;;Windrichtung;Luftdruck;Niederschlagsmenge", "Einheit;\u252c\u2591C;%;m/s;;deg;hPa;mm",
           "Höhe [m];34,0;34,0;34,0;;34,0;34,0;20,00", "Messmethode;HMP155 (Vaisala);HMP155 (Vaisala);Gill (2D);Propeller;Gill (2D);PTB110A (Vaisala);gauge (TRwS204)", "Datum + Zeit (CET);;;;;;;"]
    linhas = [f"{t + pd.Timedelta(1, 'h'):%d.%m.%Y %H:%M};{br(x.temp)};{br(x.ur)};{br(x.vento)};{br(x.vento + 1)};{br(x.dir)};{br(x.pres)};{br(x.chuva)}" for t, x in d.iterrows()]
    rel = AN.rodar("mastro", [gravar(tmp_path, "m.csv", [*cab, *linhas, *[";;;;;;;"] * 300])], tmp_path / "x", "marca o fim do intervalo", **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    L, f = fichas(tmp_path / "x")
    assert L["leitura"]["tempo"]["fuso"] == "Etc/GMT-1" and f["variaveis"]["wspd_mean"]["coluna"] == "Windgeschwindigkeit" and f["variaveis"]["temp_mean"]["de"] == "degC"
    for var, certo in (("temp_mean", d.temp), ("rh_mean", d.ur), ("wspd_mean", d.vento), ("atmos_pressure", d.pres / 10), ("tbrg_precip_total", d.chuva)):
        confere(rel, var, certo, 1e-2, 600)


def test_estacao_com_numero_de_serie_e_milhar(tmp_path):
    d = clima(300, 47)
    local = d.index - pd.Timedelta(4, "h")
    cab = ['Line#,Date,"RH (S-THB 10290124:-1-2), %, Telhado","Solar Radiation (S-LIB 10290124:2375831-1), W/m^2, Telhado","Pressure (S-BPB 10290124:10236707-1), mbar, Telhado",'
           '"Temperature (S-THB 10290124:10268927-1), *C, Telhado","RH (S-THB 10290124:10268927-2), %, Telhado","Battery (U30 10290124:10290124-B), V, Telhado"']
    linhas = [f'{k},{t:%m/%d/%y %H:%M:%S},,{x.rad},"{x.pres:,.1f}",{x.temp},{x.ur},4.42' for k, (t, (_, x)) in enumerate(zip(local, d.iterrows()), 1)]
    rel = AN.rodar("hobo", [gravar(tmp_path, "Weather_2026_03_04_18_46_22_EDT_1.csv", [*cab, *linhas])], tmp_path / "x", "marca o fim do intervalo", sitio={"lat": 42.4, "lon": LON, "alt": 20.0}, **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    L, f = fichas(tmp_path / "x")
    assert L["leitura"]["tempo"]["fuso"] == "Etc/GMT+4" and f["variaveis"]["temp_mean"]["coluna"].startswith("Temperature")
    for var, certo in (("temp_mean", d.temp), ("rh_mean", d.ur), ("atmos_pressure", d.pres / 10), ("down_short_hemisp", d.rad)):
        confere(rel, var, certo, 1e-2, 300)


def test_uma_medida_ruim_nao_derruba_as_outras(tmp_path):
    d = clima(600, 48)
    p = gravar(tmp_path, "r.csv", ["time,temp (°C),rh (%),wind speed (m/s),pressure (kPa)", *[f"{t:%Y-%m-%d %H:%M:%S},{x.temp},{x.ur},{x.vento},{x.pres}" for t, x in d.iterrows()]])
    rel = AN.rodar("ruim", [p], tmp_path / "x", "UTC; marca o fim do intervalo", **QUIETO)
    assert rel["aprovado"] and "atmos_pressure" in rel["fora"][0] and "atmos_pressure" not in fichas(tmp_path / "x")[1]["variaveis"]
    assert "## Ficou de fora" in (tmp_path / "x" / "RELATORIO.md").read_text(encoding="utf-8")
    confere(rel, "temp_mean", d.temp, 1e-3, 600)


def test_um_estado_nao_e_o_nome_de_uma_estacao(tmp_path):
    d = clima(600, 48)
    estado = np.where(np.arange(len(d)) < 100, 2, np.where(np.arange(len(d)) < 200, 0, 1))
    p = gravar(tmp_path, "2026-03-02.csv", ["time,Speed,Surface State site 1,Air Temperature (°C),Surface Temperature (°C),Wind Speed (m/s),\"Precipitation, Rolling (past 3 hours) (mm)\"", *[
        f"{t:%Y-%m-%d %H:%M:%S},{60 + x.vento:.1f},{e},{x.temp},{x.temp + 5:.2f},{x.vento},{x.ur}" for (t, x), e in zip(d.iterrows(), estado)]])
    rel = AN.rodar("estrada", [p], tmp_path / "x", "UTC; marca o fim do intervalo", **QUIETO)
    v = fichas(tmp_path / "x")[1]["variaveis"]
    assert rel["aprovado"] and v["temp_mean"]["coluna"] == "Air Temperature (°C)" and v["wspd_mean"]["coluna"] == "Wind Speed (m/s)" and "tbrg_precip_total" not in v
    confere(rel, "temp_mean", d.temp, 1e-3, 600)


def contextos():
    """(nome, cabeçalho, linha, o que tem de sair com o nome da ARM, o que nunca pode)."""
    yield "mare", "DATA;ORA;LIVELLO;TEMPERATURA ACQUA (°C);TEMPERATURA ARIA (°C);VELOCITA VENTO (m/s)", lambda x: f"0.1;{x.temp - 8:.2f};{x.temp};{x.vento}", {"temp_mean": "TEMPERATURA ARIA (°C)", "wspd_mean": "VELOCITA VENTO (m/s)"}
    yield "irrigacao", "date;time;Temperature(°C);Humidity (%);Soil Moisture(%);Water Level", lambda x: f"{x.temp};{x.ur};100;High", {"temp_mean": "Temperature(°C)", "rh_mean": "Humidity (%)"}
    yield "carro", "date;time;Speed (km/h);Engine RPM;Coolant Temperature (°C);Intake Air Temperature (°C)", lambda x: f"{x.vento * 20:.1f};2000;{80 + x.vento:.1f};{x.temp}", {}
    yield "poco", "date;time;Abs Pres (kPa);Temp (°C);Water Level (meters)", lambda x: f"{110 + x.vento / 10:.3f};{x.temp};{1 + x.vento / 10:.3f}", {}
    yield "casa", "date;time;T_kitchen (°C);T_living (°C);T_bath (°C)", lambda x: f"{x.temp};{x.temp + 1:.2f};{x.temp + 2:.2f}", {}


@pytest.mark.parametrize("nome,cab,linha,certo", list(contextos()), ids=lambda x: x if isinstance(x, str) and len(x) < 10 else "")
def test_o_contexto_diz_se_e_o_ar(tmp_path, nome, cab, linha, certo):
    d = clima(600, 48)
    p = gravar(tmp_path, "c.csv", [cab, *[f"{t:%Y-%m-%d};{t:%H:%M};{linha(x)}" for t, x in d.iterrows()]])
    rel = AN.rodar(nome, [p], tmp_path / "x", "UTC; marca o fim do intervalo", **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    v = fichas(tmp_path / "x")[1]["variaveis"]
    assert {n: x["coluna"] for n, x in v.items() if n in R.DAS_MEDIDAS} == certo, v


def test_sem_unidade_o_valor_impossivel_nao_vira_unidade(tmp_path):
    d = clima(3600, 24 * 6)
    linhas = [f"{t:%Y-%m-%d %H:%M:%S},{x.temp},{x.ur},{x.rad * 3.6e-3:.3f},{x.temp * t.hour:.2f}" for t, x in d.iterrows()]
    p = gravar(tmp_path, "b.csv", ["time,Temperature (°C),Humidity (%),Solar Radiation,temp_x_hour", *linhas])
    rel = AN.rodar("sol", [p], tmp_path / "x", "UTC; marca o fim do intervalo", **QUIETO)
    v = fichas(tmp_path / "x")[1]["variaveis"]
    assert "down_short_hemisp" not in v and "temp_x_hour" not in v and any("Solar Radiation" in q and "kJ/m²" in q for q in rel["perguntas"])
    rel = AN.rodar("sol", [p], tmp_path / "y", "UTC; marca o fim do intervalo; radiação solar em MJ/m² por hora", **QUIETO)
    confere(rel, "down_short_hemisp", d.rad, 0.5, 3600)


def test_unidade_americana_numa_coluna_vale_para_o_arquivo(tmp_path):
    d = clima(600, 48)
    linhas = [f"{t:%Y-%m-%d %H:%M:%S},{x.temp * 1.8 + 32:.1f}{'s' if k % 50 == 7 else ''},{x.pres * 0.02953:.2f},{x.vento * 2.237:.1f},{'S' if k % 50 == 7 else 'G'}" for k, (t, x) in enumerate(d.iterrows())]
    p = gravar(tmp_path, "l.csv", ["time,temperature (°F),station pressure,wind speed,temperature flag", *linhas])
    rel = AN.rodar("lcd", [p], tmp_path / "x", "UTC; marca o fim do intervalo", **QUIETO)
    v = fichas(tmp_path / "x")[1]["variaveis"]
    assert v["atmos_pressure"]["de"] == "inHg" and "wspd_mean" not in v and any("wind speed" in q and "mph" in q for q in rel["perguntas"])
    assert any(n.startswith("SEM VALOR") and "s'" in n for n in rel["notas"]) and any(n.startswith("MARCAS DO ARQUIVO") and "temperature flag" in n for n in rel["notas"])
    rel = AN.rodar("lcd", [p], tmp_path / "y", "UTC; marca o fim do intervalo; vento em mph", **QUIETO)
    confere(rel, "wspd_mean", d.vento, 0.05, 600)


def test_a_legenda_do_cabecalho_diz_o_que_e_a_coluna(tmp_path):
    d = clima(3600, 24 * 10)
    cab = ["-BEGIN HEADER-", "T2M                   Temperature at 2 Meters (C) ", "PS                    Surface Pressure (kPa) ", "QQ                    Wind Speed at 10 Meters (m/s) ", "-END HEADER-", "YEAR,MO,DY,HR,T2M,PS,QQ"]
    p = gravar(tmp_path, "n.csv", [*cab, *[f"{t.year},{t.month},{t.day},{t.hour},{x.temp},{x.pres / 10:.2f},{x.vento}" for t, x in d.iterrows()]])
    rel = AN.rodar("nasa", [p], tmp_path / "x", "UTC; marca o fim do intervalo", **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    for var, certo in (("temp_mean", d.temp), ("atmos_pressure", d.pres / 10), ("wspd_mean", d.vento)):
        confere(rel, var, certo, 0.01, 3600)
    m = clima(900, 48)
    cab = ["#            TS   parameter     Description", "#         69928       00060     Discharge, cubic feet per second", "agency_cd\tsite_no\tdatetime\ttz_cd\t69928_00060\t69928_00060_cd", "5s\t15s\t20d\t6s\t14n\t10s"]
    p = gravar(tmp_path, "u.txt", [*cab, *[f"X\t0164\t{t - pd.Timedelta(5, 'h'):%Y-%m-%d %H:%M}\tEST\t{x.ur * 90:.0f}\tP" for t, x in m.iterrows()]])
    rel = AN.rodar("rio", [p], tmp_path / "y", "marca o fim do intervalo", **QUIETO)
    v = fichas(tmp_path / "y")[1]["variaveis"]
    assert rel["aprovado"] and v["discharge"]["para"] == "ft^3/s"
    confere(rel, "discharge", (m.ur * 90).round(), 1.0, 900)


def test_o_parametro_e_a_unidade_em_colunas(tmp_path):
    d = clima(3600, 24 * 4)
    p = gravar(tmp_path, "o.csv", ["location,utc,local,parameter,value,unit,latitude,longitude", *[
        f"Embaixada,{t:%Y-%m-%dT%H:%M:%S}.000Z,{t - pd.Timedelta(5, 'h'):%Y-%m-%dT%H:%M:%S}-05:00,pm25,{x.vento * 9:.1f},µg/m³,-12.1,-76.97" for t, x in d.iterrows()]])
    rel = AN.rodar("ar", [p], tmp_path / "x", "marca o fim do intervalo", **QUIETO)
    assert rel["aprovado"] and fichas(tmp_path / "x")[1]["variaveis"]["pm25"]["para"] == "ug/m^3"
    confere(rel, "pm25", d.vento * 9, 0.06, 3600)


# ---------------------------------------------------------------- jeitos de escrever que aparecem em arquivos públicos

def publicos():
    """(nome, linhas, descrição, o que tem de sair). O horário é o começo do intervalo. Os nomes são os de formatos conhecidos, e os números são inventados."""
    def horas(passo, h):
        d = clima(passo, h)
        d.index = d.index - pd.Timedelta(passo, "s")
        return d
    f = lambda c: c * 1.8 + 32
    br = lambda x: f"{x:g}".replace(".", ",")
    h, d = horas(3600, 24 * 20), horas(600, 72)
    todas = lambda d: dict(temp_mean=d.temp, rh_mean=d.ur, atmos_pressure=d.pres / 10, wspd_mean=d.vento, wdir_mean=d.dir, tbrg_precip_total=d.chuva)
    yield "siglas_com_ponto", ['"Date Time","p (mbar)","T (degC)","Tpot (K)","Tdew (degC)","rh (%)","sh (g/kg)","rho (g/m**3)","wv (m/s)","wd (deg)"', *[
        f"{t:%d.%m.%Y %H:%M:%S},{x.pres},{x.temp},{x.temp + 273.15:.2f},{x.orvalho},{x.ur},3.2,1290.1,{x.vento},{x.dir}" for t, x in d.iterrows()]], "UTC", dict(
            temp_mean=d.temp, dew_point_mean=d.orvalho, rh_mean=d.ur, wspd_mean=d.vento, atmos_pressure=d.pres / 10, rho=d.temp * 0 + 1290.1)
    yield "hora_com_pontos", ["Date;Time;CO(GT);T;RH;AH;;", *[f"{t:%d/%m/%Y};{t:%H.%M.%S};2,6;{br(x.temp)};{br(x.ur)};0,7578;;" for t, x in h.iterrows()]], "UTC; T é a temperatura do ar em °C; RH: umidade relativa em %", dict(
        temp_mean=h.temp, rh_mean=h.ur)
    yield "hora_cheia", ["No,year,month,day,hour,TEMP,PRES,cbwd", *[f"{k + 1},{t.year},{t.month},{t.day},{t.hour},{x.temp},{x.pres},NW" for k, (t, x) in enumerate(h.iterrows())]], "UTC", dict(temp_mean=h.temp, atmos_pressure=h.pres / 10)
    yield "data_e_hora_cheia", ["Date,Count,Hour,Temperature(°C),Humidity(%),Solar Radiation (MJ/m2)", *[f"{t:%d/%m/%Y},254,{t.hour},{x.temp},{x.ur},{x.rad * 3.6e-3:.4f}" for t, x in h.iterrows()]], "UTC", dict(
        temp_mean=h.temp, rh_mean=h.ur, down_short_hemisp=h.rad)
    yield "hora_colada", ["ID;MESS_DATUM;TT (°C);eor", *[f" 44;{t:%Y%m%d%H}; {x.temp};eor" for t, x in h.iterrows()]], "UTC", dict(temp_mean=h.temp)
    yield "de_1_a_24", ["Date,Hour Ending,Temperature (C)", *[f"{t:%m/%d/%Y},{t.hour + 1},{x.temp}" for t, x in h.iterrows()]], "UTC", dict(temp_mean=h.temp)
    yield "metar", ["station,valid,tmpf,dwpf,relh,drct,sknt,mslp", *[f"DSM,{t:%Y-%m-%d %H:%M},{f(x.temp):.2f},{f(x.orvalho):.2f},{x.ur},{x.dir},{x.vento * 1.94384:.2f},M" for t, x in h.iterrows()]], "UTC", dict(
        temp_mean=h.temp, dew_point_mean=h.orvalho, rh_mean=h.ur, wspd_mean=h.vento, wdir_mean=h.dir)
    yield "unidade_grudada", ["Time,TemperatureF,PressureIn,WindDirection,WindDirectionDegrees,WindSpeedMPH,WindSpeedGustMPH,Humidity,Conditions,DateUTC", *[
        f"{t - pd.Timedelta(5, 'h'):%Y-%m-%d %H:%M:%S},{f(x.temp):.2f},{x.pres * 0.02953:.3f},NNW,{x.dir},{x.vento * 2.23694:.2f},{(x.vento + 1) * 2.23694:.2f},{x.ur},,{t:%Y-%m-%d %H:%M:%S}" for t, x in d.iterrows()]], "", dict(
            temp_mean=d.temp, rh_mean=d.ur, wspd_mean=d.vento, wspd_max=d.vento + 1, wdir_mean=d.dir, atmos_pressure=d.pres / 10)
    yield "unidade_partida", ["timestamp_utc,timestamp_local,air_temp_deg_c,rel_humidity_pct,wind_speed_m_s,wind_dir_deg,pressure_h_pa,rain_mm,pm2_5_ug_m3", *[
        f"{t:%Y-%m-%d %H:%M:%S},{t - pd.Timedelta(4, 'h'):%Y-%m-%d %H:%M:%S},{x.temp},{x.ur},{x.vento},{x.dir},{x.pres},{x.chuva},{x.vento * 4:.1f}" for t, x in d.iterrows()]], "", {**todas(d), "pm2_5": d.vento * 4}
    yield "de_fora_e_de_dentro", ['"date","Appliances","T1","RH_1","T_out","Press_mm_hg","RH_out"', *[f'"{t:%Y-%m-%d %H:%M:%S}","60","19.8","47.5","{x.temp}","{x.pres * 0.750062:.2f}","{x.ur}"' for t, x in d.iterrows()]], "UTC", dict(
        temp_mean=d.temp, rh_mean=d.ur, atmos_pressure=d.pres / 10)
    yield "hora_antes_da_utc", ["LocalTime,GMT Time,Out Temp (F),Out Hum (%),Baro (in)", *[f"{t - pd.Timedelta(4, 'h'):%m/%d/%Y %H:%M},{t:%m/%d/%Y %H:%M},{f(x.temp):.2f},{x.ur},{x.pres * 0.02953:.3f}" for t, x in d.iterrows()]], "", dict(
        temp_mean=d.temp, rh_mean=d.ur, atmos_pressure=d.pres / 10)
    for lingua, cab, hora in (("alemao", "Datum;Uhrzeit;Lufttemperatur [°C];rel. Feuchte [%];Luftdruck [hPa];Windgeschwindigkeit [m/s];Windrichtung [°];Niederschlag [mm]", "%H:%M"),
                              ("frances", "Date;Heure;Température (°C);Humidité (%);Pression (hPa);Vitesse du vent (m/s);Direction du vent (°);Pluie (mm)", "%Hh%M"),
                              ("espanhol", "Fecha;Hora;Temperatura (°C);Humedad (%);Presión (hPa);Velocidad del viento (m/s);Dirección del viento (°);Lluvia (mm)", "%H:%M"),
                              ("italiano", "Data;Ora;Temperatura (°C);Umidità (%);Pressione (hPa);Velocità del vento (m/s);Direzione del vento (°);Pioggia (mm)", "%H.%M")):
        yield lingua, [cab, *[";".join([f"{t:%d.%m.%Y}", f"{t:{hora}}", *map(br, (x.temp, x.ur, x.pres, x.vento, x.dir, x.chuva))]) for t, x in h.iterrows()]], "UTC", todas(h)
    yield "unidade_na_celula", ["Date,Time,Temperature,Dew Point,Humidity,Wind,Speed,Pressure", *[
        f"{t:%m/%d/%Y},{t:%I:%M %p},{f(x.temp):.2f} °F,{f(x.orvalho):.2f} °F,{x.ur} °%,{list(FF.RUMOS)[int(x.dir // 22.5)]},{x.vento * 2.23694:.2f} mph,{x.pres * 0.02953:.3f} in" for t, x in d.iterrows()]], "UTC", dict(
            temp_mean=d.temp, dew_point_mean=d.orvalho, rh_mean=d.ur, wspd_mean=d.vento, wdir_mean=d.dir // 22.5 * 22.5, atmos_pressure=d.pres / 10)
    yield "nanossegundos", ["name,time,temperature", *[f"clima,{int(t.timestamp()) * 10**9},{x.temp}" for t, x in d.iterrows()]], "", dict(temp_mean=d.temp)
    yield "fuso_numa_coluna", ["agency,datetime,tz_cd,temp (°C)", *[f"X,{t - pd.Timedelta(5, 'h'):%Y-%m-%d %H:%M},EST,{x.temp}" for t, x in d.iterrows()]], "", dict(temp_mean=d.temp)
    yield "resumo_no_fim", ["time,temp (°C),rh (%)", *[f"{t:%Y-%m-%d %H:%M:%S},{x.temp},{x.ur}" for t, x in d.iterrows()], "", "Average,24.1,80", "Max,31,99"], "UTC", dict(temp_mean=d.temp, rh_mean=d.ur)


@pytest.mark.parametrize("nome,linhas,descricao,certo", list(publicos()), ids=lambda x: x if isinstance(x, str) and len(x) < 22 and " " not in x else "")
def test_jeitos_de_escrever_de_arquivos_publicos(tmp_path, nome, linhas, descricao, certo):
    rel = AN.rodar(nome, [gravar(tmp_path, "p.csv", linhas)], tmp_path / "x", descricao, **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    for var, s in certo.items():
        x = lido(rel, var).reindex(s.index)
        assert np.nanmax(np.abs(x - s)) <= 0.05 and x.notna().sum() == s.notna().sum(), (var, fichas(tmp_path / "x")[1]["variaveis"][var], x.head(), s.head())
    if nome == "de_1_a_24":
        assert any("vão de 1 a 24" in n for n in rel["notas"])


def test_o_fuso_numa_coluna():
    for valores, quer in ((["EDT", "EST"], "America/New_York"), (["America/Bogota"], "America/Bogota"), (["UTC-3"], "Etc/GMT+3"), (["+02:00"], "Etc/GMT-2"), (["CST"], ""), (["A", "B"], None), (["3"], None), (["-5"], None)):
        achado = R.fuso_numa_coluna(pd.DataFrame({"x": ["1", "2", "3", "4"] * 5, "f": (valores * 20)[:20]}))
        assert (achado and achado[0]) == quer, valores


def test_nomes_que_parecem_outra_medida():
    """O nome engana: potência não é radiação, água precipitável não é chuva, razão de umidade não é umidade relativa."""
    casos = {"Global_active_power": ("", ""), "Precipitable_Water(cm)": ("", "cm"), "HumidityRatio": ("", ""), "rho (g/m**3)": ("", "g/m^3"), "Global": ("", ""), "Global (W/m²)": ("down_short_hemisp", "W/m^2"),
             "Solar panel voltage (V)": ("", "V"), "Fan Speed (m/s)": ("", "m/s"), "Oil Pressure (psi)": ("", "psi"), "Bodentemperatur (°C)": ("", "degC"), "Température du sol (°C)": ("", "degC"), "Rain sensor": ("", ""),
             "Set Temp (°C)": ("", "degC"), "Taxa (kg/m2/s2)": ("", "kg/m2/s2"), "Temp (xyz/2)": ("", "xyz/2"), "Water Temp (°C)": ("", "degC"), "Daily Rain (mm)": ("", "mm"), "Wall temperature [°C]": ("", "degC")}
    for nome, quer in casos.items():
        c, = R.interpretar([nome], [""])
        assert (c.arm, c.unidade) == quer, nome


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
    cidades = [("Lima", -12.0, -77.0), ("Oslo", 59.9, 10.7), ("Perth", -31.9, 115.9), ("Quito", -0.2, -78.5), ("Tokyo", 35.7, 139.7)]
    yield "cidades", ["city,lat,lon,time,temp (°C)", *[f"{c}{k},{a + k % 7},{o - k % 5},{h(d.index[k // 60])},{20 + k % 9}" for k in range(300) for c, a, o in [cidades[k % 5]]]], "lugar diferente"
    yield "a_pe", ["time,latitude,longitude,CO2 (ppm)", *[f"{h(a)},{41.96256 + k * 1e-6:.5f},{-88.1244 - k * 4e-5:.5f},400" for k, a in enumerate(t)]], "se move"
    yield "sol", ["city,temp (°C),sunrise,sunset", *[f"Lyon,{x.temp},{t:%Y-%m-%d} 04:{k % 60:02d}:11,{t:%Y-%m-%d} 18:{k % 60:02d}:22" for k, (t, x) in enumerate(d.iterrows())]], "o nascer e o pôr do sol"
    yield "de_1970", ["time,temp (°C),rh (%)", *[f"1970-01-01 00:00:00.{k:09d},," for k in range(200)], *[f"{h(a)},{x.temp},{x.ur}" for a, x in d.iterrows()]], "datas de 1970"
    yield "so_a_data", ["date,temp (°C),rh (%)", *[f"{t:%Y-%m-%d},{x.temp},{x.ur}" for t, x in clima(86400, 24 * 90).iterrows()]], "um valor por dia"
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


# ---------------------------------------------------------------- perguntar em vez de supor

def test_palavra_desconhecida_no_nome_nao_e_ignorada(tmp_path):
    for nome, arm in {"Concrete Temp. (°C)": "", "cold_pixel_temp": "", "Total Dissolved Solids (ppt)": "", "CO2 battery": "", "Ultra-Violet Radiation Index": "", "Tao_sw": "", "temp_x_hour": "", "is_rain": "", "Max Daily Gust (mph)": "",
                      "Disruption to Camping Events": "", "Relative Pressure (inHg)": "", "Clearsky GHI": "", "RDC-Salon_Température (°C)": "", "Outdoor Temperature (°F)": "temp_mean", "AS19 (Temperature)": "temp_mean", "DHT22_temperature": "temp_mean",
                      "abs. air pressure [hPa]": "atmos_pressure", "Hourly Rain (in/hr)": "precip_rate", "relative Luftfeuchtigkeit": "rh_mean", "Umidade_Ar": "rh_mean", "SlrW_Avg": "down_short_hemisp", "WS_ms_S_WVT": "wspd_mean", "BattV_Min": "logger_volt",
                      "Diffuse Horizontal Irradiance": "down_short_diffuse_hemisp", "DNI": "short_direct_normal"}.items():
        c, = R.interpretar([nome], [""])
        assert c.arm == arm, (nome, c)
    d = clima(600, 24)
    linhas = [f"{t:%Y-%m-%d %H:%M:%S},{x.temp + 9},{x.temp},{x.ur}" for t, x in d.iterrows()]
    rel = AN.rodar("pal", [gravar(tmp_path, "a.csv", ["time,Vesi temperature (°C),Porch temperature (°C),RH (%)", *linhas])], tmp_path / "x", "UTC; marca o fim do intervalo", **QUIETO)
    v = fichas(tmp_path / "x")[1]["variaveis"]
    assert "temp_mean" not in v and v["vesi_temperature"]["para"] == "degC" and any("'vesi'" in q and "é a temperatura do ar" in q for q in rel["perguntas"])
    # a resposta, nas palavras que a pergunta sugere
    rel = AN.rodar("pal", [tmp_path / "a.csv"], tmp_path / "y", "UTC; marca o fim do intervalo. Porch temperature (°C) é a temperatura do ar", **QUIETO)
    confere(rel, "temp_mean", d.temp, 0.01, 600)


def test_vento_chuva_e_radiacao_sem_unidade_viram_pergunta(tmp_path):
    d = clima(600, 48)
    d["chuva"] = np.where(d.chuva > 0, 0.37, 0)
    linhas = [f"{t:%Y-%m-%d %H:%M:%S},{x.temp},{x.ur},{x.vento * 3.6:.2f},{x.vento * 5:.2f},{x.rad / 10.76391:.4f},{x.chuva}" for t, x in d.iterrows()]
    p = gravar(tmp_path, "a.csv", ["time,Temperature (°C),RH (%),Wind Speed,Wind Gust,Solar Radiation,Rain", *linhas])
    rel = AN.rodar("sem", [p], tmp_path / "x", "UTC; marca o fim do intervalo", **QUIETO)
    assert rel["aprovado"] and not {"wspd_mean", "wspd_max", "down_short_hemisp", "tbrg_precip_total"} & set(fichas(tmp_path / "x")[1]["variaveis"]) and len(rel["perguntas"]) == 4
    assert "## Perguntas" in (tmp_path / "x" / "RELATORIO.md").read_text(encoding="utf-8")
    rel = AN.rodar("sem", [p], tmp_path / "y", "UTC; marca o fim do intervalo; vento em km/h, radiação em W/ft², chuva em mm", **QUIETO)
    assert not rel["perguntas"]
    confere(rel, "wspd_mean", d.vento, 0.01, 600)
    confere(rel, "wspd_max", d.vento * 5 / 3.6, 0.01, 600)                       # a rajada está na unidade do vento
    confere(rel, "down_short_hemisp", d.rad, 0.05, 600)
    confere(rel, "tbrg_precip_total", d.chuva, 1e-3, 600)


def test_o_fuso_ao_lado_da_hora_numa_coluna_separada(tmp_path):
    d = clima(120, 48, inicio="2026-07-24 10:00")
    local = d.index - pd.Timedelta(3, "h")
    linhas = [f"{l:%m/%d/%Y},{l:%H:%M:%S} -0300,{x.temp},{x.ur}" for l, (_, x) in zip(local, d.iterrows())]
    rel = AN.rodar("fus", [gravar(tmp_path, "a.csv", ["Date,Time,Temperature (°C),RH (%)", *linhas])], tmp_path / "x", "marca o fim do intervalo", **QUIETO)
    confere(rel, "temp_mean", d.temp, 0.01, 120)
    # 07/25/2026 é um dia, e nunca o dia 25/07/20 às 26 h
    assert not [f for _, f, *_ in T._candidatos([T.Tabela("a", pd.DataFrame({0: [f"{l:%m/%d/%Y}" for l in local], 1: ["1.0"] * len(d)}), [])], ["Date", "x"]) if "%y%H" in f]


def test_a_hora_que_nao_se_le_e_dita_e_nao_esquecida(tmp_path):
    t = pd.date_range("2026-03-01", periods=400, freq="1h")
    p = gravar(tmp_path, "a.csv", ["Date,Clock,T (°C)", *[f"{x:%Y%m%d%H},at {x:%H:%M} sharp,{20 + k % 7}" for k, x in enumerate(t)]])
    rel = AN.rodar("hor", [p], tmp_path / "x", **QUIETO)
    assert not rel["aprovado"] and "'Clock'" in rel["tentativas"][0]["problemas"][0]


@pytest.mark.parametrize("formato", ["%m.%d.%y %I:%M:%S %p", "%Y:%m:%d %H:%M:%S", "%d_%m_%Y %H_%M_%S", "%d.%b.%Y %H:%M", "%b %d, %Y %I:%M %p", "%Y-%m-%d %H:%M:%S,000"])
def test_toda_ordem_com_todo_separador(formato):
    t = pd.date_range("2026-01-28 21:50", periods=700, freq="5min")
    a = T.descobrir([T.Tabela("a", pd.DataFrame({0: t.strftime(formato), 1: ["1.5"] * len(t)}), [])], ["Date", "x"])
    assert a and (a[0].tempos == t).all()


def test_fuso_escrito_no_cabecalho():
    for linha, fuso in {"Time Offset = -04:00:00,,,": "Etc/GMT+4", "utc_offset_seconds,-10800": "Etc/GMT+3", "Time zone: GMT+1": "Etc/GMT-1", "Offset from UTC: +05:30": "Asia/Kolkata"}.items():
        assert R.desvio_no_cabecalho([linha])[0] == fuso
    assert not any(R.desvio_no_cabecalho([x]) for x in ("Start Time = 2025-10-07 15:08:15", "Time interval: 10", "Data offset = 4", "timezone,Brazil"))


def test_sensores_que_falham_juntos(tmp_path):
    d = clima(300, 48)
    d.loc[d.index[[100, 101, 300]], ["temp", "ur", "vento"]] = [-17.8, 255.0, 113.3]
    linhas = [f"{t:%Y-%m-%d %H:%M:%S},{x.temp},{x.ur},{x.vento}" for t, x in d.iterrows()]
    rel = AN.rodar("jun", [gravar(tmp_path, "a.csv", ["time,Temperature (°C),Humidity (%),Wind speed (m/s)", *linhas])], tmp_path / "x", "UTC; marca o fim do intervalo", **QUIETO)
    x = lido(rel, "temp_mean")
    assert rel["aprovado"] and x.min() > 15 and x.isna().sum() >= 3 and any("falham juntos" in a for a in rel["tentativas"][0]["avisos"])


def test_unidade_grudada_no_nome_e_rotulo_do_sensor():
    casos = {"Salon_HUMIDITY%<>Avg": "%", "Salon_CO2_CONCENTRATIONppm<>Avg": "ppm", "Meteo_Abs_humidityg/m3<>Avg": "g/m^3", "Salon_TEMPERATURE°C<>Avg": "degC", "PRESSUREhPa": "hPa", "RDO Saturation (%Sat) (1147)": "%", "Resistivity (Ω⋅cm) (1154)": "ohm cm"}
    for nome, u in casos.items():
        assert R.interpretar([nome], [""])[0].unidade == u, nome
    c = R.interpretar(["Wassergehalt, m³/m³ (LGR S/N: 1, SEN S/N: 2, LBL: Soil moisture 10cm)"], [""])[0]
    assert (c.limpo, c.unidade) == ("Wassergehalt Soil moisture 10cm", "m^3/m^3")
    assert R.interpretar(["Meteo_Abs_humidityg/m3<>Avg"], [""])[0].arm == ""


@pytest.mark.parametrize("desce", [False, True])
def test_sonda_na_agua(tmp_path, desce):
    n = 400
    t = pd.date_range("2026-03-01 15:08:15", periods=n, freq="2s" if desce else "5min")
    fundo = np.linspace(0, 9.8, n) if desce else np.full(n, 1.5)
    cab = ["Location Name = LAGO", "Time Offset = -04:00:00", "Date Time,Temperature (°C) (11558),Turbidity (NTU) (11543),Depth (m) (11479),Total Dissolved Solids (ppt) (11544),Barometric Pressure (mbar) (11535)"]
    p = gravar(tmp_path, "s.csv", [*cab, *[f"{h:%Y-%m-%d %H:%M:%S},{21 - z:.3f},{1 + z:.2f},{z:.3f},{0.03 + z / 1000:.4f},1002.{k % 10}" for k, (h, z) in enumerate(zip(t, fundo))]])
    rel = AN.rodar("son", [p], tmp_path / "x", **QUIETO)
    if desce:
        assert not rel["aprovado"] and "a sonda foi descida na água" in rel["tentativas"][0]["problemas"][0]
        return
    L, f = fichas(tmp_path / "x")
    assert not {"temp_mean", "tbrg_precip_total"} & set(f["variaveis"]) and {"atmos_pressure", "temperature_11558", "turbidity_11543", "total_dissolved_solids_11544"} <= set(f["variaveis"]) and L["leitura"]["tempo"]["fuso"] == "Etc/GMT+4"


def test_a_segunda_coluna_vale_se_a_primeira_nao_serve(tmp_path):
    d = clima(600, 24)
    linhas = [f"{t:%Y-%m-%d %H:%M:%S},,{x.temp},{x.ur}" for t, x in d.iterrows()]
    rel = AN.rodar("seg", [gravar(tmp_path, "a.csv", ["time,Temperature (°C),Temp (°C),RH (%)", *linhas])], tmp_path / "x", "UTC; marca o fim do intervalo", **QUIETO)
    confere(rel, "temp_mean", d.temp, 0.01, 600)


def test_a_altitude_diz_a_unidade_da_pressao():
    x = pd.Series([768.0, 769, 767, 768.5] * 10)
    assert R.unidade_pelo_valor("atmos_pressure", x)[0] is None and R.unidade_pelo_valor("atmos_pressure", x, 2200)[0] == "hPa" and R.unidade_pelo_valor("atmos_pressure", x, 0)[0] == "Torr"


def test_o_sol_desmente_o_lugar_suposto(tmp_path):
    d = clima(600, 48)                                 # a 59° O; o arquivo diz a hora de quem está 45° a leste
    h = d.index - pd.Timedelta(3, "h") + pd.Timedelta(3, "h")
    linhas = [f"{t:%Y-%m-%dT%H:%M:%S}+03:00,{x.temp},{x.ur},{x.rad}" for t, (_, x) in zip(h, d.iterrows())]
    p = gravar(tmp_path, "a.csv", ["time,Temperature (°C),RH (%),Solar Radiation (W/m²)", *linhas])
    rel = AN.rodar("lug", [p], tmp_path / "x", "marca o fim do intervalo", **QUIETO)
    assert not rel["aprovado"] and "--sitio" in rel["tentativas"][0]["problemas"][0] and "longitude -1" in rel["tentativas"][0]["problemas"][0]
    assert AN.rodar("lug", [p], tmp_path / "y", "marca o fim do intervalo", sitio={"lat": -3.0, "lon": -14.0, "alt": 40.0}, **QUIETO)["aprovado"]


def test_unidade_que_nao_conheco_sai_como_esta(tmp_path):
    d = clima(600, 24)
    linhas = [f"{t:%Y-%m-%d %H:%M:%S},{x.temp},{x.vento * 3:.2f}" for t, x in d.iterrows()]
    p = gravar(tmp_path, "a.csv", ["time,Air Temperature (°C),Sap flux density (g/m²/s¹)", *linhas])
    rel = AN.rodar("cop", [p], tmp_path / "x", "UTC; marca o fim do intervalo", **QUIETO)
    v = fichas(tmp_path / "x")[1]["variaveis"]["sap_flux_density"]
    assert rel["aprovado"] and v["copia"] and v["de"] == v["para"] == "g/m²/s¹"
    confere(rel, "sap_flux_density", (d.vento * 3).round(2), 0.01, 600)


def test_a_data_lida_tem_de_estar_escrita_na_linha():
    t = pd.date_range("2026-01-20 10:35", periods=900, freq="7min")
    for f in ("%m/%d/%Y %H:%M:%S", "%d/%m/%y %I:%M %p", "%Y%m%d%H%M", "%d %b %Y %H:%M", "%H:%M %d.%m.%Y", "%m/%d/%Y %H:%M:%S -0300"):
        assert T.algarismos_batem(T.Achado([0], f.replace("-0300", "%z"), 420, 0, t), T.Tabela("a", pd.DataFrame({0: t.strftime(f)}), [])), f
    h = pd.date_range("2026-01-20 01:00", periods=60, freq="h")                 # as 24:00 são as 00:00 do dia seguinte
    ate_24 = pd.DataFrame({0: [f"{x - pd.Timedelta(1, 'h'):%d/%m/%Y}" for x in h], 1: [f"{x.hour or 24}:00" for x in h]})
    assert T.algarismos_batem(T.Achado([0, 1], "%d/%m/%Y %H:%M", 3600, 0, h), T.Tabela("a", ate_24, []))
    assert not T.algarismos_batem(T.Achado([0], "%m/%d/%y%H", 420, 0, t), T.Tabela("a", pd.DataFrame({0: ["01/25/2023"] * 50}), []))


def test_a_legenda_depois_da_tabela(tmp_path):
    d = clima(3600, 48)
    linhas = [f"{t:%Y%m%d:%H%M},{x.temp},{x.vento},{x.dir:.1f}" for t, x in d.iterrows()]
    pe = ["", "T2: 2-m air temperature (degree Celsius)", "W10: 10-m wind speed (m/s)", "WD: 10-m wind direction (0 = N, 90 = E) (degree)", "Feito por alguém, 2001-2026"]
    rel = AN.rodar("pe", [gravar(tmp_path, "a.csv", ["time,T2,W10,WD", *linhas, *pe])], tmp_path / "x", "UTC; marca o fim da hora", **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    for var, col in (("temp_mean", "temp"), ("wspd_mean", "vento"), ("wdir_mean", "dir")):
        confere(rel, var, d[col], 0.01, 3600)


def test_rumo_do_vento_com_outros_nomes():
    for nome in ("Wind Bearing (degrees)", "wind_degree", "wind_from_direction", "Wind Heading (°)", "winddeg", "wind_dirn"):
        assert R.interpretar([nome], [""])[0].arm == "wdir_mean", nome



# ---------------------------------------------------------------- o que a quinta medida mostrou

def _problema(rel: dict) -> str:
    assert not rel["aprovado"]
    return rel["tentativas"][0]["problemas"][0]


def test_nomes_com_um_campo_a_mais(tmp_path):
    d = clima(600, 24)
    linhas = [f"{t:%Y-%m-%d %H:%M:%S},{x.temp * 1.8 + 32:.2f},{x.ur},{x.orvalho * 1.8 + 32:.2f},{x.pres}" for t, x in d.iterrows()]
    rel = AN.rodar("mai", [gravar(tmp_path, "a.csv", ["time,temp_f,humidity,dewpoint_f,pressure,gas", *linhas])], tmp_path / "x", "UTC; marca o fim do intervalo", **QUIETO)
    confere(rel, "temp_mean", d.temp, 0.01, 600)
    confere(rel, "atmos_pressure", d.pres / 10, 0.001, 600)
    texto = (tmp_path / "x" / "RELATORIO.md").read_text(encoding="utf-8")
    assert "supus que o último, 'gas', é o que ficou sem coluna" in texto.split("## Como")[0]
    # a que falta é a primeira medida: os números não casam com os nomes, e não se entrega nada trocado
    rel = AN.rodar("mei", [gravar(tmp_path, "b.csv", ["time,gas,temp_f,humidity,dewpoint_f,pressure", *linhas])], tmp_path / "y", "UTC", **QUIETO)
    assert "--nomes" in _problema(rel)


def test_nomes_no_comeco_e_numeros_no_resto_do_cabecalho(tmp_path):
    d = clima(600, 24)
    linhas = [f"{t:%m/%d/%y %H:%M:%S},{x.temp},{x.ur},0.00,0.00,16,2,STAT,60,LAT" for t, x in d.iterrows()]
    p = gravar(tmp_path, "9_2026-03-02.csv", ["DATE,T,RH,WD,WS,114,32,2,-3,6,0", *linhas])
    rel = AN.rodar("sob", [p], tmp_path / "x", "Monitor em UTC; marca o fim do intervalo; temperatura em °C, umidade em %.", **QUIETO)
    confere(rel, "temp_mean", d.temp, 0.01, 600)
    assert not {"wspd_mean", "wdir_mean"} & set(fichas(tmp_path / "x")[1]["variaveis"]) and any("há anemômetro?" in x for x in rel["perguntas"])
    texto = (tmp_path / "x" / "RELATORIO.md").read_text(encoding="utf-8").split("## Como")[0]
    assert "valem os 5 nomes do começo" in texto and "a ordem do dia e do mês" not in texto        # o nome do arquivo decide


def test_data_e_hora_separadas_so_nos_nomes(tmp_path):
    d = clima(600, 24)
    linhas = [f"{t:%Y-%m-%d %H:%M:%S},{x.temp},{x.ur}" for t, x in d.iterrows()]
    rel = AN.rodar("sep", [gravar(tmp_path, "a.csv", ["Date,Time,Temperature (°C),RH (%)", *linhas])], tmp_path / "x", "UTC; marca o fim do intervalo", **QUIETO)
    confere(rel, "temp_mean", d.temp, 0.01, 600)
    confere(rel, "rh_mean", d.ur, 0.05, 600)


@pytest.mark.parametrize("anda", [True, False])
def test_cabecalho_de_muitas_linhas(tmp_path, anda):
    n = 300
    t = pd.date_range("2026-03-01 10:00", periods=n, freq="1min")
    lat = 51.41 + (np.arange(n) * 4e-4 if anda else 0)
    cab = [",lat,long,11,11,12,12", ",,,result,resultQuality,result,resultQuality", "description,,,Weather mast,Weather mast,Weather mast,Weather mast",
           "observation_type,,,Air temperature,Air temperature,Relative humidity,Relative humidity", "units,,,Degrees Celsius,Degrees Celsius,Percent,Percent", "phenomenonTime,,,,,,"]
    linhas = [f"{h:%Y-%m-%d %H:%M:%S},{a:.5f},3.03,{20 + k % 7 / 10},{1 + k % 2},{80 + k % 9},2" for k, (h, a) in enumerate(zip(t, np.broadcast_to(lat, n)))]
    rel = AN.rodar("nav", [gravar(tmp_path, "a.csv", [*cab, *linhas])], tmp_path / "x", **QUIETO)
    if anda:
        assert "o aparelho se move" in _problema(rel)
        return
    v = fichas(tmp_path / "x")[1]["variaveis"]
    assert rel["aprovado"] and not [n for n, x in v.items() if "uality" in x["coluna"]], v
    x = lido(rel, "temp_mean").dropna()
    assert len(x) == n and x.between(19.9, 20.7).all() and any("das colunas de latitude e longitude: 51.41, 3.03" in y for y in rel["notas"])


def test_o_prazo_no_nome_nao_e_a_medida_da_linha():
    nomes = ["temperature_24h_mean", "humidity_24h_mean", "rain_1h_mm", "temperature_c", "wind_deg", "visibility_m", "rain_30min (mm)", "Wind Speed 10m (m/s)"]
    c = {x.nome: x for x in R.interpretar(nomes, [""] * len(nomes))}
    assert not any(c[n].arm for n in ("temperature_24h_mean", "humidity_24h_mean", "rain_1h_mm", "visibility_m", "rain_30min (mm)"))
    assert (c["temperature_c"].arm, c["wind_deg"].arm, c["Wind Speed 10m (m/s)"].arm, c["visibility_m"].unidade) == ("temp_mean", "wdir_mean", "wspd_mean", "m")


def test_legenda_com_a_unidade_ao_lado_do_nome(tmp_path):
    d = clima(900, 24)
    cab = ["# Servico de irradiacao", "# Site latitude (positive means North);-2.145", "# Site longitude (positive means East);-59.0", "# Elevation (m);130", f"# Date beginning;{d.index[0]:%Y-%m-%d}",
           f"# Date end;{d.index[-1]:%Y-%m-%d}", "# Time reference (hour);UT", "# Date - Instant;The date or instant given for each value corresponds to the end of the summarization",
           "# Irradiation (Wh/m2);Irradiation over the period (-999 if no data)", "# Clear-Sky (Wh/m2);Irradiation over the period if the sky were clear", "# Temperature (K);Temperature at 2 m above ground",
           "# Relative humidity (%);Relative humidity at 2 m above ground", "# Rainfall (kg/m2);Rainfall (= rain depth in mm)", "# Date;Time;Global Horiz;Clear-Sky;Temperature;Relative Humidity;Rainfall"]
    linhas = [f"{(t - pd.Timedelta(1, 's')):%Y-%m-%d};{'24:00' if t.hour == t.minute == 0 else f'{t:%H:%M}'};{x.rad / 4:.4f};{x.rad / 3:.4f};{x.temp + 273.15:.2f};{x.ur};{x.chuva:.6f}" for t, x in d.iterrows()]
    rel = AN.rodar("sol", [gravar(tmp_path, "a.csv", [*cab, *linhas])], tmp_path / "x", **QUIETO)
    assert rel["aprovado"], rel["tentativas"]
    L, f = fichas(tmp_path / "x")
    assert (L["leitura"]["tempo"]["fuso"], L["leitura"]["tempo"]["marca"]) == ("UTC", "fim") and f["variaveis"]["tbrg_precip_total"]["de"] == "kg/m^2" and "clear_sky" in f["variaveis"]
    for var, certo, folga in (("temp_mean", d.temp, 0.01), ("down_short_hemisp", d.rad, 0.01), ("rh_mean", d.ur, 0.05), ("tbrg_precip_total", d.chuva, 1e-3)):
        confere(rel, var, certo, folga, 900)
    with netCDF4.Dataset(rel["netcdfs"][0]) as ds:
        assert float(ds["lat"][...]) == pytest.approx(-2.145)


def test_sem_a_data_e_tabelas_com_titulo(tmp_path):
    d = clima(60, 6)
    rel = AN.rodar("hor", [gravar(tmp_path, "medidor.csv", ["Zeit [hh:mm:ss];Temperatur [°C]", *[f"{t:%H:%M:%S};{x.temp}" for t, x in d.iterrows()]])], tmp_path / "x", **QUIETO)
    assert "as linhas só trazem a hora" in _problema(rel) and "sem a data" in _problema(rel)
    h, linhas = clima(3600, 72), ["=== PREVISAO ===", "Vento: km/h", ""]
    for dia, x in h.groupby((h.index - pd.Timedelta(1, "s")).normalize()):
        linhas += ["=" * 60, f"DIA {dia:%d.%m.%Y}", "=" * 60, "", "Hora  | Temp °C | Vento | Tempo", "-" * 40, *[f"{t:%H:%M} | {y.temp} | 167 S/{y.vento:.0f} | 61 Chuva" for t, y in x.iterrows()], ""]
    problema = _problema(AN.rodar("pre", [gravar(tmp_path, "previsao_20260302.txt", linhas)], tmp_path / "y", **QUIETO))
    assert "a data está só nos títulos" in problema and "strftime" not in problema and "format=" not in problema


def test_utc_com_z_minusculo(tmp_path):
    d = clima(120, 12)
    linhas = [f"{t:%Y/%m/%dT%H:%M:%S}z,{x.temp},{x.ur}" for t, x in d.iterrows()]
    rel = AN.rodar("zed", [gravar(tmp_path, "a.csv", ["UTCDateTime,Temperature (°C),RH (%)", *linhas])], tmp_path / "x", "marca o fim do intervalo", **QUIETO)
    confere(rel, "temp_mean", d.temp, 0.01, 120)
    assert "o fuso do relógio" not in (tmp_path / "x" / "RELATORIO.md").read_text(encoding="utf-8").split("## Como")[0]
    assert T.ler_texto(pd.Series(["2025-05-12T00:01:55z"]), "ISO8601")[1]


def test_unidades_da_descricao_para_colunas_noutra_lingua():
    d = ("Estação num rio: vazão em ft³/s, temperatura da água em °C, oxigênio dissolvido em mg/L e pH. PM2.5 e PM10 em µg/m³; CO, NO e O3 em ppb; "
         "umidade do solo e do ar em %, pressão em hPa. Visibilidade em m.")
    dita = lambda nome: R.unidade_dita_da_coluna(R.interpretar([nome], [""])[0], d)     # noqa: E731
    certo = {"Discharge": "ft^3/s", "Temperature": "degC", "Dissolved oxygen": "mg/L", "PM2.5": "ug/m^3", "PM10": "ug/m^3", "CO": "ppb", "NO": "ppb", "O3": "ppb", "Soil_Moisture": "%", "visibility": "m",
             "pH": "", "Soil_Temperature": "", "Conductivity": "", "CO2": ""}
    assert {n: dita(n) for n in certo} == certo
    classe = "Poluentes em µg/m³ e vento em m/s, material particulado em ng/m³"
    assert [R.unidade_dita_da_coluna(R.interpretar([n], [""])[0], classe) for n in ("no2", "so2", "pm2_5_cf_1", "pm2.5_aqi", "p_0_3_um", "wind")] == ["ug/m^3", "ug/m^3", "ug/m^3", "", "", "m/s"]


def test_t_ao_lado_da_umidade_e_no_ao_lado_do_no2(tmp_path):
    d = clima(600, 24)
    linhas = [f"{t:%Y-%m-%d %H:%M:%S},{x.temp + 9},{x.temp},{x.ur},{x.vento * 10:.1f},{x.vento * 4:.1f}" for t, x in d.iterrows()]
    p = gravar(tmp_path, "a.csv", ["DATE,TE,T,RH,NO,NO2", *linhas])
    rel = AN.rodar("sig", [p], tmp_path / "x", "UTC; marca o fim do intervalo; NO e NO2 em ppb", **QUIETO)
    confere(rel, "temp_mean", d.temp, 0.01, 600)
    confere(rel, "no", (d.vento * 10).round(1), 0.01, 600)
    assert "a unidade de temp_mean (degC)" in (tmp_path / "x" / "RELATORIO.md").read_text(encoding="utf-8").split("## Como")[0]


def test_o_numero_da_etiqueta_nao_e_a_hora(tmp_path):
    r = np.random.default_rng(3)
    dias = pd.date_range("2024-02-20", periods=40, freq="9D")
    linhas = [f"M{k % 9},{d:%m/%d/%Y},{tag},{1 + r.random():.3f}" for k, d in enumerate(dias) for tag in (*range(1, 13), *range(101, 113))]
    problema = _problema(AN.rodar("tag", [gravar(tmp_path, "a.csv", ["sample,measurement_day,tag,CH4 (ppm)", *linhas])], tmp_path / "x", **QUIETO))
    assert "não achei a data e a hora" in problema or "só trazem a data" in problema


def test_o_lugar_no_cabecalho():
    certo = {("Lat/Lon: 51.41, 3.03",): (51.41, 3.03), ("Latitude: 51,41", "Longitude: 3,03"): (51.41, 3.03), ("Lat: -2.1 Lon: -59.0 Alt: 130 m",): (-2.1, -59.0), (",lat,long,11,11,12,12",): None,
             ("# Site latitude (positive means North);41.006", "# Site longitude (positive means East);28.976"): (41.006, 28.976)}
    for linhas, lugar in certo.items():
        x = R.sitio_no_cabecalho(list(linhas))
        assert (x and (x["lat"], x["lon"])) == lugar, linhas


def test_a_hora_final_do_arquivo_nao_e_a_marca():
    from geracao_netcdf import deteccao
    assert deteccao._marca_do_cabecalho(["Hora final: 23:59", "Hora inicial: 00:00"]) is None
    assert deteccao._marca_do_cabecalho(["End of period: 2020-02-01", "Estação 3"]) is None
    assert deteccao._marca_do_cabecalho(["# Date beginning;2004-04-01", "# Date end;2004-04-01", "# Note;Each time stamp marks the end of the interval"]) == "fim"


def test_o_comando_aceita_um_lugar_ao_sul(tmp_path, capsys):
    d = clima(600, 24)
    p = gravar(tmp_path, "a.csv", ["time,Temperature (°C),RH (%)", *[f"{t:%Y-%m-%d %H:%M:%S},{x.temp},{x.ur}" for t, x in d.iterrows()]])
    assert AN.main(["--nome", "sul", "--entrada", str(p), "--saida", str(tmp_path / "x"), "--sitio", "-2.18,-59.02,60", "--descricao", "UTC; marca o fim do intervalo"]) == 0
    with netCDF4.Dataset(next((tmp_path / "x").glob("*.nc"))) as ds:
        assert float(ds["lat"][...]) == pytest.approx(-2.18) and float(ds["alt"][...]) == pytest.approx(60)
    assert "o lugar do aparelho" not in capsys.readouterr().out.split("## Como")[0]
