"""Aparelhos descritos só por fichas: Picarro, MAAP, medidor de campo elétrico e GNSS. Os arquivos são inventados,
no formato dos que estão no FTP, com defeitos de verdade: linha estragada, valor colado, relógio torto."""
import json
import math
from pathlib import Path

import netCDF4
import numpy as np
import pandas as pd
import pytest

from geracao_netcdf import aparelho_novo as AN, atto, autoconferencia as AC, coleta as C, ficha as F, fisica_ficha as FF, identidades as ID
from geracao_netcdf.aparelhos import caminho_do_aparelho, carregar
from geracao_netcdf.esquema import carregar_constantes
from tests.test_rotina_diaria import CALADO, FTPFalso, T, ftp  # noqa: F401 - fixture

NOVOS = ("picarro", "maap", "efm", "gnss")


# ---------------------------------------------------------------- os arquivos

def picarro(inicio="2026-12-19 00:00:03", horas=2, semente=1, trocada=False) -> str:
    """Uma linha a cada 1,05 s, com a válvula mudando de entrada a cada 5 minutos. Cada entrada tem o seu CO2, e
    o ar da anterior ainda é medido por um minuto depois da troca."""
    r = np.random.default_rng(semente)
    n = int(horas * 3600 / 1.05)
    seg = np.arange(n) * 1.05
    t = pd.Timestamp(inicio) + pd.to_timedelta(seg, unit="s")
    pos = (seg // 300).astype(int) % 6 + 1
    ar = np.where(seg % 300 < 60, np.roll(pos, int(300 / 1.05)), pos)
    seco12 = 400 + 20.0 * ar + r.normal(0, 0.05, n)
    h2o = 0.03 + 0.005 * np.sin(seg / 500)
    seco13 = seco12 * 0.0111
    umido12, umido13 = (x * (1 - 0.0183 * h2o) for x in (seco12, seco13))
    if trocada:
        seco12, umido12 = umido12 * 1.02, seco12
    linhas = ["DATE TIME EPOCH_TIME MPVPosition CavityPressure CavityTemp 12CO2 12CO2_dry 13CO2 13CO2_dry H2O CH4 Delta_Raw Ratio_Raw"]
    for i in range(n):
        x = t[i].floor("ms")
        linhas.append(f"{x:%Y-%m-%d}   {x:%H:%M:%S}.{x.microsecond // 1000:03d}   {x.timestamp():.3f}   {pos[i]:.10E}   1.4000E+02   4.5000E+01   {umido12[i]:.10E}   "
                      f"{seco12[i]:.10E}   {umido13[i]:.10E}   {seco13[i]:.10E}   {h2o[i]:.10E}   1.95   -10.5   {umido13[i] / umido12[i]:.10E}")
    return "\r\n".join(linhas) + "\r\n"


def maap(inicio="2026-12-02 00:01:00", n=600, adiantado_min=3.0) -> str:
    """Uma linha a cada 5 min, sem nomes: a massa no filtro cresce com a concentração vezes 0,5 m3/h."""
    r = np.random.default_rng(2)
    t = pd.date_range(inicio, periods=n, freq="5min")
    bc = np.round(0.7 + 0.3 * np.sin(np.arange(n) / 40) + r.normal(0, 0.05, n), 2)
    massa = np.cumsum(bc * 0.5 / 12) % 10
    linhas = ["\x8c\x07~x\x00:06:00 000000"]                               # a serial ligada no meio de uma linha
    for i in range(n):
        pc = t[i] - pd.Timedelta(minutes=adiantado_min)
        media = "-0.9002147E+1" if i % 50 == 7 else " 0.4935610E+3"
        linhas.append(f"[{pc:%Y-%m-%d %H:%M:%S}.123] {t[i]:%y-%m-%d  %H:%M:%S} {'0A0000' if i == 3 else '000000'}   {bc[i]:.2f}   {massa[i]:.2f}   500   0.00{media}   0.69   0.96")
    return "\r\n".join(linhas) + "\r\n"


def gnss(inicio="2025-12-09 00:00:00", n=300) -> str:
    t = pd.date_range(inicio, periods=n, freq="10min")
    k = np.arange(n)
    P, temp = np.round(1005 + 2 * np.sin(k / 20), 2), np.round(26 + 5 * np.sin(k / 23), 2)
    zhd, zwd, tm = 0.0022829 * P, 0.30 + 0.05 * np.sin(k / 37), 121.3 + 0.5574 * (temp + 273.15)
    linhas = []
    for i in range(n):
        h, w = round(zhd[i], 4), round(zwd[i], 4)
        pwv = zwd[i] * 216685 / (373900 / tm[i] + 22.1)
        contador = "" if i < 40 else f"{(i - 40) * 600} "                   # o arquivo mudou de jeito no meio
        linhas.append(f"{contador}cafe {'RADIO' if i < 100 else 'GNSSM'} {t[i]:%Y%m%d%H%M%S} {int((t[i] - pd.Timestamp('2000-01-01 12:00')).total_seconds())} "
                      f"{P[i]:.2f} {temp[i]:.2f} {110 if i % 3 else 80:.2f} {h + w:.4f} {h:.4f} {w:.4f} {tm[i]:.2f} {pwv:.4f}")
    return "\n".join(linhas) + "\n"


def efm(inicio="2026-05-10 00:01:00", n=1440) -> str:
    t = pd.date_range(inicio, periods=n, freq="min")
    cab = ['"TOA5","EFM_ATTO","CR1000","75467","CR1000.Std.32.05","CPU:x.CR1","8190","slow"',
           '"TIMESTAMP","RECORD","Sigla_EFM","Latitude","Longitude","Altitude","E_field_Avg","leakage_cur_Avg","Tensao_Bateria_Avg","Bateria_Litio_Avg","Umidade_Interna_Avg","Temp_Interna_Avg"',
           '"TS","RN","","Gdec","Gdec","m","V/m","nA","V","V","%","C"', '"","","Smp","Smp","Smp","Smp","Avg","Avg","Avg","Avg","Avg","Avg"']
    return "\r\n".join(cab + [f'"{t[i]:%Y-%m-%d %H:%M:%S}",{1000 + i},"EFM_ATTO",-2.18,-59.02,40,{-95 + 20 * math.sin(i / 90):.3f},-0.043,12.84,2.175,{60 + i % 7},{25 + i % 5}'
                              for i in range(n)]) + "\r\n"


def ler(nome: str, texto: str, pasta: Path, arquivo: str = "bruto.dat"):
    (pasta / arquivo).write_bytes(texto.encode("latin-1"))
    const = carregar_constantes(caminho_do_aparelho(nome) / "variables_info.json")
    return carregar(nome).ler([pasta / arquivo], const)


# ---------------------------------------------------------------- as fichas registradas

@pytest.mark.parametrize("nome", NOVOS)
def test_esquema_em_dia_com_a_ficha(nome):
    """O netCDF_info.json sai da ficha da física: quem muda uma gera o outro."""
    pasta = caminho_do_aparelho(nome)
    ficha = json.loads((pasta / "ficha_fisica.json").read_text(encoding="utf-8"))
    assert FF.esquema(ficha, AN.SITIO_ATTO) == json.loads((pasta / "netCDF_info.json").read_text(encoding="utf-8"))
    assert C.fonte(nome)["pasta"] and nome in atto.conhecidos() and nome not in atto.APARELHOS


def test_picarro_medias_e_a_troca_de_entrada(tmp_path):
    t = ler("picarro", picarro(), tmp_path)
    assert all(c["ok"] for c in t.attrs["conferencias"]) and len(t.attrs["conferencias"]) == 3
    assert len(t) in (120, 121) and set(t["Interval"]) == {60.0}
    minuto = t[(t["__assentando"] == 0) & (t["__amostras"] > 50)]
    verdade = (400 + 20.0 * minuto["inlet_position__media"]) * 1.0111
    assert len(minuto) > 40 and np.allclose(minuto["co2_dry__media"], verdade, atol=0.1)       # longe da troca, cada entrada é a dela
    assert (minuto["co2_dry__desvio"] < 0.1).all()
    # os 2 primeiros minutos de cada entrada ainda trazem o ar da anterior, e é o que a marca diz
    ruim = t[t["__assentando"] == 1]
    assert np.abs(ruim["co2_dry__media"] - (400 + 20.0 * ruim["inlet_position__media"]) * 1.0111).max() > 10


def test_conta_que_nao_fecha_e_alerta(tmp_path):
    t = ler("picarro", picarro(horas=0.3, trocada=True), tmp_path)
    achados = AC.contas("picarro", t.attrs["conferencias"], "2026-12-19")
    assert [a.nivel for a in achados] == ["alerta", "ok", "ok"] and "coluna trocada" in achados[0].mensagem


def test_maap_linha_estragada_valor_colado_e_relogio(tmp_path):
    t = ler("maap", maap(adiantado_min=-4.0), tmp_path)
    assert len(t) == 600 and t.index[0] == T("2026-12-01 23:56") and set(t["Interval"]) == {300.0}
    conta, = t.attrs["conferencias"]
    assert conta["ok"] and conta["fracao"] > 0.97
    assert any("4.0 min atrasado" in a for a in t.attrs["avisos"]) and any("1 linha(s) cortada(s)" in a for a in t.attrs["avisos"])
    ficha = carregar("maap").ficha_fisica
    assert FF.valores(ficha, "instrument_status", t, 300.0)[3] == 0x0A0000
    assert FF.valores(ficha, "sample_flow", t, 300.0)[0] == pytest.approx(500 / 60)


def test_gnss_dois_jeitos_no_mesmo_arquivo(tmp_path):
    t = ler("gnss", gnss(), tmp_path)
    assert len(t) == 300 and all(c["ok"] and c["fracao"] == 1 for c in t.attrs["conferencias"])
    ficha = carregar("gnss").ficha_fisica
    assert set(FF.valores(ficha, "met_source", t, 600.0)) == {1.0, 2.0}
    a = AC.faixas("gnss", {n: FF.valores(ficha, n, t, 600.0) for n in ficha["variaveis"]}, ficha)
    ur = next(x for x in a if "rh_mean" in x.mensagem)
    assert (ur.nivel, ur.codigo) == ("aviso", "SENSOR_RUIM") and "satura" in ur.mensagem
    # as duas parcelas trocadas somam o mesmo, e a faixa de cada uma é que não: quem acusa é a conta da pressão
    trocado = "\n".join(" ".join([*x.split()[:-4], x.split()[-3], x.split()[-4], *x.split()[-2:]]) for x in gnss().splitlines())
    ok = [c["ok"] for c in ler("gnss", trocado, tmp_path, "outro.dat").attrs["conferencias"]]
    assert ok == [True, False, False, True]


def test_bateria_de_litio_pede_manutencao(tmp_path):
    t = ler("efm", efm(), tmp_path)
    ficha = carregar("efm").ficha_fisica
    a, = AC.faixas("efm", {n: FF.valores(ficha, n, t, 60.0) for n in ficha["variaveis"]}, ficha)
    assert (a.nivel, a.codigo) == ("aviso", "MANUTENCAO") and "2.17 V" in a.mensagem and "lítio" in a.mensagem


# ---------------------------------------------------------------- do FTP ao NetCDF

@pytest.mark.parametrize("nome,caminho,texto,dia,passos", [
    ("maap", "MAAP/MAAP_Campina/campina_maap_20261202", maap(n=600), "2026-12-03", 288),
    ("gnss", "GNSS/timeSeries.ATTO.txt", gnss(), "2025-12-10", 144),
    ("efm", "FieldMill/manual/EFM_ATTO_slow_2026_05_10_0001.dat", efm(), "2026-05-10", 1440),
    ("picarro", "Picarro/2026/12/19/CFGDS2402-20261219-000003Z-DataLog_User.dat", picarro(horas=1), "2026-12-19", 1440)])
def test_rotina_com_um_aparelho_da_ficha(ftp, tmp_path, nome, caminho, texto, dia, passos):  # noqa: F811
    ftp.por(caminho, texto.encode("latin-1"), f"{T(dia) + pd.Timedelta(hours=12):%Y-%m-%d %H:%M}")
    achados = atto.processar([nome], [T(dia)], tmp_path / "dados", tmp_path / "saida", figuras=False, **CALADO)
    assert not [a for a in achados if a.nivel == "alerta" and a.codigo not in ("SEM_DADO",)], [a.mensagem for a in achados]
    nc, = (tmp_path / "saida" / nome).glob("*.nc")
    with netCDF4.Dataset(nc) as ds:
        assert len(ds.dimensions["time"]) == passos and ds.datastream == f"att{nome}CA.b1"
        if nome == "picarro":
            q = ds["qc_co2_dry"][:].filled(0)
            assert (q[:2] & 16 > 0).all() and (q[3:5] & 16 == 0).all() and ds["number_samples"][2] in (57, 58)
            assert "MPVPosition" in ds["qc_co2_dry"].bit_5_description and "co2_dry_std" in ds.variables
        if nome == "gnss":
            assert ds["met_source"].flag_meanings == "RADIO GNSSM" and ds["met_source"][:].filled(0)[-1] == 2
    assert atto.processar([nome], [T(dia)], tmp_path / "dados", tmp_path / "saida2", baixar=False, figuras=False, **CALADO)     # sem rede, do espelho
    assert list((tmp_path / "saida2" / nome).glob("*.nc"))


def test_que_arquivos_cobrem_o_dia():
    def ent(*nomes):
        return [C.Entrada(n, n, "", "") for n in nomes]
    p = C.fonte("picarro")
    horas = ent(*[f"CFGDS2402-20261219-{h:02d}3304Z-DataLog_User.dat" for h in range(24)], "CFGDS2402-20261218-223304Z-DataLog_User.dat",
                "CFGDS2402-20261218-213304Z-DataLog_User.dat", "CFGDS2402-20261220-003304Z-DataLog_User.dat", "outro.dat")
    achados = [e.nome[10:25] for e in C._escolher(p, horas, T("2026-12-19"))]
    assert len(achados) == 25 and achados[0] == "20261218-223304" and achados[-1] == "20261219-233304"
    m = C.fonte("maap")
    blocos = ent("campina_maap_20261008", "campina_maap_20261119", "campina_maap_20261215.txt", "202612.log")
    assert [e.nome for e in C._escolher(m, blocos, T("2026-11-01"))] == ["campina_maap_20261008"]
    assert [e.nome for e in C._escolher(m, blocos, T("2026-11-19"))] == ["campina_maap_20261008", "campina_maap_20261119"]
    assert [e.nome for e in C._escolher(m, blocos, T("2027-01-01"))] == ["campina_maap_20261215.txt"]
    assert C._escolher(m, blocos, T("2026-10-01")) == []


# ---------------------------------------------------------------- as contas entre colunas

def tabela(**cols) -> pd.DataFrame:
    n = len(next(iter(cols.values())))
    return pd.DataFrame(cols, index=pd.date_range("2026-01-01", periods=n, freq="min"))


@pytest.mark.parametrize("ruim", ["__import__('os').system('ls')", "{a}.sum()", "{a}[0]", "abs(x={a})", "lambda: 1", "{a} if 1 else 2", "exec('1')", "'a' * 9",
                                  "{a} and {b}", "[1, 2]", "a + 1", "True"])
def test_expressao_nao_e_codigo(ruim):
    with pytest.raises(ID.ExpressaoInvalida):
        ID.avaliar(ruim, tabela(a=np.arange(5.0), b=np.arange(5.0)))


def test_contas_das_expressoes():
    t = tabela(**{"12CO2": np.array([1.0, 2.0, 4.0]), "b": np.array([3.0, 3.0, 3.0])})
    assert ID.avaliar("({12CO2} + {b}) * 2 ** 2 - -1", t).tolist() == [17, 21, 29]
    assert np.allclose(ID.avaliar("raiz(maximo({12CO2}, {b}))", t), np.sqrt([3, 3, 4]))
    assert ID.avaliar("variacao({12CO2})", t)[1:].tolist() == [1, 2] and ID.avaliar("dt", t)[1:].tolist() == [60, 60]
    with pytest.raises(ID.ExpressaoInvalida, match="não existe"):
        ID.avaliar("{c}", t)
    r, = ID.conferir([{"nome": "x", "a": "{b}", "b": "3", "tolerancia": 0, "quando": ["{12CO2} > 1", "dt < 100"]}], t)
    assert (r["linhas"], r["fracao"], r["ok"]) == (2, 1.0, True)
    assert ID.problemas([{"a": "{b}", "b": "3"}, {"a": "{b}"}, {"a": "{b} ++", "b": "1", "tolerancia": 1}]) and ID.problemas("x")


def test_acha_as_relacoes_sozinho():
    r = np.random.default_rng(0)
    n = 900
    seco, umido = np.round(2.29 + r.normal(0, 0.002, n), 4), np.round(0.3 + r.normal(0, 0.03, n), 4)
    bc = np.round(np.abs(r.normal(0.8, 0.2, n)), 2)
    t = tabela(c0=seco + umido, c1=seco, c2=umido, c3=bc, c4=np.round(np.cumsum(bc * 0.5 / 60), 3), c5=r.normal(0, 1, n),
               c6=np.arange(n) * 60 + (pd.Timestamp("2026-01-01") - pd.Timestamp("2000-01-01 12:00")).total_seconds(), c7=np.round(1.8 * bc + 32, 3))
    achadas = {(x["tipo"], x["colunas"][0]): x for x in ID.relacoes(t)}
    assert set(achadas) == {("soma", "c0"), ("acumulado", "c4"), ("relogio", "c6"), ("proporcional", "c7")}
    assert "J2000" in achadas["relogio", "c6"]["texto"] and achadas["acumulado", "c4"]["colunas"] == ["c4", "c3"]
    assert "0.5 vezes" in achadas["acumulado", "c4"]["texto"]


# ---------------------------------------------------------------- o que o agente acha num arquivo desconhecido

@pytest.mark.parametrize("texto,colunas,formato,limpar,passo,conta", [
    (picarro(horas=0.5), ["DATE", "TIME"], "ISO8601", [], 1, "EPOCH_TIME"),
    ("\n".join(maap().splitlines()[1:]), ["c0", "c1"], "%y-%m-%d %H:%M:%S", ["prefixo_entre_colchetes", "menos_colado"], 300, "'c4' acumula 'c3'"),
    (gnss(), ["c2"], "%Y%m%d%H%M%S", ["campos_a_mais_na_frente"], 600, "'c7' = 'c9' + 'c8'")])
def test_detectores_num_formato_novo(tmp_path, texto, colunas, formato, limpar, passo, conta):
    p = tmp_path / "x_2026.dat"
    p.write_text(texto, encoding="latin-1")
    leitura, _, notas = AN.propor_leitura([p], "novo")
    L = leitura["leitura"]
    assert (L["tempo"]["colunas"], L["tempo"]["formato"], L.get("limpar", [])) == (colunas, formato, limpar), notas
    achado, contas = AN.olhar_as_colunas(leitura, [p])
    assert achado == pytest.approx(passo, rel=0.1) and any(conta in c for c in contas), contas


def test_nome_parecido_nao_vira_umidade():
    cab = {"nomes": ["leakage_cur_Avg", "CavityPressure", "Umidade_Interna_Avg", "RH", "ws_10m", "Bateria_V"], "unidades": ["nA", "", "%", "%", "m/s", "V"]}
    f, notas = AN.propor_fisica("x", cab)
    # a que não é uma das medidas conhecidas entra com o nome e a unidade dela
    assert {k: v["coluna"] for k, v in f["variaveis"].items()} == {"rh_mean": "RH", "wspd_mean": "ws_10m", "logger_volt": "Bateria_V", "leakage_cur_avg": "leakage_cur_Avg"}
    assert any("de dentro do aparelho" in n and "CavityPressure" in n and "Umidade_Interna_Avg" in n for n in notas)


def test_agente_registra_o_aparelho_com_medias(tmp_path):
    p = tmp_path / "log.dat"
    p.write_text(picarro(horas=0.5), encoding="utf-8")
    r = AN.rodar("isotopos", [p], tmp_path / "novo", descricao="relógio em UTC", log=lambda *_: None)
    md = (tmp_path / "novo" / "RELATORIO.md").read_text(encoding="utf-8")
    assert r["aprovado"], md
    assert "médias de 1 minuto" in md and "conta entre colunas" in md and len(r["netcdfs"]) == 1


def test_ficha_errada_diz_o_que_corrigir():
    base = {"aparelho": "x", "variaveis": {"a": {"coluna": "A", "de": "ppm", "para": "ppm", "long_name": "a"}}}
    casos = [({"a": {"coluna": "A", "expressao": "{B}", "de": "ppm", "para": "ppm", "long_name": "a"}}, "e não as duas"),
             ({"a": {"expressao": "{B}.x", "de": "ppm", "para": "ppm", "long_name": "a"}}, "não é permitido"),
             ({"a": {"coluna": "A", "operacao": "codigo", "long_name": "a"}}, "precisa de 'codigos'")]
    for variaveis, texto in casos:
        with pytest.raises(FF.FichaFisicaInvalida, match=texto):
            FF.normalizar({**base, "variaveis": variaveis})
    with pytest.raises(FF.FichaFisicaInvalida, match="'assenta_s' só faz sentido"):
        FF.normalizar({**base, "agregar": {"assenta_s": 60}})
    with pytest.raises(FF.FichaFisicaInvalida, match="tolerancia"):
        FF.normalizar({**base, "conferencias": [{"a": "{A}", "b": "1"}]})
    with pytest.raises(F.FichaInvalida, match="limpar"):
        F.normalizar({"leitura": {"separador": ",", "decimal": ".", "tempo": {"colunas": ["t"], "formato": "unix"}, "colunas": {}, "limpar": ["regex"]}})


def test_media_de_direcao_passa_pelo_norte():
    ficha = {"aparelho": "x", "agregar": {}, "variaveis": {"wdir": {"coluna": "d", "de": "degree", "para": "degree", "long_name": "d"}}}
    t = pd.DataFrame({"d": [350.0, 10.0, 355.0, 5.0], "Interval": 15.0}, index=pd.date_range("2026-01-01", periods=4, freq="15s"))
    a = FF.agregar(FF.normalizar(ficha), t, 60)
    m = float(a["wdir__media"].iloc[0])
    assert min(m, 360 - m) < 1e-6 and 5 < float(a["wdir__desvio"].iloc[0]) < 10
