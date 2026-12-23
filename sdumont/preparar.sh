#!/bin/bash
# Prepara o SDumont2nd para o benchmark do agente. Rode no nó de login, dentro do repositório.
#
#   bash sdumont/preparar.sh ambiente      # ambiente conda com PyTorch e as bibliotecas (~10 min)
#   bash sdumont/preparar.sh modelo 7B     # baixa um modelo (também 14B e 32B)
#   bash sdumont/preparar.sh verificar     # filas, cota, ambiente e modelos baixados
#   bash sdumont/preparar.sh resultados    # tabela comparativa e resumos da última grade
#   bash sdumont/preparar.sh tudo          # ambiente, modelos, teste e grade, em sequência
#   bash sdumont/preparar.sh ficha         # grade da ficha (o modelo só confere a ficha)
#   bash sdumont/preparar.sh treino        # ajusta o modelo da ficha (LoRA) e o avalia
#   bash sdumont/preparar.sh cpu           # avalia o modelo treinado só na CPU, sem GPU
#   bash sdumont/preparar.sh reenviar 842015 4-5   # reenvia tarefas presas na fila
#
# Os nós de computação não acessam a internet: pacotes e modelos são baixados aqui, no
# nó de login. Lá cada processo pode rodar no máximo 30 minutos, por isso cada modelo é
# baixado num comando separado; se um download for interrompido, rode o mesmo comando de
# novo, que ele continua de onde parou.

set -o pipefail
RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$RAIZ" || exit 1

declare -A MODELOS=(
    [7B]=Qwen/Qwen2.5-Coder-7B-Instruct     # ~15 GB
    [14B]=Qwen/Qwen2.5-Coder-14B-Instruct   # ~30 GB
    [32B]=Qwen/Qwen2.5-Coder-32B-Instruct   # ~66 GB
)

uso() { sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }

# Mostra o começo de um job (até ~10 min na fila e 2,5 min de log): uma falha de ambiente
# aparece nos primeiros minutos, ainda com a janela aberta.
mostrar_inicio() {
    local j="$1" log="$2" est=""
    echo "Esperando o job começar (até 10 min) para mostrar o início do log..."
    for _ in $(seq 60); do
        est=$(squeue -h -j "$j" -o %T 2>/dev/null)
        if [ "$est" = RUNNING ] || [ -z "$est" ]; then break; fi
        sleep 10
    done
    if [ -n "$est" ] && [ "$est" != RUNNING ]; then
        echo "O job $j ainda está na fila ($est). Acompanhe pelo painel."
    else
        sleep 5
        timeout 150 tail -n +1 -f "$log"
        echo; echo "== Estado do job $j: $(sacct -j "$j" -X -n -o State 2>/dev/null | head -1)"
        echo "O job continua no SDumont; acompanhe pelo painel."
    fi
}

case "${1:-}" in
ambiente)
    source sdumont/ambiente.sh
    if [ ! -d "$AMBIENTE" ]; then
        conda create -y --prefix "$AMBIENTE" python=3.12 || exit 1
        source activate "$AMBIENTE"
    fi
    set -e
    python -m pip install --upgrade pip
    # Build do PyTorch para CUDA 12.6: roda com os drivers de CUDA 12 dos nós H100.
    python -m pip install torch --index-url https://download.pytorch.org/whl/cu126
    # pandas 2: o pandas 3 removeu o jeito de juntar data e hora na leitura que os modelos
    # aprenderam (parse_dates com dicionário ou lista de listas), e isso derrubou 45% das
    # tentativas do modo do zero na grade de 02/12 (docs/comparacao_modelos.md).
    python -m pip install "transformers==5.20.2" "accelerate>=1.1" "huggingface_hub>=1.31" \
        netCDF4 "pandas>=2.2,<3" numpy pyyaml requests pytest "peft>=0.13"
    python -c "import torch, transformers, pandas, numpy; print('Pronto: torch', torch.__version__, \
'(CUDA', str(torch.version.cuda) + '), transformers', transformers.__version__, \
'| pandas', pandas.__version__, '| numpy', numpy.__version__)"
    ;;
modelo)
    [ -n "${2:-}" ] && [ -n "${MODELOS[$2]:-}" ] || { echo "Use: modelo 7B, modelo 14B ou modelo 32B"; exit 2; }
    source sdumont/ambiente.sh
    echo "Baixando ${MODELOS[$2]} para $HF_HOME (pode levar até ~20 min)"
    hf download "${MODELOS[$2]}" --max-workers 8 && echo "Modelo ${MODELOS[$2]} pronto."
    ;;
verificar)
    source sdumont/ambiente.sh
    echo "== Filas que você pode usar (procure lncc-h100_shared e lncc-h100_dev)"
    sacctmgr list user "$USER" -s format=partition%20,MaxJobs,MaxSubmit,MaxNodes,MaxCPUs,MaxWall
    projeto="$(basename "$(dirname "$HOME")")"    # o HOME é /scratch/<projeto>/<login>
    echo; echo "== Cota do projeto $projeto"
    lfs quota -hg "$projeto" /scratch 2>/dev/null || echo "(não consegui ler a cota)"
    echo; echo "== Ambiente"
    python -c "import torch, transformers, netCDF4, pandas, numpy; print('torch', torch.__version__, \
'| transformers', transformers.__version__, '| netCDF4', netCDF4.__version__, \
'| pandas', pandas.__version__, '| numpy', numpy.__version__)" \
        || echo "Falta o ambiente: rode 'bash sdumont/preparar.sh ambiente'."
    echo; echo "== Modelos baixados em $HF_HOME"
    for t in 7B 14B 32B; do
        d="$HF_HOME/hub/models--${MODELOS[$t]//\//--}"
        # -L: o huggingface_hub 2 guarda os pesos num diretório de blobs compartilhado e
        # deixa só links dentro da pasta do modelo
        if [ -d "$d" ]; then echo "$t: $(du -shL "$d" | cut -f1)"; else echo "$t: falta (bash sdumont/preparar.sh modelo $t)"; fi
    done
    echo; echo "== Repositório: $(git log --oneline -1)"
    ;;
resultados)
    source sdumont/ambiente.sh
    shopt -s nullglob                    # um padrão sem arquivo some, em vez de ir literal
    pastas=()
    if [ -n "${2:-}" ]; then
        pastas=("${2%/}")
    else
        # a grade mais recente de cada tipo (a pasta mexida por último): comparação, ficha, treino e CPU
        for p in "$(ls -1dt benchmarks/results/sdumont_20*/ 2>/dev/null | head -n 1)" \
                 "$(ls -1dt benchmarks/results/sdumont_ficha_*/ 2>/dev/null | head -n 1)" \
                 "$(ls -1dt benchmarks/results/sdumont_treino_*/ 2>/dev/null | head -n 1)" \
                 "$(ls -1dt benchmarks/results/sdumont_cpu_*/ 2>/dev/null | head -n 1)"; do
            [ -n "$p" ] && pastas+=("${p%/}")
        done
    fi
    [ "${#pastas[@]}" -gt 0 ] || { echo "Nenhuma grade em benchmarks/results/sdumont_*"; exit 1; }
    : > "$HOME/.tentativas.lst"
    incluir=()
    for pasta in "${pastas[@]}"; do
        echo "== $pasta"
        resumos=("$pasta"/*/resumo.json)
        if [ "${#resumos[@]}" -gt 0 ]; then
            python -m geracao_netcdf.comparar "${resumos[@]%/resumo.json}" --saida "$pasta/comparacao"
        else
            echo "(ainda sem rodadas concluídas)"
        fi
        for r in "${resumos[@]}"; do
            echo "RESUMO_JSON $(basename "$(dirname "$r")") $(python -c 'import json, sys
print(json.dumps(json.load(open(sys.argv[1], encoding="utf-8")), ensure_ascii=False, separators=(",", ":")))' "$r")"
        done
        # Junto vão as tentativas, só os textos (pedido, resposta do modelo, plug-in ou ficha,
        # retorno com o erro e relatório), sem os NetCDF gerados nem as cópias dos dados.
        find "$pasta" -path '*/agente/*' \( -name 'prompt.md' -o -name 'pedido.md' \
            -o -name 'resposta_*.md' -o -name 'plugin_*.py' -o -name 'ficha*.json' \
            -o -name 'notas_detectores.txt' -o -name 'retorno_*.md' -o -name 'relatorio.json' \) \
            >> "$HOME/.tentativas.lst"
        incluir+=("$pasta"/comparacao.* "$pasta"/*/resumo.*)
        [ -d "$pasta/logs" ] && incluir+=("$pasta/logs")
        [ -d "$pasta/descricoes" ] && incluir+=("$pasta/descricoes")      # o que cada modelo leu nas frases da prova
    done
    incluir+=(modelos/*/treino.log)      # a perda do treino, passo a passo (sem os pesos)
    tar czf "$HOME/resultados_sdumont.tar.gz" "${incluir[@]}" -T "$HOME/.tentativas.lst" || exit 1
    echo; echo "Também em $HOME/resultados_sdumont.tar.gz (para baixar com scp):"
    echo "resumos, comparação, logs e $(wc -l < "$HOME/.tentativas.lst") arquivos de tentativas, de: ${pastas[*]}"
    ;;
tudo)
    # Cada passo é um processo separado (o nó de login limita cada um a 30 min). A grade
    # é submetida já dependendo do teste: só começa se o teste terminar bem.
    script="$RAIZ/sdumont/preparar.sh"
    bash "$script" ambiente || exit 1
    for t in 7B 14B 32B; do
        for vez in 1 2 3; do
            bash "$script" modelo "$t" && break
            echo "Download do $t interrompido; continuando (tentativa $((vez + 1)) de 3)."
        done
    done
    bash "$script" verificar
    teste=$(sbatch --parsable ${CONTA:+--account="$CONTA"} sdumont/teste.srm) || exit 1
    echo; echo "Teste: job $teste (fila de desenvolvimento, até 20 min)."
    echo "A grade só começa se o teste terminar bem; se ele falhar, a grade é cancelada."
    DEPENDE="$teste" bash "$RAIZ/sdumont/submeter.sh" ablacao
    ;;
ficha)
    # Grade da ficha: 7B e 14B com 1 GPU, 32B com 2 (ver sdumont/ficha.srm). Não depende
    # de teste: as rodadas são curtas e cada uma mostra na hora se o ambiente funciona.
    pasta="benchmarks/results/sdumont_ficha_$(date +%Y-%m-%d)"
    mkdir -p "$pasta/logs"
    comum=(--parsable -o "$pasta/logs/%x_%A_%a.out" --mem-per-gpu="${MEM_POR_GPU:-64G}")
    [ -n "${CONTA:-}" ] && comum+=(--account="$CONTA")
    a=$(SAIDA_BASE="$pasta" sbatch "${comum[@]}" --array=0,1,3,4,6,7,9,10 --gpus=1 \
        --time=01:00:00 sdumont/ficha.srm) || exit 1
    b=$(SAIDA_BASE="$pasta" sbatch "${comum[@]}" --array=2,5,8,11 --gpus=2 \
        --time=02:00:00 sdumont/ficha.srm) || exit 1
    echo "Grade da ficha: 7B e 14B no job $a, 32B no job $b. Resultados em $pasta."
    echo "Acompanhe com: squeue -u $USER"
    ;;
treino)
    # Ajuste fino do modelo da ficha (sdumont/treino.srm): dados sintéticos, LoRA e avaliação nas
    # 399 descrições da prova e nos 18 formatos (benchmark, novos e inéditos), ao lado do modelo
    # base e do da 1ª rodada. RODADA=r3 por padrão (modelo em modelos/ficha-7b-r3).
    # Precisa do peft no ambiente (instala, se faltar).
    source sdumont/ambiente.sh
    if ! python -c "import peft" 2>/dev/null; then
        echo "Falta o peft no ambiente; instalando com: bash sdumont/preparar.sh ambiente"
        bash "$RAIZ/sdumont/preparar.sh" ambiente || exit 1
    fi
    # Onde o ambiente e o modelo estão de verdade. O normal no SDumont2nd é o HOME levar ao /scratch,
    # onde já estão; se estiverem em outro sistema de arquivos, são copiados para o /scratch, ao lado
    # do repositório, onde o ambiente.sh os procura quando o HOME não serve.
    base="$(dirname "$(pwd -P)")"
    modelo="${MODELO:-Qwen/Qwen2.5-Coder-7B-Instruct}"
    dmod="hub/models--${modelo//\//--}"
    echo "HOME=$HOME, de verdade $(readlink -f "$HOME") | repositório: $(pwd -P)"
    echo "ambiente: $(readlink -f "$AMBIENTE") | modelo: $(readlink -f "$HF_HOME/$dmod")"
    if [ ! -d "$base/conda-env/geracao-netcdf" ]; then
        echo "Copiando o ambiente para $base/conda-env/geracao-netcdf, onde os nós o enxergam..."
        mkdir -p "$base/conda-env" && cp -a "$(readlink -f "$AMBIENTE")" "$base/conda-env/geracao-netcdf" || exit 1
    fi
    if [ ! -d "$base/.cache/huggingface/$dmod" ]; then
        [ -d "$HF_HOME/$dmod" ] || { echo "Falta o modelo: bash sdumont/preparar.sh modelo 7B"; exit 1; }
        echo "Copiando o modelo $modelo para $base/.cache/huggingface, onde os nós o enxergam..."
        mkdir -p "$base/.cache/huggingface/hub" && cp -a "$(readlink -f "$HF_HOME/$dmod")" "$base/.cache/huggingface/hub/" || exit 1
    fi
    echo "Nos nós: ambiente em $base/conda-env/geracao-netcdf, modelos em $base/.cache/huggingface"
    # Uma cópia do peft numa pasta do repositório, por garantia.
    v=$(python -c "import peft; print(peft.__version__)") || exit 1
    python -m pip install -q --no-deps --upgrade --target .pacotes "peft==$v" || exit 1
    echo "peft $v também em $RAIZ/.pacotes"
    pasta="benchmarks/results/sdumont_treino_$(date +%Y-%m-%d)"
    mkdir -p "$pasta/logs"
    comum=(--parsable -o "$pasta/logs/%x_%j.out" --mem-per-gpu="${MEM_POR_GPU:-64G}")
    [ -n "${CONTA:-}" ] && comum+=(--account="$CONTA")
    # Sem o conda ativado aqui: herdado pelo job, ele impedia a ativação no nó (ver ambiente.sh).
    j=$(env -u CONDA_PREFIX -u CONDA_SHLVL -u CONDA_DEFAULT_ENV -u CONDA_PROMPT_MODIFIER \
        SAIDA_BASE="$pasta" sbatch "${comum[@]}" sdumont/treino.srm) || exit 1
    echo "Treino no job $j (até 6 h). Resultados em $pasta; modelo em modelos/."
    mostrar_inicio "$j" "$pasta/logs/geracao-treino_$j.out"
    ;;

cpu)
    # O 7B treinado sem GPU (sdumont/cpu.srm): a avaliação nos 13 formatos com o modelo só na CPU.
    modelo_cpu="${PASTA_MODELO:-modelos/ficha-7b/fundido}"
    [ -d "$modelo_cpu" ] || { echo "Falta $modelo_cpu: rode o treino antes (bash sdumont/preparar.sh treino)"; exit 1; }
    pasta="benchmarks/results/sdumont_cpu_$(date +%Y-%m-%d)"
    mkdir -p "$pasta/logs"
    comum=(--parsable -o "$pasta/logs/%x_%j.out" --mem-per-gpu="${MEM_POR_GPU:-64G}")
    [ -n "${CONTA:-}" ] && comum+=(--account="$CONTA")
    j=$(env -u CONDA_PREFIX -u CONDA_SHLVL -u CONDA_DEFAULT_ENV -u CONDA_PROMPT_MODIFIER \
        SAIDA_BASE="$pasta" sbatch "${comum[@]}" sdumont/cpu.srm) || exit 1
    echo "Teste sem GPU no job $j (até 4 h). Resultados em $pasta."
    mostrar_inicio "$j" "$pasta/logs/geracao-cpu_$j.out"
    ;;
reenviar)
    # Tarefas presas na fila (ex.: o 32B, de 2 GPUs, parado com QOSMaxMemoryPerNode): cancela
    # só essas tarefas e as submete de novo na mesma pasta de resultados, com memória
    # explícita (MEM_POR_GPU, padrão 64G por GPU). As outras tarefas do job continuam.
    job="${2:-}"; tarefas="${3:-}"
    [[ "$job" =~ ^[0-9]+$ && "$tarefas" =~ ^[0-9,-]+$ ]] \
        || { echo "Use: reenviar <job> <tarefas>, por exemplo: reenviar 842015 4-5"; exit 2; }
    pasta=""
    for d in benchmarks/results/sdumont_20*/; do [ -d "$d" ] && pasta="${d%/}"; done
    [ -n "$pasta" ] || { echo "Nenhuma grade em benchmarks/results/sdumont_*"; exit 1; }
    lista=()
    IFS=, read -ra partes <<< "$tarefas"
    for p in "${partes[@]}"; do
        if [[ "$p" == *-* ]]; then
            for ((k = ${p%-*}; k <= ${p#*-}; k++)); do lista+=("$k"); done
        else
            lista+=("$p")
        fi
    done
    com32=0; outras=0
    for k in "${lista[@]}"; do
        if [ "$k" = 4 ] || [ "$k" = 5 ]; then com32=1; else outras=1; fi
    done
    [ "$com32$outras" = 11 ] && { echo "O 32B (tarefas 4 e 5) usa 2 GPUs: reenvie-o separado."; exit 2; }
    for k in "${lista[@]}"; do      # nunca reenvia o que já rodou: sobrescreveria o resultado
        est=$(sacct -j "${job}_${k}" -X -n -P -o State 2>/dev/null | head -1)
        case "$est" in
            COMPLETED*|RUNNING*|COMPLETING*)
                echo "A tarefa $k do job $job está $est; não reenvio (sobrescreveria o resultado)."
                exit 2 ;;
        esac
    done
    if [ "$com32" = 1 ]; then gpus=2; tempo=06:00:00; else gpus=1; tempo=03:00:00; fi
    mem="${MEM_POR_GPU:-64G}"
    echo "== O que as tarefas pediam e por que esperavam"
    scontrol show job "${job}_${lista[0]}" 2>/dev/null | grep -E "JobState|TRES=|MinMemory" | head -6
    # Primeiro submete as novas; as antigas só são canceladas se a submissão der certo.
    novo=$(SAIDA_BASE="$pasta" sbatch --parsable ${CONTA:+--account="$CONTA"} \
        -o "$pasta/logs/%x_%A_%a.out" --array="$tarefas" --gpus="$gpus" --mem-per-gpu="$mem" \
        --time="$tempo" sdumont/comparacao.srm) \
        || { echo "O sbatch recusou o reenvio (mensagem acima). Nada foi cancelado."; exit 1; }
    if [[ "$tarefas" =~ ^[0-9]+$ ]]; then alvo="${job}_${tarefas}"; else alvo="${job}_[${tarefas}]"; fi
    scancel "$alvo" || echo "Atenção: não consegui cancelar $alvo; cancele com: scancel '$alvo'"
    echo "Reenviadas as tarefas $tarefas no job $novo ($gpus GPU(s) e $mem por GPU), com os"
    echo "resultados em $pasta; as tarefas $tarefas do job $job foram canceladas."
    sleep 5
    squeue -j "$novo" -o '%i %T %R'
    ;;
*)
    uso
    ;;
esac
