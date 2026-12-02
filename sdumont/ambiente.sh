# Carrega o ambiente do benchmark no SDumont2nd. Use com "source", não execute.
#
#   source sdumont/ambiente.sh
#
# AMBIENTE e HF_HOME podem ser trocados antes, se quiser outro lugar.

AMBIENTE="${AMBIENTE:-$HOME/conda-env/geracao-netcdf}"
export HF_HOME="${HF_HOME:-$HOME/.cache/huggingface}"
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
