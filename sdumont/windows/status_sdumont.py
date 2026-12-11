#!/usr/bin/env python3
"""Estado da comparação de modelos no SDumont2nd, em JSON (só leitura).

O painel local (painel_sdumont.py) copia este arquivo para o SDumont e o roda pelo SSH a
cada atualização. Usa só a biblioteca padrão do Python 3 do sistema (não precisa do conda).
"""
import glob
import json
import os
import re
import subprocess
import time

REPO = os.path.expanduser("~/geracao-netcdf-agentes")
USUARIO = os.environ.get("USER", "")


def sh(cmd):
    try:
        return subprocess.run(cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              universal_newlines=True, timeout=60).stdout
    except Exception:
        return ""


def cauda(caminho, n=15):
    try:
        with open(caminho, encoding="utf-8", errors="replace") as f:
            return [l.rstrip("\n") for l in f.readlines()[-n:]]
    except OSError:
        return []


def rodadas(srm="comparacao.srm"):
    """Linhas do array RODADAS do script da grade: índice -> modelo, modo e o nome da pasta
    de resultados. Entende a grade da comparação (sdumont/comparacao.srm) e a da ficha
    (sdumont/ficha.srm)."""
    lista = []
    try:
        texto = open(os.path.join(REPO, "sdumont", srm), encoding="utf-8").read()
    except OSError:
        return lista
    bloco = texto.split("RODADAS=(", 1)[-1].split("\n)", 1)[0]
    if srm == "ficha.srm":
        for m in re.finditer(r'"(\S+) (benchmark|novos) (com_controle|sem_controle)"', bloco):
            modelo = m.group(1).split("/")[-1]
            lista.append({"indice": len(lista), "modelo": modelo,
                          "modo": "ficha %s %s" % (m.group(2), m.group(3).replace("_", " ")),
                          "anti_repeticao": True,
                          "nome": "%s_ficha_%s_%s" % (modelo, m.group(2), m.group(3))})
        return lista
    for m in re.finditer(r'"(\S+) (\w+)( --sem-anti-repeticao)?"', bloco):
        modelo = m.group(1).split("/")[-1]
        lista.append({"indice": len(lista), "modelo": modelo, "modo": m.group(2),
                      "anti_repeticao": not m.group(3),
                      "nome": "%s_%s%s" % (modelo, m.group(2), "" if not m.group(3) else "_sem_anti")})
    return lista


def expandir(ids):
    """'841926_[0-3,6]' -> [0, 1, 2, 3, 6]"""
    m = re.search(r"\[([^\]]+)\]", ids)
    if not m:
        return []
    saida = []
    for parte in m.group(1).split("%")[0].split(","):
        if "-" in parte:
            a, b = parte.split("-")
            saida += list(range(int(a), int(b) + 1))
        elif parte.isdigit():
            saida.append(int(parte))
    return saida


def jobs():
    """Estado de cada job e tarefa (sacct) e o motivo de espera dos pendentes (squeue)."""
    estado = {}
    saida = sh("sacct -u %s -S now-4days -X -P -n --format=JobID,JobName%%40,State,Elapsed,"
               "NodeList,Start,End,ExitCode" % USUARIO)
    for linha in saida.splitlines():
        c = linha.split("|")
        if len(c) < 8:
            continue
        jid, nome, st, tempo, no, ini, fim, cod = c[:8]
        base, _, tarefa = jid.partition("_")
        info = {"job": base, "nome": nome, "estado": st.split()[0], "tempo": tempo, "no": no,
                "inicio": ini, "fim": fim, "codigo": cod}
        if tarefa.startswith("["):
            for t in expandir(jid):
                estado[(base, t)] = dict(info, tarefa=t)
        elif tarefa.isdigit():
            estado[(base, int(tarefa))] = dict(info, tarefa=int(tarefa))
        else:
            estado[(base, None)] = dict(info, tarefa=None)
    # o squeue também traz os jobs que esperam outro (Dependency): o sacct só lista um job
    # depois que ele pode começar
    for linha in sh("squeue -u %s -h -o '%%i|%%T|%%R|%%j'" % USUARIO).splitlines():
        c = linha.split("|")
        if len(c) < 4:
            continue
        base, _, tarefa = c[0].partition("_")
        alvos = expandir(c[0]) if tarefa.startswith("[") else [int(tarefa) if tarefa.isdigit() else None]
        for t in alvos:
            info = estado.setdefault((base, t), {"job": base, "nome": c[3], "tempo": "", "no": "",
                                                 "inicio": "", "fim": "", "codigo": "", "tarefa": t})
            info["motivo"] = c[2]
            info["estado"] = c[1]
    return estado


def progresso(log):
    """Formatos concluídos, acertos e a última linha útil do log de uma rodada."""
    feitos = corretos = 0
    ultima = ""
    for l in cauda(log, 400):
        if l.startswith("== "):
            feitos += 1
            corretos += "CORRETO" in l
            ultima = l
        elif l.startswith("[rd80_") or l.startswith("Rodada ") or "Error" in l or "Traceback" in l:
            ultima = l
    return feitos, corretos, ultima


def diagnostico(rods):
    """Por que as rodadas esperam na fila: o que o job pede (memória, GPUs), a memória dos nós
    e os limites da partição e das QOS. Só leitura; só roda quando há rodada esperando."""
    pendentes = ["%s_%d" % (r["job"], r["indice"]) for r in rods if r.get("estado") == "PENDING" and r.get("job")]
    if not pendentes:
        return {}
    return {
        "job": sh("scontrol show job %s" % pendentes[0])[:3000],
        "nos": sh("sinfo -p lncc-h100_shared,lncc-h100_dev -N -h -o '%N|%P|%m|%e|%G|%T'")[:4000],
        "particao": sh("scontrol show partition lncc-h100_shared")[:2000],
        "qos": sh("sacctmgr -n -P show qos format=name,maxtrespernode,maxtres,maxtrespu,grptres,maxwall")[:3000],
    }


def treino(est):
    """O treino do modelo da ficha (sdumont/treino.srm): o job, o log, a perda e a avaliação."""
    pastas = [p for p in glob.glob(os.path.join(REPO, "benchmarks/results/sdumont_treino_*")) if os.path.isdir(p)]
    prep = cauda(os.path.expanduser("~/treino_preparar.log"), 8)
    if not pastas and not prep:
        return None
    pasta = max(pastas, key=os.path.getmtime) if pastas else None
    js = sorted((j for j in est.values() if j["nome"] == "geracao-treino"), key=lambda j: int(j["job"]))
    j = js[-1] if js else None
    log = os.path.join(pasta, "logs", "geracao-treino_%s.out" % j["job"]) if j and pasta else ""
    perdas = glob.glob(os.path.join(REPO, "modelos", "*", "treino.log"))
    avaliacao = []
    for r in sorted(glob.glob(os.path.join(pasta, "*", "resumo.json"))) if pasta else []:
        try:
            d = json.load(open(r, encoding="utf-8"))
        except (OSError, ValueError):
            continue
        avaliacao.append({"rodada": os.path.basename(os.path.dirname(r)),
                          "corretas": d.get("corretas"), "variantes": d.get("variantes")})
    return {
        "pasta": os.path.relpath(pasta, REPO).replace(os.sep, "/") if pasta else None,
        "job": j["job"] if j else None, "estado": j["estado"] if j else "NÃO SUBMETIDO",
        "tempo": j["tempo"] if j else "", "no": j["no"] if j else "",
        "motivo": j.get("motivo", "") if j else "", "codigo": j["codigo"] if j else "",
        "preparacao": prep, "log": cauda(log, 25) if log else [],
        "perda": cauda(max(perdas, key=os.path.getmtime), 6) if perdas else [],
        "avaliacao": avaliacao,
    }


def main():
    # a grade mais recente (a pasta mexida por último): da comparação ou da ficha
    pastas = [p for p in glob.glob(os.path.join(REPO, "benchmarks/results/sdumont_20*"))
              + glob.glob(os.path.join(REPO, "benchmarks/results/sdumont_ficha_*")) if os.path.isdir(p)]
    pasta = max(pastas, key=os.path.getmtime) if pastas else None
    e_ficha = bool(pasta) and os.path.basename(pasta).startswith("sdumont_ficha_")
    nome_job = "geracao-ficha" if e_ficha else "geracao-netcdf"
    est = jobs()
    grade = [j for j in est.values() if j["nome"] == nome_job]
    testes = sorted((j for j in est.values() if j["nome"] == "geracao-netcdf-teste"), key=lambda j: j["job"])
    teste = testes[-1] if testes else None
    log_teste = os.path.join(REPO, "geracao-netcdf-teste-%s.out" % teste["job"]) if teste else ""
    linhas_teste = cauda(log_teste, 30)

    rods = rodadas("ficha.srm" if e_ficha else "comparacao.srm")
    for r in rods:
        cand = [j for j in grade if j["tarefa"] == r["indice"]]
        j = sorted(cand, key=lambda x: x["job"])[-1] if cand else None
        r.update({"job": j["job"] if j else None, "estado": j["estado"] if j else "NÃO SUBMETIDA",
                  "tempo": j["tempo"] if j else "", "no": j["no"] if j else "",
                  "motivo": j.get("motivo", "") if j else "", "codigo": j["codigo"] if j else ""})
        nome = r.pop("nome")
        r["total"] = 6 if "novos" in r["modo"] else 7      # formatos da rodada
        r["log"] = []
        if j and pasta:
            log = os.path.join(pasta, "logs", "%s_%s_%d.out" % (nome_job, j["job"], r["indice"]))
            r["feitos"], r["corretos"], r["ultima"] = progresso(log)
            r["log"] = cauda(log, 25)
        resumo = os.path.join(pasta, nome, "resumo.json") if pasta else ""
        if resumo and os.path.exists(resumo):
            d = json.load(open(resumo, encoding="utf-8"))
            r["resumo"] = {k: d.get(k) for k in ("corretas", "variantes", "acerto_na_1a", "media_iteracoes")}
            r["resumo"]["repeticoes"] = sum(x.get("repeticoes", 0) for x in d.get("linhas", []))
            r["resumo"]["formatos"] = {x["variante"]: [x["correto"], x["iteracoes"]] for x in d.get("linhas", [])}

    comparacao = ""
    if pasta and os.path.exists(os.path.join(pasta, "comparacao.md")):
        comparacao = open(os.path.join(pasta, "comparacao.md"), encoding="utf-8").read()
    prep = cauda(os.path.expanduser("~/preparar_tudo.log"), 10)
    print(json.dumps({
        "agora": time.strftime("%Y-%m-%d %H:%M:%S"),
        "grade": "ficha" if e_ficha else "comparacao",
        "pasta": os.path.relpath(pasta, REPO).replace(os.sep, "/") if pasta else None,
        "preparacao": {"terminou": any("No fim:" in l for l in prep), "ultimas": prep},
        "teste": dict(teste or {}, ok=any("TESTE OK" in l for l in linhas_teste), ultimas=linhas_teste),
        "rodadas": rods,
        "comparacao": comparacao,
        "diagnostico": diagnostico(rods),
        "treino": treino(est),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
