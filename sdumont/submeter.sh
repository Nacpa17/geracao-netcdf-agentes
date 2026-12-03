#!/bin/bash
# Submete a grade do benchmark no SDumont2nd. Rode no nó de login, dentro do repositório.
#
#   bash sdumont/submeter.sh            # 7B e 14B (1 GPU cada) e 32B (2 GPUs), nos dois modos
#   bash sdumont/submeter.sh ablacao    # o mesmo e também 7B e 14B sem anti-repetição
#
# Se o sbatch reclamar de "accounting/QOS policy", rode com o projeto:
#   CONTA=cptec bash sdumont/submeter.sh

set -eo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
SAIDA_BASE="benchmarks/results/sdumont_$(date +%Y-%m-%d)"
export SAIDA_BASE
mkdir -p "$SAIDA_BASE/logs"
# Memória explícita por GPU: com a memória padrão da fila, o 32B (2 GPUs) ficou parado com
# QOSMaxMemoryPerNode enquanto as rodadas de 1 GPU passavam. 64 GB por GPU sobram para os
# três modelos (os pesos vão para a GPU).
opcoes=(--parsable -o "$SAIDA_BASE/logs/%x_%A_%a.out" --mem-per-gpu="${MEM_POR_GPU:-64G}")
[ -n "${CONTA:-}" ] && opcoes+=(--account="$CONTA")
# DEPENDE=<job>: a grade espera esse job terminar bem (e é cancelada se ele falhar)
[ -n "${DEPENDE:-}" ] && opcoes+=(--dependency="afterok:$DEPENDE" --kill-on-invalid-dep=yes)

j1=$(sbatch "${opcoes[@]}" --array=0-3 --gpus=1 --time=03:00:00 sdumont/comparacao.srm)
j2=$(sbatch "${opcoes[@]}" --array=4-5 --gpus=2 --time=06:00:00 sdumont/comparacao.srm)
echo "7B e 14B: job $j1 | 32B: job $j2"
if [ "${1:-}" = "ablacao" ]; then
    j3=$(sbatch "${opcoes[@]}" --array=6-9 --gpus=1 --time=03:00:00 sdumont/comparacao.srm)
    echo "Ablação sem anti-repetição: job $j3"
fi
echo "Resultados em $SAIDA_BASE. Acompanhe com: squeue -u $USER"
echo "No fim: bash sdumont/preparar.sh resultados"
