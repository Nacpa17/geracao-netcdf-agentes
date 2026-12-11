"""Leitor de estado do painel do SDumont2nd (sdumont/windows/status_sdumont.py).

Roda sem Slurm: as saídas do sacct e do squeue são simuladas.
"""
import importlib.util
import json
import shutil
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


def carregar():
    spec = importlib.util.spec_from_file_location("status_sdumont", RAIZ / "sdumont/windows/status_sdumont.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_rodadas_batem_com_o_array_do_slurm():
    mod = carregar()
    mod.REPO = str(RAIZ)
    rods = mod.rodadas()
    assert [r["indice"] for r in rods] == list(range(10))
    assert [r["modelo"].split("-")[-2] for r in rods[:6]] == ["7B", "7B", "14B", "14B", "32B", "32B"]
    assert [r["modo"] for r in rods[:2]] == ["com_exemplo", "do_zero"]
    assert [r["anti_repeticao"] for r in rods] == [True] * 6 + [False] * 4


def test_expandir_intervalos_do_array():
    mod = carregar()
    assert mod.expandir("841926_[0-3,6]") == [0, 1, 2, 3, 6]
    assert mod.expandir("841927_[4-5%2]") == [4, 5]
    assert mod.expandir("841925") == []


def test_estado_completo(tmp_path, monkeypatch, capsys):
    mod = carregar()
    repo = tmp_path / "repo"
    (repo / "sdumont").mkdir(parents=True)
    shutil.copy(RAIZ / "sdumont/comparacao.srm", repo / "sdumont/comparacao.srm")
    pasta = repo / "benchmarks/results/sdumont_2026-12-02"
    (pasta / "logs").mkdir(parents=True)
    (pasta / "logs/geracao-netcdf_841926_1.out").write_text(
        "Rodada Qwen2.5-Coder-7B-Instruct do_zero\n== rd80_original: CORRETO em 1 tentativa\n"
        "== rd80_ponto_virgula: ERRADO em 5 tentativas\n[rd80_tab] tentativa 2\n", encoding="utf-8")
    (pasta / "Qwen2.5-Coder-7B-Instruct_com_exemplo").mkdir()
    (pasta / "Qwen2.5-Coder-7B-Instruct_com_exemplo/resumo.json").write_text(json.dumps({
        "corretas": 6, "variantes": 7, "acerto_na_1a": 5, "media_iteracoes": 1.4,
        "linhas": [{"variante": "original", "correto": True, "iteracoes": 1, "repeticoes": 0},
                   {"variante": "tab", "correto": False, "iteracoes": 5, "repeticoes": 2}]}), encoding="utf-8")
    (repo / "geracao-netcdf-teste-841925.out").write_text("pytest ok\nTESTE OK\n", encoding="utf-8")
    home = tmp_path / "home"
    home.mkdir()
    (home / "preparar_tudo.log").write_text("...\nNo fim: bash sdumont/preparar.sh resultados\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))   # o ~ do Python no Windows (o script roda no SDumont)
    mod.REPO = str(repo)

    sacct = "\n".join([
        "841925|geracao-netcdf-teste|COMPLETED|00:12:01|gpu01|ini|fim|0:0",
        "841926_0|geracao-netcdf|COMPLETED|01:10:00|gpu02|ini|fim|0:0",
        "841926_1|geracao-netcdf|RUNNING|00:30:00|gpu02|ini|Unknown|0:0",
        "841926_[2-3]|geracao-netcdf|PENDING|00:00:00|None assigned|Unknown|Unknown|0:0",
        "841927_[4-5]|geracao-netcdf|PENDING|00:00:00|None assigned|Unknown|Unknown|0:0",
        "841928_6|geracao-netcdf|FAILED|00:01:00|gpu03|ini|fim|1:0",
    ])
    squeue = ("841926_[2-3]|PENDING|(QOSMaxGRESPerUser)|geracao-netcdf\n"
              "841927_[4-5]|PENDING|(Priority)|geracao-netcdf\n"
              "841930_[7-8]|PENDING|(Dependency)|geracao-netcdf\n")   # só no squeue
    chamados = []

    def falso(cmd):
        chamados.append(cmd)
        if cmd.startswith("sacct "):
            return sacct
        if cmd.startswith("squeue"):
            return squeue
        return "saída de " + cmd.split()[0]

    monkeypatch.setattr(mod, "sh", falso)
    mod.main()
    d = json.loads(capsys.readouterr().out)

    assert d["pasta"] == "benchmarks/results/sdumont_2026-12-02"
    assert d["preparacao"]["terminou"] is True
    assert d["teste"]["job"] == "841925" and d["teste"]["ok"] is True
    est = {r["indice"]: r for r in d["rodadas"]}
    assert est[0]["estado"] == "COMPLETED" and est[0]["resumo"]["corretas"] == 6
    assert est[0]["resumo"]["repeticoes"] == 2
    assert est[0]["resumo"]["formatos"] == {"original": [True, 1], "tab": [False, 5]}
    assert est[1]["estado"] == "RUNNING" and (est[1]["feitos"], est[1]["corretos"]) == (2, 1)
    assert est[1]["ultima"] == "[rd80_tab] tentativa 2"
    assert est[2]["motivo"] == "(QOSMaxGRESPerUser)" and est[5]["motivo"] == "(Priority)"
    assert est[6]["estado"] == "FAILED"
    assert (est[7]["estado"], est[7]["motivo"], est[7]["job"]) == ("PENDING", "(Dependency)", "841930")
    assert est[9]["estado"] == "NÃO SUBMETIDA"
    # diagnóstico da fila: o primeiro pendente é a tarefa 2 do 841926
    assert "scontrol show job 841926_2" in chamados
    assert d["diagnostico"]["job"] == "saída de scontrol" and d["diagnostico"]["qos"] == "saída de sacctmgr"


def test_grade_da_ficha(tmp_path, monkeypatch, capsys):
    # a pasta da ficha é a mais recente: o painel passa a mostrar as 12 rodadas da ficha
    mod = carregar()
    repo = tmp_path / "repo"
    (repo / "sdumont").mkdir(parents=True)
    for srm in ("comparacao.srm", "ficha.srm"):
        shutil.copy(RAIZ / "sdumont" / srm, repo / "sdumont" / srm)
    antiga = repo / "benchmarks/results/sdumont_2026-12-02"
    antiga.mkdir(parents=True)
    pasta = repo / "benchmarks/results/sdumont_ficha_2026-12-03"
    (pasta / "logs").mkdir(parents=True)
    (pasta / "logs/geracao-ficha_900001_3.out").write_text(
        "Rodada 3\n== toa5_campbell: CORRETO (78/78 variáveis, 2 tentativa(s))\n", encoding="utf-8")
    (pasta / "Qwen2.5-Coder-7B-Instruct_ficha_benchmark_com_controle").mkdir()
    (pasta / "Qwen2.5-Coder-7B-Instruct_ficha_benchmark_com_controle/resumo.json").write_text(json.dumps({
        "corretas": 7, "variantes": 7, "acerto_na_1a": 6, "media_iteracoes": 1.1,
        "linhas": [{"variante": "original", "correto": True, "iteracoes": 1}]}), encoding="utf-8")
    import os
    os.utime(antiga, (1, 1))                     # a da ficha é a mexida por último
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))   # o ~ do Python no Windows (o script roda no SDumont)
    mod.REPO = str(repo)
    sacct = "\n".join(["900001_0|geracao-ficha|COMPLETED|00:05:00|gpu01|ini|fim|0:0",
                       "900001_3|geracao-ficha|RUNNING|00:01:00|gpu02|ini|Unknown|0:0",
                       "841926_0|geracao-netcdf|COMPLETED|01:00:00|gpu03|ini|fim|0:0"])
    monkeypatch.setattr(mod, "sh", lambda cmd: sacct if cmd.startswith("sacct ") else "")
    mod.main()
    d = json.loads(capsys.readouterr().out)
    assert d["pasta"].endswith("sdumont_ficha_2026-12-03") and len(d["rodadas"]) == 12
    assert d["grade"] == "ficha"
    est = {r["indice"]: r for r in d["rodadas"]}
    assert est[0]["modo"] == "ficha benchmark com controle" and est[0]["resumo"]["corretas"] == 7
    assert est[3]["estado"] == "RUNNING" and (est[3]["feitos"], est[3]["corretos"]) == (1, 1)
    assert (est[0]["total"], est[3]["total"]) == (7, 6)          # benchmark: 7 formatos; novos: 6
    assert est[1]["estado"] == "NÃO SUBMETIDA"
