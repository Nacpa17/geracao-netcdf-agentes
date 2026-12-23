"""Correção da ficha pela física, dado estragado do campo e modelo que repete ou cai."""
import json
import shutil
from copy import deepcopy
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from geracao_netcdf import (agente_ficha as A, bench, conferencia as C, deteccao as D, ficha as F, novo, reparo as R,
                            tempo as T)
from geracao_netcdf.agente import PontoControle
from geracao_netcdf.esquema import carregar_constantes, carregar_esquema
from geracao_netcdf.llm import ClienteRoteirizado

RESPOSTAS = Path(__file__).resolve().parents[1] / "benchmarks" / "geracao" / "respostas_ficha-7b"


def mudo(*a):
    pass


@pytest.fixture(scope="module")
def prep(tmp_path_factory):
    return bench.preparar(tmp_path_factory.mktemp("bench"), n_minutos=720, minutos_por_arquivo=360)


def entrada(prep, v):
    const = carregar_constantes(prep["constantes"][v])
    return [Path(a) for a in prep["dados"][v]], F.receita("rd80", const), const


def copiar(prep, v, pasta):
    pasta.mkdir(parents=True, exist_ok=True)
    return [Path(shutil.copy(a, pasta / Path(a).name)) for a in prep["dados"][v]]


def igual_ao_gabarito(prep, tabela):
    """As contagens de cada minuto lido são as do formato original."""
    arqs, rec, const = entrada(prep, "original")
    certa = F.ler(D.propor_ficha(arqs, rec)[0], arqs, rec, const)
    certa = certa[~certa.index.duplicated(keep=False)]
    t = tabela[~tabela.index.duplicated(keep=False)]
    t = t[t.index.isin(certa.index)]
    cont = rec.contagens
    return len(t) >= len(certa) - 2 and bool((t[cont].to_numpy() == certa.loc[t.index, cont].to_numpy()).all())


# --------------------------------------------------------------------------
# a correção
# --------------------------------------------------------------------------

def test_todos_os_formatos_corrigidos_sem_modelo(tmp_path):
    # os detectores erram a leitura de 7 dos 11; com a correção e os pontos de controle, nenhum
    for conjunto, quantos in (("novos", 6), ("ineditos", 5)):
        r = bench.rodar("nenhum", "ficha_sem_modelo", pasta=tmp_path / conjunto, conjunto=conjunto,
                        n_minutos=1440, agente_completo=True, log=mudo)
        assert r["corretas"] == quantos, [(x["variante"], x["etapa_final"]) for x in r["linhas"]]
        assert r["reparo"] and "Correção pela física" in (tmp_path / conjunto / "resumo.md").read_text("utf-8")


def test_a_correcao_conserta_o_que_o_7b_treinado_errou(tmp_path):
    # no SDumont, o 7B repetiu três vezes a leitura errada nestes dois; a física resolve na 1ª
    r = bench.rodar(f"roteiro:{RESPOSTAS / 'novos'}", "ficha", ["toa5_campbell", "espacos_sem_cabecalho"],
                    pasta=tmp_path, max_iteracoes=3, controle=False, conjunto="novos", agente_completo=True,
                    log=mudo)
    assert [(x["correto"], x["iteracoes"], x["corrigida_pela_fisica"]) for x in r["linhas"]] == [(True, 1, 1)] * 2


def test_reparo_acha_tudo_e_explica(prep):
    arqs, rec, const = entrada(prep, "espacos_sem_cabecalho")
    ruim = D.propor_ficha(arqs, rec)[0]
    ruim["leitura"]["tempo"].update(fuso="America/Manaus", marca="fim")     # o que só a descrição diz
    ficha, notas = R.reparar(ruim, arqs, rec, const)
    L = ficha["leitura"]
    assert L["separador"] == "espacos" and L["linha_dos_nomes"] is None
    assert L["colunas"]["contagens"] == "c3..c22" and L["colunas"]["RI"] == "c23"
    assert (L["tempo"]["fuso"], L["tempo"]["marca"]) == ("America/Manaus", "fim")      # fica como estava
    assert "a chuva calculada das contagens bate" in notas[1]


def test_fuso_que_nao_se_entende_volta_ao_modelo(prep):
    # o fuso só está na descrição: o que não dá para ler não pode virar UTC calado
    le = lambda fuso, marca="fim": R.fuso_e_marca({"fuso": fuso, "marca": marca})      # noqa: E731
    assert le("UTC-4") == ("Etc/GMT+4", "fim") and le("-03:00") == ("Etc/GMT+3", "fim") and le("GMT")[0] == "UTC"
    assert le("Brasília", "início do intervalo") == ("America/Sao_Paulo", "inicio")
    assert le("America/Manaus", "end") == ("America/Manaus", "fim")
    assert le("hora local") is None and le("UTC", "sei lá") is None and le("UTC-3:30") is None
    assert R.fuso_e_marca(None) == ("UTC", "inicio")
    arqs, rec, const = entrada(prep, "espacos_sem_cabecalho")
    ruim = D.propor_ficha(arqs, rec)[0]
    ruim["leitura"]["tempo"]["fuso"] = "hora local"
    assert R.reparar(ruim, arqs, rec, const) is None
    ruim["leitura"]["tempo"]["fuso"] = "UTC-4"
    ficha, notas = R.reparar(ruim, arqs, rec, const)
    assert ficha["leitura"]["tempo"]["fuso"] == "Etc/GMT+4" and "lidos como 'Etc/GMT+4'" in notas[-1]


def test_sem_chuva_nao_adivinha(tmp_path):
    # sem chuva não há o que conferir: a correção não inventa colunas
    seco = tmp_path / "seco.txt"
    linhas = [f"2024-12-15 {i // 60:02d}:{i % 60:02d}:00 60 " + " ".join(["0"] * 20) + " 0.0 0.0 0.0"
              for i in range(300)]
    seco.write_text("\n".join(linhas) + "\n", encoding="utf-8")
    from geracao_netcdf.sintetico import constantes_rd80
    const = constantes_rd80()
    rec = F.receita("rd80", const)
    assert R.reparar(D.propor_ficha([seco], rec)[0], [seco], rec, const) is None


def test_contagens_deslocadas_sem_ri_na_ficha_nao_passam(prep):
    # sem a coluna RI na ficha, a coerência não tinha com que comparar e a ficha errada passava
    arqs, rec, const = entrada(prep, "original")
    ficha = D.propor_ficha(arqs, rec)[0]
    nomes = F.nomes_da_linha(arqs[0].read_text(encoding="utf-8").splitlines()[0], "\t")
    i = nomes.index("n1")
    ficha["leitura"]["colunas"] = {"contagens": nomes[i - 1:i + 19]}                 # o Interval no lugar do n1
    reprovada, _, _ = C.conferir_leitura(ficha, arqs, rec, const)
    assert reprovada.etapa == "coerencia" and "'n1', 'n2'" in reprovada.problemas[0]
    ficha["leitura"]["colunas"] = {"contagens": "n1..n20"}                           # as certas, sem dizer o RI
    reprovada, _, avisos = C.conferir_leitura(ficha, arqs, rec, const)
    assert reprovada is None and any("é o RI do aparelho" in a for a in avisos)


# --------------------------------------------------------------------------
# dado estragado
# --------------------------------------------------------------------------

@pytest.mark.parametrize("formato", ["original", "toa5_campbell"])
def test_estragos_de_campo_nao_reprovam_o_resto(formato, prep, tmp_path):
    arqs = copiar(prep, formato, tmp_path)
    (tmp_path / ("0000" + arqs[0].suffix)).write_text("", encoding="utf-8")              # reiniciado: vazio
    b = arqs[0].read_bytes().split(b"\n")
    b.insert(len(b) // 2, b[1 if formato == "toa5_campbell" else 0])                     # cabeçalho de novo
    arqs[0].write_bytes(b"\n".join(b))
    arqs[1].write_bytes(arqs[1].read_bytes()[:-40] + b"\x00" * 300)                      # a energia caiu
    todos = [tmp_path / ("0000" + arqs[0].suffix), *arqs]
    _, rec, const = entrada(prep, formato)
    proposta = D.propor_ficha(todos, rec)[0]
    reprovada, tabela, avisos = C.conferir_leitura(proposta, todos, rec, const)
    if reprovada:
        assert formato == "toa5_campbell"
        proposta, _ = R.reparar(proposta, todos, rec, const)
        reprovada, tabela, avisos = C.conferir_leitura(proposta, todos, rec, const)
    assert reprovada is None
    proposta["leitura"]["tempo"].update(fuso="UTC", marca="fim" if formato == "toa5_campbell" else "inicio")
    assert igual_ao_gabarito(prep, F.ler(proposta, todos, rec, const))
    assert any("sem nenhuma linha de dados" in a for a in avisos)
    assert any("2 linha(s) cortada(s) ou que não são dado" in a for a in avisos)


def test_muita_linha_estranha_e_a_ficha_que_esta_errada(prep, tmp_path):
    arqs = copiar(prep, "original", tmp_path)
    linhas = arqs[0].read_text(encoding="utf-8").splitlines()
    linhas[50:90] = [x[:30] for x in linhas[50:90]]
    arqs[0].write_text("\n".join(linhas), encoding="utf-8")
    _, rec, const = entrada(prep, "original")
    reprovada, _, _ = C.conferir_leitura(D.propor_ficha(arqs, rec)[0], arqs, rec, const)
    assert reprovada is not None                      # 40 de 360 não é uma linha cortada: ninguém esconde isso


def test_texto_do_windows_e_marca_de_codificacao(prep, tmp_path):
    for nome, muda in (("utf16", lambda b: b.decode("utf-8").encode("utf-16")), ("bom", lambda b: b"\xef\xbb\xbf" + b)):
        arqs = copiar(prep, "original", tmp_path / nome)
        for a in arqs:
            a.write_bytes(muda(a.read_bytes()))
        _, rec, const = entrada(prep, "original")
        ficha = D.propor_ficha(arqs, rec)[0]
        assert not any("\ufeff" in c for c in ficha["leitura"]["tempo"]["colunas"])
        assert igual_ao_gabarito(prep, F.ler(ficha, arqs, rec, const))


@pytest.mark.parametrize("codigo", ["-9999", "-99,9", "NAN", ""])
def test_codigo_de_ausente_nao_vira_medida(codigo, prep, tmp_path):
    arqs = copiar(prep, "original", tmp_path)                       # TAB e vírgula decimal
    linhas = arqs[0].read_text(encoding="utf-8").splitlines()
    for i in (40, 41, 200):
        c = linhas[i].split("\t")
        linhas[i] = "\t".join(c[:2] + [codigo] * (len(c) - 2))
    arqs[0].write_text("\n".join(linhas) + "\n", encoding="utf-8")
    _, rec, const = entrada(prep, "original")
    ficha, notas = D.propor_ficha(arqs, rec)
    esperado = [codigo] if codigo.startswith("-") else None
    assert ficha["leitura"].get("ausentes") == esperado
    reprovada, tabela, avisos = C.conferir_leitura(ficha, arqs, rec, const)
    assert reprovada is None and any("3 minuto(s) sem medição" in a for a in avisos)
    assert np.isnan(tabela[rec.contagens].to_numpy()).any(axis=1).sum() == 3
    # o pedido só fala do campo quando o arquivo tem o código: o modelo treinado não o conhece
    pedido = A.montar_pedido("", arqs, rec, ficha, notas)
    assert ("- ausentes:" in pedido) == bool(esperado)


def test_temperatura_negativa_nao_e_codigo_de_ausente():
    linhas = [["-9.5", "-999", "3"], ["-8.0", "1.2", "4"], ["-999", "1.3", "5"]]
    assert D.detectar_ausentes(linhas) == ["-999"]          # pela 2ª coluna; a 1ª tem negativos de verdade
    assert D.detectar_ausentes([x[:1] for x in linhas]) == []


def test_fim_do_horario_de_verao():
    # 18/02/2018, Brasília: das 23:00 às 23:59 do dia 17 a hora se repete; a ordem decide
    idx = pd.DatetimeIndex(["2018-02-17 22:30", "2018-02-17 23:00", "2018-02-17 23:30",
                            "2018-02-17 23:00", "2018-02-17 23:30", "2018-02-18 00:00"])
    utc = F._para_utc(idx, "America/Sao_Paulo")
    assert list(utc.strftime("%d %H:%M")) == ["18 00:30", "18 01:00", "18 01:30", "18 02:00", "18 02:30", "18 03:00"]


# --------------------------------------------------------------------------
# dia e mês
# --------------------------------------------------------------------------

@pytest.fixture(scope="module")
def ambiguo(tmp_path_factory):
    """mm/dd/aaaa, 5 e 6 de março: também lê como 3 de maio e 3 de junho."""
    from geracao_netcdf.sintetico import constantes_rd80, simular_minutos
    pasta = tmp_path_factory.mktemp("ambiguo")
    const = constantes_rd80()
    rec = F.receita("rd80", const)
    df = simular_minutos(inicio="2024-03-05 13:53:00", n_minutos=600, semente=7)
    t = df.copy()
    t.insert(0, "tempo", df.index.strftime("%m/%d/%Y %H:%M:%S"))
    arq = pasta / "dados.csv"
    t.to_csv(arq, sep=";", index=False)
    return arq, df, rec, const


def test_dia_e_mes_o_aviso_e_os_pontos_de_controle(ambiguo, tmp_path):
    arq, df, rec, const = ambiguo
    esquema = carregar_esquema(bench.ESQUEMA_RD80)
    ficha = D.propor_ficha([arq], rec)[0]
    # os dados não decidem: aprova com o aviso (dia antes do mês, como no Brasil)
    conf = C.conferir(ficha, [arq], rec, esquema, const, tmp_path / "a")
    assert conf.ok and any("dia e o mês podem estar trocados" in a for a in conf.avisos)
    # um valor conhecido decide
    i = df["RI"].astype(float).idxmax()
    ponto = PontoControle(f"{i:%Y-%m-%d %H:%M:%S}", "rain_rate", round(float(df["RI"][i]), 3), tolerancia_rel=0.01)
    final, conf, ajustes = C.conferir_e_ajustar(ficha, [arq], rec, esquema, const, tmp_path / "b", [ponto], log=mudo)
    assert conf.ok and final["leitura"]["tempo"]["formato"].startswith("%m/%d/%Y")
    assert "dia e mês estavam trocados" in ajustes[0]
    assert not C.dia_ou_mes({"leitura": {"tempo": {"formato": "%Y-%m-%d %H:%M"}}}, pd.DataFrame(index=[pd.Timestamp(
        "2024-01-20")]))


def test_medida_do_futuro_decide_o_dia_e_o_mes():
    # 5 de janeiro escrito mm/dd: lido ao contrário seria 1º de maio, que ainda não chegou
    dia = pd.Timestamp("2027-01-05 10:00")
    e = R.estruturas("t;a;b\n" + "\n".join(f"{dia + pd.Timedelta(k, 'min'):%m/%d/%Y %H:%M};1;2" for k in range(30)), 3)[0]

    def melhor(agora):
        a = T.descobrir([T.Tabela("x.csv", e.dados, [])], e.nomes, agora=pd.Timestamp(agora))[0]
        return a.formato, a.obs
    assert melhor("2027-01-06") == ("%m/%d/%Y %H:%M", "")
    assert melhor("2027-08-01")[0] == "%d/%m/%Y %H:%M" and "confira" in melhor("2027-08-01")[1]


# --------------------------------------------------------------------------
# o modelo que repete ou cai
# --------------------------------------------------------------------------

class ComTemperatura(ClienteRoteirizado):
    temperatura = None

    def conversar(self, mensagens):
        self.temperaturas = getattr(self, "temperaturas", []) + [self.temperatura]
        return super().conversar(mensagens)


def bloco(ficha):
    return f"```json\n{json.dumps(ficha)}\n```"


def test_ficha_repetida_avisa_e_sorteia(prep, tmp_path):
    arqs, rec, const = entrada(prep, "iso_utc")
    errada = bloco({"leitura": {"colunas": {"contagens": "x1..x20"}}})
    certa = bloco({"leitura": {"colunas": {"contagens": "n01..n20"}}})
    cli = ComTemperatura([errada, errada, errada, certa])
    res = A.rodar(arqs, rec, carregar_esquema(bench.ESQUEMA_RD80), const, tmp_path, cliente=cli, log=mudo,
                  max_iteracoes=4, anti_repeticao=True)
    assert res.sucesso and [t.repete for t in res.tentativas] == [None, 1, 1, None]
    assert cli.temperaturas == [None, None, 0.7, 1.0] and cli.temperatura is None
    assert "esta ficha é igual à da tentativa 1" in cli.chamadas[2][-1]["content"]
    assert "ATENÇÃO" not in cli.chamadas[1][-1]["content"]
    # no benchmark, a repetição só é contada: a nota continua a do modelo sozinho
    cli = ComTemperatura([errada, errada])
    res = A.rodar(arqs, rec, carregar_esquema(bench.ESQUEMA_RD80), const, tmp_path / "b", cliente=cli, log=mudo,
                  max_iteracoes=2)
    assert not res.sucesso and res.tentativas[1].repete == 1 and cli.temperaturas == [None, None]


def test_modelo_fora_do_ar_fica_a_ficha_dos_detectores(prep, tmp_path):
    def cai(_):
        raise ConnectionError("HTTPConnectionPool(host='localhost', port=11434): recusada")
    rel = novo.processar("rd80", prep["dados"]["original"], tmp_path / "a", descricao="relógio em UTC",
                         cliente=ClienteRoteirizado(cai, nome="ollama"), log=mudo)
    assert rel["aprovado"] and [t["etapa"] for t in rel["tentativas"]] == ["modelo", "ok"]
    assert "(o modelo não respondeu)" in rel["origem_da_ficha"]
    assert any("sem conexão com o servidor do modelo (localhost:11434)" in a for a in rel["avisos"])
    assert rel["lido_na_descricao"] == ["o fuso: UTC (regras)"]
    assert any("nem o arquivo nem a descrição dizem o início/fim do intervalo" in a for a in rel["avisos"])
    md = (tmp_path / "a" / "RELATORIO.md").read_text(encoding="utf-8")
    assert "2 (ficha dos detectores): ok" in md
    # no benchmark o modelo que cai derruba a rodada: ninguém confunde os detectores com ele
    arqs, rec, const = entrada(prep, "original")
    with pytest.raises(ConnectionError):
        A.rodar(arqs, rec, carregar_esquema(bench.ESQUEMA_RD80), const, tmp_path / "b",
                cliente=ClienteRoteirizado(cai), log=mudo, reparo=True, anti_repeticao=True)


def test_sem_coluna_de_chuva_as_contagens_saem_pelos_nomes(prep, tmp_path, monkeypatch):
    # sem a coluna do RI no arquivo a física não acha as contagens: valem os nomes das colunas, com o
    # aviso. O modelo só diz o fuso: o resto da ficha que ele manda, e está errado, não entra
    arqs = copiar(prep, "hora_local", tmp_path / "dados")
    for a in arqs:
        linhas = [x.split("\t") for x in a.read_text(encoding="utf-8").splitlines()]
        fora = {j for j, n in enumerate(linhas[0]) if n.split(" ")[0] in ("RI", "RA", "RAT")}
        assert len(fora) == 3
        a.write_text("\n".join("\t".join(c for j, c in enumerate(x) if j not in fora) for x in linhas) + "\n",
                     encoding="utf-8")
    errada = bloco({"leitura": {"tempo": {"fuso": "America/Manaus"}, "colunas": {"contagens": "gotas1..gotas20"}}})
    rel = novo.processar("rd80", [str(a) for a in arqs], tmp_path / "nc", descricao="hora de Manaus",
                         cliente=ComTemperatura([errada] * 3), log=mudo)
    assert rel["aprovado"], rel["problemas"]
    assert rel["ficha"]["leitura"]["tempo"]["fuso"] == "America/Manaus"
    assert rel["ficha"]["leitura"]["colunas"]["contagens"] == "n1..n20"
    assert len(rel["tentativas"]) == 1
    assert any("sem a coluna RI" in a for a in rel["avisos"])
    # e sem a correção, com o fuso que só o modelo leu: vale, com o aviso de que ele não mostrou onde
    monkeypatch.setattr(R, "reparar", lambda *a, **k: None)
    rel = novo.processar("rd80", [str(a) for a in arqs], tmp_path / "nc2", descricao="arquivos do logger de Manaus",
                         cliente=ComTemperatura([errada] * 3), log=mudo)
    assert rel["aprovado"] and rel["ficha"]["leitura"]["tempo"]["fuso"] == "America/Manaus"
    assert any("o modelo leu o fuso (America/Manaus) sem mostrar onde a descrição o diz" in a for a in rel["avisos"])
    # se a descrição não cita lugar nenhum, o modelo inventou
    rel = novo.processar("rd80", [str(a) for a in arqs], tmp_path / "nc3", descricao="arquivos do logger",
                         cliente=ComTemperatura([errada] * 3), log=mudo)
    assert rel["ficha"]["leitura"]["tempo"]["fuso"] == "UTC"
    assert any("não diz de que lugar é a hora" in a for a in rel["avisos"])


def test_sem_reparo_reprova_como_antes_e_vazio_e_erro_de_uso(prep, tmp_path, capsys):
    base = ["--aparelho", "rd80", "--entrada", *prep["dados"]["toa5_campbell"]]
    assert novo.main([*base, "--saida", str(tmp_path / "a"), "--sem-reparo"]) == 1
    assert novo.main([*base, "--saida", str(tmp_path / "b")]) == 0
    rel = json.loads((tmp_path / "b" / "relatorio.json").read_text(encoding="utf-8"))
    assert rel["origem_da_ficha"].endswith("+ correção pela física")
    assert rel["tentativas"][0]["corrigida_de"] == "leitura"
    assert "falhava na etapa `leitura` e foi corrigida pela física" in \
        (tmp_path / "b" / "RELATORIO.md").read_text(encoding="utf-8")
    vazio = tmp_path / "vazio.dat"
    vazio.write_text("", encoding="utf-8")
    assert novo.main(["--aparelho", "rd80", "--entrada", str(vazio), "--saida", str(tmp_path / "c")]) == 2
    assert "vazios" in capsys.readouterr().err


def test_arquivo_que_nao_e_do_aparelho_reprova_sem_estourar(tmp_path):
    casos = {"binario.dat": np.random.default_rng(0).bytes(5000), "uma.txt": b"oi\n",
             "prosa.txt": "Relatório de campo, dia 12; tudo certo.\n".encode() * 40,
             "outro.csv": b"data;hora;temp\n" + b"".join(b"15/12/2024;%02d:%02d;25\n" % divmod(i, 60)
                                                        for i in range(300))}
    for nome, conteudo in casos.items():
        (tmp_path / nome).write_bytes(conteudo)
        rel = novo.processar("rd80", [str(tmp_path / nome)], tmp_path / f"nc_{nome}", log=mudo)
        assert not rel["aprovado"] and rel["problemas"] and not rel["netcdfs"], nome


def test_ficha_corrigida_volta_ao_modelo_quando_o_controle_falha(prep, tmp_path):
    # a física acerta a leitura; o ponto de controle impossível devolve ao modelo a ficha já corrigida
    arqs, rec, const = entrada(prep, "toa5_campbell")
    ponto = PontoControle("2024-12-15 20:00:00", "rain_rate", 999.0)
    cli = ComTemperatura([bloco({"leitura": {"linha_dos_nomes": 0}})] * 2)
    res = A.rodar(arqs, rec, carregar_esquema(bench.ESQUEMA_RD80), const, tmp_path, cliente=cli, pontos=[ponto],
                  max_iteracoes=2, log=mudo, reparo=True)
    assert not res.sucesso and res.etapa_final == "controle" and res.tentativas[0].corrigida_de == "leitura"
    retorno = cli.chamadas[1][-1]["content"]
    assert "A leitura já foi corrigida" in retorno and '"linha_dos_nomes": 1' in retorno
    assert deepcopy(res.ficha)["leitura"]["linha_dos_nomes"] == 1
