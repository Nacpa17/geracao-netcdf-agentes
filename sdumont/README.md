# Rodar o benchmark no SDumont2nd

O SDumont2nd, do LNCC, tem nós com 4 GPUs H100 de 80 GB. Neles cabe a comparação inteira, sem carregar os modelos em 4 bits: Qwen2.5-Coder 7B, 14B e 32B, nos dois modos, mais a ablação sem anti-repetição. Rodando em paralelo, a grade deve levar algumas horas, em vez dos vários dias de sessões gratuitas do Colab.

Regras do cluster que definiram estes scripts (do [manual do SDumont2nd](https://github.com/lncc-sered/manual-sdumont2nd/wiki)):

- Os nós de computação não acessam a internet. Por isso os pacotes e os modelos são baixados antes, no nó de login.
- No nó de login não se roda aplicação, e nenhum processo pode passar de 30 minutos. Lá só instalamos pacotes e baixamos os modelos, um de cada vez.
- Filas usadas: `lncc-h100_dev` (teste, até 20 min) e `lncc-h100_shared` (até 2 GPUs por job e 24 h). É obrigatório informar `--time` e o número de GPUs, e os scripts já fazem isso.
- O HOME fica no Lustre (`/scratch/<projeto>/<login>`) e **não tem backup**.

## 1. Acesso (uma vez, só você)

Estes passos envolvem senhas, por isso só você pode fazê-los.

1. Defina a senha em <https://novasenhasdumont.lncc.br> com o seu login e siga o e-mail.
2. Instale o cliente da VPN do LNCC conforme o manual que veio no e-mail e conecte com o seu login e a senha do passo 1. Enquanto a VPN estiver ligada, toda a sua internet passa pelo LNCC.
3. Entre por SSH:

   ```bash
   ssh <seu.login>@login.sdumont2nd.lncc.br
   ```

## 2. Preparar (uma vez, no nó de login)

Atalho: `bash sdumont/preparar.sh tudo` faz os passos 2 a 4 em sequência. Ele submete a grade dependendo do teste: a grade só começa se o teste terminar bem e é cancelada se ele falhar. Passo a passo:

```bash
git clone https://github.com/Nacpa17/geracao-netcdf-agentes.git
cd geracao-netcdf-agentes
bash sdumont/preparar.sh ambiente      # conda com PyTorch e bibliotecas (~10 min)
bash sdumont/preparar.sh modelo 7B     # ~15 GB
bash sdumont/preparar.sh modelo 14B    # ~30 GB
bash sdumont/preparar.sh modelo 32B    # ~66 GB; se for interrompido, rode de novo
bash sdumont/preparar.sh verificar     # filas, cota, ambiente e modelos
```

Os três modelos ocupam cerca de 110 GB. O `verificar` mostra a cota do projeto e as filas a que você tem acesso; procure `lncc-h100_shared` e `lncc-h100_dev`.

## 3. Testar (até 20 min)

```bash
sbatch sdumont/teste.srm
squeue -u $USER                        # espere o job sair da lista
tail geracao-netcdf-teste-*.out        # tem de terminar em "TESTE OK"
```

O teste confere a GPU, roda os testes automáticos, o circuito do agente com as respostas gravadas e o 7B numa rodada curta.

## 4. Rodar a grade

```bash
bash sdumont/submeter.sh ablacao       # sem "ablacao", só as 6 rodadas principais
squeue -u $USER
```

| índice | modelo | modo | GPUs |
|---|---|---|---|
| 0 e 1 | Qwen2.5-Coder-7B | com exemplo / do zero | 1 |
| 2 e 3 | Qwen2.5-Coder-14B | com exemplo / do zero | 1 |
| 4 e 5 | Qwen2.5-Coder-32B | com exemplo / do zero | 2 |
| 6 a 9 | 7B e 14B sem anti-repetição (ablação) | os dois modos | 1 |

Cada rodada é uma tarefa de um *array* do Slurm. O limite dos projetos premium é o equivalente a 2 nós ao mesmo tempo (8 GPUs); o que passar disso espera na fila. O log de cada rodada fica em `benchmarks/results/sdumont_<data>/logs/`.

## 5. Resultados

```bash
bash sdumont/preparar.sh resultados
```

Mostra a tabela comparativa e os resumos (linhas `RESUMO_JSON`) e grava tudo em `~/resultados_sdumont.tar.gz`. Para trazer o arquivo para o seu computador, com a VPN ligada:

```bash
scp <seu.login>@login.sdumont2nd.lncc.br:resultados_sdumont.tar.gz .
```

Mande esse arquivo (ou cole a saída do comando) para registrar no repositório.

## Problemas comuns

- **`Job violates accounting/QOS policy`**: informe o projeto, com `CONTA=<projeto> bash sdumont/submeter.sh` e `sbatch --account=<projeto> sdumont/teste.srm`.
- **Job parado com `QOSMinGRES` ou `QOSMaxGRESPerUser`**: é o limite de GPUs; espere as outras tarefas terminarem.
- **O teste falha na GPU** (`torch.cuda.is_available()` falso ou erro de CUDA): mande o arquivo `.out`. O ambiente usa o PyTorch para CUDA 12.6, que é o que roda com mais versões de driver.
- **Download interrompido** (limite de 30 min do nó de login): rode o mesmo comando; ele continua de onde parou.
- **A fila não aparece no `verificar`**: mande a saída do comando.
