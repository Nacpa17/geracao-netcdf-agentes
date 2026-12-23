"""Ajuste fino (LoRA) de um Qwen2.5-Coder para preencher a ficha de leitura.

    python -m geracao_netcdf.treino --rodada r3 --saida treino/fichas-r3.jsonl --validacao treino/validacao-r3.jsonl
    python scripts/treinar_lora.py --dados treino/fichas-r3.jsonl --validar-em treino/validacao-r3.jsonl \
        --modelo Qwen/Qwen2.5-Coder-7B-Instruct --saida modelos/ficha-7b-r3 --lr 5e-5 --epocas 1 --fundir

Precisa de GPU (no SDumont2nd: bash sdumont/preparar.sh treino). Treina só os
adaptadores LoRA, com a perda só na última resposta: a ficha em JSON e, nos exemplos de
correção (ficha errada, retorno da conferência, ficha certa), só a ficha certa. Com --fundir,
grava também o modelo completo em <saida>/fundido, que o bench e o agente usam
como --llm hf:<saida>/fundido. Para rodar em CPU, converta o modelo fundido para
GGUF com o llama.cpp e sirva pelo Ollama (docs/atto.md).

Com --validar-em, a perda é medida a cada --validar-cada passos em exemplos que não se parecem com
os do treino (outras frases, outros formatos de data), e fica o ponto em que ela foi menor; se ela
para de cair por --paciencia medidas, o treino acaba. Na 2ª rodada a perda do treino já era 0,004 no
passo 60 de 713: o resto foi decorar, e o modelo ficou pior nos formatos inéditos.

Os formatos da avaliação (benchmark, novos e inéditos) não estão nos dados de treino.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import time
from pathlib import Path


def tokenizar(tok, exemplo, max_len):
    msgs = exemplo["messages"]
    prompt = tok.apply_chat_template(msgs[:-1], tokenize=False, add_generation_prompt=True)
    completo = prompt + msgs[-1]["content"] + (tok.eos_token or "")
    ids_prompt = tok(prompt, add_special_tokens=False)["input_ids"]
    ids = tok(completo, add_special_tokens=False)["input_ids"][:max_len]
    n = min(len(ids_prompt), len(ids))
    return ids, [-100] * n + ids[n:]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dados", required=True)
    ap.add_argument("--modelo", default="Qwen/Qwen2.5-Coder-7B-Instruct")
    ap.add_argument("--saida", required=True)
    ap.add_argument("--epocas", type=float, default=2.0)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--acumular", type=int, default=8, help="exemplos por passo do otimizador")
    ap.add_argument("--max-len", type=int, default=6144,
                    help="tokens por exemplo (os de correção chegam a uns 5 mil)")
    ap.add_argument("--validacao", type=float, default=0.05, help="fração separada para a perda de validação")
    ap.add_argument("--validar-em", help="exemplos de validação (.jsonl) diferentes dos de treino: fica o melhor ponto neles")
    ap.add_argument("--validar-cada", type=int, default=25, help="passos entre duas validações, com --validar-em")
    ap.add_argument("--paciencia", type=int, default=5, help="para depois de tantas validações sem melhorar")
    ap.add_argument("--fundir", action="store_true", help="grava o modelo completo em <saida>/fundido")
    ap.add_argument("--semente", type=int, default=0)
    a = ap.parse_args(argv)

    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM, AutoTokenizer, get_cosine_schedule_with_warmup

    random.seed(a.semente)
    torch.manual_seed(a.semente)
    def carregar(caminho):
        return [json.loads(l) for l in Path(caminho).read_text(encoding="utf-8").splitlines() if l.strip()]

    exemplos = carregar(a.dados)
    random.shuffle(exemplos)
    if a.validar_em:
        val, trein = carregar(a.validar_em), exemplos
    else:
        n_val = max(1, int(len(exemplos) * a.validacao))
        val, trein = exemplos[:n_val], exemplos[n_val:]
    import transformers

    tok = AutoTokenizer.from_pretrained(a.modelo)
    chave = "dtype" if int(transformers.__version__.split(".")[0]) >= 5 else "torch_dtype"
    modelo = AutoModelForCausalLM.from_pretrained(a.modelo, device_map="auto", **{chave: torch.bfloat16})
    modelo.gradient_checkpointing_enable()
    modelo.enable_input_require_grads()
    modelo = get_peft_model(modelo, LoraConfig(
        r=a.rank, lora_alpha=2 * a.rank, lora_dropout=0.05, task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]))
    modelo.print_trainable_parameters()
    def com_resposta(lista):
        # exemplo em que o --max-len cortou a resposta inteira não ensina nada (e dá perda NaN)
        boas = [x for x in (tokenizar(tok, e, a.max_len) for e in lista) if any(r != -100 for r in x[1])]
        if len(boas) < len(lista):
            print(f"{len(lista) - len(boas)} exemplo(s) sem resposta dentro de --max-len {a.max_len}: fora")
        return boas

    dados_t, dados_v = com_resposta(trein), com_resposta(val)
    if not dados_t or not dados_v:
        raise SystemExit(f"nenhum exemplo cabe em --max-len {a.max_len}: aumente o --max-len")
    otim = torch.optim.AdamW([p for p in modelo.parameters() if p.requires_grad], lr=a.lr, weight_decay=0.0)
    passos = math.ceil(len(dados_t) * a.epocas / a.acumular)
    sched = get_cosine_schedule_with_warmup(otim, max(1, passos // 20), passos)
    disp = next(modelo.parameters()).device

    def perda(ids, rot):
        x = torch.tensor([ids], device=disp)
        y = torch.tensor([rot], device=disp)
        return modelo(input_ids=x, labels=y).loss

    def validar():
        modelo.eval()
        with torch.no_grad():
            v = sum(float(perda(i, r)) for i, r in dados_v) / len(dados_v)
        modelo.train()
        return v

    log = Path(a.saida) / "treino.log"
    Path(a.saida).mkdir(parents=True, exist_ok=True)
    print(f"{len(dados_t)} exemplos de treino, {len(dados_v)} de validação, {passos} passos")
    def anotar(texto):
        print(texto, flush=True)
        with open(log, "a", encoding="utf-8") as f:
            f.write(texto + "\n")

    def pesos():
        return {n: p.detach().to("cpu", copy=True) for n, p in modelo.named_parameters() if p.requires_grad}

    melhor, guardado, sem_melhorar = None, None, 0
    if a.validar_em:                                  # o ponto de partida também conta: o modelo sem treino
        melhor, guardado = (validar(), 0), pesos()
        anotar(f"passo 0/{passos} | validação {melhor[0]:.4f}")
    modelo.train()
    ordem = list(range(len(dados_t)))
    passo, acum, soma, ini = 0, 0, 0.0, time.time()
    while passo < passos:
        random.shuffle(ordem)
        for i in ordem:
            l = perda(*dados_t[i]) / a.acumular
            l.backward()
            soma += float(l.detach())
            acum += 1
            if acum == a.acumular:
                torch.nn.utils.clip_grad_norm_(modelo.parameters(), 1.0)
                otim.step()
                sched.step()
                otim.zero_grad()
                passo += 1
                acum = 0
                cada = a.validar_cada if a.validar_em else 20
                if passo % cada == 0 or passo == passos:
                    n_passos = cada if passo % cada == 0 else passo % cada
                    texto = f"passo {passo}/{passos} perda {soma * 1.0 / n_passos:.4f} ({time.time() - ini:.0f} s)"
                    if a.validar_em:
                        v = validar()
                        if v < melhor[0]:
                            melhor, guardado, sem_melhorar = (v, passo), pesos(), 0
                            modelo.save_pretrained(Path(a.saida) / "lora")     # se o job cair, o melhor até aqui está no disco
                        else:
                            sem_melhorar += 1
                        texto += f" | validação {v:.4f} (melhor: {melhor[0]:.4f}, no passo {melhor[1]})"
                    elif passo % 100 == 0 or passo == passos:
                        texto += f" | validação {validar():.4f}"
                    anotar(texto)
                    soma = 0.0
                if passo >= passos or sem_melhorar >= a.paciencia:
                    break
        if sem_melhorar >= a.paciencia:
            anotar(f"parou no passo {passo}: {sem_melhorar} validações sem melhorar")
            break
    if guardado is not None:
        with torch.no_grad():
            for n, p in modelo.named_parameters():
                if n in guardado:
                    p.copy_(guardado[n].to(p.device))
        anotar(f"fica o do passo {melhor[1]} (validação {melhor[0]:.4f})")
    modelo.save_pretrained(Path(a.saida) / "lora")
    tok.save_pretrained(Path(a.saida) / "lora")
    if a.fundir:
        fundido = modelo.merge_and_unload()
        fundido.save_pretrained(Path(a.saida) / "fundido", safe_serialization=True)
        tok.save_pretrained(Path(a.saida) / "fundido")
    print(f"Pronto: {a.saida}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
