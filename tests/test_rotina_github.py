"""A rotina inteira numa chamada (atto-campina-rotina), como roda no GitHub: a vez de cada passo, os avisos numa issue e a página."""
import re
import shlex
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from geracao_netcdf import aviso, figuras as F, rotina as R
from geracao_netcdf.autoconferencia import ALERTA, Achado
from geracao_netcdf.estado import gravar_json

RAIZ = Path(__file__).parents[1]
T = pd.Timestamp


# ---------------------------------------------------------------- os avisos

class GitHubFalso:
    def __init__(self):
        self.issues, self.comentarios, self.pedidos = [], [], []

    def __call__(self, metodo, caminho, **kw):
        self.pedidos.append((metodo, caminho))
        if metodo == "GET":
            return [i for i in self.issues if i["state"] == "open"]
        if caminho.endswith("/comments"):
            self.comentarios.append((int(caminho.split("/")[-2]), kw["json"]["body"]))
            return {}
        self.issues.append({"number": len(self.issues) + 1, "state": "open", **kw["json"]})
        return self.issues[-1]


@pytest.fixture
def github(tmp_path, monkeypatch):
    for k, v in {"GITHUB_REPOSITORY": "alguem/dados", "GITHUB_TOKEN": "t", "GITHUB_WORKSPACE": str(tmp_path), "GITHUB_REF_NAME": "main"}.items():
        monkeypatch.setenv(k, v)
    falso = GitHubFalso()
    monkeypatch.setattr(aviso, "_github", falso)
    return falso


def test_os_avisos_vao_para_uma_issue_so(github, tmp_path):
    cfg = aviso.carregar_config("github")
    pdf = tmp_path / "netcdf_atto/relatorios/semana 51.pdf"
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"%PDF")
    achados = [Achado("rd80", ALERTA, "SEM_DADO_NOVO", "último dado há 51 h")]
    ocorrencias: dict = {}
    agora = datetime(2026, 12, 24, 11, tzinfo=timezone.utc)
    aviso.atualizar_ocorrencias(ocorrencias, achados, ["rd80"], agora)
    manda = lambda quando: aviso.avisar_ocorrencias(ocorrencias, [], "Conferência de hoje", "# tudo\n\n- item", cfg, [pdf, tmp_path / "nao_existe.png"], agora=quando, log=lambda *_: None)
    assert manda(agora) == 1 and manda(agora) == 0                       # uma vez por ocorrência, como no e-mail
    issue, = github.issues
    assert issue["title"] == aviso.ISSUE and issue["assignees"] == ["alguem"]
    (numero, corpo), = github.comentarios
    assert numero == 1 and corpo.startswith("### 1 alerta(s): RD-80") and "último dado há 51 h" in corpo
    assert "<details><summary>Relatório completo da conferência</summary>\n\n# tudo" in corpo and corpo.count("<details>") == corpo.count("</details>") == 1
    assert "[semana 51.pdf](https://github.com/alguem/dados/blob/main/netcdf_atto/relatorios/semana%2051.pdf)" in corpo and "nao_existe" not in corpo
    # o lembrete, uma semana depois, vai para a mesma issue; se alguém a fechou, abre outra
    assert manda(datetime(2026, 12, 31, 11, tzinfo=timezone.utc)) == 1 and len(github.issues) == 1
    github.issues[0]["state"] = "closed"
    assert manda(datetime(2027, 1, 7, 11, tzinfo=timezone.utc)) == 1 and [n for n, _ in github.comentarios] == [1, 1, 2]


def test_sem_o_token_o_erro_diz_o_que_falta(monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", "alguem/dados")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    with pytest.raises(aviso.ErroDeConfiguracao, match="GITHUB_TOKEN"):
        aviso.carregar_config("github")


def test_recusa_do_github_e_um_erro_de_rede(monkeypatch):
    """A rotina trata OSError como e-mail fora do ar: anota e segue."""
    import requests
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    r = requests.Response()
    r.status_code, r._content = 403, b"Resource not accessible by integration"
    monkeypatch.setattr(requests, "request", lambda *a, **k: r)
    with pytest.raises(OSError, match="403: Resource not accessible"):
        aviso._github("GET", "repos/alguem/dados/issues")


# ---------------------------------------------------------------- a vez de cada passo

def livro(saida: Path, dias: dict[str, dict]) -> None:
    gravar_json(saida / "estado.json", {"dias": {"rd80": dias}, "ocorrencias": {}})


class Opcoes:
    def __init__(self, saida, **kw):
        self.__dict__.update({"dados": "d", "saida": str(saida), "de": None, "ate": None, "aparelhos": None, "proposta": False, **kw})


def test_o_segundo_agente_vem_sempre_depois_do_primeiro(tmp_path):
    a = Opcoes(tmp_path, de="2026-12-01", ate="2026-12-23", aparelhos=["rd80"])
    passos = R.primeiros_passos(a, ["--avisar", "--config-email", "github"])
    assert [(p.modulo == R.AUDITOR, p.opcoes[0], "--avisar" in p.opcoes) for p in passos] == [
        (False, "--de", False), (True, "--auditar", False), (False, "--ontem", True), (True, "--ontem", True)]
    assert len(R.primeiros_passos(Opcoes(tmp_path), [])) == 2


def test_a_semana_e_o_mes_saem_uma_vez_e_se_recuperam(tmp_path):
    nomes = lambda hoje: [p.nome for p in R.ultimos_passos(Opcoes(tmp_path), [], T(hoje))]
    livro(tmp_path, {"2026-12-14": {}})
    assert nomes("2026-12-22 11:07") == ["o relatório da semana 2026-W51"]            # terça: a segunda foi pulada
    (tmp_path / "relatorios").mkdir()
    (tmp_path / "relatorios/semana_2026-W51.pdf").write_bytes(b"")
    assert nomes("2026-12-22 11:07") == nomes("2026-12-27 11:07") == []
    assert nomes("2026-12-28 11:07") == ["o relatório da semana 2026-W52"]
    (tmp_path / "relatorios/semana_2026-W52.pdf").write_bytes(b"")
    assert nomes("2027-01-01 11:07") == [] and nomes("2027-01-02 11:07") == nomes("2027-01-03 11:07") == ["a validação dos instrumentos"]
    gravar_json(tmp_path / "validacao/validacao.json", {"periodo": ["2026-12-14", "2027-01-02"]})
    assert nomes("2027-01-03 11:07") == []
    livro(tmp_path, {"2027-01-02": {}})                                              # sem dado do mês passado, não há o que validar
    (tmp_path / "validacao/validacao.json").unlink()
    assert nomes("2027-01-03 11:07") == []


def test_um_passo_que_quebra_nao_para_os_outros(tmp_path, monkeypatch, capsys):
    chamados = []

    class Fim:
        def __init__(self, returncode):
            self.returncode = returncode

    def de_mentira(comando, **_):
        chamados.append(comando[2])
        return Fim({R.GERADOR: 2, R.AUDITOR: 1}[comando[2]])                         # 1 é alerta no dado, e não falha
    monkeypatch.setattr(R.subprocess, "run", de_mentira)
    pagina = tmp_path / "README.md"
    codigo = R.main(["--dados", str(tmp_path / "d"), "--saida", str(tmp_path / "s"), "--pagina", str(pagina)])
    assert codigo == 2 and chamados[:2] == [R.GERADOR, R.AUDITOR]
    assert "não terminou: o primeiro agente" in capsys.readouterr().out
    texto = pagina.read_text(encoding="utf-8")
    assert "**Não terminou: o primeiro agente" in texto and "ainda não conferiu nenhum arquivo" in texto


@pytest.mark.parametrize("opcoes", [["--de", "24/12/2026"], ["--ate", "2026-12-24"], ["--de", "2026-12-24", "--ate", "2026-12-01"]])
def test_datas_que_nao_fazem_sentido(opcoes, monkeypatch, capsys):
    monkeypatch.setattr(R.subprocess, "run", lambda *a, **k: pytest.fail("não era para rodar"))
    assert R.main(opcoes) == 2 and capsys.readouterr().err


# ---------------------------------------------------------------- a página

def test_a_pagina_diz_a_situacao(tmp_path):
    saida = tmp_path / "netcdf_atto"
    dia = lambda n, mm=None, nc="x.nc": {"passos_com_dado": n, "passos": 1440, "netcdf": nc, "resumo": {} if mm is None else {"chuva_mm": mm}}
    gravar_json(saida / "estado.json", {
        "dias": {"rd80": {"2026-12-22": dia(1440, 3.44), "2026-12-23": dia(1380, 0.0, None)}, "parsivel2": {"2026-12-22": dia(0), "2026-12-23": dia(0)}},
        "ocorrencias": {"rd80|X": {"aparelho": "rd80", "codigo": "X", "desde": "2026-12-23", "mensagem": "reprovado no validador", "avisado_em": None}}})
    gravar_json(saida / "conferencia.json", {"achados": [{"aparelho": "parsivel2", "nivel": "espera", "dia": "2026-12-23"}]})
    gravar_json(saida / "validacao/auditoria.json", {"dias": {
        "rd80|2026-12-22": {"parecer": "confere"}, "rd80|2026-12-23": {"parecer": "sem NetCDF"}, "parsivel2|2026-12-22": {"parecer": "sem dado"}}})
    for f in ("figuras/dia_20261222.png", "relatorios/semana_2026-W51.pdf", "validacao/AUDITORIA.md"):
        (saida / f).parent.mkdir(parents=True, exist_ok=True)
        (saida / f).write_bytes(b"")
    t = R.pagina(saida, tmp_path / "dados_atto", tmp_path / "README.md", datetime(2026, 12, 24, 11, 9, tzinfo=timezone.utc))
    assert "**Quinta, 24/12/2026, 08:09 de Brasília.** 1 alerta aberto. Dos 2 arquivos, 1 conferem" in t
    assert "- **RD-80**, desde 23/12/2026: reprovado no validador" in t
    assert "| 23/12 | 96%, 0,0 mm (reprovado) | falta chegar | **RD-80: sem NetCDF** |\n| 22/12 | 100%, 3,4 mm | sem dado | confere |" in t
    assert "![Os aparelhos em 22/12/2026](netcdf_atto/figuras/dia_20261222.png)" in t and "[Semana 2026-W51](netcdf_atto/relatorios/semana_2026-W51.pdf)" in t
    # todo link da página leva a algo que existe, também quando ela não fica ao lado dos dados
    (tmp_path / "docs").mkdir()
    t = R.pagina(saida, tmp_path / "dados_atto", tmp_path / "docs/situacao.md")
    links = [x for x in re.findall(r"\]\(([^)]+)\)", t) if not x.startswith("http")]
    assert len(links) >= 3 and all((tmp_path / "docs" / x).exists() for x in links)


def test_a_linha_da_chuva_acumulada_para_no_dia_que_nao_chegou(tmp_path, monkeypatch):
    dias = ["2026-12-14", "2026-12-15", "2026-12-16"]
    tab = pd.DataFrame([{"dia": d, "aparelho": "rd80", "chuva_mm": 1.0} for d in dias] + [{"dia": d, "aparelho": "met_campina", "chuva_mm": 2.0} for d in dias[:2]])
    monkeypatch.setattr(F, "resumo_diario", lambda *a: tab)
    feitas = []
    monkeypatch.setattr(F.plt, "close", feitas.append)
    F.periodo(tmp_path, dias, ["rd80", "met_campina"])
    acumuladas = {x.get_label().split(" (")[0]: np.asarray(x.get_ydata(), dtype=float) for x in feitas[0].axes[1].lines}
    np.testing.assert_array_equal(acumuladas["RD-80"], [1, 2, 3])
    np.testing.assert_array_equal(acumuladas["pluviômetro da estação"], [2, 4, np.nan])


# ---------------------------------------------------------------- o arquivo que vai para o outro repositório

def test_o_arquivo_do_github_chama_a_rotina_do_jeito_certo(tmp_path, monkeypatch):
    texto = (RAIZ / "implantacao/github.yml").read_text(encoding="utf-8")
    y = yaml.safe_load(texto)
    assert y[True]["schedule"] == [{"cron": "7 11 * * *"}]                            # 11h UTC: depois que o servidor recebe o dado
    assert y["permissions"] == {"contents": "write", "issues": "write"}
    passos = {s.get("name"): s for s in y["jobs"]["rotina"]["steps"]}
    linha = passos["Rodar os dois agentes"]["run"].replace('${DE:+--de "$DE"}', "--de 2026-12-01").replace('${ATE:+--ate "$ATE"}', "--ate 2026-12-02")
    comando, *opcoes = shlex.split(linha)
    assert comando in (RAIZ / "pyproject.toml").read_text(encoding="utf-8") and "$" not in linha
    recebidas = []
    monkeypatch.setattr(R, "rodar", lambda passos: recebidas.extend(passos) or [])
    monkeypatch.setattr(R, "pagina", lambda *a, **k: "")
    monkeypatch.chdir(tmp_path)
    assert R.main(opcoes) == 0 and (tmp_path / "README.md").exists()
    assert recebidas[0].opcoes[:4] == ["--de", "2026-12-01", "--ate", "2026-12-02"]
    # o que vem de quem clica em Run workflow entra como variável, e nunca colado no comando
    assert "${{ inputs" not in linha and passos["Guardar"]["if"] == "always()"
