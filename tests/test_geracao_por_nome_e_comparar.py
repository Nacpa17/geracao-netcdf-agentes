"""Seleção de arquivos pela data no nome (-p) e tabela comparativa do benchmark."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from geracao_netcdf.comparar import carregar_resumos, markdown, nome_do_modelo, tabela
from geracao_netcdf.gerar import selecionar_por_nome

RAIZ = Path(__file__).resolve().parents[1]


def test_selecionar_por_nome_pega_o_dia_e_os_vizinhos():
    nomes = ["RD-241214-135300.txt", "RD-241215-135300.txt", "RD-241216-135300.txt",
             "RD-241217-135300.txt", "RD-241218-135300.txt", "dados_20241216.txt",
             "outro_20241219.txt", "sem_data.txt"]
    escolhidos = selecionar_por_nome([Path(n) for n in nomes], datetime(2024, 12, 16))
    assert [p.name for p in escolhidos] == [
        "RD-241215-135300.txt", "RD-241216-135300.txt", "RD-241217-135300.txt",
        "dados_20241216.txt"]


def test_selecionar_por_nome_vira_o_mes_e_o_ano():
    nomes = ["RD-241231-120000.txt", "RD-250101-120000.txt", "RD-250102-120000.txt"]
    escolhidos = selecionar_por_nome([Path(n) for n in nomes], datetime(2025, 1, 1))
    assert len(escolhidos) == 3


def _gerar(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "geracao_netcdf.gerar", *args],
                          cwd=RAIZ, capture_output=True, text=True, timeout=300, check=False)


def test_cli_por_nome_gera_so_o_dia_pedido(rd80_brutos, tmp_path):
    # os dois arquivos sintéticos começam em 15/12 e o segundo cruza a meia-noite
    pasta = rd80_brutos[0].parent
    r = _gerar("--aparelho", "rd80", "--entrada", str(pasta), "--saida", str(tmp_path),
               "-p", "16/12/2024")
    assert r.returncode == 0, r.stdout + r.stderr
    assert [p.name for p in tmp_path.glob("*.nc")] == ["attrd80CA.b1.20241216.000000.nc"]


def test_cli_por_nome_sem_arquivo(rd80_brutos, tmp_path):
    r = _gerar("--aparelho", "rd80", "--entrada", str(rd80_brutos[0].parent),
               "--saida", str(tmp_path), "-p", "01/01/2030")
    assert r.returncode == 2 and "Nenhum arquivo" in r.stdout


def test_cli_dia_e_por_nome_sao_exclusivos(tmp_path):
    r = _gerar("--aparelho", "rd80", "--entrada", str(tmp_path), "--saida", str(tmp_path),
               "--dia", "16/12/2024", "-p", "16/12/2024")
    assert r.returncode == 2 and "not allowed" in r.stderr


def _resumo(pasta: Path, llm: str, modo: str, resultados: dict[str, tuple[bool, int]],
            anti_repeticao: bool = True) -> Path:
    linhas = [{"variante": v, "correto": ok, "iteracoes": it, "tempo_modelo_s": 30.0}
              for v, (ok, it) in resultados.items()]
    n_ok = sum(ok for ok, _ in resultados.values())
    resumo = {"llm": llm, "modo": modo, "anti_repeticao": anti_repeticao,
              "variantes": len(linhas), "corretas": n_ok,
              "acerto_na_1a": sum(ok and it == 1 for ok, it in resultados.values()),
              "media_iteracoes": round(sum(it for _, it in resultados.values()) / len(linhas), 2),
              "linhas": linhas}
    pasta.mkdir(parents=True)
    (pasta / "resumo.json").write_text(json.dumps(resumo), encoding="utf-8")
    return pasta


def test_tabela_comparativa(tmp_path):
    a = _resumo(tmp_path / "a", "hf:Qwen/Qwen2.5-Coder-7B-Instruct", "do_zero",
                {"original": (True, 2), "iso_utc": (False, 5)})
    b = _resumo(tmp_path / "b", "hf:Qwen/Qwen2.5-Coder-7B-Instruct", "com_exemplo",
                {"original": (True, 1), "iso_utc": (True, 1)})
    (tmp_path / "vazia").mkdir()
    resumos = carregar_resumos([a, b, tmp_path / "vazia"])
    cab, linhas = tabela(resumos)
    assert cab[:3] == ["modelo", "modo", "corretas"] and cab[-2:] == ["original", "iso_utc"]
    assert [l[1] for l in linhas] == ["com_exemplo", "do_zero"]          # ordenado por modo
    assert linhas[0][2] == "2/2" and linhas[1][2] == "1/2"
    assert linhas[1][-1] == "não (5)" and linhas[0][6] == 1.0           # 2 × 30 s = 1 min
    assert linhas[0][5] == "—"                       # resumo antigo, sem repetições
    md = markdown(cab, linhas)
    assert md.count("\n|") == 3 and "Qwen2.5-Coder-7B-Instruct" in md
    c = _resumo(tmp_path / "c", "hf:Qwen/Qwen2.5-Coder-7B-Instruct", "do_zero",
                {"original": (False, 5)}, anti_repeticao=False)
    _, linhas = tabela(carregar_resumos([a, b, c]))
    assert [l[1] for l in linhas] == ["com_exemplo", "do_zero", "do_zero (sem anti-repetição)"]


def test_nome_do_modelo():
    assert nome_do_modelo("hf:Qwen/Qwen2.5-Coder-14B-Instruct") == "Qwen2.5-Coder-14B-Instruct"
    assert nome_do_modelo("openai:gpt-x@http://localhost:8000/v1") == "gpt-x"
    assert nome_do_modelo("roteiro:benchmarks/geracao/solucoes") == "respostas gravadas"
    assert nome_do_modelo("hf:modelos/ficha-7b-r2/fundido") == "ficha-7b-r2"
    assert nome_do_modelo("hf:modelos/ficha-7b/fundido/") == "ficha-7b"


class _TorchFalso:
    """Imita o pedaço do torch que tipo_de_ponto_flutuante consulta."""
    bfloat16, float16 = "bf16", "fp16"

    def __init__(self, capacidade):
        cap = capacidade
        self.cuda = type("cuda", (), {"is_available": staticmethod(lambda: cap is not None),
                                      "get_device_capability": staticmethod(lambda i=0: cap)})


def test_tipo_de_ponto_flutuante_por_gpu():
    from geracao_netcdf.llm import tipo_de_ponto_flutuante
    assert tipo_de_ponto_flutuante(_TorchFalso((8, 0))) == "bf16"     # A100
    assert tipo_de_ponto_flutuante(_TorchFalso((8, 9))) == "bf16"     # L4
    assert tipo_de_ponto_flutuante(_TorchFalso((7, 5))) == "fp16"     # T4
    assert tipo_de_ponto_flutuante(_TorchFalso(None)) == "auto"       # sem GPU


def test_resumos_recuperados_da_saida_do_notebook(tmp_path):
    pasta = RAIZ / "benchmarks/results/2026-11-28_colab_t4"
    subprocess.run([sys.executable, "-I", str(RAIZ / "scripts/resumos_da_saida_do_notebook.py"),
                    str(pasta / "saida_celula3.txt"), str(tmp_path),
                    str(pasta / "plugins_md5.txt")], check=True, capture_output=True)
    r = {p.parent.name.split("Coder-")[1]: json.loads(p.read_text(encoding="utf-8"))
         for p in tmp_path.glob("*/resumo.json")}
    assert (r["7B-Instruct_com_exemplo"]["corretas"], r["7B-Instruct_do_zero"]["corretas"]) == (1, 0)
    assert r["7B-Instruct_do_zero"]["completa"] and not r["14B-Instruct_com_exemplo"]["completa"]
    assert sum(x["repeticoes"] for x in r["7B-Instruct_do_zero"]["linhas"]) == 21
    assert {x["variante"]: x["etapa_final"] for x in r["7B-Instruct_com_exemplo"]["linhas"]}[
        "hora_local"] == "controle"
    # o que está no repositório é o que o script gera
    for p in tmp_path.glob("*/resumo.json"):
        assert json.loads(p.read_text(encoding="utf-8")) == json.loads(
            (pasta / p.parent.name / "resumo.json").read_text(encoding="utf-8"))
