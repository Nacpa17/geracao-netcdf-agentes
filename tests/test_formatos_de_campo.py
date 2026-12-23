"""Arquivos com as manias dos de verdade: data em várias colunas, no nome ou no cabeçalho, intervalo de
2 minutos, número de série de planilha, .gz, dado cru do RD-80... Os layouts são os dos servidores do
CPTEC e da NOAA (scripts/testar_estacoes_reais.py); os números são simulados."""
import gzip
import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from geracao_netcdf import (agente_ficha as A, conferencia as C, descricao as DE, ficha as F, novo, reparo as R,
                            sintetico_campo as SC, tempo as T)
from geracao_netcdf.aparelhos.rd80 import gotas
from geracao_netcdf.sintetico import CONTAGENS, constantes_rd80

RAIZ = Path(__file__).resolve().parents[1]
CONST = constantes_rd80()
REC = F.receita("rd80", CONST)


def mudo(*a):
    pass


def chuva(inicio, n, passo=60, semente=3):
    return SC.simular(pd.Timestamp(inicio), n, passo, np.random.default_rng(semente))


def linha(r, sep="\t"):
    return sep.join([*(str(int(r[c])) for c in CONTAGENS), f"{r['RI']:.4f}", f"{r['RA']:.4f}"])


def achar(arquivos, descricao="relógio em UTC, horário no início do intervalo"):
    """A ficha que o agente acha sem modelo, a tabela lida com ela e o relatório."""
    from geracao_netcdf.bench import ESQUEMA_RD80
    from geracao_netcdf.esquema import carregar_esquema
    r = A.rodar(arquivos, REC, carregar_esquema(ESQUEMA_RD80), CONST, arquivos[0].parent / "agente", descricao=descricao,
                cliente=None, log=mudo, reparo=True, ler_descricao=True)
    assert r.sucesso, r.problemas
    return r.ficha["leitura"], F.ler(r.ficha, arquivos, REC, CONST), r


def confere(tabela, df):
    assert tabela.index.equals(df.index.rename("time")) or list(tabela.index) == list(df.index)
    assert (tabela[CONTAGENS].to_numpy() == df[CONTAGENS].to_numpy()).all()
    assert (tabela["Interval"].to_numpy() == df["Interval"].to_numpy()).all()


# --------------------------------------------------------------------------
# os layouts das estações
# --------------------------------------------------------------------------

def test_noaa_com_a_hora_na_1a_linha_e_intervalo_de_2_minutos(tmp_path):
    df = chuva("2017-01-08 00:00", 90, passo=120)
    arqs = []
    for h, bloco in df.groupby(df.index.floor("h")):
        nomes = "  ".join(["MM:SS:mmm MM:SS:mmm", *(f"B{i}" for i in range(1, 21)), "R[mm/h]", "RA[mm]"])
        linhas = [f"Distromet RD-80 (SN: 212{h:%H}02) Time (YYJJJHH): {h:%y%j%H} UTC", nomes]
        for t, r in bloco.iterrows():
            fim = t + pd.Timedelta(120, "s")
            seca = r[CONTAGENS].sum() == 0
            linhas.append(f"{t:%M:%S}:000-{fim:%M:%S}:000  " + ("  ".join(["0"] * 20 + ["-99.9900"] * 2) if seca else linha(r, "  ")))
        a = tmp_path / f"czc{h:%y%j%H}b20.txt"
        a.write_text("\r\n".join(linhas) + "\r\n", encoding="utf-8")
        arqs.append(a)
    L, t, r = achar(arqs, "um registro a cada 2 minutos, em UTC")
    confere(t, df)
    assert L["tempo"]["faixa"] and L["tempo"]["base"]["formato"] == "%y%j%H" and L["integracao_s"] == 120
    assert L["nomes"][:2] == ["MM:SS:mmm MM:SS:mmm", "B1"]          # o nome com espaço dentro não vira duas colunas
    assert len(r.arquivos_finais) == 1


def test_segundos_fora_do_minuto_cheio_e_arquivo_compactado(tmp_path):
    # o DISDRODATA começa quando a pessoa liga o programa: 13:32:10, 13:33:10...
    df = chuva("2018-11-17 13:32:10", 300)
    nomes = "\t".join(["YYYY-MM-DD", "hh:mm:ss", "Status", "Interval [s]", *CONTAGENS, "RI [mm/h]", "RA [mm]"])
    linhas = [nomes] + [f"{t:%Y-%m-%d}\t{t:%H:%M:%S}\t\t60\t{linha(r)}" for t, r in df.iterrows()]
    a = tmp_path / "RD-181117-133210.txt.gz"
    a.write_bytes(gzip.compress(("\n".join(linhas) + "\n").encode()))
    _, t, _ = achar([a])
    confere(t, df)
    cortado = tmp_path / "cortado.gz"                 # cópia interrompida: vale o que deu para ler
    cortado.write_bytes(a.read_bytes()[:-3000])
    assert F._texto(cortado, "utf-8").startswith(nomes)


def test_dado_cru_soma_as_gotas_nas_classes_do_fabricante(tmp_path):
    linhas = ["10:03:21:21:00:00= 01 0d 0e 7f", "10:03:21:21:00:10= 48 00", "10:03:21:21:00:20=", "10:03:21:21:00:30=",
              "10:03:21:21:00:40= 7a 7E", "10:03:21:21:00:50="]
    linhas += [f"10:03:21:21:{m:02d}:{s}0= 1f" for m in range(1, 5) for s in range(6)] + ["10:03:21:21:05:00= 1f", "10:03:21:21:05:10= 2"]
    a = tmp_path / "DISL01000120100321210000"
    a.write_text("\r\n".join(linhas), encoding="utf-8")
    assert gotas.e_gotas(a.read_text()) and not gotas.e_gotas("a;b\n1;2\n3;4\n")
    rel = novo.processar("rd80", [str(a)], tmp_path / "nc", descricao="relógio em UTC, no início do intervalo", log=mudo)
    assert rel["aprovado"] and rel["ficha"]["leitura"]["formato"] == "gotas"
    t = F.ler(rel["ficha"], [a], REC, CONST)
    # 01 e 0d são a classe 1; 0e, a 2; 48 (72), a 9; 7a e 7e, a 19; 7f, a 20; 00 não é gota
    assert t.loc["2010-03-21 21:00", CONTAGENS].astype(int).tolist() == [2, 1, 0, 0, 0, 0, 0, 0, 1] + [0] * 9 + [2, 1]
    assert t["Interval"].tolist() == [60] * 5 + [10] and t["n3"].tolist() == [0, 6, 6, 6, 6, 1]
    assert any("1 linha(s) cortada(s)" in x for x in rel["avisos"])
    assert "Dado cru do RD-80" in (tmp_path / "nc" / "RELATORIO.md").read_text(encoding="utf-8")


# --------------------------------------------------------------------------
# data e hora
# --------------------------------------------------------------------------

@pytest.mark.parametrize("colunas, tempo, nome, cabecalho, certo", [
    ([["2004", "2004"], ["47", "47"], ["2359", "2400"]], {"formato": "%Y %j %H%M"}, "", [], "2004-02-16 23:59"),
    ([["2024.0"] * 2, ["3.0"] * 2, ["5", "5"], ["7", "7"], ["3", "4"]], {"formato": "%Y %m %d %H %M"}, "", [], "2024-03-05 07:03"),
    ([["45641.57847222", "45641.57916667"]], {"formato": "excel"}, "", [], "2024-12-15 13:53"),
    ([["739601.57847222", "739601.57916667"]], {"formato": "matlab"}, "", [], "2024-12-15 13:53"),
    ([["1734270780000", "1734270840000"]], {"formato": "unix_ms"}, "", [], "2024-12-15 13:53"),
    ([["15 de dezembro de 2024 13:53", "15 de dez. de 2024 13:54"]], {"formato": "%d %b %Y %H:%M"}, "", [], "2024-12-15 13:53"),
    ([["23:59", "0:00"]], {"formato": "%H:%M", "base": {"de": "nome", "padrao": r"_(\d{8})", "formato": "%Y%m%d"}},
     "rd80_20241231.txt", [], "2024-12-31 23:59"),
    ([["58:00:000-59:00:000", "59:00:000-00:00:000"]], {"formato": "%M:%S:%f", "faixa": True, "base": {
        "de": "cabecalho", "padrao": r"(\d{7}) UTC", "formato": "%y%j%H"}}, "", ["Time (YYJJJHH): 0536523 UTC"], "2005-12-31 23:58"),
    ([["10:24:00", "10:25:00"]], {"formato": "%H:%M:%S", "base": {"de": "nome", "padrao": r"(\d{8})", "formato": "%Y%m%d"}},
     "20241231.txt", [], "2024-12-31 10:24")])       # 24:00 dentro de 10:24:00 não é meia-noite
def test_le_o_horario_de_muitos_jeitos(colunas, tempo, nome, cabecalho, certo):
    h = T.horarios([pd.Series(c) for c in colunas], tempo, nome, cabecalho)
    assert list(h.inicio) == [pd.Timestamp(certo), pd.Timestamp(certo) + pd.Timedelta(1, "min")]


def test_a_virada_da_meia_noite_decide_entre_dia_e_mes(tmp_path):
    for i, (nome, formato, dias) in enumerate([("a", "%m/%d/%Y", 1), ("b", "%d/%m/%Y", 1), ("c", "%m/%d/%Y", 3)]):
        df = chuva("2023-05-04 18:00", 600 * dias, semente=i)       # 4 de maio: 05/04 ou 04/05
        arqs = []
        for k in range(dias):                         # num arquivo só, ou de um arquivo para o outro
            bloco = df.iloc[k * 600:(k + 1) * 600]
            a = tmp_path / f"{nome}{k}.txt"
            a.write_text("\n".join(["data\thora\t" + "\t".join([*CONTAGENS, "RI", "RA"])] + [
                f"{t.strftime(formato)}\t{t:%H:%M}\t{linha(r)}" for t, r in bloco.iterrows()]) + "\n", encoding="utf-8")
            arqs.append(a)
        L, t, r = achar(arqs)
        confere(t, df)
        assert L["tempo"]["formato"].startswith(formato) and not any("trocados" in x for x in r.avisos)
        # a ficha com os dois trocados, que antes passava, agora é reprovada
        trocada = C.trocar_dia_e_mes({"aparelho": "rd80", "leitura": L})
        reprovada, _, _ = C.conferir_leitura(trocada, arqs, REC, CONST)
        assert reprovada.etapa == "previa" and "o dia e o mês estão trocados" in reprovada.problemas[0]


def test_dia_ou_mes_sem_como_decidir_sai_com_aviso_e_a_descricao_resolve(tmp_path):
    df = chuva("2023-05-04 08:00", 300)
    a = tmp_path / "x.csv"
    a.write_text("\n".join(["data,hora," + ",".join([*CONTAGENS, "RI", "RA"])] + [
        f"{t:%m/%d/%Y},{t:%H:%M},{linha(r, ',')}" for t, r in df.iterrows()]) + "\n", encoding="utf-8")
    _, t, r = achar([a])
    assert any("trocados" in x for x in r.avisos)
    _, t, r = achar([a], "relógio em UTC, horário no início do minuto, data no formato mm/dd/aaaa")
    confere(t, df)
    assert DE.ler("A data está em 4 colunas (dia, mes, ano, HHMM).") == {"ordem": "dia"}


def test_a_coluna_de_segundos_nao_fica_de_fora():
    # a ordem do dia e do mês veio da descrição, e os segundos se perdiam no desempate
    t = pd.date_range("2023-01-06 12:05:40", periods=600, freq="60s")
    df = pd.DataFrame({j: [str(int(x.strftime(f))) for x in t] for j, f in enumerate(["%d", "%m", "%Y", "%H", "%M", "%S"])})
    for ordem in (None, "dia"):
        a = T.descobrir([T.Tabela("x", df, [])], ["dia", "mes", "ano", "hora", "minuto", "segundo"], ordem=ordem)[0]
        assert "%S" in a.formato and (a.tempos == t).all()


@pytest.mark.parametrize("sep, formato", [("\t", "%b %d %Y %H:%M:%S"), ("  ", "%d %b %Y %H:%M"), (" ", "%b %d %Y %H:%M")])
def test_mes_escrito_com_a_data_partida_em_colunas(tmp_path, sep, formato):
    # "Jul 29 2022 05:08:00" num arquivo por TAB, com minutos sem medição: os espaços da data dividiam
    # melhor que o TAB, e o dia 29 virava o 29º dia do ano, calado
    df = chuva("2022-07-29 05:08", 400, passo=120)
    linhas = [f"{t.strftime(formato)}{sep}" + (sep.join(["NAN"] * 22) if i in (50, 90, 200) else linha(r, sep))
              for i, (t, r) in enumerate(df.iterrows())]
    a = tmp_path / "x.txt"
    a.write_text("\n".join(linhas) + "\n", encoding="utf-8")
    _, t, _ = achar([a])
    assert t.index.equals(df.index.rename("time")) and (t["Interval"].dropna() == 120).all()
    bons = [i for i in range(len(df)) if i not in (50, 90, 200)]
    assert (t[CONTAGENS].to_numpy()[bons] == df[CONTAGENS].to_numpy()[bons]).all()


def test_ano_na_frente_nao_tem_duvida():
    assert T.ordem_do_formato("%Y-%m-%d %H:%M") is None and T.ordem_do_formato("%y%m%d") is None
    assert C.trocar_dia_e_mes({"leitura": {"tempo": {"formato": "%Y/%m/%d %H:%M"}}}) is None
    f, notas = DE.aplicar({"leitura": {"tempo": {"formato": "%Y-%m-%d"}}}, {"ordem": "dia"})
    assert f["leitura"]["tempo"]["formato"] == "%Y-%m-%d" and not notas      # antes virava %Y-%d-%m


def test_numero_de_serie_nao_e_data_e_a_hora_compacta_nao_vira_segundo():
    x = "Distromet RD-80 (SN: 2120202) Time (YYJJJHH): 2221101 UTC"
    assert T._pista(x, x.index("2221101"), "%y%j%H") == 3 and T._pista(x, x.index("2120202"), "%y%j%H") == -1
    s = pd.Series([f"{h:02d}{m:02d}" for h in range(3) for m in range(60)])
    assert T._hora_compacta(s, "%H%M") and not T._hora_compacta(s, "%H%M%S")
    assert not T._le(pd.Series(["60"] * 20), "%y%j")               # o Interval não é o dia 60 de 2000


# --------------------------------------------------------------------------
# estrutura e colunas
# --------------------------------------------------------------------------

def test_infinito_e_ausente_e_nao_contagem():
    x = F._numero(pd.Series(["3", "-Inf", "inf", "NaN", ""]), ".")
    assert x.tolist()[0] == 3 and x.isna().tolist() == [False, True, True, True, True]


def test_nomes_em_comentario_sem_nome_e_a_menos():
    dados = [f"{i + 1}\t2024-05-20\t{i // 60:02d}:{i % 60:02d}\t" + "\t".join(["0"] * 20) for i in range(12)]
    nomes = ["data", "hora", *CONTAGENS]
    for topo, esperado in (("# n\t" + "\t".join(nomes), ["n", "data"]),       # numpy.savetxt
                           ("\t" + "\t".join(nomes), ["c0", "data"]),          # índice do pandas
                           ("\t".join(nomes), ["c0", "data"])):                 # write.table do R
        e = R.estruturas("\n".join([topo, *dados]), 21)[0]
        assert e.nomes[:2] == esperado and e.dados.shape == (12, 23)
        df, lidos = F.tabela_bruta(e.leitura(), Path("x"), F._linhas_uteis("\n".join([topo, *dados]), e.comentario))
        assert lidos == e.nomes and len(df) == 12
    # o diâmetro como nome da coluna parece dado, mas não é
    topo = "\t".join(["n", "data", "hora", *(f"{d:.3f}" for d in CONST["drop_mean_diam"])])
    assert R.estruturas("\n".join([topo, *dados]), 21)[0].nomes[3] == "0.359"


def test_sem_chuva_as_contagens_saem_pelos_nomes_ou_pela_forma():
    n = 40
    base = np.zeros((n, 24))
    base[:, 1], base[:, 0] = 60, np.arange(n)
    base[:, 22] = 12.5
    nomes = ["num", "dt", *(f"canal{i}" for i in range(1, 21)), "bat", "RI"]
    papeis = R.colunas_pelos_nomes(nomes, list(range(24)), base, CONST, 60)
    assert papeis["contagens"] == list(range(2, 22)) and papeis["RI"] == 23
    sem = [f"c{j}" for j in range(24)]
    assert R.colunas_pelos_nomes(sem, list(range(1, 23)), base, CONST, 60)["contagens"] == list(range(2, 22))
    # a taxa seca (0.0000) ao lado das contagens não é contagem
    seca = np.zeros((n, 23))
    seca[:, 0] = 60
    textos = pd.DataFrame({j: ["60" if j == 0 else "0" if j < 21 else "0.0000"] * n for j in range(23)})
    assert R.colunas_pelos_nomes(sem[:23], list(range(23)), seca, CONST, 60, textos)["contagens"] == list(range(1, 21))


def test_quando_nao_da_diz_o_que_mandar(tmp_path):
    seco = "\n".join(f"2024-05-20;{h:02d}:{m:02d};" + ";".join(["0"] * 23) for h in range(3) for m in range(60))
    for nome, texto, esperado in (("seco.csv", seco, "mande junto um arquivo com chuva"),
                                  ("foto.txt", "isto não é um dado\n" * 30, "nenhum separador divide os dados"),
                                  ("sem_hora.csv", "\n".join(";".join(["7"] * 24) for _ in range(99)), "nenhuma leitura da data")):
        a = tmp_path / nome
        a.write_text(texto + "\n", encoding="utf-8")
        rel = novo.processar("rd80", [str(a)], tmp_path / f"nc_{nome}", descricao="em UTC", log=mudo)
        assert not rel["aprovado"] and not rel["netcdfs"] and esperado in rel["problemas"][0], rel["problemas"]


def test_janeiro_nao_engana_o_dia_do_ano(tmp_path):
    """9 de janeiro é o dia 9 do ano: "mês 1, dia 9" não pode sumir como repetição de "dia 9 do ano"."""
    linhas = ["\t".join([str(i + 1), "1", "9", "2019", str(9 + i // 60), str(i % 60), *["0"] * 20, "0.0000"]) for i in range(300)]
    df = pd.DataFrame([x.split("\t") for x in linhas])
    nomes = [f"c{j}" for j in range(df.shape[1])]
    por_ordem = {o: T.descobrir([T.Tabela("a.txt", df, [])], nomes, None, o)[0] for o in ("mes", "dia", None)}
    assert por_ordem["mes"].tempos[0] == pd.Timestamp("2019-01-09 09:00") and por_ordem["dia"].tempos[0] == pd.Timestamp("2019-09-01 09:00")
    assert "os dados não decidem" in por_ordem[None].obs


def test_contador_nao_e_chuva_nem_gota(tmp_path):
    """Num dia seco, o número da linha e o do registro "batem" entre si como se fossem taxa e gotas."""
    n = 600
    linhas = ["\t".join(["DateTime", "RECORD", *(f"Class_{i:02d}" for i in range(1, 21)), "RainRate"])]
    for i in range(n):
        t = pd.Timestamp("2020-11-17 13:08") + pd.Timedelta(i, "min")
        linhas.append("\t".join([f'"{i + 1}"', f"{t:%Y-%m-%dT%H:%M:%SZ}", str(i + 1), *["0"] * 20, "0.0000"]))
    a = tmp_path / "a.txt"
    a.write_text("\n".join(linhas) + "\n", encoding="utf-8")
    rel = novo.processar("rd80", [str(a)], tmp_path / "nc", descricao="em UTC, início do minuto", log=mudo)
    assert rel["aprovado"] and rel["ficha"]["leitura"]["colunas"]["contagens"] == "Class_01..Class_20"
    assert any("confira com um dia de chuva" in x for x in rel["avisos"])


def test_coluna_da_hora_sem_nome_e_classes_ao_contrario(tmp_path):
    linhas = ["Date: 2019-12-18", "          " + "  ".join(f"canal{i}" for i in range(20, 0, -1)) + "  taxa"]
    linhas += [f"{i // 60:02d}:{i % 60:02d}:00  " + "  ".join(["0"] * 19 + [str(int(i == 7))]) + "  0.0000" for i in range(300)]
    a = tmp_path / "a.dat"
    a.write_text("\n".join(linhas) + "\n", encoding="utf-8")
    rel = novo.processar("rd80", [str(a)], tmp_path / "nc", descricao="em UTC, início do minuto", log=mudo)
    assert rel["aprovado"] and rel["ficha"]["leitura"]["colunas"]["contagens"] == "canal1..canal20"


def test_formatos_sorteados_saem_todos_certos():
    """Uma amostra da medida de scripts/avaliar_campo.py: a tabela lida é a que gerou os arquivos."""
    spec = importlib.util.spec_from_file_location("avaliar_campo", RAIZ / "scripts" / "avaliar_campo.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    notas = [modulo.um((2027, i, 240, False, i % 3 == 0)) for i in range(24)]      # um em cada três, sem chuva
    assert not [x for x in notas if x["nota"] not in ("certo", "errado com aviso")], notas
    assert sum(x["nota"] == "certo" for x in notas) >= 22
    assert len({x["tempo"] for x in notas}) >= 9
