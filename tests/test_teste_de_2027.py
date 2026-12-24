"""O teste de 2027: o que foi escrito antes não muda mais, e a conta que vai julgá-lo já funciona."""
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from geracao_netcdf.validacao import agente as AG, defeitos as DF, espectros as ES, protocolo as PR, teste as TE

RAIZ = Path(__file__).resolve().parents[1]
ASSINATURA = "44d66f8af84dd8f34be8fec5a1e2ecb9306534db58f1481187822e8ebc9f6958"  # das previsões, gravadas em 24/12/2026. Não troque: é o que prova que elas são de antes


@pytest.fixture(scope="module")
def prot():
    return PR.carregar(TE.PASTA / "protocolo.json")


@pytest.fixture(scope="module")
def chuva(prot):
    """Quarenta dias de janeiro e fevereiro de 2027, inventados: os três aparelhos sem defeito, com o Parsivel² de hoje."""
    s = DF.simular(prot, inicio="2027-01-01")
    for d in pd.date_range("2027-01-01", periods=40):
        s["parsivel2"].dias.setdefault(f"{d:%Y-%m-%d}", {})["serial"] = "452948"
    return s


def _assina(x: dict) -> str:
    return hashlib.sha256(json.dumps(x, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


# ---------------------------------------------------------------- o que está congelado

def test_as_previsoes_sao_as_de_dezembro_de_2026(prot):
    P = TE.previsoes()
    assert _assina(P) == ASSINATURA
    assert P["protocolo"] == {"versao": prot["versao"], "sha256": prot.sha256}
    assert P["fixado_em"] < P["de"] and [p["id"] for p in P["previsoes"]] == [f"P{i}" for i in range(1, 18)]
    for p in P["previsoes"]:
        assert p["n_min"] > 0 and (p["de"] is not None or p["ate"] is not None)
        assert p["centro"] is None or TE.julgar(p, {"valor": p["centro"], "n": p["n_min"]}) == TE.DENTRO           # o passado cabe na própria previsão


def test_o_documento_diz_o_mesmo_que_o_arquivo():
    texto = (RAIZ / "docs" / "teste_de_2027.md").read_text(encoding="utf-8")
    P = TE.previsoes()
    for p in P["previsoes"]:
        assert f"| {p['id']} | {p['o_que']} | {TE.faixa(p)} |" in texto, p["id"]
    assert P["protocolo"]["sha256"] in texto and ASSINATURA in texto


def test_toda_medida_prevista_tem_conta(chuva, prot):
    a = AG.Agente(".", "2027-01-01", "2027-02-09", prot, None, log=lambda *_: None, series=chuva)
    a.rodar()
    medidas = set(TE.medir(a)) | {"auditoria"}
    assert {p["medida"] for p in TE.previsoes()["previsoes"]} <= medidas | {"pequenas, 50"}                          # a chuva inventada não passa de 50 mm/h por 30 minutos


# ---------------------------------------------------------------- a rodada

def test_antes_de_comecar(tmp_path):
    r = TE.rodar(tmp_path, agora=pd.Timestamp("2026-12-30"), log=lambda *_: None)
    assert "começa em 01/01/2027" in r["erro"] and not (tmp_path / "validacao").exists()


def test_parcial_julga_e_diz_que_e_parcial(chuva, tmp_path):
    (tmp_path / "validacao").mkdir()
    dias = {f"rd80|2027-01-{d:02d}": {"aparelho": "rd80", "dia": f"2027-01-{d:02d}", "parecer": "confere"} for d in range(1, 32)}
    dias |= {f"met_campina|2027-01-{d:02d}": {"aparelho": "met_campina", "dia": f"2027-01-{d:02d}", "parecer": "não confere" if d == 9 else "confere"} for d in range(1, 32)}
    dias |= {"rd80|2026-12-31": {"aparelho": "rd80", "dia": "2026-12-31", "parecer": "não confere"}}                 # de antes do período: não conta
    (tmp_path / "validacao" / "auditoria.json").write_text(json.dumps({"dias": dias}), encoding="utf-8")
    r = TE.rodar(tmp_path, agora=pd.Timestamp("2027-02-10 12:00"), series=chuva, log=lambda *_: None)
    v = {x["medido"] and x["id"]: x for x in r["itens"]}
    assert r["ate"] == "2027-02-09" and not r["fechado"]
    # três aparelhos perfeitos: a proporção não é a do sítio, e o teste tem de dizer isso
    assert v["P1"]["veredito"] == "dentro" and v["P2"]["veredito"] == "fora" and v["P2"]["medido"]["valor"] == pytest.approx(1, abs=0.05)
    assert v["P16"]["veredito"] == "dentro" and v["P17"]["veredito"] == "fora" and v["P17"]["medido"] == {"valor": pytest.approx(61 / 62, abs=1e-4), "n": 62}
    assert v["P15"]["veredito"] == "sem dado bastante"                                                               # nenhum padrão eletrônico na chuva inventada
    md = (tmp_path / "validacao" / "TESTE_2027.md").read_text(encoding="utf-8")
    assert "**Parcial**" in md and "| P2 |" in md and "aparelho trocado" in md                                       # a báscula inventada é a de 0,254 mm
    assert not any(x["trocado"] for x in r["itens"] if x["id"] in ("P5", "P6", "P15"))


def test_se_o_protocolo_mudar_vale_o_congelado(chuva, tmp_path, monkeypatch):
    outro = json.loads(PR.PADRAO.read_text(encoding="utf-8"))
    outro["versao"], outro["evento"]["total_min_mm"] = "9.9", 5.0
    (tmp_path / "novo.json").write_text(json.dumps(outro), encoding="utf-8")
    monkeypatch.setattr(PR, "PADRAO", tmp_path / "novo.json")
    r = TE.rodar(tmp_path, agora=pd.Timestamp("2027-06-05"), series=chuva, log=lambda *_: None)
    assert set(r["medidas"]) == {"congelado", "atual"} and r["fechado"] and r["ate"] == "2027-05-31"
    assert r["medidas"]["atual"]["rd80/parsivel2"]["n"] < r["medidas"]["congelado"]["rd80/parsivel2"]["n"]
    assert r["protocolo"]["versao"] != "9.9" and "O protocolo do pacote mudou depois que o teste foi escrito" in TE.markdown(r)


def test_comando(tmp_path, capsys):
    assert AG.main(["--saida", str(tmp_path), "--teste-2027", "--caderno", str(tmp_path / "nao_existe.csv")]) in (0, 2)      # antes ou depois de 2027 começar
    assert "Teste de 2027" in "".join(capsys.readouterr())


# ---------------------------------------------------------------- o caderno de campo

CADERNO = """inicio_utc,fim_utc,aparelho,o_que,observacao,quem
2027-01-10 14:00,2027-01-10 14:20,pluviômetro,limpeza,água jogada no funil,Fulano
2027-02-03 12:00,2027-02-20 13:00,pluviometro,defeito,funil com folhas,Fulano
2027-03-01 11:00,,RD-80,teste,botão TEST,Beltrana
2027-03-15 03:00,2027-03-15 04:00,sítio,energia,,Beltrana
,,,,,
"""


def test_o_modelo_do_caderno_serve(tmp_path):
    modelo = (RAIZ / "docs" / "caderno_de_campo_2027.csv").read_text(encoding="utf-8")
    assert modelo.strip() == CADERNO.splitlines()[0]                             # só o cabeçalho: nenhum exemplo que pudesse passar por anotação
    (tmp_path / "c.csv").write_text(CADERNO, encoding="utf-8")
    c = TE.ler_caderno(tmp_path / "c.csv")
    assert [(x["aparelho"], x["o_que"]) for x in c] == [("met_campina", "limpeza"), ("met_campina", "defeito"), ("rd80", "teste"), ("", "energia")]
    assert c[2]["ate"] == c[2]["de"]
    (tmp_path / "c.csv").write_text(CADERNO.replace("limpeza", "faxina"), encoding="utf-8")
    with pytest.raises(ValueError, match="linha 2 do caderno"):
        TE.ler_caderno(tmp_path / "c.csv")


def test_o_agente_contra_o_caderno(tmp_path):
    (tmp_path / "c.csv").write_text(CADERNO, encoding="utf-8-sig")
    c = TE.ler_caderno(tmp_path / "c.csv")

    def rec(id_, ap, causa, de, ate):
        return {"id": id_, "aparelho": ap, "causa": causa, "de": de, "ate": ate, "trechos": [[de, ate]]}
    recs = [rec("R1", "met_campina", "basculadas_sem_chuva", "2027-01-10 14:05", "2027-01-10 14:18"),          # a limpeza explica
            rec("R2", "met_campina", "entupido", "2027-02-05 10:00", "2027-02-19 10:00"),                       # o defeito foi achado
            rec("R3", "rd80", "surto", "2027-03-14 20:00", "2027-03-14 20:05"),                                 # a energia, a menos de dois dias
            rec("R4", "rd80", "surto", "2027-04-20 20:00", "2027-04-20 20:05")]                                 # ninguém anotou nada
    r = TE.com_o_caderno(recs, c, pd.Timestamp("2027-01-01"), pd.Timestamp("2027-05-31"))
    assert (r["anotacoes"], r["a_achar"], r["achadas"], r["acusacoes"], r["explicadas"]) == (4, 2, 1, 4, 3)
    assert "teste, rd80: botão TEST" in r["nao_vistas"][0] and r["sem_explicacao"][0].startswith("R4") and r["achou"] == TE.POUCO
    muitas = [x | {"o_que": "defeito"} for x in c[:2]] * 3
    assert TE.com_o_caderno(recs, muitas, pd.Timestamp("2027-01-01"), pd.Timestamp("2027-05-31"))["achou"] == TE.DENTRO
    assert TE.com_o_caderno([], muitas, pd.Timestamp("2027-01-01"), pd.Timestamp("2027-05-31"))["achou"] == TE.FORA


# ---------------------------------------------------------------- o segundo Parsivel² e a correção do tempo morto

def test_o_parsivel_que_nao_ve_as_menores(prot):
    """Achado de verdade: desde abril de 2026, o aparelho de série 452948 conta um quinto das gotas de 0,375 a 0,5 mm."""
    s = DF.copiar(DF.simular(prot))
    dias = [f"{d:%Y-%m-%d}" for d in pd.date_range("2025-01-01", periods=40)]
    for k, d in enumerate(dias):
        s["parsivel2"].dias[d] = {**s["parsivel2"].dias.get(d, {}), "serial": "111" if k < 20 else "222"}
    segundo = s["parsivel2"].onde >= 20 * 1440
    s["parsivel2"].n[np.ix_(segundo, [2, 3])] //= 5
    x, y = ES.por_serie(s, prot)
    assert (x["serial"], x["de"], x["ate"], y["serial"], y["de"]) == ("111", dias[0], dias[19], "222", dias[20])
    assert not x["menores"]["nao_ve"] and x["menores"]["razao"] == pytest.approx(1, abs=0.15)
    assert y["menores"]["nao_ve"] and y["menores"]["razao"] == pytest.approx(0.2, abs=0.05)
    for a, b in zip(x["faixas"], y["faixas"]):                                   # de 0,5 mm para cima, os dois dizem o mesmo
        assert a["pequenas"] == pytest.approx(b["pequenas"], rel=0.12)
    assert prot["espectro"]["faixa_mm"][0] >= prot["espectro"]["menores"]["classe_mm"][1]


def test_as_duas_correcoes_do_tempo_morto_sao_a_mesma_conta(prot):
    """Uma é do gerador, e a outra, do validador: escritas à parte."""
    from geracao_netcdf.aparelhos.rd80.tempo_morto import corrigir
    d = np.array(prot["instrumentos"]["rd80"]["classes"])[:, 0]
    n = np.random.default_rng(3).poisson(np.geomspace(60, 0.3, 20), size=(200, 20)).astype(float)
    assert np.allclose(ES.sem_tempo_morto(n, d, np.full(200, 60.0)), corrigir(n, d), rtol=1e-9)
