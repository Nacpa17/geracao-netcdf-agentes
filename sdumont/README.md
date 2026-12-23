# Rodar o benchmark no SDumont2nd

O SDumont2nd, do LNCC, tem nós com 4 GPUs H100 de 80 GB. Neles cabe a comparação inteira, sem carregar os modelos em 4 bits: Qwen2.5-Coder 7B, 14B e 32B, nos dois modos, mais a ablação sem anti-repetição. Rodando em paralelo, a grade deve levar algumas horas, em vez dos vários dias de sessões gratuitas do Colab.

Regras do cluster que definiram estes scripts (do [manual do SDumont2nd](https://github.com/lncc-sered/manual-sdumont2nd/wiki)):

- Os nós de computação não acessam a internet. Por isso os pacotes e os modelos são baixados antes, no nó de login.
- No nó de login não se roda aplicação, e nenhum processo pode passar de 30 minutos. Lá só instalamos pacotes e baixamos os modelos, um de cada vez.
- Filas usadas: `lncc-h100_dev` (teste, até 20 min) e `lncc-h100_shared` (até 2 GPUs por job e 24 h). É obrigatório informar `--time` e o número de GPUs, e os scripts já fazem isso.
- O HOME fica no Lustre (`/scratch/<projeto>/<login>`) e **não tem backup**; no nó de login ele aparece como `/prj/<projeto>/<login>`, caminho que leva até lá. Não ative o ambiente antes de um `sbatch`: o job herda o `CONDA_PREFIX` e o conda do nó deixa de pôr o ambiente no PATH (o `sdumont/ambiente.sh` já se protege disso).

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

O ambiente fixa o **pandas 2**. O pandas 3 removeu o jeito de juntar data e hora na leitura que os modelos aprenderam (`parse_dates` com dicionário ou lista de listas), e na grade de 02/12 isso derrubou 45% das tentativas do modo do zero ([análise](../docs/comparacao_modelos.md#grade-completa-no-sdumont2nd-02-e-03122026)). Rodar `ambiente` de novo num ambiente que já existe só ajusta as versões, e o teste recusa um ambiente com o pandas 3.

## 3. Testar (até 20 min)

```bash
sbatch sdumont/teste.srm
squeue -u $USER                        # espere o job sair da lista
tail geracao-netcdf-teste-*.out        # tem de terminar em "TESTE OK"
```

O teste confere a GPU, roda os testes automáticos, o circuito do agente com as respostas gravadas e o 7B numa rodada curta. Nessa rodada o 7B não precisa acertar, só carregar na GPU e responder: com 2 tentativas ele pode errar, e medir isso é o papel da grade. Quando erra, o log mostra o fim do erro, para conferir que veio do código gerado e não do ambiente.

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

Cada rodada é uma tarefa de um *array* do Slurm. Uma tarefa termina como `COMPLETED` quando a rodada chega ao fim, acertando ou não (os acertos ficam no `resumo.json`); `FAILED` quer dizer que o benchmark quebrou. O limite dos projetos premium é o equivalente a 2 nós ao mesmo tempo (8 GPUs); o que passar disso espera na fila. O log de cada rodada fica em `benchmarks/results/sdumont_<data>/logs/`.

## 5. Resultados

```bash
bash sdumont/preparar.sh resultados
```

Mostra a tabela comparativa e os resumos (linhas `RESUMO_JSON`) e grava tudo em `~/resultados_sdumont.tar.gz`. Para trazer o arquivo para o seu computador, com a VPN ligada:

```bash
scp <seu.login>@login.sdumont2nd.lncc.br:resultados_sdumont.tar.gz .
```

Mande esse arquivo (ou cole a saída do comando) para registrar no repositório.

## Pelo Windows: atalhos e painel

A pasta [`windows/`](windows/) tem os mesmos passos em atalhos de dois cliques, para quem usa o SSH do próprio Windows. Copie a pasta para o computador, ligue a VPN e siga o `LEIA-ME.txt`:

| atalho | o que faz |
|---|---|
| `1-preparar-e-rodar.cmd` | clona o repositório no SDumont (ou o deixa igual ao do GitHub) e roda `preparar.sh tudo` em segundo plano |
| `2-ver-andamento.cmd` | final do registro da preparação, `squeue` e quantas rodadas já terminaram |
| `3-baixar-resultados.cmd` | `preparar.sh resultados`, baixa `resultados_sdumont.tar.gz` e o extrai em `resultados/` |
| `4-painel.cmd` | abre o painel local no navegador |

O painel (`painel_sdumont.py`, em Streamlit) mostra o fluxo preparação → teste → rodadas → comparação, com o estado de cada tarefa do Slurm, o motivo de espera na fila, os formatos já concluídos, os acertos por formato e os logs, e se atualiza sozinho. Na primeira vez o `4-painel.cmd` instala o Streamlit e o paramiko (precisa do Python 3 no Windows) e deixa o registro em `painel.log`.

Como ele lida com o acesso:

- A senha é digitada no próprio painel e fica só na memória dele. Uma senha recusada não é tentada de novo, porque 5 erros bloqueiam a conta.
- Só aceita o servidor com a impressão digital ED25519 do `login.sdumont2nd.lncc.br` (a mesma que o SSH mostra na primeira conexão).
- Só lê: a cada atualização copia `status_sdumont.py` para `~/.painel_sdumont/` e o roda (`sacct`, `squeue`, logs e `resumo.json`), sem submeter nem cancelar nada.
- O último estado lido fica em `estado_sdumont.json`, ao lado do painel, sem a senha.

## Treino do modelo da ficha

`bash sdumont/preparar.sh treino` (ou o atalho `6-rodar-treino.cmd`) confere o ambiente e o modelo, submete o `sdumont/treino.srm` e mostra o começo do job. A 1ª rodada (09/12/2026) gerou 2000 exemplos, ajustou o 7B com LoRA e gravou o modelo em `modelos/ficha-7b/`; levou 45 minutos numa H100. A 2ª rodada (`RODADA=r2`) gera 3000 exemplos, 35% deles de correção (ficha errada, retorno da conferência, ficha certa), em `treino/fichas-r2.jsonl`; grava o modelo em `modelos/ficha-7b-r2/` sem mexer no da 1ª. Depois avalia o modelo novo nos 18 formatos (benchmark, novos e inéditos), com e sem pontos de controle, e, com pontos de controle, o 7B base e o `ficha-7b` nos mesmos conjuntos e o 14B nos inéditos. Levou 1h18 em 20/12/2026 e não superou a 1ª ([análise](../docs/ficha.md#a-2ª-rodada-de-treino-sdumont2nd-20122026)). 

A 3ª rodada (`RODADA=r3`, o padrão) deixou de ser necessária em 23/12/2026 ([por quê](../docs/ficha.md#o-7b-sem-treino-como-segundo-leitor-23122026-versão-1120)), e o job responde a uma pergunta antes de treinar: o 7B sem treino e o `ficha-7b` já leem bem as 399 descrições da prova? É o que o agente pede ao modelo desde a versão 1.11.0. Se as regras e o 7B sem treino bastam, ele para aí (`TREINAR=sim` treina assim mesmo). Senão, treina com 2000 perguntas curtas, 500 fichas dos formatos simples e 500 dos formatos de campo, com o gabarito conferido registro por registro. A cada 25 passos mede a perda em frases e formatos de data que o treino não vê, guarda o melhor ponto e para se ela deixa de cair (na 2ª rodada, a perda já era 0,004 no passo 60 de 713, e o resto foi decorar). No fim avalia o modelo novo nas descrições e nos 18 formatos, sozinho e com o agente completo, ao lado do 7B base e do `ficha-7b`, e o 14B só nas descrições. Umas 2 horas. As respostas de cada modelo ficam em `descricoes/`, na pasta da rodada.

`MODELO=...` troca o modelo base. O `preparar.sh resultados` (`3-baixar-resultados.cmd`) traz a avaliação, a perda passo a passo e o estado dos jobs, sem os pesos do modelo; com algum job na fila ou rodando, o atalho não atualiza o código do SDumont.

`bash sdumont/preparar.sh cpu` (ou `7-testar-sem-gpu.cmd`) roda a mesma avaliação com o modelo treinado só na CPU: o job esconde a GPU do nó (`CUDA_VISIBLE_DEVICES` vazio) e usa 16 threads (`THREADS=8` imita um PC comum). Só usa o que se instala com pip, sem ferramenta externa, e mede se o modelo funciona sem placa de vídeo e em quanto tempo. A CPU dos nós do SDumont2nd é de servidor, então num PC comum o tempo deve ser maior.

## Comprimir o modelo treinado para o Ollama

O Ollama lê modelos em GGUF. A conversão do `modelos/ficha-7b/fundido` é feita pelo `convert_hf_to_gguf.py` do llama.cpp (com o `sentencepiece` instalado no ambiente, que o conversor importa mesmo para o Qwen), com `--outtype q8_0` (8 bits por peso, uns 8 GB, praticamente sem perda). Ela é rodada à mão, no nó de login: os passos estão em `sdumont/windows/COMPRIMIR.txt`, e o `8-terminal-sdumont.cmd` abre o terminal. Depois, o `9-modelo-no-ollama.cmd` baixa o arquivo e cria no Ollama o `ficha-7b` e o `ficha-7b-cpu` (`num_gpu 0`), com os `Modelfile-*` da mesma pasta (formato ChatML do Qwen2.5, com o prompt de sistema padrão que o modelo viu no treino). No agente: `--llm openai:ficha-7b-cpu@http://localhost:11434/v1`.

Os `Modelfile-*` decodificam como o `transformers` no SDumont: sem sorteio (`temperature 0`) e com a penalidade de repetição do `generation_config.json` do Qwen2.5-Coder (1.1) sobre a conversa inteira (`repeat_last_n -1`; o padrão do Ollama olha só os últimos 64 tokens).

## Testar no PC, com o Ollama

O `10-testar-no-pc.cmd` roda os 13 formatos no Windows, com o modelo do Ollama, e compara formato a formato com o SDumont: acerto, tentativas, tempo do modelo e se a resposta saiu idêntica. Na primeira vez ele cria um ambiente Python em `pc\.venv` e instala o pacote a partir do wheel em `pc\` (as dependências vêm do PyPI). Antes de rodar, recria o modelo escolhido no Ollama com o `Modelfile` da pasta. O resto está em `testar_no_pc.py`: ele manda `temperature 0` em cada pedido, impede a suspensão do Windows enquanto roda e grava tudo em `resultados\pc\<data>_<modelo>\`, inclusive o `teste.log` com o que aparece na janela. Só no processador (`ficha-7b-cpu`), cada resposta leva alguns minutos. O `11-testar-na-placa-de-video.cmd` faz o mesmo com o `ficha-7b` na placa de vídeo, sem precisar digitar a opção 2, no ambiente que o 10 criou.

O `12-ler-descricoes-no-pc.cmd` mostra as 399 descrições da prova ao Qwen2.5-Coder 7B sem treino (que ele baixa da biblioteca do Ollama, 4,7 GB) e ao `ficha-7b`, na placa de vídeo, e confere o que cada um lê com a pergunta curta. Leva uns 15 minutos por modelo, sem VPN, e o resultado fica em `resultados\pc`.

O CI roda os testes também no Windows, com o Python 3.14 desse PC. O `tests/test_respostas_do_7b.py` refaz, sem o modelo, as 17 respostas do 7B treinado gravadas no SDumont (`benchmarks/geracao/respostas_ficha-7b/`) e confere o resultado formato por formato. Assim, uma diferença no teste do PC vem do modelo comprimido ou do Ollama, não do sistema.

## Problemas comuns

- **`Job violates accounting/QOS policy`**: informe o projeto, com `CONTA=<projeto> bash sdumont/submeter.sh` e `sbatch --account=<projeto> sdumont/teste.srm`.
- **Job parado com `QOSMinGRES` ou `QOSMaxGRESPerUser`**: é o limite de GPUs; espere as outras tarefas terminarem.
- **Tarefa parada com `QOSMaxMemoryPerNode` enquanto outras passam na frente**: aconteceu com o 32B (2 GPUs) na primeira grade, submetida sem memória explícita. Ele esperou quase 5 horas (das 21h58 às 2h45) até aparecer um nó com 2 GPUs e memória livres, e aí rodou normalmente, um modo depois do outro. O `submeter.sh` agora pede 64 GB por GPU (`MEM_POR_GPU` muda o valor), o que deve facilitar o encaixe. Para tarefas já na fila, `bash sdumont/preparar.sh reenviar <job> <tarefas>` (ex.: `reenviar 842015 4-5`) submete as tarefas de novo com memória explícita, na mesma pasta de resultados, e só então cancela as antigas. Ele recusa tarefas que já rodaram ou estão rodando, para não sobrescrever resultados. O 32B vai num reenvio separado das tarefas de 1 GPU.
- **O teste falha na GPU** (`torch.cuda.is_available()` falso ou erro de CUDA): mande o arquivo `.out`. O ambiente usa o PyTorch para CUDA 12.6, que é o que roda com mais versões de driver.
- **Download interrompido** (limite de 30 min do nó de login): rode o mesmo comando; ele continua de onde parou.
- **A fila não aparece no `verificar`**: mande a saída do comando.
