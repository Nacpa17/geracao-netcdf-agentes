"""Os 13 formatos no PC, com o 7B treinado no Ollama (usado pelo 10-testar-no-pc.cmd).

Roda os 6 formatos novos e os 7 do benchmark com os pontos de controle e até 3 tentativas,
como no SDumont2nd, e compara formato a formato com o resultado de lá (09/12/2026): acerto,
tentativas, tempo do modelo e se a resposta saiu idêntica. Tudo fica em
resultados\\pc\\<data>_<modelo>\\: as duas rodadas (resumo.md, resumo.json e, em agente\\,
o pedido e as respostas de cada tentativa), comparacao.md/.csv e o teste.log, com o que
aparece na janela.

    python testar_no_pc.py [--modelo ficha-7b-cpu] [--url http://localhost:11434/v1]

Precisa do pacote geracao-netcdf (o atalho o instala em pc\\.venv) e do Ollama aberto, com o
modelo criado pelo 9-modelo-no-ollama.cmd.
"""
from __future__ import annotations

import argparse
import csv
import ctypes
import hashlib
import os
import platform
import subprocess
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

import requests

AQUI = Path(__file__).resolve().parent
CONJUNTOS = ("novos", "benchmark")

# Rodadas do SDumont2nd de 09/12/2026 (benchmarks/results/sdumont_cpu_2026-12-09 e
# sdumont_treino_2026-12-09), com controle e até 3 tentativas:
# formato -> (correto, tentativas, segundos de modelo só na CPU, segundos de modelo na H100)
SDUMONT = {
    "novos": {
        "toa5_campbell": (False, 3, 496.8, 27.4),
        "espacos_sem_cabecalho": (False, 3, 264.7, 15.1),
        "epoca_unix": (True, 1, 55.2, 3.2),
        "latin1_acentos": (True, 1, 66.6, 3.9),
        "fim_hora_local": (True, 1, 55.5, 3.2),
        "brasilia_ingles": (True, 1, 58.1, 3.3),
    },
    "benchmark": {
        "original": (True, 1, 73.7, 20.9),
        "ponto_e_virgula": (True, 1, 56.4, 3.3),
        "iso_utc": (True, 1, 57.0, 3.4),
        "hora_local": (True, 1, 59.5, 3.5),
        "fim_do_intervalo": (True, 1, 55.7, 3.3),
        "colunas_trocadas": (True, 1, 59.3, 3.5),
        "cabecalho_longo": (True, 1, 54.7, 3.3),
    },
}
# As respostas de lá (iguais na CPU e na H100), uma por tentativa: os 16 primeiros dígitos do
# sha256 do texto sem espaços nas pontas (benchmarks/geracao/respostas_ficha-7b no repositório)
RESPOSTAS_SDUMONT = {
    "brasilia_ingles": ["4df64fc63e2140e8"],
    "epoca_unix": ["9977c01f654e894e"],
    "espacos_sem_cabecalho": ["ef990bdd83c46ab8", "7e3218b8f5b247f6", "7e3218b8f5b247f6"],
    "fim_hora_local": ["8b3618844d976445"],
    "latin1_acentos": ["8526d79aa12e635d"],
    "toa5_campbell": ["e2ef08e344f5d675", "e2ef08e344f5d675", "e2ef08e344f5d675"],
    "cabecalho_longo": ["9adf9b4b0282e1cb"],
    "colunas_trocadas": ["2adcdb3f5b88d196"],
    "fim_do_intervalo": ["582a17cfa55080ec"],
    "hora_local": ["1d4d725f1607ce7f"],
    "iso_utc": ["49adce5644980299"],
    "original": ["2adcdb3f5b88d196"],
    "ponto_e_virgula": ["876e1ba3e7fba31f"],
}


class Registro:
    """Escreve na janela e no teste.log ao mesmo tempo."""

    def __init__(self, arquivo: Path):
        self.arquivo = open(arquivo, "a", encoding="utf-8")

    def __call__(self, *partes) -> None:
        texto = " ".join(str(p) for p in partes)
        try:
            print(texto, flush=True)
        except UnicodeEncodeError:
            print(texto.encode("ascii", "replace").decode(), flush=True)
        self.arquivo.write(texto + "\n")
        self.arquivo.flush()


def _cliente_com_relogio(cliente, log):
    """Mostra quando o modelo começa e quanto levou: na CPU são alguns minutos por vez."""
    from geracao_netcdf.llm import ClienteLLM

    class ComRelogio(ClienteLLM):
        def __init__(self):
            self.nome, self.chamadas = cliente.nome, 0

        def conversar(self, mensagens):
            self.chamadas += 1
            t0 = time.time()
            log(f"   modelo pensando (pedido {self.chamadas}, {datetime.now():%H:%M})...")
            resposta = cliente.conversar(mensagens)
            log(f"   resposta em {time.time() - t0:.0f} s")
            return resposta

    return ComRelogio()


def manter_acordado() -> None:
    """Impede a suspensão do Windows enquanto este programa roda (a tela ainda pode apagar)."""
    try:
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)
    except Exception:
        pass


def descrever_pc() -> str:
    cpu = platform.processor() or platform.machine()
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            cpu = winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
    except Exception:
        pass
    partes = [platform.platform(), cpu, f"{os.cpu_count()} threads"]
    try:
        class Memoria(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        m = Memoria()
        m.dwLength = ctypes.sizeof(Memoria)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            partes.append(f"{m.ullTotalPhys / 2**30:.0f} GB de RAM")
    except Exception:
        pass
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total",
                            "--format=csv,noheader"], capture_output=True, text=True, timeout=20)
        if r.returncode == 0 and r.stdout.strip():
            partes.append("placa: " + r.stdout.strip().replace("\n", "; "))
    except Exception:
        pass
    return " | ".join(partes)


def conferir_ollama(url: str, modelo: str, log) -> bool:
    raiz = url.rstrip("/").removesuffix("/v1")
    try:
        r = requests.get(f"{raiz}/api/tags", timeout=10)
        r.raise_for_status()
    except requests.RequestException:
        log(f"O Ollama não respondeu em {raiz}. Abra o Ollama e rode o atalho de novo.")
        return False
    nomes = {m.get("name", "") for m in r.json().get("models", [])}
    if not {modelo, f"{modelo}:latest"} & nomes:
        log(f"O modelo {modelo} não está no Ollama (tem: {', '.join(sorted(nomes)) or 'nenhum'}).")
        log("Rode antes o 9-modelo-no-ollama.cmd.")
        return False
    try:
        versao = requests.get(f"{raiz}/api/version", timeout=10).json().get("version", "?")
        info = requests.post(f"{raiz}/api/show", json={"model": modelo, "name": modelo},
                             timeout=60).json()
        params = " | ".join(" ".join(l.split()) for l in info.get("parameters", "").splitlines()
                            if l.strip())
        log(f"Ollama {versao}; {modelo}: {params}")
    except (requests.RequestException, ValueError):
        pass
    return True


def _resposta_igual(pasta_agente: Path, variante: str) -> tuple[int, int]:
    """(respostas idênticas às do SDumont, respostas comparadas) neste formato."""
    ref = RESPOSTAS_SDUMONT.get(variante, [])
    iguais = comparadas = 0
    for n, h in enumerate(ref, start=1):
        arq = pasta_agente / variante / f"resposta_{n}.md"
        if not arq.exists():
            break
        texto = arq.read_text(encoding="utf-8").strip()
        comparadas += 1
        iguais += hashlib.sha256(texto.encode()).hexdigest()[:16] == h
    return iguais, comparadas


def comparar_com_o_sdumont(resumos: dict, pastas: dict, gpu: bool, log) -> list[list]:
    lado = "H100" if gpu else "CPU"
    linhas = [["conjunto", "formato", "PC: certo", "PC: tentativas", "PC: s de modelo",
               "SDumont: certo", "SDumont: tentativas", f"SDumont {lado}: s de modelo",
               "respostas idênticas"]]
    log("")
    log(f"{'formato':<24}{'PC':<30}{'SDumont (' + lado + ')':<30}respostas iguais")
    for conjunto, r in resumos.items():
        for x in r["linhas"]:
            v = x["variante"]
            ok, it, s_cpu, s_gpu = SDUMONT[conjunto][v]
            s_ref = s_gpu if gpu else s_cpu
            iguais, comp = _resposta_igual(pastas[conjunto] / "agente", v)
            pc = f"{'certo' if x['correto'] else 'ERRADO'}, {x['iteracoes']}x, {x['tempo_modelo_s']:.0f} s"
            sd = f"{'certo' if ok else 'ERRADO'}, {it}x, {s_ref:.0f} s"
            marca = "" if (x["correto"], x["iteracoes"]) == (ok, it) else "   <-- diferente"
            log(f"{v:<24}{pc:<30}{sd:<30}{iguais}/{comp}{marca}")
            linhas.append([conjunto, v, x["correto"], x["iteracoes"], x["tempo_modelo_s"],
                           ok, it, s_ref, f"{iguais}/{comp}"])
    return linhas


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--modelo", default="ficha-7b-cpu",
                    help="ficha-7b-cpu (só o processador) ou ficha-7b (placa de vídeo)")
    ap.add_argument("--url", default="http://localhost:11434/v1")
    ap.add_argument("--conjuntos", nargs="+", choices=CONJUNTOS, default=list(CONJUNTOS))
    ap.add_argument("--saida", default=str(AQUI / "resultados" / "pc"))
    a = ap.parse_args()

    saida = Path(a.saida) / f"{datetime.now():%Y-%m-%d_%Hh%M}_{a.modelo}"
    saida.mkdir(parents=True, exist_ok=True)
    log = Registro(saida / "teste.log")
    manter_acordado()
    try:
        import netCDF4
        import numpy
        import pandas

        from importlib.metadata import version as versao

        from geracao_netcdf import bench, comparar
        from geracao_netcdf.llm import criar_cliente

        log(f"Teste no PC, {datetime.now():%d/%m/%Y %H:%M}: {a.modelo} no Ollama, resultados em {saida}")
        log(f"PC: {descrever_pc()}")
        log(f"Python {sys.version.split()[0]} | geracao-netcdf {versao('geracao-netcdf')}"
            f" | numpy {numpy.__version__} | pandas {pandas.__version__} | netCDF4 {netCDF4.__version__}")
        if not conferir_ollama(a.url, a.modelo, log):
            return 2

        # temperatura 0 no pedido: sem sorteio, como no SDumont (a API compatível com a da
        # OpenAI pode usar outra temperatura quando o pedido não diz)
        llm = f"openai:{a.modelo}@{a.url}"
        base = criar_cliente(llm, temperatura=0.0)
        log("Carregando o modelo (a primeira resposta demora mais)...")
        t0 = time.time()
        base.conversar([{"role": "user", "content": "Responda apenas: ok"}])
        log(f"Modelo pronto em {time.time() - t0:.0f} s.")
        cliente = _cliente_com_relogio(base, log)

        resumos, pastas, inicio = {}, {}, time.time()
        for conjunto in a.conjuntos:
            pastas[conjunto] = saida / f"{a.modelo}-pc_{conjunto}_com_controle"
            qual = "que os detectores não viram" if conjunto == "novos" else "do benchmark"
            log("")
            log(f"=== {len(SDUMONT[conjunto])} formatos {qual} ({conjunto}) ===")
            t0 = time.time()
            resumos[conjunto] = bench.rodar(llm, "ficha", pasta=pastas[conjunto],
                                            max_iteracoes=3, controle=True, conjunto=conjunto,
                                            cliente=cliente, log=log)
            r = resumos[conjunto]
            log(f"=== {conjunto}: {r['corretas']}/{r['variantes']} certos, "
                f"{(time.time() - t0) / 60:.0f} min ===")

        # a mesma comparação das outras rodadas (comparacao.md e .csv)
        cab, linhas = comparar.tabela(list(resumos.values()))
        (saida / "comparacao.md").write_text(comparar.markdown(cab, linhas), encoding="utf-8")
        with (saida / "comparacao.csv").open("w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows([cab, *linhas])

        tabela = comparar_com_o_sdumont(resumos, pastas, a.modelo == "ficha-7b", log)
        with (saida / "pc_e_sdumont.csv").open("w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows(tabela)
        log("")
        for conjunto, r in resumos.items():
            esperado = sum(x[0] for x in SDUMONT[conjunto].values())
            log(f"{conjunto}: PC {r['corretas']}/{r['variantes']}, "
                f"SDumont {esperado}/{len(SDUMONT[conjunto])}")
        primeiras = [x["tempo_modelo_s"] for r in resumos.values() for x in r["linhas"]
                     if x["correto"] and x["iteracoes"] == 1]
        if primeiras:
            log(f"Tempo do modelo por arquivo certo na 1a tentativa: {sum(primeiras) / len(primeiras):.0f} s"
                " no PC (SDumont: uns 58 s só na CPU, 3 a 4 s na H100).")
        log(f"Total: {(time.time() - inicio) / 60:.0f} min. Resultados em {saida}")
        return 0
    except Exception:
        log("")
        log("ERRO:")
        log(traceback.format_exc())
        return 1


if __name__ == "__main__":
    sys.exit(main())
