# Carrega o ambiente do benchmark no SDumont2nd. Use com "source", não execute.
#
#   source sdumont/ambiente.sh
#
# AMBIENTE e HF_HOME podem ser trocados antes, se quiser outro lugar.

# No SDumont2nd o HOME de verdade fica no Lustre, em /scratch/<projeto>/<login>; o /prj/<projeto>/<login>
# do HOME leva até lá. Se o HOME não servir (sem conda-env), o ambiente e os modelos são procurados no
# $SCRATCH ou ao lado do repositório, pelo caminho físico. Num job, um AMBIENTE ou HF_HOME herdado do
# nó de login que não exista no nó também é refeito assim.
_raiz_fisica="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
_base="$HOME"
if [ ! -d "$_base/conda-env" ]; then
    if [ -n "${SCRATCH:-}" ] && [ -d "$SCRATCH/conda-env" ]; then _base="$SCRATCH"; else _base="$(dirname "$_raiz_fisica")"; fi
fi
if [ -z "${AMBIENTE:-}" ] || { [ -n "${SLURM_JOB_ID:-}" ] && [ ! -d "$AMBIENTE" ]; }; then
    AMBIENTE="$_base/conda-env/geracao-netcdf"
fi
if [ -z "${HF_HOME:-}" ] || { [ -n "${SLURM_JOB_ID:-}" ] && [ ! -d "$HF_HOME" ]; }; then
    export HF_HOME="$_base/.cache/huggingface"
fi
export PYTHONUNBUFFERED=1 TQDM_DISABLE=1 HF_HUB_DISABLE_PROGRESS_BARS=1

# Em shell não interativo o comando "module" às vezes não vem definido.
if ! type module >/dev/null 2>&1; then
    for init in /etc/profile.d/lmod.sh /etc/profile.d/modules.sh /usr/share/lmod/lmod/init/bash; do
        if [ -f "$init" ]; then . "$init"; break; fi
    done
fi

module load anaconda3/2024.10
if [ -d "$AMBIENTE" ]; then
    # Num job, o sbatch traz do nó de login o CONDA_PREFIX e o CONDA_SHLVL de um ambiente já ativado.
    # Com eles o conda só "reativa" e deixa o PATH como está, e o "module load" acima já pôs o Python
    # do anaconda na frente: os jobs 844474, 844851 e 864714 do treino rodaram com esse Python, sem
    # torch, transformers nem peft. As grades não pegavam isso porque eram submetidas sem ativar o
    # ambiente antes.
    if [ -n "${SLURM_JOB_ID:-}" ]; then
        unset CONDA_SHLVL CONDA_PREFIX CONDA_DEFAULT_ENV CONDA_PROMPT_MODIFIER
    fi
    source activate "$AMBIENTE"
    # Garantia: o Python do ambiente na frente do PATH.
    if [ "$(command -v python)" != "$AMBIENTE/bin/python" ]; then
        export PATH="$AMBIENTE/bin:$PATH" CONDA_PREFIX="$AMBIENTE"
    fi
fi
