"""Ajuste fino (LoRA) de um Qwen2.5-Coder para preencher a ficha de leitura.

    python -m geracao_netcdf.treino --n 3000 --correcoes 0.35 --saida treino/fichas-r2.jsonl
    python scripts/treinar_lora.py --dados treino/fichas-r2.jsonl \
        --modelo Qwen/Qwen2.5-Coder-7B-Instruct --saida modelos/ficha-7b-r2 --fundir

Precisa de GPU (no SDumont2nd: bash sdumont/preparar.sh treino). Treina só os
adaptadores LoRA, com a perda só na última resposta: a ficha em JSON e, nos exemplos de
correção (ficha errada, retorno da conferência, ficha certa), só a ficha certa. Com --fundir,
grava também o modelo completo em <saida>/fundido, que o bench e o agente usam
como --llm hf:<saida>/fundido. Para rodar em CPU, converta o modelo fundido para
GGUF com o llama.cpp e sirva pelo Ollama (docs/atto.md).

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
    ap.add_argument("--fundir", action="store_true", help="grava o modelo completo em <saida>/fundido")
    ap.add_argument("--semente", type=int, default=0)
    a = ap.parse_args(argv)

    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM, AutoTokenizer, get_cosine_schedule_with_warmup

    random.seed(a.semente)
    torch.manual_seed(a.semente)
    exemplos = [json.loads(l) for l in Path(a.dados).read_text(encoding="utf-8").splitlines() if l.strip()]
    random.shuffle(exemplos)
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
                if passo % 20 == 0 or passo == passos:
                    n_passos = 20 if passo % 20 == 0 else passo % 20
                    texto = f"passo {passo}/{passos} perda {soma * 1.0 / n_passos:.4f} ({time.time() - ini:.0f} s)"
                    if passo % 100 == 0 or passo == passos:
                        texto += f" | validação {validar():.4f}"
                    print(texto)
                    with open(log, "a", encoding="utf-8") as f:
                        f.write(texto + "\n")
                    soma = 0.0
                if passo >= passos:
                    break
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
