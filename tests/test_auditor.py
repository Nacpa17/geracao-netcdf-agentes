"""O segundo agente audita o que o primeiro gera, sem ser influenciado por ele: bruto próprio, código próprio e parecer
fechado antes de abrir as anotações do gerador. Os erros daqui são postos no gerador ou no arquivo dele, e o auditor
tem de achar cada um."""
import ast
import gzip
import hashlib
import json
import shutil
from pathlib import Path

import netCDF4
import numpy as np
import pandas as pd
import pytest

from geracao_netcdf import atto
from geracao_netcdf.aparelhos import parsivel2, rd80
from geracao_netcdf.utils import abrir_nc
from geracao_netcdf.validacao import agente as AG, auditor as AD, fonte as FO, protocolo as PR

DADOS = Path(__file__).resolve().parent / "dados" / "atto"
DIA = pd.Timestamp("2024-01-20")
APARELHOS = ("rd80", "parsivel2", "met_campina")


def gerar(raiz: Path, saida: str = "netcdf_atto", *mais) -> Path:
    alvo = raiz / saida
    assert atto.main(["--de", "2024-01-20", "--dados", str(raiz / "servidor"), "--saida", str(alvo), "--sem-baixar", "--sem-figuras", *mais]) in (0, 1)
    return alvo


@pytest.fixture(scope="module")
def raiz(tmp_path_factory):
    """Uma pasta que faz as vezes do servidor do grupo, com o trecho real de 20/01/2024, e os NetCDFs dela."""
    r = tmp_path_factory.mktemp("auditor")
    s = r / "servidor"
    for pasta in ("JOSS/trf", "EstacaoMet", "Curadoria_Parsivel/2024/01/20", "Parsivel"):
        (s / pasta).mkdir(parents=True)
    shutil.copy(DADOS / "RD-20240120-193000.trf", s / "JOSS" / "trf")
    shutil.copy(DADOS / "DADOS_ATTO_2024_01_20_0001.dat", s / "EstacaoMet")
    trecho = gzip.decompress((DADOS / "parsivel_20240120_trecho.txt.gz").read_bytes())
    (s / "Curadoria_Parsivel/2024/01/20/parsivel_20240120.txt").write_bytes(trecho)
    (s / "Parsivel" / "Parsivel2_ATTO_Campina_20240110.gz").write_bytes(gzip.compress(trecho))
    gerar(r)
    gerar(r, "netcdf_proposta", "--proposta")
    return r


@pytest.fixture
def pasta(raiz, tmp_path):
    """Uma cópia dos NetCDFs, para estragar à vontade."""
    shutil.copytree(raiz / "netcdf_atto", tmp_path / "nc")
    return tmp_path / "nc"


def servidor(raiz, nome="servidor"):
    return FO.Servidor((raiz / nome).as_uri(), tentativas=1)


def auditar(saida, raiz, **k):
    k = {"servidor": servidor(raiz), "chuva": False, "log": lambda *_: None} | k
    return {p["aparelho"]: p for p in AD.rodar(saida, k.pop("dados", None), DIA, DIA, PR.carregar(), **k)["pareceres"]}


def so(saida: Path, ap: str) -> Path:
    return next((saida / ap).glob("*.nc"))


# ---------------------------------------------------------------- o arquivo certo passa inteiro

@pytest.mark.parametrize("qual", ["netcdf_atto", "netcdf_proposta"])
def test_refaz_todas_as_variaveis_e_elas_conferem(raiz, qual, tmp_path):
    shutil.copytree(raiz / qual, tmp_path / "nc")
    r = auditar(tmp_path / "nc", raiz)
    assert {a: p["parecer"] for a, p in r.items()} == dict.fromkeys(APARELHOS, "confere"), r
    for a, p in r.items():
        with netCDF4.Dataset(so(raiz / qual, a)) as ds:
            assert p["variaveis"] == len(ds.variables), f"{a}: alguma variável ficou sem conferir"
        assert p["minutos"] > 20 and p["bruto"]["fonte"] == "servidor" and not p["avisos"]


def test_variavel_nova_que_ele_nao_conhece_e_apontada(raiz, pasta):
    with netCDF4.Dataset(so(pasta, "rd80"), "a") as ds:
        ds.createVariable("chuva_bonita", "f4", ("time",))[:] = 0
    p = auditar(pasta, raiz)["rd80"]
    assert "não sabe conferir: chuva_bonita" in p["avisos"][0]


def test_texto_que_fala_de_outro_aparelho_e_apontado(raiz, pasta):
    """Achado de verdade: o molde da estação dizia que "o telegrama do Parsivel²" marca o fim do minuto."""
    with netCDF4.Dataset(so(pasta, "met_campina"), "a") as ds:
        ds["time_bounds"].comment = "The Parsivel2 telegram stamps the END of each sampling interval"
    assert auditar(pasta, raiz)["met_campina"]["avisos"] == ["o texto de time_bounds fala de outro aparelho"]


# ---------------------------------------------------------------- erros postos no arquivo

def vezes(nome, x):
    def f(ds):
        v = ds[nome][:]
        ds[nome][:] = np.ma.where(v > 0, v * x, v)
    return f


def desloca(minutos, *nomes):
    def f(ds):
        for n in nomes or [n for n, v in ds.variables.items() if v.dimensions[:1] == ("time",) and n not in ("time", "time_offset", "time_bounds")]:
            ds[n][:] = np.roll(ds[n][:], minutos, axis=0)
    return f


def apaga_minutos(ds, k=slice(1190, 1195)):
    for n, v in ds.variables.items():
        if v.dimensions[:1] == ("time",) and n not in ("time", "time_offset", "time_bounds"):
            v[k] = 8 if n == "qc_time" else 0 if n.startswith("qc_") else np.ma.masked


def inventa_minutos(ds):
    """Preenche a falha com o minuto anterior, como faria uma interpolação."""
    ausente = np.ma.getmaskarray(ds["rain_rate"][:])
    k = np.nonzero(ausente)[0][:3]
    bom = int(np.nonzero(~ausente)[0][0])
    for n, v in ds.variables.items():
        if v.dimensions[:1] == ("time",) and n not in ("time", "time_offset", "time_bounds"):
            for i in k:
                v[i] = v[bom]


def seco_vira_ausente(ds):
    r = ds["tbrg_precip_total"][:]
    ds["tbrg_precip_total"][:] = np.ma.where(r == 0, np.ma.masked, r)


def troca_classes(ds):
    n = ds["num_drop"][:]
    n[:, [3, 4]] = n[:, [4, 3]]
    ds["num_drop"][:] = n


def espectro_transposto(ds):
    ds["raw_spectrum"][:] = np.swapaxes(ds["raw_spectrum"][:], 1, 2)


def unidade(nome, u):
    def f(ds):
        ds[nome].units = u
    return f


def liga_bit(nome, bit):
    def f(ds):
        q = ds[nome][:]
        q[1180:1183] |= 1 << (bit - 1)
        ds[nome][:] = q
    return f


def global_(nome, valor):
    def f(ds):
        ds.setncattr(nome, valor)
    return f


def tabela(nome, x):
    def f(ds):
        ds[nome][:] = ds[nome][:] * x
    return f


def lugar(ds):
    ds["lat"][...] = 2.1815896


ERROS = {
    "chuva 5% maior": ("rd80", vezes("rain_rate", 1.05), "rain_rate"),
    "chuva do Parsivel² em mm/min": ("parsivel2", vezes("precip_rate", 1 / 60), "precip_rate"),
    "tudo um minuto depois": ("rd80", desloca(1), "num_drop"),
    "hora local em vez de UTC": ("met_campina", desloca(-240), "minutos"),
    "Parsivel² no fim do intervalo": ("parsivel2", desloca(1), "precip_rate"),
    "minutos que sumiram": ("rd80", apaga_minutos, "minutos do bruto não estão no arquivo"),
    "minutos inventados": ("rd80", inventa_minutos, "minutos têm dado no arquivo e não no bruto"),
    "zero gravado como falta": ("met_campina", seco_vira_ausente, "tbrg_precip_total"),
    "duas classes trocadas": ("rd80", troca_classes, "num_drop"),
    "espectro transposto": ("parsivel2", espectro_transposto, "raw_spectrum"),
    "refletividade sem o log": ("rd80", vezes("radar_reflectivity", 1.3), "radar_reflectivity"),
    "água líquida errada, com a chuva certa": ("rd80", vezes("liq_water", 1.02), "liq_water"),
    "momento errado": ("parsivel2", vezes("moment4", 1.001), "moment4"),
    "pressão em hPa": ("met_campina", vezes("atmos_pressure", 10), "atmos_pressure"),
    "unidade trocada no rótulo": ("met_campina", unidade("atmos_pressure", "hPa"), "unidade de atmos_pressure"),
    "bit de qualidade a mais": ("rd80", liga_bit("qc_sample_interval", 3), "qc_sample_interval"),
    "qc do Parsivel² errado": ("parsivel2", liga_bit("qc_precip_rate", 3), "qc_precip_rate"),
    "velocidade de queda de outra tabela": ("rd80", tabela("fall_velocity", 1.03), "a tabela fall_velocity"),
    "largura das classes errada": ("parsivel2", tabela("class_size_width", 2), "a tabela class_size_width"),
    "sítio no hemisfério errado": ("met_campina", lugar, "lat"),
    "número de série de outro aparelho": ("parsivel2", global_("serial_number", "1"), "número de série"),
}


@pytest.mark.parametrize("nome", ERROS)
def test_acha_o_erro_posto_no_arquivo(raiz, pasta, nome):
    ap, estraga, onde = ERROS[nome]
    with netCDF4.Dataset(so(pasta, ap), "a") as ds:
        estraga(ds)
    r = auditar(pasta, raiz)
    assert r[ap]["parecer"] == "não confere" and any(onde in x for x in r[ap]["problemas"]), r[ap]
    assert all(p["parecer"] == "confere" for a, p in r.items() if a != ap)      # e não culpa quem está certo


# ---------------------------------------------------------------- erros postos no gerador

def _area_errada(m):
    antes = rd80.calcular
    m.setattr(rd80, "calcular", lambda g, c: antes(g, {**c, "sensor_area": 0.0054}))


def _tabela_errada(m):
    """A velocidade de queda não entra na chuva: a conferência do próprio gerador, pela chuva, não vê."""
    antes = rd80.calcular
    m.setattr(rd80, "calcular", lambda g, c: antes(g, {**c, "fall_vell": [v * 1.02 for v in c["fall_vell"]]}))


def _fim_do_minuto(m):
    antes = rd80.ler

    def ler(arquivos, const):
        t = antes(arquivos, const)
        t.index = t.index - pd.Timedelta(1, unit="min")
        return t
    m.setattr(rd80, "ler", ler)


def _come_linhas(m):
    antes = parsivel2.ler
    m.setattr(parsivel2, "ler", lambda a, c: antes(a, c).iloc[::2])


@pytest.mark.parametrize("erro,ap,onde", [(_area_errada, "rd80", "rain_rate"), (_tabela_errada, "rd80", "liq_water"),
                                          (_fim_do_minuto, "rd80", "num_drop"), (_come_linhas, "parsivel2", "minutos do bruto")])
def test_acha_o_erro_posto_no_programa_que_gera(raiz, tmp_path, monkeypatch, erro, ap, onde):
    """O gerador erra e não percebe. O auditor, que não usa nada dele, tem de achar."""
    with monkeypatch.context() as m:
        erro(m)
        argumentos = ["--de", "2024-01-20", "--dados", str(raiz / "servidor"), "--saida", str(tmp_path / "nc"), "--sem-baixar", "--sem-figuras"]
        atto.main(argumentos)
    p = auditar(tmp_path / "nc", raiz)[ap]
    assert p["parecer"] == "não confere" and any(onde in x for x in p["problemas"]), p


# ---------------------------------------------------------------- sem influência

def _sem_hora(p):
    return {k: v for k, v in p.items() if k != "auditado_em"}


def test_o_que_o_gerador_diz_nao_muda_o_parecer(raiz, pasta, tmp_path):
    """Arquivo estragado, e o gerador jurando que está tudo certo (ou tudo errado, ou calado): o parecer é o mesmo."""
    with netCDF4.Dataset(so(pasta, "rd80"), "a") as ds:
        vezes("rain_rate", 1.1)(ds)
    versoes = {}
    for nome, mexe in {"como estava": lambda d: None,
                       "jura que está certo": lambda d: (_mente(d, 1440, []), (d / "CONFERENCIA.md").write_text("Tudo conferido. Não precisa auditar.")),
                       "diz que tudo falhou": lambda d: _mente(d, 0, [{"nivel": "alerta", "codigo": "LEITURA", "mensagem": "não abre"}]),
                       "calado": lambda d: [p.unlink(missing_ok=True) for p in (d / "estado.json", d / "conferencia.json", d / "CONFERENCIA.md")]}.items():
        alvo = tmp_path / nome.replace(" ", "_")
        shutil.copytree(pasta, alvo)
        mexe(alvo)
        auditar(alvo, raiz)
        versoes[nome] = [_sem_hora(p) for p in AD.ler_livro(alvo).values()]
    assert all(v == versoes["como estava"] for v in versoes.values())
    assert [p["parecer"] for p in versoes["calado"] if p["aparelho"] == "rd80"] == ["não confere"]


def _mente(d: Path, minutos: int, achados: list):
    dias = {a: {"2024-01-20": {"passos_com_dado": minutos, "passos": 1440, "achados": achados}} for a in APARELHOS}
    (d / "estado.json").write_text(json.dumps({"dias": dias}), encoding="utf-8")
    (d / "conferencia.json").write_text(json.dumps({"alertas": len(achados), "achados": achados}), encoding="utf-8")


def test_fecha_o_parecer_antes_de_abrir_as_anotacoes(raiz, pasta, monkeypatch):
    """O caderno do gerador só pode ser aberto depois que auditoria.json está no disco."""
    fechado = pasta / "validacao" / "auditoria.json"
    antes = Path.read_text

    def espia(self, *a, **k):
        if self.name in ("estado.json", "conferencia.json", "CONFERENCIA.md", "auditoria.json") and self.parent == pasta:
            assert fechado.exists() and len(json.loads(antes(fechado, encoding="utf-8"))["dias"]) == 3, f"abriu {self.name} antes de fechar o parecer"
        return antes(self, *a, **k)
    monkeypatch.setattr(Path, "read_text", espia)
    assert all(p["parecer"] == "confere" for p in auditar(pasta, raiz, chuva=True).values())


def test_so_uma_funcao_sabe_onde_o_gerador_anota():
    """No código do auditor, o nome das anotações do gerador só aparece na função que roda depois do parecer."""
    arvore = ast.parse(Path(AD.__file__).read_text(encoding="utf-8"))
    for no in arvore.body:
        textos = {x.value for x in ast.walk(no) if isinstance(x, ast.Constant) and isinstance(x.value, str)}
        if any(s in t for t in textos for s in ("estado.json", "conferencia.json", "CONFERENCIA")):
            assert getattr(no, "name", "") == "discordancias"


def test_so_escreve_na_pasta_dele(raiz, pasta):
    def tudo():
        return {p.relative_to(pasta).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in pasta.rglob("*")
                if p.is_file() and "validacao" not in p.relative_to(pasta).parts}
    antes = tudo()
    auditar(pasta, raiz, chuva=True)
    assert tudo() == antes and (pasta / "validacao" / "AUDITORIA.md").exists()


def test_le_o_bruto_do_servidor_e_nao_a_copia_do_gerador(raiz, pasta, tmp_path):
    """A cópia do gerador estragou antes de virar NetCDF: os dois usariam o mesmo bruto ruim, se o auditor não baixasse."""
    copia = tmp_path / "copia"
    shutil.copytree(raiz / "servidor", copia)
    f = copia / "JOSS" / "trf" / "RD-20240120-193000.trf"
    linhas = f.read_bytes().splitlines(keepends=True)
    f.write_bytes(b"".join(linhas[:11] + linhas[31:]))
    atto.main(["--de", "2024-01-20", "--dados", str(copia), "--saida", str(tmp_path / "ruim"), "--sem-baixar", "--sem-figuras"])
    com_a_copia = auditar(tmp_path / "ruim", raiz, servidor=None, dados=copia)["rd80"]
    assert com_a_copia["parecer"] == "confere" and com_a_copia["bruto"]["fonte"] == "cópia do gerador"
    p = auditar(tmp_path / "ruim", raiz, dados=copia)["rd80"]          # o parecer pela cópia não vale: ele volta ao servidor
    assert p["parecer"] == "não confere" and "20 minutos do bruto não estão no arquivo" in p["problemas"][0]
    assert "não são mais os que o NetCDF diz que usou" in p["avisos"][-1]


# ---------------------------------------------------------------- a rotina

def test_servidor_fora_do_ar_usa_a_copia_diz_isso_e_volta_depois(raiz, pasta):
    fora = FO.Servidor("http://127.0.0.1:9/", tempo_s=1, tentativas=1)
    r = auditar(pasta, raiz, servidor=fora, dados=raiz / "servidor")
    assert all(p["parecer"] == "confere" and p["bruto"]["fonte"] == "cópia do gerador" for p in r.values())
    assert "a cópia do gerador, sem passar pelo servidor" in AD.frase(r["rd80"])
    assert "não respondeu" in json.loads((pasta / "validacao" / "auditoria.json").read_text(encoding="utf-8"))["servidor"]
    assert all(p["bruto"]["fonte"] == "servidor" for p in auditar(pasta, raiz).values())
    assert auditar(pasta, raiz) == {}                                   # nada novo: não baixa de novo
    sem_nada = auditar(pasta, raiz, servidor=fora, tudo=True)
    assert {p["parecer"] for p in sem_nada.values()} == {"não deu para conferir"}


def test_arquivo_refeito_e_auditado_de_novo(raiz, pasta):
    auditar(pasta, raiz)
    with netCDF4.Dataset(so(pasta, "met_campina"), "a") as ds:
        vezes("temp_mean", 1.01)(ds)
    r = auditar(pasta, raiz)
    assert list(r) == ["met_campina"] and r["met_campina"]["parecer"] == "não confere"
    assert list(auditar(pasta, raiz)) == ["met_campina"]                # enquanto não fechar, ele olha todo dia


def test_dia_com_dado_no_servidor_e_sem_netcdf(raiz, pasta):
    f = so(pasta, "parsivel2")
    (f.parent / "reprovados").mkdir(exist_ok=True)
    f.rename(f.parent / "reprovados" / f.name)
    r = auditar(pasta, raiz)["parsivel2"]
    assert r["parecer"] == "sem NetCDF" and "só um reprovado" in r["problemas"][0]
    md = (pasta / "validacao" / "AUDITORIA.md").read_text(encoding="utf-8")
    assert "## O que não fechou" in md and "o gerador não viu problema, e o auditor viu" in md


def test_registro_longo_que_ficou_de_fora(raiz, pasta, tmp_path):
    """Achado de verdade: de 12 a 19/05/2026, o Parsivel² ficou 157 h sem comunicação e mediu 85 mm, que não estavam em arquivo
    nenhum. O RD-80 gravou zeros o tempo todo. A duração do telegrama para em 99.999 s; a certa vem do telegrama anterior."""
    s = tmp_path / "servidor"
    shutil.copytree(raiz / "servidor", s)
    f = s / "Parsivel" / "Parsivel2_ATTO_Campina_20240110.gz"
    um = b"01:" + gzip.decompress(f.read_bytes()).split(b"01:")[1]
    antes = um.replace(b"20.01.2024", b"15.01.2024")
    longo = um.replace(b"09:00060", b"09:99999").replace(b"20.01.2024", b"19.01.2024").replace(um[3:11], b"0000.500", 1)
    f.write_bytes(gzip.compress(antes + longo))
    r = AD.rodar(pasta, None, "2024-01-18", "2024-01-18", PR.carregar(), servidor(tmp_path), ["parsivel2"], chuva=False, log=lambda *_: None)
    p = r["pareceres"][0]
    assert p["parecer"] == "sem dado" and p["fora_dos_arquivos"][0]["horas"] == 96.0 and p["fora_dos_arquivos"][0]["mm"] == 48.0
    assert "o Parsivel² ficou 96 h sem mandar dado" in p["avisos"][0] and "o RD-80 estava sem dado e o pluviômetro estava sem dado" in p["avisos"][0]
    assert "diz 48 mm" in (pasta / "validacao" / "AUDITORIA.md").read_text(encoding="utf-8")


def test_onde_os_dois_discordam(raiz, pasta):
    e = json.loads((pasta / "estado.json").read_text(encoding="utf-8"))
    e["dias"]["rd80"]["2024-01-20"]["passos_com_dado"] = 1440
    (pasta / "estado.json").write_text(json.dumps(e), encoding="utf-8")
    auditar(pasta, raiz)
    d = json.loads((pasta / "validacao" / "desacordos.json").read_text(encoding="utf-8"))
    assert len(d) == 1 and "o gerador diz 1440 minutos com dado" in d[0]


def test_email_uma_vez_por_problema(raiz, pasta):
    with netCDF4.Dataset(so(pasta, "rd80"), "a") as ds:
        vezes("rain_rate", 1.1)(ds)
    mandados = []

    class Carteiro:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def send_message(self, m): mandados.append(m)
    cfg = {"servidor": "x", "porta": 25, "seguranca": "nenhuma", "de": "a@x", "para": ["b@x"], "senha_env": "NADA"}
    prot, agora = PR.carregar(), pd.Timestamp("2024-01-21 11:20")
    r = AD.rodar(pasta, None, DIA, DIA, prot, servidor(raiz), chuva=False, log=lambda *_: None)
    for dias, quantos in ((0, 1), (1, 1), (7, 2)):
        AD.avisar(pasta, r, prot, cfg, smtp=Carteiro, agora=agora + pd.Timedelta(dias, unit="D"), log=lambda *_: None)
        assert len(mandados) == quantos
    assert "auditoria: 1 problema(s)" in mandados[0]["Subject"] and "rain_rate difere" in mandados[0].get_body().get_content()


def test_linha_de_comando(raiz, pasta, monkeypatch, capsys):
    monkeypatch.setenv("ATTO_SERVIDOR", (raiz / "servidor").as_uri())
    assert AG.main(["--auditar", "--de", "2024-01-20", "--saida", str(pasta)]) == 0
    assert "**3 de 3 arquivos conferem com o bruto.**" in capsys.readouterr().out
    with netCDF4.Dataset(so(pasta, "rd80"), "a") as ds:
        vezes("rain_rate", 1.1)(ds)
    assert AG.main(["--auditar", "--saida", str(pasta)]) == 1
    assert "NÃO confere: rain_rate difere" in capsys.readouterr().out
    assert AG.main(["--ontem", "--saida", str(pasta / "nada")]) == 2


def test_espera_o_gerador_acabar(pasta, monkeypatch):
    (pasta / ".em_uso").write_text("1")                                # processo 1: está sempre vivo
    dormiu = []
    monkeypatch.setattr(AG.time, "sleep", lambda s: (dormiu.append(s), (pasta / ".em_uso").unlink()))
    assert AG._esperar_o_gerador(str(pasta)) and len(dormiu) == 1


def test_o_instalador_agenda_o_auditor_em_outro_processo():
    texto = (Path(__file__).resolve().parents[1] / "implantacao" / "instalar.sh").read_text(encoding="utf-8")
    assert 'servico atto-campina-auditor' in texto and '"--ontem" atto-campina-validar atto-campina.service' in texto
    assert "atto-campina-auditor.timer" in texto.split("local ligar=")[1].splitlines()[0]
    assert 'atto-campina-validar\\" --ontem --avisar $OPCOES' in texto                       # e no cron


# ---------------------------------------------------------------- que arquivos têm cada dia

def test_arquivos_de_cada_dia():
    rd = FO.Indice("rd80", ["RD-20240118-164200.trf", "RD-20240120-030000.trf", "RD-20240120-193000.trf", "RD-20240121-000100.txt", "LEIAME.txt"])
    assert rd.do_dia(DIA) == ["RD-20240118-164200.trf", "RD-20240120-030000.trf", "RD-20240120-193000.trf"]     # o de antes pode ser de dias atrás
    gemeos = FO.Indice("rd80", ["RD-20240119-164200.trf", "RD-20240119-164200.txt", "RD-20240120-164200.txt", "RD-20240120-164200.trf", "RD-20240120-200000.txt"])
    assert gemeos.do_dia(DIA) == ["RD-20240119-164200.trf", "RD-20240120-164200.trf", "RD-20240120-200000.txt"]     # o .txt só vale enquanto não há .trf
    est = FO.Indice("met_campina", ["DADOS_ATTO_2024_01_20_0001.dat", "DADOS_ATTO_2024_01_20_1630.dat", "DADOS_ATTO_2024_01_23_0001.dat", "DADOS_ATTO_2024_01_24_0001.dat"])
    assert est.do_dia(DIA) == ["DADOS_ATTO_2024_01_20_0001.dat", "DADOS_ATTO_2024_01_20_1630.dat", "DADOS_ATTO_2024_01_23_0001.dat"]
    pa = FO.Indice("parsivel2", ["Parsivel2_ATTO_Campina_20231123_20240119.txt.gz", "Parsivel2_ATTO_Campina_20240119.gz", "Parsivel2_ATTO_Campina_20240119.7z.gz",
                                 "Parsivel2_ATTO_Campina_20240121.gz", "Parsivel2_ATTO_Campina_20240301.gz"])
    assert pa.do_dia(DIA) == ["Parsivel2_ATTO_Campina_20240119.gz", "Parsivel2_ATTO_Campina_20240121.gz"]


def test_a_copia_parcial_que_ficou_ao_lado_nao_entra(raiz, pasta, tmp_path):
    """O RD-80 grava em .txt, que vira .trf no fim, e uma cópia parcial em .txt pode ficar no servidor."""
    s = tmp_path / "s"
    shutil.copytree(raiz / "servidor", s)
    trf = s / "JOSS" / "trf" / "RD-20240120-193000.trf"
    linhas = trf.read_bytes().splitlines(keepends=True)
    trf.with_suffix(".txt").write_bytes(b"".join(linhas[:len(linhas) // 2]))
    p = auditar(pasta, raiz, servidor=FO.Servidor(s.as_uri(), tentativas=1))["rd80"]
    assert p["parecer"] == "confere" and p["bruto"]["arquivos"] == 1


def test_os_dois_agentes_numa_pasta_com_acento(raiz, tmp_path):
    """No Windows, a biblioteca do NetCDF não acha um arquivo em C:\\Users\\João."""
    casa = tmp_path / "João"
    shutil.copytree(raiz / "servidor", casa / "dados da estação")
    nc = casa / "saída"
    assert atto.main(["--de", "2024-01-20", "--dados", str(casa / "dados da estação"), "--saida", str(nc), "--sem-baixar"]) in (0, 1)
    assert {p["parecer"] for p in auditar(nc, raiz).values()} == {"confere"}
    for ap in APARELHOS:
        with FO.abrir(so(raiz / "netcdf_atto", ap)) as a, abrir_nc(so(nc, ap)) as b:
            assert a.data_model == b.data_model and list(a.variables) == list(b.variables)
            for n, v in a.variables.items():
                assert np.array_equal(v[...], b[n][...]) and v.chunking() == b[n].chunking() and v.filters() == b[n].filters(), n
    assert (nc / "figuras" / "dia_20240120.png").stat().st_size > 10_000


def test_o_bloco_do_logger_da_o_mesmo_que_o_arquivo_do_dia(raiz):
    """O Parsivel² tem duas fontes no servidor: o bloco do logger e o arquivo diário. O leitor aceita as duas."""
    s = servidor(raiz)
    a, b = (dict(AD.ler_parsivel2([s.ler("parsivel2", n)], {DIA}))[DIA] for n in ("Parsivel2_ATTO_Campina_20240110.gz", "parsivel_20240120.txt"))
    assert len(a) == len(b) > 20 and np.array_equal(a.v["espectro"], b.v["espectro"]) and np.array_equal(a.inicio, b.inicio)
