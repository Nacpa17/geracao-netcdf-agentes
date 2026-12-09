# Carrega o ambiente do benchmark no SDumont2nd. Use com "source", não execute.
#
#   source sdumont/ambiente.sh
#
# AMBIENTE e HF_HOME podem ser trocados antes, se quiser outro lugar.

# No SDumont2nd o HOME de verdade fica no Lustre, em /scratch/<projeto>/<login>; o /prj/<projeto>/<login>
# que aparece no HOME leva até lá. Desde a noite de 03/12/2026 os nós de computação não acham mais
# o /prj (os jobs 844474 e 844851 rodaram com o Python do anaconda, sem o ambiente). Quando o HOME
# não serve, o ambiente e os modelos são procurados no $SCRATCH ou ao lado do repositório, pelo
# caminho físico, que os nós enxergam. Num job, um AMBIENTE ou HF_HOME herdado do nó de login que
# não exista no nó também é refeito assim.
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
    source activate "$AMBIENTE"
fi
