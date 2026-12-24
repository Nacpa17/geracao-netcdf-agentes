"""O agente validador (geracao_netcdf.validacao): instrumentos simulados, em que a verdade é conhecida,
defeitos postos de propósito e o trecho real de 20/01/2024 de ponta a ponta."""
import ast
import json
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from geracao_netcdf import atto
from geracao_netcdf.llm import ClienteRoteirizado
from geracao_netcdf.validacao import (agente as AG, contexto as CO, dados as DA, defeitos as DF, espectros as ES, eventos as EV,
                                      investigacao as IN, pares as PA, parecer as PC, protocolo as PR, redacao as RE)

PACOTE = Path(AG.__file__).parent
DADOS = Path(__file__).resolve().parent / "dados" / "atto"


@pytest.fixture(scope="module")
def prot():
    return PR.carregar()


@pytest.fixture(scope="module")
def perfeitos(prot):
    """Três instrumentos sem defeito, 40 dias. Não altere: copie antes."""
    return DF.simular(prot)


# ---------------------------------------------------------------- independência e protocolo

def test_o_validador_nao_usa_o_codigo_que_gera_o_dado():
    """Se o gerador errar, o validador não pode errar junto: nada de leitura, física ou constantes de lá."""
    livres = {"geracao_netcdf": {"VERSAO", "aviso"}, "geracao_netcdf.estado": None, "geracao_netcdf.llm": None}
    for arq in PACOTE.glob("*.py"):
        for no in ast.walk(ast.parse(arq.read_text(encoding="utf-8"))):
            nomes = [(a.name, None) for a in no.names] if isinstance(no, ast.Import) else \
                [(no.module or "", a.name) for a in no.names] if isinstance(no, ast.ImportFrom) else []
            for modulo, nome in nomes:
                if not modulo.startswith("geracao_netcdf") or modulo.startswith("geracao_netcdf.validacao"):
                    continue
                if modulo == "geracao_netcdf" and nome == "validacao":
                    continue
                assert modulo in livres and (livres[modulo] is None or nome in livres[modulo]), f"{arq.name} importa {modulo}.{nome}"


def test_protocolo_tem_assinatura_e_mostra_o_que_mudou(prot, tmp_path):
    assert len(prot.sha256) == 64 and prot.diferencas == []
    d = json.loads(PR.PADRAO.read_text(encoding="utf-8"))
    d["concordancia"]["tolerancia_rel"] = 0.4
    (tmp_path / "p.json").write_text(json.dumps(d), encoding="utf-8")
    outro = PR.carregar(tmp_path / "p.json")
    assert outro.sha256 != prot.sha256 and outro.diferencas == ["concordancia.tolerancia_rel: 0.25 -> 0.4"]
    del d["evento"]["seco_min"]
    (tmp_path / "p.json").write_text(json.dumps(d), encoding="utf-8")
    with pytest.raises(ValueError, match="evento.seco_min"):
        PR.carregar(tmp_path / "p.json")


def test_a_tabela_de_classes_e_a_mesma_do_gerador(prot):
    """Digitada à parte, tem de dar os mesmos números: se um dos dois mudar, alguém precisa olhar."""
    from geracao_netcdf.aparelhos import caminho_do_aparelho
    from geracao_netcdf.esquema import carregar_constantes
    c = carregar_constantes(caminho_do_aparelho("rd80") / "variables_info.json")
    meus = np.array(prot["instrumentos"]["rd80"]["classes"])
    assert np.allclose(meus, np.c_[c["drop_mean_diam"], c["fall_vell"], c["delta_diam"]], atol=6e-4)
    p = carregar_constantes(caminho_do_aparelho("parsivel2") / "variables_info.json")
    assert np.allclose(DA.MEIO_D, p["particle_size"], atol=2e-3)


# ---------------------------------------------------------------- com instrumentos perfeitos

def test_separa_eventos_por_quinze_minutos_secos():
    x = np.zeros(200, dtype=bool)
    x[10:20] = x[34:40] = x[56:60] = True            # 14 secos juntam; 16 separam
    assert EV.separar(x, 15).tolist() == [[10, 39], [56, 59]]
    assert EV.separar(np.zeros(5, dtype=bool), 15).shape == (0, 2)


def test_instrumentos_perfeitos_nao_tem_suspeito(prot, perfeitos):
    e, inv, casos = DF._rodar(perfeitos, prot)
    assert len(e) >= 15
    assert all(c.suspeito is None for c in casos)
    assert not any(len(m) for m in inv.falsas.values())
    assert all(f is None for f in inv.relogios.fora)
    m = PA.por_evento(e, "rd80", "parsivel2", prot)
    assert m["razao"] == pytest.approx(1, abs=0.06) and m["r"] > 0.99
    meses = PC.por_mes(e, casos, perfeitos, prot)
    assert set(meses["parecer"]) <= {PC.APTO, PC.SEM_EVIDENCIA} and (meses["parecer"] == PC.APTO).any()
    assert PC.recomendar(casos, prot, inv.falsas, perfeitos) == []


def test_repartir_as_classes_conserva_o_numero_de_gotas(prot):
    m = ES.repartir(prot)
    assert m.shape == (20, 32) and np.allclose(m.sum(axis=1), 1)


def test_espectros_iguais_dao_razao_um_e_sem_tempo_morto(prot, perfeitos):
    r = ES.comparar(perfeitos, prot)
    d = np.array(r["diametro_mm"])
    for f in r["faixas"]:
        q = np.array(f["razao"])[(d > 0.5) & (d < 2.5)]
        assert np.all(np.abs(q - 1) < 0.25), (f["de"], q)
    assert ES.tempo_morto(r, prot)["aparece"] is False


def test_tempo_morto_aparece_no_espectro(prot, perfeitos):
    s = DF.copiar(perfeitos)
    DF._tempo_morto(s, None, prot, np.random.default_rng(0))
    assert ES.tempo_morto(ES.comparar(s, prot), prot)["aparece"] is True


def test_escala_do_diametro_acha_a_calibracao(prot, perfeitos):
    n = len(perfeitos["rd80"])
    antes = ES.escala_do_diametro(perfeitos, prot, 0, n)["escala"]
    s = DF.copiar(perfeitos)
    DF._calibracao(1.08)(s, None, prot, None)
    depois = ES.escala_do_diametro(s, prot, 0, n)["escala"]
    assert depois / antes == pytest.approx(1 / 1.08, abs=0.02)


def test_intervalo_de_confianca_e_fixo_e_contem_a_razao(prot):
    x = np.array([1.0, 2, 3, 4, 5, 6, 7])
    a, b = PA.metricas(x * 1.1, x, prot), PA.metricas(x * 1.1, x, prot)
    assert a == b and a["razao"] == pytest.approx(1.1) and a["ic_razao"][0] <= 1.1 + 1e-9 <= a["ic_razao"][1] + 2e-9
    assert PA.metricas([], [], prot) is None


# ---------------------------------------------------------------- com defeitos

@pytest.mark.parametrize("nome", ["RD-80: colunas trocadas para cima", "RD-80: relógio 20 min atrasado", "RD-80: hora local em vez de UTC",
                                  "Parsivel²: janela suja", "Parsivel²: chuva informada errada", "Pluviômetro entupido", "Pluviômetro que trava no pico",
                                  "Pluviômetro: constante da báscula errada", "Pluviômetro: relógio 1 h atrasado"])
def test_acha_o_defeito_e_nao_culpa_outro(prot, perfeitos, nome):
    d = next(x for x in DF.DEFEITOS if x.nome == nome)
    r = DF.medir(perfeitos, d, prot, np.random.default_rng(5))
    assert r["alvos"] >= 4 and r["outro"] == 0 and r["mes"] == 1
    assert r["instrumento"] >= 0.7 * r["alvos"] and r["causa"] >= 0.8 * r["instrumento"], r


@pytest.mark.parametrize("nome", ["RD-80: botão de teste", "RD-80: pancada no cone", "Pluviômetro: limpeza ou calibração"])
def test_acha_a_chuva_que_nao_houve(prot, perfeitos, nome):
    d = next(x for x in DF.DEFEITOS if x.nome == nome)
    for semente in range(4):
        r = DF.medir(perfeitos, d, prot, np.random.default_rng(semente))
        assert r["causa"] == r["alvos"] == 1, (semente, r)


def test_chuva_de_uma_classe_so_nao_e_falsa_se_o_parsivel_viu(prot, perfeitos):
    """03/01/2024, 16:53: a frente da pancada trouxe 15 gotas de 1,9 mm, e o Parsivel² viu as mesmas."""
    s = DF.copiar(perfeitos)
    t = DF._um_seco(s, np.random.default_rng(2))
    n = np.zeros((1, 20), dtype=np.int64)
    n[0, 11] = 30
    DF.trocar_contagens(s["rd80"], prot, np.array([t]), n)
    assert t in IN.falsa_chuva(s, prot)["pancada"]
    p = np.zeros((1, 32), dtype=np.int64)
    p[0, 13] = 25
    DF.trocar_contagens(s["parsivel2"], prot, np.array([t]), p)
    assert not any(t in m for m in IN.falsa_chuva(s, prot).values())


PADRAO = np.array([1, 0, 0, 1, 2, 13, 1] + [0] * 12 + [30])           # 09/09/2023, 09:35, e mais 793 minutos


def test_padrao_eletronico_se_reconhece_sozinho(prot):
    c = prot["falsa_chuva"]["surto"]
    forte = np.array([4, 22, 27, 41, 29, 7, 3, 0, 2, 2, 3, 6, 10, 7, 7, 14, 15, 16, 11, 16])          # chuva de verdade, 23/03/2024, 19:36
    dois = np.array([1, 0, 0, 2, 4, 26, 1, 0, 0, 1] + [0] * 9 + [59])                                 # duas vezes no minuto
    sem_classe_6 = PADRAO.copy()
    sem_classe_6[5] = 0
    assert IN.tem_padrao_eletronico(np.array([PADRAO, forte, dois, sem_classe_6, np.zeros(20)]), c).tolist() == [True, False, True, False, False]


def test_padrao_eletronico_sem_o_parsivel_e_as_recomendacoes(prot, perfeitos):
    s = DF.copiar(perfeitos)
    del s["parsivel2"]
    seco = np.nonzero(~IN._perto(np.nan_to_num(s["rd80"].v["mm"]) > 0, 60))[0]
    juntos = seco[(seco > 5000)][:60]                                      # uma hora seguida: 29 mm
    so = [int(seco[seco > 20000][0]), int(seco[seco > 45000][0])]          # e dois isolados
    minutos = np.r_[juntos, so]
    DF.trocar_contagens(s["rd80"], prot, minutos, np.tile(PADRAO, (len(minutos), 1)))
    s["met_campina"].v["mm"][juntos[0] - 2: juntos[0]] = np.nan            # a estação caiu junto
    _, inv, casos = DF._rodar(s, prot)
    assert sorted(inv.falsas["surto"]) == sorted(minutos)
    quem = [c for c in casos if c.suspeito == "rd80"]
    assert len(quem) == 1 and quem[0].causa == "surto" and quem[0].confianca == "alta"
    recs = [r for r in PC.recomendar(casos, prot, inv.falsas, s) if r["causa"] == "surto"]
    assert [r["minutos"] for r in recs] == [60, 2] and "espalhados por 2025" in recs[1]["motivo"] and len(recs[1]["dias"]) == 2
    e = CO.energia(s, inv.falsas["surto"], prot)
    assert e["episodios"] == 3 and e["com_falha_nos_outros"] == 1 and e["ao_acaso"] < 0.01 and e["mm"] == pytest.approx(62 * 0.488, rel=0.01)


def test_zeros_com_o_sitio_sem_dado_nao_sao_seca(prot, perfeitos):
    """De 12 a 19/05/2026 o RD-80 gravou 157 h de zeros com o sensor parado, e o Parsivel² mediu 85 mm no mesmo tempo."""
    s = DF.copiar(perfeitos)
    i, j = 10 * 1440, 10 * 1440 + 40 * 60
    rd = s["rd80"]
    ruido = np.setdiff1d(np.arange(0, len(rd), 97), np.arange(i, j))      # fora dali, o cone conta uma gota de vez em quando, como sempre
    rd.v["gotas"][ruido] = np.maximum(rd.v["gotas"][ruido], 1)
    rd.v["gotas"][i:j] = 0.0
    assert IN.mudo(s, prot)["trechos"] == []                              # os outros medem: se é seco, é seco mesmo
    for a in ("parsivel2", "met_campina"):
        for k in s[a].v:
            s[a].v[k][i:j] = np.nan
    x, = IN.mudo(s, prot)["trechos"]
    assert (x["i0"], x["i1"]) == (i, j) or (abs(x["i0"] - i) < 97 and abs(x["i1"] - j) < 97)
    rec, = PC.recomendar([], prot, {}, s, IN.mudo(s, prot))
    assert rec["causa"] == "mudo" and "tratar o período como sem dado" in rec["o_que_fazer"] and "h de zeros" in rec["motivo"]
    rd.v["gotas"][i + 1200: i + 1215] = 3                                 # o cone contando ruído no meio: o sensor está ligado
    assert IN.mudo(s, prot)["trechos"] == []


def test_com_o_rd80_e_o_pluviometro_o_espectro_decide(prot, perfeitos):
    """De julho de 2024 a junho de 2025 só havia os dois. O espectro do RD-80 mostra que choveu."""
    s = DF.copiar(perfeitos)
    DF._entupir(0.0, False)(s, None, prot, None)
    del s["parsivel2"]
    _, _, casos = DF._rodar(s, prot)
    divergem = [c for c in casos if c.situacao == "divergem"]
    assert len(divergem) >= 10 and all(c.suspeito == "met_campina" and c.causa == "entupido" and c.confianca == "media" for c in divergem)
    assert min(c.evidencias["fracao_com_espectro_de_chuva"] for c in divergem) > 0.9


def test_a_temperatura_confirma_a_chuva_que_o_pluviometro_nao_viu(prot):
    s = DF.simular(prot, dias=150, semente=4)
    metade = len(s["rd80"]) // 2
    DF.trocar_chuva(s["met_campina"], np.zeros(metade), metade, 2 * metade)          # entupido na segunda metade
    for x in s["parsivel2"].v.values():
        x[metade:] = np.nan                                                          # e sem o Parsivel²
    t = 28 + np.random.default_rng(1).normal(0, 0.1, len(s["rd80"]))
    e, _, casos = DF._rodar(s, prot)
    assert CO.testemunha(s, e, casos, prot) is None                                  # sem temperatura, não há testemunha
    for x in e.itertuples():
        t[x.p: x.u + 30] -= 3
    s["met_campina"].v["temp"] = t
    r = CO.testemunha(s, e, casos, prot)
    assert r["grupos"]["so_o_rd80_viu"]["fracao_que_esfriou"] > 0.95 and r["grupos"]["horas_secas"]["fracao_que_esfriou"] < 0.05
    assert r["parcela_de_chuva"] == pytest.approx(1, abs=0.1) and r["ic"][0] > 0.8


IGUAIS = {"rd80/met_campina": 1.0, "rd80/parsivel2": 1.0, "parsivel2/met_campina": 1.0}        # o costume dos simulados


def test_sai_da_razao_de_costume(prot, perfeitos):
    """12% no diâmetro dão 40% na chuva: o RD-80 fica longe de um e, com a tolerância, ainda perto do outro. Quem
    diz de quem é a mudança é o par que continua como sempre foi."""
    s = DF.copiar(perfeitos)
    DF._constante(0.88)(s, None, prot, None)                     # o pluviômetro daqui mede menos, desde sempre
    costume = {"rd80/met_campina": 1 / 0.88, "rd80/parsivel2": 1.0, "parsivel2/met_campina": 1 / 0.88}
    _, _, antes = DF._rodar(s, prot, costume)
    assert not any(c.suspeito for c in antes)
    DF._calibracao(0.89)(s, None, prot, None)
    _, _, casos = DF._rodar(s, prot, costume)
    com = [c for c in casos if c.situacao == "divergem"]
    assert len(com) >= 0.4 * len(casos) and {(c.suspeito, c.causa) for c in com} == {("rd80", "escala")}
    assert any("a maioria não decide" in p for c in com for p in c.passos) and any("vez o que costuma" in p for c in com for p in c.passos)


def test_prova_no_proprio_dado_vale_quando_a_maioria_nao_decide(prot, perfeitos):
    s = DF.copiar(perfeitos)
    DF._constante(0.9)(s, None, prot, None)
    for g in ("r", "mm"):
        s["parsivel2"].v[g] = s["parsivel2"].v[g] * 1.27         # concorda com o RD-80, e não com o pluviômetro
    _, _, casos = DF._rodar(s, prot, IGUAIS)
    quais = [c for c in casos if c.mm.get("parsivel2", 0) > 4 and any("a maioria não decide" in p for p in c.passos)]
    assert len(quais) >= 5 and all((c.suspeito, c.causa) == ("parsivel2", "incoerencia_interna") for c in quais)


def test_agua_que_escorre_entre_uma_pancada_e_outra(prot, perfeitos):
    """O funil meio entupido devolve a água devagar, e a pancada seguinte cai antes de ela acabar."""
    inv = IN.Investigador(DF.copiar(perfeitos), EV.catalogar(perfeitos, prot), prot, IGUAIS)
    n = 400
    chuva, bascula = np.zeros(n), np.zeros(n)
    chuva[50:70] = chuva[130:150] = 0.5
    bascula[85:128:6] = 0.254                                    # 8 basculadas no intervalo seco
    bascula[55:70:5] = 0.254
    for a, v in (("rd80", chuva), ("parsivel2", chuva), ("met_campina", bascula)):
        inv.s[a].v["r"], inv.s[a].v["mm"] = v * 60, v
    inv.n = n
    x = pd.Series({"a": 45, "b": 155})
    assert inv._escorrido(x, ["rd80", "parsivel2"]) == pytest.approx(8 * 0.254)
    inv.s["met_campina"].v["mm"] = np.where(np.arange(n) < 80, bascula, 0)
    assert inv._escorrido(x, ["rd80", "parsivel2"]) == 0


def test_quem_foi_condenado_no_mes_nao_serve_de_referencia(prot, perfeitos):
    s = DF.copiar(perfeitos)
    DF._calibracao(1.2)(s, None, prot, None)
    e, _, casos = DF._rodar(s, prot, IGUAIS)
    m = PC.por_mes(e, casos, s, prot).set_index(["aparelho", "mes"])["parecer"]
    assert m["rd80", "2025-01"] == PC.NAO_USAR and m["parsivel2", "2025-01"] == PC.APTO and m["met_campina", "2025-01"] == PC.APTO


def test_costume_medido_fora_do_mes_do_teste(prot, perfeitos):
    e = EV.catalogar(perfeitos, prot)
    assert DF.costume_sem_o_mes(e, 0, len(perfeitos["rd80"]), prot) == prot["hipoteses"]["escala"]["costume"]       # sobra pouco: vale o fixo
    junto = pd.concat([e.assign(a=e["a"] + k * 10**6, b=e["b"] + k * 10**6) for k in range(3)], ignore_index=True)
    r = DF.costume_sem_o_mes(junto, 0, 60 * 1440, prot)
    assert set(r) == set(IGUAIS) and all(v == pytest.approx(1, abs=0.06) for v in r.values())


def test_com_dois_instrumentos_nao_aponta_culpado_sem_prova(prot, perfeitos):
    s = DF.copiar(perfeitos)
    DF._perde_gotas(s, None, prot, np.random.default_rng(0))
    del s["met_campina"]
    _, _, casos = DF._rodar(s, prot)
    divergem = [c for c in casos if c.situacao == "divergem"]
    assert divergem and all(c.suspeito is None and c.confianca == "baixa" for c in divergem)


def test_falha_de_dado_tira_o_evento_do_par_com_o_motivo(prot, perfeitos):
    s = DF.copiar(perfeitos)
    e = EV.catalogar(s, prot)
    x = e.iloc[3]
    s["parsivel2"].v["mm"][x.a: x.a + (x.b - x.a) // 2] = np.nan
    e2 = EV.catalogar(s, prot)
    fora = EV.excluidos(e2, PA.PARES, prot)
    assert set(fora["par"]) == {"rd80 x parsivel2", "parsivel2 x met_campina"}
    assert fora["motivo"].str.contains("Parsivel² com dado em 5").all()


def test_marcacoes_tiram_minutos_dos_dois_lados(prot, perfeitos):
    s = DF.copiar(perfeitos)
    secos = np.nonzero(s["rd80"].v["r"] == 0)[0][:300:3]
    DF.trocar_contagens(s["rd80"], prot, secos, np.eye(1, 20, 0, dtype=np.int64).repeat(len(secos), 0) * 3)     # três gotinhas por minuto
    e, _, casos = DF._rodar(s, prot)
    r = CO.recortes(s, IN.falsa_chuva(s, prot), e, casos, prot)
    assert [x["recorte"] for x in r] == prot["marcacoes"]["subconjuntos"]
    assert r[0]["minutos_fora"] == 0 and r[1]["minutos_fora"] >= len(secos) and r[1]["mm_fora"] < 1
    assert r[1]["parsivel2"]["razao"] == pytest.approx(r[0]["parsivel2"]["razao"], abs=0.03)


def test_troca_da_bascula_aparece_no_dado(prot, perfeitos):
    s = DF.copiar(perfeitos)["met_campina"]
    fev = 31 * 1440
    s.v["mm"][fev:] = np.round(s.v["mm"][fev:] / 0.254) * 0.203
    b = PC.resolucao_da_bascula(s)
    assert [x["mm"] for x in b] == [0.254, 0.203] and b[1]["de"] == "2025-02"
    e = EV.catalogar({**perfeitos, "met_campina": s}, prot)
    antes, depois = (x["metricas"] for x in PA.por_bascula(e, "rd80", "met_campina", prot, np.ones(len(e), dtype=bool), b))
    assert antes["razao"] == pytest.approx(1, abs=0.05) and depois["razao"] == pytest.approx(0.254 / 0.203, abs=0.06)
    assert antes["n"] + depois["n"] == len(e) and PA.por_bascula(e, "rd80", "met_campina", prot, True, b[:1]) == []


def test_registros_longos_do_parsivel():
    """Até 10 minutos, reparte a média e as gotas; de horas, sai da série e fica à parte."""
    n = np.zeros((10, 32), dtype=int)
    n[2, 5], n[7, 6] = 10, 99
    v = {k: np.array([0, 0, 6.0, np.nan, np.nan, 0, 0, 4.0, np.nan, np.nan]) for k in ("r", "r_calc", "mm", "gotas", "fora_da_curva", "laser")}
    dt = np.array([60, 60, 180, np.nan, np.nan, 60, 60, 54000, np.nan, np.nan])
    v["mm"] = v["r"] * dt / 3600
    longos = DA._intervalos_longos(v, n, dt, 600)
    assert v["r"][2:5].tolist() == [6, 6, 6] and v["mm"][2:5].tolist() == [0.1, 0.1, 0.1]
    assert n[2:5, 5].tolist() == [4, 3, 3] and v["gotas"][2:5].tolist() == [4, 3, 3]
    assert longos == [{"minuto": 7, "minutos": 900, "mm": 60.0}] and np.isnan(v["r"][7]) and n[7].sum() == 0


# ---------------------------------------------------------------- decisões e redação

def test_decisao_fica_registrada_e_vale_para_os_dias_do_periodo(prot, perfeitos, tmp_path):
    s = DF.copiar(perfeitos)
    DF._entupir(0.1, False)(s, None, prot, None)
    _, inv, casos = DF._rodar(s, prot)
    recs = PC.recomendar(casos, prot, inv.falsas, s)
    assert [r["causa"] for r in recs] == ["entupido"] and "não usar a chuva" in recs[0]["o_que_fazer"]
    assert recs == PC.recomendar(casos, prot, inv.falsas, s)                       # o código não muda
    dia = recs[0]["de"][:10]
    pasta = tmp_path / "validacao"
    pasta.mkdir()
    (pasta / "recomendacoes.json").write_text(json.dumps(recs), encoding="utf-8")
    assert [r["decisao"] for r in PC.ressalvas(tmp_path, dia, dia)] == [None]            # esperando decisão
    assert PC.ressalvas(tmp_path, "2024-12-01", "2024-12-31") == []
    with pytest.raises(KeyError):
        PC.decidir(pasta, "R000000", "aceita", "Fulano")
    with pytest.raises(ValueError):
        PC.decidir(pasta, recs[0]["id"], "aceita", " ")
    PC.decidir(pasta, recs[0]["id"], "aceita", "Fulano", "limpo em fevereiro")
    assert PC.ressalvas(tmp_path, dia, dia)[0]["decisao"]["por"] == "Fulano"
    de, ate = recs[0]["trechos"][0]
    assert (de, ate) == (recs[0]["de"], recs[0]["ate"])
    quase = recs[0] | {"id": "R123456", "trechos": [[de, f"{pd.Timestamp(ate) + pd.Timedelta(20, unit='min'):%Y-%m-%d %H:%M}"]]}
    assert PC.decisao_de(quase, PC.ler_decisoes(pasta))["por"] == "Fulano"                 # chegou o dado que faltava: é o mesmo trecho
    maior = quase | {"ate": "2025-03-30 00:00", "trechos": [[de, "2025-03-30 00:00"]]}      # no mês seguinte ele continuou entupido
    assert PC.decisao_de(maior, PC.ler_decisoes(pasta)) is None                            # ninguém decidiu sobre a parte nova
    assert PC.ja_dito(maior, PC.ler_decisoes(pasta)) == f"já aceita até {pd.Timestamp(ate):%d/%m/%Y}, por Fulano"
    assert PC.decisao_de(quase | {"causa": "escala"}, PC.ler_decisoes(pasta)) is None
    PC.decidir(pasta, recs[0]["id"], "recusada", "Fulano", "era outro aparelho")           # a última é a que vale
    assert PC.ressalvas(tmp_path, dia, dia) == []


def test_resumo_do_modelo_so_entra_com_os_numeros_do_resultado():
    base = ["Foram 24 eventos de chuva de 1 mm ou mais.", "O RD-80 somou 3% a mais que o Parsivel² (razão de 0,98 a 1,07)."]
    assert RE.conferir("O período teve 24 eventos, e o RD-80 ficou 3% acima do Parsivel², com razão entre 0,98 e 1,07.", base) is None
    assert "12" in RE.conferir("O período teve 24 eventos, e o RD-80 ficou 12% acima do Parsivel², o que é pouco.", base)
    assert RE.conferir("Curto.", base)


# ---------------------------------------------------------------- o que o painel, o chat e a semana mostram

@pytest.fixture(scope="module")
def entupido(prot, perfeitos, tmp_path_factory):
    """Uma pasta de saída validada em que o pluviômetro ficou entupido nos 40 dias."""
    from geracao_netcdf.estado import Estado
    saida = tmp_path_factory.mktemp("entupido")
    s = DF.copiar(perfeitos)
    DF._entupir(0.1, False)(s, None, prot, None)
    e = Estado(saida)
    for a, x in s.items():
        for k, d in enumerate(pd.date_range("2025-01-01", periods=40)):
            v = x.v["mm"][k * 1440: (k + 1) * 1440]
            e.anotar(a, d, {"passos": 1440, "passos_com_dado": 1440, "achados": [], "resumo": {
                "chuva_mm": float(v.sum()), "intensidade_max_mm_h": float(v.max() * 60), "cobertura": 1.0}})
    e.salvar()
    r = AG.validar(saida, "2025-01-01", "2025-02-09", series=s, log=lambda *_: None)
    return saida, r


def test_relatorio_com_instrumento_ruim(entupido):
    saida, r = entupido
    assert r["parecer"]["contagem"]["met_campina"].get("não usar") and "entupido" in r["resumo"]["texto"]
    assert r["parecer"]["contagem"]["rd80"].get("apto") and not r["parecer"]["contagem"]["rd80"].get("não usar")
    md = (saida / "validacao" / "VALIDACAO.md").read_text(encoding="utf-8")
    assert "não usar a chuva do pluviômetro" in md and "## O que o agente fez" in md
    assert (saida / "validacao" / "validacao.pdf").stat().st_size > 50_000
    e = pd.read_csv(saida / "validacao" / "eventos.csv")
    assert (e["suspeito"] == "met_campina").sum() >= 10 and {"mm_rd80", "cob_rd80", "causa"} <= set(e)


def test_chat_avisa_que_o_pluviometro_nao_serve(entupido):
    from geracao_netcdf import chat_dados as CD
    saida, _ = entupido
    ctx = CD.contexto(saida, hoje=pd.Timestamp("2025-02-10"))
    r = CD.regras("quanto choveu em janeiro?", ctx)
    assert "Validação: estação meteorológica" in r and "esperando decisão" in r
    r = CD.regras("posso usar o pluviômetro em janeiro de 2025?", ctx)
    assert "estação meteorológica: não usar" in r and "RD-80: apto" in r
    assert CD.regras("o que diz a validação?", ctx).startswith("Foram")
    assert "Última validação" in CD.mensagens("e aí?", ctx)[0]["content"]


def test_relatorio_da_semana_cita_a_validacao(entupido):
    from geracao_netcdf import relatorio_semanal as RS
    saida, _ = entupido
    rotulo, dias = RS.semana("2025-W03", pd.Timestamp("2025-02-10"))
    s = RS.resumir(saida, rotulo, dias, ["rd80", "met_campina"], [])
    assert "Na última validação: Estação meteorológica" in s.texto and "entupido" in s.texto


def test_painel_mostra_e_registra_a_decisao(entupido):
    pytest.importorskip("streamlit")
    import sys

    from streamlit.testing.v1 import AppTest

    from geracao_netcdf import chat_dados as CD
    saida, r = entupido
    argv = sys.argv
    sys.argv = ["painel_atto.py", "--saida", str(saida)]
    try:
        at = AppTest.from_file(str(Path(CD.__file__).with_name("painel_atto.py")), default_timeout=60).run()
        assert not at.exception, at.exception
        assert any("Parecer por mês" in m.value for m in at.markdown)
        assert any("esperando decisão" in x.label for x in at.expander)
        quem = [t for t in at.text_input if t.label == "Quem decidiu"][0]
        quem.set_value("Fulana")
        [b for b in at.button if b.label == "Registrar"][0].click().run()
        assert not at.exception, at.exception
        assert any("aceita por Fulana" in x.label for x in at.expander)
    finally:
        sys.argv = argv
    d = PC.ler_decisoes(saida / "validacao")
    assert [x["por"] for x in d.values()] == ["Fulana"] and list(d) == [r["recomendacoes"][0]["id"]]


# ---------------------------------------------------------------- de ponta a ponta, com dado real

@pytest.fixture(scope="module")
def rodada(tmp_path_factory):
    raiz = tmp_path_factory.mktemp("validar")
    dados, saida = raiz / "dados_atto", raiz / "netcdf_atto"
    import gzip
    alvo = dados / "Curadoria_Parsivel" / "2024" / "01" / "20" / "parsivel_20240120.txt"
    alvo.parent.mkdir(parents=True)
    alvo.write_bytes(gzip.decompress((DADOS / "parsivel_20240120_trecho.txt.gz").read_bytes()))
    (dados / "JOSS" / "trf").mkdir(parents=True)
    shutil.copy(DADOS / "RD-20240120-193000.trf", dados / "JOSS" / "trf")
    (dados / "EstacaoMet").mkdir()
    shutil.copy(DADOS / "DADOS_ATTO_2024_01_20_0001.dat", dados / "EstacaoMet")
    assert atto.main(["--de", "2024-01-20", "--dados", str(dados), "--saida", str(saida), "--sem-baixar", "--sem-figuras"]) == 0
    return dados, saida


def test_de_ponta_a_ponta_com_o_trecho_de_20_01_2024(rodada, capsys):
    dados, saida = rodada
    antes = {p: p.read_bytes() for p in saida.rglob("*.nc")}
    assert AG.main(["--saida", str(saida), "--dados", str(dados)]) == 0, capsys.readouterr()
    v = saida / "validacao"
    r = json.loads((v / "validacao.json").read_text(encoding="utf-8"))
    assert r["periodo"] == ["2024-01-20", "2024-01-20"] and r["catalogo"]["eventos"] == 1
    assert all(c["iguais"] == c["minutos"] > 0 and c["sha_ruim"] == 0 for c in r["produto"]["bruto"])
    assert r["produto"]["recalculo"]["rd80"]["pior"] < 1e-4
    assert r["protocolo"]["sha256"] == PR.carregar().sha256 and len(r["passos"]) == 17
    for nome in ("VALIDACAO.md", "validacao.pdf", "eventos.csv", "excluidos.csv", "entradas.csv", "casos.jsonl", "recomendacoes.json"):
        assert (v / nome).stat().st_size > 0, nome
    assert {p: p.read_bytes() for p in saida.rglob("*.nc")} == antes                   # não mexe no dado
    capsys.readouterr()
    assert AG.main(["--saida", str(saida), "--evento", "E0001"]) == 0
    assert "com o evento inteiro" in capsys.readouterr().out and (v / "eventos" / "E0001.png").stat().st_size > 10_000
    assert AG.main(["--saida", str(saida), "--evento", "E0099"]) == 2
    assert AG.main(["--saida", str(saida), "--decidir", "R000000", "--resposta", "aceita", "--por", "Fulano"]) == 2


def test_acusa_o_netcdf_que_nao_bate_com_o_bruto(rodada, tmp_path):
    import netCDF4
    from geracao_netcdf.validacao import bruto as BR
    dados, saida = rodada
    copia = tmp_path / "netcdf"
    shutil.copytree(saida, copia)
    arq = next((copia / "rd80").glob("*.nc"))
    with netCDF4.Dataset(arq, "a") as ds:
        ds["num_drop"][19 * 60 + 51, 3] += 1
    r = BR.conferir(copia, dados, "rd80", "2024-01-20", "2024-01-20", 1, 1)
    assert r["diferentes"] == 1 and r["exemplos"] == ["2024-01-20 19:51"]


def test_registro_de_20_segundos_e_achado_no_minuto_em_que_comecou():
    """01/06/2024: o aparelho acertou o relógio e gravou das 14:20:40 às 14:21:00."""
    import gzip

    from geracao_netcdf.validacao import bruto as BR
    modelo = "01:" + gzip.decompress((DADOS / "parsivel_20240120_trecho.txt.gz").read_bytes()).decode("latin-1").split("\n01:")[1]

    def telegrama(hora, dura):
        return "\r\n".join(f"20:{hora}" if x.startswith("20:") else f"09:{dura:05d}" if x.startswith("09:") else x.rstrip("\r") for x in modelo.split("\n"))
    p = Path(__file__).parent / "nao_existe"
    BR_linhas, BR._linhas = BR._linhas, lambda _: (telegrama("14:21:00", 20) + "\r\n" + telegrama("14:22:00", 60)).splitlines()
    try:
        r = BR._parsivel2([p], pd.Timestamp("2024-01-20"))
    finally:
        BR._linhas = BR_linhas
    assert sorted((k[0], k[1]) for k in r) == [((861,), 60), ((861, 860), 20)]


def test_dois_pedacos_secos_no_acerto_do_relogio(tmp_path):
    """03/10/2026: um intervalo de 19 s e outro de 38 s, os dois sem chuva. Só o início diz qual é qual."""
    import hashlib
    import json

    import netCDF4
    from geracao_netcdf.validacao import bruto as BR
    campos = [("20:32:00", 19), ("20:33:00", 38), ("20:34:00", 60)]
    texto = "\r\n".join(f"01:0000.000\r\n09:{d:05d}\r\n11:00000\r\n20:{h}\r\n21:03.10.2026\r\n93:{'000;' * 1024}" for h, d in campos)
    dados, saida = tmp_path / "dados", tmp_path / "netcdf"
    dados.mkdir()
    (saida / "parsivel2").mkdir(parents=True)
    (dados / "parsivel_20261003.txt").write_bytes(texto.encode())
    with netCDF4.Dataset(saida / "parsivel2" / "attldCA.b1.20261003.000000.nc", "w") as ds:
        ds.input_sha256 = json.dumps({"parsivel_20261003.txt": hashlib.sha256(texto.encode()).hexdigest()})
        for nome, k in (("time", 3), ("bound", 2), ("v", 32), ("d", 32)):
            ds.createDimension(nome, k)
        ds.createVariable("base_time", "i8", ())[...] = int(pd.Timestamp("2026-10-03").timestamp())
        ds.createVariable("time", "f8", ("time",))[:] = [1231 * 60, 1232 * 60, 1233 * 60]
        ds.createVariable("time_bounds", "f8", ("time", "bound"))[:] = [[73901, 73920], [73942, 73980], [73980, 74040]]
        ds.createVariable("raw_spectrum", "f8", ("time", "v", "d"))[:] = 0
        for nome in ("precip_rate", "number_detected_particles"):
            ds.createVariable(nome, "f8", ("time",))[:] = 0
    r = BR.conferir(saida, dados, "parsivel2", "2026-10-03", "2026-10-03", 1, 1)
    assert (r["minutos"], r["iguais"], r["so_no_netcdf"], r["so_no_bruto"], r["sha_ok"]) == (3, 3, 0, 0, 1)


def test_resumo_escrito_por_modelo_que_inventa_e_recusado(rodada):
    dados, saida = rodada
    llm = ClienteRoteirizado(["O RD-80 somou 47% a mais que o Parsivel² em 312 eventos, um resultado que surpreende."])
    r = AG.validar(saida, "2024-01-20", "2024-01-20", llm=llm, log=lambda *_: None, pdf=False)
    assert r["resumo"]["autor"] == "regras" and "47" in r["resumo"]["modelo_recusado"]


def test_sem_netcdf_ou_com_data_errada_explica(tmp_path, capsys):
    assert AG.main(["--saida", str(tmp_path)]) == 2
    assert "atto-campina" in capsys.readouterr().err


def test_datas_do_periodo(rodada, capsys):
    _, saida = rodada
    assert AG.main(["--saida", str(saida), "--de", "2024-01-20", "--ate", "2024-01-10"]) == 2
    assert AG.main(["--saida", str(saida), "--de", "ontem"]) == 2
    assert pd.Timestamp("2024-01-20") == pd.Timestamp("20240120") and "Data inválida" in capsys.readouterr().err
