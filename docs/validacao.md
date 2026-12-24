# O segundo agente: audita todo dia e valida os instrumentos

São dois agentes, para um não influenciar o outro. **Um faz:** busca o dado do ATTO-Campina e gera os NetCDFs (`atto-campina`). **O outro audita** (`atto-campina-validar`), e responde a duas perguntas:

1. **O arquivo está certo?** Todo dia, ele confere cada NetCDF novo contra o bruto do servidor.
2. **O instrumento está certo?** Uma vez por mês, ele compara os três instrumentos entre si, descobre qual errou quando eles discordam e diz em que meses cada um serve. Aqui ele segue a seção *Planned validation at ATTO Campina* do manual de gestão de dados do RD-80 do grupo (versão 5, de 05/11/2026).

```bash
atto-campina-validar --ontem                           # a auditoria de todo dia
atto-campina-validar --auditar --de 2024-01-01 --ate 2024-01-31
atto-campina-validar                                   # tudo o que há em netcdf_atto
atto-campina-validar --de 2024-01-01 --ate 2024-01-31
atto-campina-validar --evento E0004                    # como ele chegou à conclusão de um evento, com a figura
atto-campina-validar --decidir R91BCC3 --resposta aceita --por "Nome" --nota "queda de energia"
atto-campina-validar --folha decisoes.xlsx             # ou todas de uma vez, numa planilha para o grupo preencher
atto-campina-validar --importar-folha decisoes.xlsx
atto-campina-validar --teste-2027                      # a chuva de 2027 contra o que foi previsto antes dela
```

Não usa placa de vídeo nem modelo de linguagem, e leva cerca de 1 minuto para quatro anos de dados. Com `--llm`, um modelo escreve o resumo, e o texto só entra se todos os números dele estiverem no resultado.

## A auditoria de todo dia

O gerador roda às 8h, e o auditor, às 8h15, noutro processo. Se o gerador falhar ou atrasar, o auditor roda do mesmo jeito. Para cada arquivo novo ou refeito, ele:

1. baixa o bruto do servidor por conta própria, em vez de usar a cópia do gerador;
2. lê o bruto com um leitor escrito à parte e refaz **todas** as variáveis do arquivo: 26 do RD-80 (28 com o esquema da proposta), 46 do Parsivel² e 21 da estação, dos horários aos bits de qualidade, e também as do Picarro (33), do MAAP (14), do campo elétrico (19), do GNSS (24), do ceilômetro (43) e do radar de chuva (23);
3. compara minuto a minuto, e aponta qualquer variável que não saiba conferir;
4. compara com o que o próprio aparelho calculou, que não passou por nenhum dos dois agentes: a intensidade e a chuva do RD-80, o número de partículas e o número de série do Parsivel²;
5. confere as unidades, as tabelas de classes, as faixas válidas, a posição do sítio e se o texto não fala de outro aparelho;
6. confere as marcas do que as pessoas aceitaram: se estão nos minutos certos, em todas as variáveis que deviam e em mais nenhum;
7. grava o parecer. Só depois abre as anotações do gerador, e mostra onde os dois discordam;
8. compara a chuva dos três aparelhos nos últimos 30 dias, com as regras da validação do mês. Um pluviômetro entupido aparece depois do terceiro evento, e não só no mês seguinte.

O parecer de cada arquivo é **confere**, **não confere**, **sem NetCDF** (o servidor tem o dado, e o gerador não entregou) ou **não deu para conferir**. Ele fica em `validacao/auditoria.json` e `validacao/AUDITORIA.md`, e aparece no painel, no relatório da semana e no chat, ao lado do número. O e-mail só sai quando algo não fecha. O auditor nunca corrige nem apaga um arquivo.

Se o servidor não responde, ele usa a cópia do gerador, diz isso no parecer e confere de novo no dia seguinte.

O Picarro, o MAAP, o campo elétrico, o GNSS, o ceilômetro e o radar de chuva ficam fora da rotina por padrão. Se houver arquivos deles na pasta, ele audita os novos e os refeitos, de qualquer data, porque o bruto desses chega com semanas de atraso. Um dia sem NetCDF só é cobrado se estiver no meio de dois que têm, ou se o aparelho for pedido pelo nome, com `--aparelhos`.

### Como se sabe que um não influencia o outro

| O que se quer evitar | O que impede | Teste |
|---|---|---|
| O mesmo erro de programa nos dois | o auditor não importa nada de leitura, física ou constantes do gerador | `test_o_validador_nao_usa_o_codigo_que_gera_o_dado` |
| O mesmo download estragado nos dois | ele baixa o bruto de novo | `test_le_o_bruto_do_servidor_e_nao_a_copia_do_gerador` |
| Acreditar no que o gerador diz | com as anotações do gerador trocadas por mentiras, o parecer tem de sair igual, letra por letra | `test_o_que_o_gerador_diz_nao_muda_o_parecer` |
| Olhar a resposta antes de responder | as anotações só podem ser abertas com o parecer já gravado | `test_fecha_o_parecer_antes_de_abrir_as_anotacoes` |
| O auditor mexer no que audita | ele só escreve na pasta `validacao/` | `test_so_escreve_na_pasta_dele` |

**Ele acha o erro?** Nos três aparelhos da rotina, os testes põem 21 tipos de erro no arquivo e 4 no próprio programa que gera: chuva 5% maior, tudo um minuto depois, hora local em vez de UTC, minutos apagados e inventados, classes trocadas, unidade errada, área do sensor errada, metade dos registros perdida. Ele acha os 25, diz em que variável e em que horário, e não culpa os outros dois arquivos. Um deles o gerador não tinha como ver: com a velocidade de queda 2% errada, a chuva continua certa, e só a água líquida, a refletividade e o espectro mudam. Nos outros seis aparelhos são mais 47 no arquivo e 8 no programa, todos achados.

### O que ela achou em quatro anos

De dezembro de 2022 a dezembro de 2026 são 3.646 arquivos e 5.127.580 minutos. **Todos conferem com o bruto, em todas as variáveis.** Os arquivos brutos usados foram comparados com os do servidor por sorteio: 269 baixados de novo, todos iguais byte a byte. A lista de arquivos de cada dia também é a mesma nos dois lugares, nos 1.483 dias dos três aparelhos. E 88 arquivos sorteados foram auditados de novo com o bruto vindo direto do servidor: todos conferem. Até chegar aí, a auditoria achou três coisas que ninguém tinha visto:

- **Um dia tinha ficado de fora.** O Parsivel² tem 621 minutos de 16/07/2024 no servidor, com chuva, e a geração dos quatro anos tinha parado na véspera. O dia foi gerado, e a validação, refeita. O gerador não tinha como avisar: ninguém pediu aquele dia a ele.
- **Chuva que não está em arquivo nenhum.** Quando o Parsivel² perde a comunicação, ele continua medindo, e o primeiro telegrama depois traz a média da falha toda. Em 11 falhas de mais de 28 horas, esse registro não cabe em nenhum dia, e quatro deles têm chuva. Dois batem com o RD-80 na falha inteira: 101,7 contra 106,2 mm (15 a 20/05/2024) e 52,0 contra 51,2 mm (17 a 26/10/2026). Os outros dois mostram o RD-80 errado: 19,5 mm contra 272,0 mm em setembro de 2023 (30,2 mm sem a falsa chuva), e 84,8 mm contra zero em maio de 2026. Nos outros sete, o registro traz zero, o que não prova tempo seco: em dois deles, os outros dois aparelhos mediram cerca de 30 e de 10 mm.
- **Zeros que não são seca.** De 12 a 19/05/2026, com o sítio sem dado, o computador do RD-80 gravou 158 horas de zeros, com 5 gotas ao todo. O Parsivel² mediu 84,8 mm no mesmo tempo. Nada avisava: o arquivo diz que há dado em 100% dos minutos. O mesmo aconteceu, sem o Parsivel² para confirmar, de 17 a 20/01/2026 (72 horas). O segundo agente passou a procurar isso (protocolo 1.7).

Também achou um erro de texto: os arquivos da estação explicavam o horário pelo "telegrama do Parsivel²". Corrigido, inclusive nos quatro aparelhos novos.

No Picarro, no MAAP, no campo elétrico e no GNSS, a primeira rodada levou a seis erros do gerador, já corrigidos: 26 horas em que o MAAP, com a bomba parada, dizia que o ar estava limpo; dois dias dele que se perdiam por causa de um arquivo com uma linha estragada; quatro do campo elétrico que a rotina nunca geraria; um número de série que não valia para 2023 e 2024; o intervalo entre as medidas do MAAP e do GNSS; e a diferença entre os relógios do MAAP, que não estava no arquivo. Depois disso, os 1.124 arquivos conferem, e também os 37 do ceilômetro e do radar de chuva, que entraram na versão 1.18.0. O que cada um mostrou está em [`outros_aparelhos.md`](outros_aparelhos.md#a-auditoria-do-segundo-agente).

Um pluviômetro entupido também não espera mais o fim do mês. Refeito dia a dia, o aviso de dezembro de 2023 sairia em 31/12, nove dias depois do primeiro evento perdido. O entupimento durou até junho de 2025.

**O que ele não garante.** Os dois agentes nasceram no mesmo projeto. Se uma regra do manual foi mal entendida, os dois podem ter entendido errado do mesmo jeito. É por isso que ele também compara com o que o aparelho calculou, e que a validação do mês compara os instrumentos entre si. No Picarro, no MAAP, no campo elétrico e no GNSS, que não têm manual do formato, essa defesa são as contas que têm de fechar entre as colunas. No ceilômetro é melhor: o aparelho manda a mesma medida por dois caminhos, e o auditor compara os dois.

## Princípios

- **Independente do gerador.** Se o gerador errar, o segundo agente não pode errar junto: código, tabelas, bruto e parecer são só dele (seção acima).
- **Critérios antes dos resultados.** Todo limite está em [`protocolo.json`](../geracao_netcdf/validacao/protocolo.json), com o porquê. O arquivo foi para o repositório antes da primeira execução com dados novos, e cada mudança fica registrada com a versão, o motivo e se foi antes ou depois dessa execução.
- **Nenhum dado é apagado ou corrigido.** O resultado sai com todos os minutos e com cada recorte.
- **O agente recomenda, e uma pessoa decide.** Cada recomendação tem um código e os minutos exatos de que fala. A decisão, com nome, data e motivo, fica em `decisoes.jsonl`, volta em todo relatório seguinte e aparece ao lado do número no chat, no painel e no relatório da semana. O que foi aceito vira uma marca no NetCDF (seção seguinte). A Portaria CNPq nº 3.004/2026 pede que a validação final seja de uma pessoa, e a última página do relatório tem o espaço para a assinatura. Para decidir todas de uma vez, há a [folha de decisões](folha_de_decisoes.md).

## O que foi aceito entra no arquivo

Até a versão 1.15, uma recomendação aceita ficava só anotada ao lado do número. Quem abria o NetCDF não sabia de nada. Agora ela liga um bit de qualidade, e **nenhum valor medido muda**.

| Aparelho | Variáveis marcadas | Bits |
|---|---|---|
| Estação | `qc_tbrg_precip_total` e `qc_tbrg_precip_rate`; se o relógio estava errado, todas | 4 e 5 |
| Parsivel² | as seis que vêm do laser; se o relógio estava errado, todas; se só a chuva informada não bate com o espectro, `qc_precip_rate` | 4 e 5 |
| RD-80 | `qc_number_detected_particles`, só com `--proposta` (item Q5 de [`decisoes_do_grupo.md`](decisoes_do_grupo.md)) | 8 e 9 |

O primeiro bit é "Bad": pluviômetro entupido, basculadas sem chuva, padrão eletrônico, zeros com o sensor parado. O segundo é "Indeterminate": relógio, calibração, laser fraco. O atributo global `quality_decisions` diz qual foi a decisão, de quem e quando:

```
RD7C38A: clogged rain gauge; 00:00 to 24:00 UTC; bad; accepted by <nome> on 2027-01-15
```

Quem usa o arquivo escolhe o que fazer com a marca:

```python
chuva = ds["tbrg_precip_rate"][:]
chuva[ds["qc_tbrg_precip_rate"][:] & 8 > 0] = np.nan        # tira o que uma pessoa disse que não serve
```

- **Só os minutos aceitos.** Se o problema continua depois da decisão, a parte nova não herda a resposta: a recomendação volta a esperar, dizendo o que já foi respondido e até quando.
- **Sozinho.** A rotina do gerador refaz os dias em que a decisão mudou, também os de anos atrás. Para não esperar o dia seguinte: `atto-campina --aplicar-decisoes`. Uma recusa posterior tira a marca do mesmo jeito.
- **Conferido.** O auditor lê as mesmas respostas com código dele e aponta marca a mais, a menos, no bit errado ou com o nome trocado. Se a resposta tem menos de dois dias e ainda não chegou ao arquivo, ele avisa sem reprovar.
- **A marca não esconde nada do validador.** Ele continua lendo todos os minutos. Senão, a recomendação sumiria, e ninguém saberia mais por que a marca está lá.

Ensaio com os quatro anos, numa cópia e com uma pessoa inventada aceitando as 18 recomendações: 545 arquivos refeitos em um minuto e meio, 699.346 minutos marcados na estação e 14.586 no RD-80, todos os arquivos aprovados pelo auditor, e a validação refeita com os mesmos resultados.

## O que a validação do mês pergunta, em ordem

1. Que produtos existem, e quando cada instrumento funcionou?
2. O NetCDF diz o mesmo que o bruto? Sorteia dias e compara minuto a minuto, com as assinaturas SHA-256.
3. Que eventos de chuva houve? Um evento acaba depois de 15 minutos secos em todos, e entra se somar 1 mm em algum (Tokay et al., 2001).
4. Os relógios batem?
5. Os instrumentos concordam? Por evento e em janelas de 5, 10 e 60 minutos, com viés, erro médio, REQM, correlação e intervalo de 95%.
6. O RD-80 passa no teste de campo do fabricante?
7. Os espectros de gotas concordam?
8. Quem errou, e por quê?
9. O RD-80 marcou chuva sozinho?
10. Choveu mesmo quando só o RD-80 viu?
11. O vento explica a diferença? O que muda sem os minutos marcados?
12. Alguém está perdendo a calibração?
13. Em que meses cada um serve?

Cada pergunta fica no relatório com a resposta e o tempo que levou.

## Como ele aponta o culpado

Dois instrumentos concordam num evento se a diferença for de até 25% ou 1 mm.

- **Com três**, o que ficou sozinho é o suspeito.
- **Com três e sem maioria**, vale o costume. O RD-80 mede sempre 0,885 do pluviômetro e 1,035 do Parsivel², e o Parsivel², 0,855 do pluviômetro. Se um deles sai dessas razões com os outros dois, no evento e nos vizinhos, e os outros dois continuam no costume entre si, é ele.
- **Com dois**, só aponta quem traz a prova no próprio dado: o padrão eletrônico do RD-80, o espectro que não bate com a chuva informada pelo Parsivel², o pluviômetro que bascula com os disdrômetros secos. Se são o RD-80 e o pluviômetro, o espectro decide se choveu: chuva enche classes de tamanho seguidas, e um defeito não.

Depois ele testa as causas que existem para aquele instrumento, da mais específica para a mais geral, e guarda cada tentativa:

| Instrumento | Causas testadas |
|---|---|
| RD-80 | falta de dado, padrão eletrônico, relógio, botão de teste, toque no cone, calibração, gotas pequenas perdidas |
| Parsivel² | falta de dado, relógio, chuva que não bate com o espectro, laser fraco, calibração, respingo |
| Pluviômetro | falta de dado, relógio, basculadas sem chuva, entupido, calibração, chuva perdida |

## Resultados de dezembro de 2022 a dezembro de 2026

Rodada de 24/12/2026, com o protocolo 1.8, 1.431 dias de RD-80, 781 de Parsivel² e 1.434 da estação. O relatório está em [`benchmarks/results/validacao_2026-12-24/`](../benchmarks/results/validacao_2026-12-24/). Os 927 eventos, as razões, os suspeitos e as recomendações são os mesmos da rodada com o protocolo 1.7. O que mudou foi a conta das gotas pequenas, agora de 0,5 mm para cima.

| Pergunta | Resposta |
|---|---|
| O produto diz o mesmo que o bruto? | Sim, em todos os dias, minutos e variáveis: 2.018.028 minutos do RD-80, 1.079.854 do Parsivel² e 2.029.698 da estação |
| Eventos | 927 de 1 mm ou mais, 469 medidos por inteiro pelos três |
| RD-80 e Parsivel² | razão de 1,02 (95%: 1,01 a 1,03) nos 313 eventos em que o Parsivel² e o pluviômetro concordam; correlação de 0,997 |
| RD-80 e pluviômetro | razão de 0,87 (0,86 a 0,89) nos mesmos eventos. O Parsivel² também fica abaixo do pluviômetro: 0,84 |
| Teste do fabricante | 6 de 9 eventos dentro de 15%, com diferença mediana de −15% |
| Relógios | nenhum evento com um relógio errado |
| Parecer do RD-80 | 40 meses apto, 2 com ressalva, 1 a não usar como está, 6 sem chuva bastante para dizer |

O que ele achou:

- **Chuva que não caiu no RD-80.** Em 794 minutos o aparelho gravou sempre as mesmas contagens (cerca de 29 gotas na classe 20, 13 na classe 6, 2 na 5 e 1 na 4), e isso soma 458,5 mm. Em setembro de 2023 foram 366,6 mm: o mês tem 441 mm no arquivo e 75 mm sem o padrão, contra 67 mm do pluviômetro, que mediu em 83% do mês. Em 30 dos 57 episódios, a estação ou o Parsivel² perdeu ou voltou a ter dado a até 5 minutos, o que por acaso aconteceria em 0,3% dos minutos: tudo indica falha de energia. O padrão existe desde 2020 (outros 100 minutos e 57 mm até novembro de 2022).
- **Zeros que não são seca no RD-80.** De 17 a 20/01/2026 e de 12 a 19/05/2026 ele gravou 230 horas de zeros, com o resto do sítio sem dado. O maior trecho sem uma gota que outro aparelho confirma seco tem 25 horas; esses têm 72 e 158. No segundo, o Parsivel² mediu 84,8 mm.
- **O pluviômetro da estação ficou entupido de 22/12/2023 a 17/06/2025**, e só mediu um ou dois eventos depois de cada limpeza. Os primeiros sinais são de 11/12/2023. As limpezas aparecem no dado como basculadas sem chuva, em 12/11/2024, 11/02, 11/03 e 17/06/2025, sempre numa terça-feira de manhã. Na última, a báscula passou de 0,254 para 0,203 mm, o que parece ser a troca do aparelho, e ele não falhou mais. A referência mudou um pouco com isso: nos eventos confirmados, a razão do RD-80 com o pluviômetro foi de 0,86 (0,85 a 0,88) com o antigo e é de 0,89 (0,88 a 0,91) com o novo.
- **Choveu mesmo.** Nos eventos de dia que só o RD-80 viu contra o pluviômetro, o ar esfriou 1 °C ou mais em 84% dos casos, perto dos 88% da chuva que os dois disdrômetros confirmam e longe dos 36% das horas secas.
- **O Parsivel² novo quase não vê gotas menores que 0,5 mm.** O aparelho foi trocado entre julho de 2024 (série 390637) e abril de 2026 (série 452948). Na chuva de 0,5 a 10 mm/h, o segundo conta 21% das gotas de 0,375 a 0,5 mm que o RD-80 indica, e o primeiro contava 74%. É assim desde o primeiro mês, com o sinal do laser normal, e o RD-80 conta as mesmas de sempre: parece configuração ou o próprio aparelho, e não sujeira. O total de chuva quase não sente, porque essas gotas são minúsculas. O número de partículas e o começo de N(D), sim.
- **O RD-80 perde gotas pequenas na chuva forte.** Das gotas de 0,5 a 1 mm que o Parsivel² conta, ele conta 82% abaixo de 2,5 mm/h, 78% de 2,5 a 10, 51% de 10 a 50 e 11% acima de 50 mm/h. Os dois Parsivel² dizem quase o mesmo (81%, 78%, 52% e 12% com o primeiro; 87%, 81%, 47% e 8% com o segundo). Das de 1,5 a 4 mm, conta entre 105% e 127%, sem essa queda. É o tempo morto do sensor, e pesa no total: com a correção do fabricante, a chuva do RD-80 aumenta 11%, e ele passa de 0,87 para 0,97 do pluviômetro ([medida](../benchmarks/results/tempo_morto_2026-12-23/README.md), item Q3 de [`decisoes_do_grupo.md`](decisoes_do_grupo.md)).
- **O Parsivel² mede mesmo quando não manda dado.** Depois de horas sem comunicação, o primeiro telegrama traz a média do intervalo todo, e o NetCDF o guarda com esse intervalo em `time_bounds`. Nas três vezes em que choveu, o total bate com o do RD-80: 30,4 contra 30,0 mm (15/10/2023, 21 h), 33,9 contra 33,4 mm (06/11/2023, 21 h) e 59,0 contra 61,6 mm (07/12/2026, 15 h). Quem lê o arquivo como se fosse um registro por minuto perde essa chuva.
- **Diferença de 5% no diâmetro.** O espectro do RD-80 cai sobre o do Parsivel² se os diâmetros dele forem multiplicados por 0,948, dentro da precisão que o fabricante dá para o aparelho. Os dados não dizem qual dos dois está certo.

### Duas testemunhas de fora

O validador disse que a falsa chuva do RD-80 parecia falta de energia, e que só o caderno de campo confirmaria. Em dezembro de 2026 apareceram duas testemunhas que não entraram no ajuste dele: as notas que o grupo escreve toda semana no servidor (`Relatorio/AAAA/Wnn/`), em que o radar de nuvens traz a hora das quedas de energia até março de 2025, e o ceilômetro, que para de mandar o telegrama de 15 s quando a energia cai. A comparação está em [`scripts/energia_do_sitio.py`](../scripts/energia_do_sitio.py).

| Falsa chuva do RD-80 (padrão eletrônico) | Episódios | Minutos | Chuva que não houve | O ceilômetro também parou |
|---|---|---|---|---|
| Curta, até 5 minutos | 41 | 51 | 28,1 mm | em 23 (56%; ao acaso seriam 2,5%) |
| Longa | 15 | 742 | 429,9 mm | em nenhum |

- **A curta é a queda de energia do sítio.** Mais da metade acontece com o ceilômetro parando na mesma hora. Das 22 quedas que o grupo anotou desde dezembro de 2022, seis têm o padrão. Falta um episódio na tabela, o de 28/12/2024, de que não há arquivo do ceilômetro: ele cai meia hora antes de uma queda anotada.
- **A longa não é.** São nove dias de setembro de 2023, 04/10/2023 e 08/10/2025, com 94% da falsa chuva. O ceilômetro gravou sem parar, e as notas dizem que o radar de nuvens estava bem. Já a estação ou o Parsivel² perderam dado nos 15 episódios. Isso aponta para a alimentação dos disdrômetros e da estação, e não para o gerador. É lá que se deve procurar, porque a falha voltou em outubro de 2025.
- **Os zeros de janeiro de 2026 começam numa queda de energia.** O ceilômetro parou às 12:32 de 17/01, por 138 minutos. O padrão eletrônico aparece às 12:45, e das 12:46 até 20/01 o RD-80 só gravou zeros: a energia voltou, e ele não. Nos zeros de 12 a 19/05/2026 o ceilômetro não parou, e o problema parece ter sido outra vez só do lado dos disdrômetros.
- **O ceilômetro não diz se choveu nesses dias.** Com a janela dele em 50%, de cada quatro horas que ele aponta como chuva, só uma tem chuva no pluviômetro.
- **As notas semanais não substituem o caderno de campo.** As do RD-80 dizem "OK" em quase todas as semanas, inclusive nas de setembro de 2023 e nas dos zeros de 2026, e as do Parsivel² dizem "broken" até hoje, com o aparelho novo mandando dado.

## O que ele ensinou ao primeiro agente

Rodar quatro anos de dados mostrou quatro erros do gerador, todos corrigidos na versão 1.13.0:

- os 22 dias de Parsivel² com chuva acima de 100 mm/h ficavam sem NetCDF, porque o limite de 99,999 mm/h vinha do arquivo da ARM usado como modelo (o fabricante dá 1200);
- valores impossíveis do anemômetro, já marcados no `qc`, reprovavam o dia inteiro da estação (69 dias);
- quando o Parsivel² gravava um intervalo curto, ao acertar o relógio, o minuto seguinte se perdia (14 dias);
- o centro da última classe do Parsivel² era 24,0 mm, e é 24,5.

E a conferência diária do gerador agora procura o padrão eletrônico do RD-80 (um minuto é aviso, três ou mais no dia são alerta) e avisa quando um registro do Parsivel² cobre horas, com a chuva desse intervalo.

Desde a versão 1.14.0, o NetCDF do RD-80 pode marcar sozinho o padrão eletrônico, o botão de teste e o ruído. As marcas só entram com a opção `--proposta`, porque mudam o arquivo do grupo. Nos quatro anos, o arquivo marca 794 minutos, e o validador, com uma regra escrita à parte, acha os mesmos 794. Quando os arquivos trazem as marcas, o validador confere as duas contas e diz se há diferença.

## Quanto dá para confiar nele

`python -m geracao_netcdf.validacao.defeitos` põe defeitos conhecidos em dado real e roda o validador sem avisar. Nos 10 meses em que os três instrumentos estavam aptos:

| Defeito | Eventos | Instrumento certo, 1.5 | 1.6 | Causa certa, 1.5 | 1.6 | Culpou outro, 1.6 |
|---|---|---|---|---|---|---|
| RD-80: botão de teste | 50 | 100% | 100% | 100% | 100% | 0% |
| RD-80: pancada no cone | 50 | 100% | 100% | 100% | 100% | 0% |
| RD-80: colunas trocadas para cima | 160 | 71% | 94% | 61% | 88% | 4% |
| RD-80: colunas trocadas para baixo | 136 | 85% | 99% | 81% | 94% | 0% |
| RD-80: calibração 12% para cima | 147 | 29% | 89% | 23% | 86% | 5% |
| RD-80: relógio 20 min atrasado | 194 | 91% | 91% | 90% | 90% | 0% |
| RD-80: hora local em vez de UTC | 331 | 96% | 97% | 95% | 95% | 0% |
| Parsivel²: janela suja | 78 | 99% | 100% | 83% | 85% | 0% |
| Parsivel²: chuva informada errada | 155 | 43% | 95% | 43% | 95% | 1% |
| Parsivel²: perde 35% das gotas | 133 | 98% | 99% | 93% | 95% | 1% |
| Parsivel²: relógio 20 min atrasado | 192 | 86% | 86% | 86% | 86% | 2% |
| Pluviômetro entupido | 185 | 97% | 98% | 97% | 97% | 0% |
| Pluviômetro entupido que solta depois | 38 | 82% | 87% | 47% | 79% | 0% |
| Pluviômetro que trava no pico | 146 | 82% | 82% | 78% | 78% | 0% |
| Pluviômetro: constante da báscula errada | 149 | 81% | 91% | 78% | 87% | 1% |
| Pluviômetro: limpeza ou calibração | 50 | 100% | 100% | 100% | 100% | 0% |
| Pluviômetro: relógio 1 h atrasado | 277 | 94% | 95% | 93% | 93% | 1% |
| **Todos** | 2.471 | **84%** | **94%** | **80%** | **91%** | **1%** |

Contam só os eventos em que o defeito mudou o total além da tolerância. Sem defeito nenhum, ele acusou alguém em 3 de 217 eventos, e os três são casos reais: dois do padrão eletrônico e um de chuva forte. Todo defeito que dura o mês deixou o mês marcado para o instrumento certo, menos um dos 10 da janela suja.

O protocolo 1.6 foi ajustado olhando esta tabela. Por isso há uma segunda, com defeitos que não foram usados no ajuste:

| Defeito nunca visto | Eventos | Instrumento certo, 1.5 | 1.6 | Causa certa, 1.5 | 1.6 |
|---|---|---|---|---|---|
| RD-80: diâmetros 9% maiores | 129 | 7% | 80% | 4% | 79% |
| RD-80: conta só 60% das gotas | 146 | 87% | 99% | 82% | 94% |
| RD-80: relógio 12 min adiantado | 197 | 93% | 93% | 92% | 92% |
| Parsivel²: informa 0,65 da chuva do espectro | 135 | 97% | 99% | 97% | 99% |
| Parsivel²: perde 25% das gotas | 112 | 92% | 98% | 88% | 94% |
| Pluviômetro: 1,35 da chuva | 142 | 96% | 99% | 87% | 95% |
| Pluviômetro entupido: 30% na hora, resto a 2,5 mm/h | 13 | 54% | 62% | 23% | 31% |
| Pluviômetro: relógio 35 min adiantado | 242 | 88% | 89% | 88% | 88% |
| **Todos** | 1.116 | **82%** | **93%** | **79%** | **91%** |

O que ele acha menos:

- **Relógio pouco errado.** Com 20 minutos de atraso no Parsivel², 86% dos eventos apontam para ele. Os outros são curtos ou isolados demais para o relógio aparecer.
- **Pluviômetro que perde só o pico**, e o que entope pouco e escorre depressa: a água volta, e o total quase fecha.
- **Diâmetros 8% menores no RD-80** não mudam o total além da tolerância em nenhum evento.
- **Outro instrumento com ressalva por tabela.** Quando o RD-80 passa o mês errado, em 17 de 50 meses outro instrumento também fica com ressalva (eram 24).
- **Gotas pequenas perdidas** aparecem na página dos espectros, e não como caso: a falta é de todos os eventos, e o costume já a inclui.

As duas tabelas foram refeitas com o protocolo 1.8, e os números são os mesmos da 1.6.

Falta o teste que nenhuma das duas faz: chuva que ninguém viu e defeito que ninguém inventou. Ele está marcado para janeiro a maio de 2027, com as previsões escritas antes: [`teste_de_2027.md`](teste_de_2027.md).

## O protocolo e a primeira execução

Os limites foram ajustados só com janeiro de 2024, novembro e dezembro de 2026, períodos já vistos, e com instrumentos simulados (versões 1.0 a 1.4). A primeira execução com os dados novos usou a versão 1.4, e o resultado dela está guardado em `primeira_execucao.json`. A versão 1.5 veio depois, por causa do que essa execução mostrou:

- a falsa chuva do RD-80 era quase toda o mesmo padrão, e a regra perdia os minutos sem Parsivel² (188 mm achados, dos 458,5);
- 193 divergências entre o RD-80 e o pluviômetro ficavam sem dono, embora o espectro mostrasse que choveu;
- a razão do parecer usava o pluviômetro como referência justamente nos eventos em dúvida;
- alguns registros do Parsivel² cobrem horas, e não um minuto.

A versão 1.6 veio dos defeitos postos de propósito, e não dos dados: um RD-80 com os diâmetros 12% maiores ficava 20% acima do pluviômetro e 40% acima do Parsivel², e, como o pluviômetro concordava com os dois, 62% dos eventos saíam sem suspeito. Ela acrescenta o costume dos pares, a prova no próprio dado também quando a maioria não decide, a água que escorre entre pancadas, e deixa de usar como referência do mês um instrumento condenado nele. No teste, o costume de cada mês é medido fora dele, para o próprio defeito não entrar na conta.

A versão 1.7 veio da auditoria: zeros por 30 horas ou mais, com o resto do sítio sem dado, deixam de contar como tempo seco.

A versão 1.8 veio das previsões para 2027. Ao separar os meses, a parcela de gotas pequenas que o RD-80 conta na chuva fraca saltava de 90%, até 2024, para 115%, em 2026. Quem tinha mudado era o Parsivel², que foi trocado. O número publicado antes (93%, 90%, 50% e 8%, de 0,375 mm para cima) misturava os dois aparelhos. Agora a conta começa em 0,5 mm, onde eles concordam, e o relatório mostra cada um à parte.

Nenhum critério de concordância mudou. As razões dos eventos confirmados são as mesmas nas execuções com a 1.4, a 1.5, a 1.6, a 1.7 e a 1.8: 1,02 entre o RD-80 e o Parsivel², 0,87 entre o RD-80 e o pluviômetro e 0,84 entre o Parsivel² e o pluviômetro, com um evento a mais desde a 1.5.

## Limites

- Concordância entre instrumentos mostra consistência, e não exatidão. Os três estão no mesmo sítio e podem errar juntos.
- A distância entre eles, a altura e o que há em volta não estão registrados.
- A causa apontada é a que os dados sustentam. Que as basculadas sem chuva são limpezas, só o caderno de campo confirma. O padrão eletrônico tem [testemunhas](#duas-testemunhas-de-fora).
- O Parsivel² não tem dado no FTP de 16/07/2024, às 10h21, a 14/04/2026. Nesse trecho só há dois instrumentos.
- Abaixo de 0,5 mm não há com o que comparar o RD-80: os dois Parsivel² não concordam entre si.

## O que depende do grupo

- Decidir sobre as 18 recomendações da rodada, na [folha de decisões](folha_de_decisoes.md).
- As datas de limpeza e de troca do pluviômetro, e o que houve com a alimentação dos disdrômetros e da estação em setembro de 2023, outubro de 2025 e janeiro e maio de 2026.
- Se o NetCDF do RD-80 deve ganhar as marcas do botão de teste, do ruído, do padrão eletrônico e do que se aceitar na folha, e a correção do tempo morto: itens Q1 a Q5 de [`decisoes_do_grupo.md`](decisoes_do_grupo.md). Estão prontas, e desligadas.
- Conferir a configuração do Parsivel² de série 452948, que quase não registra gotas menores que 0,5 mm.
- Anotar o que acontece no sítio de janeiro a maio de 2027, e só mostrar em junho: [`teste_de_2027.md`](teste_de_2027.md).
- O que o grupo já tinha feito na etapa de validação, para comparar.

## Arquivos de uma rodada

Em `<saida>/validacao/`:

| Arquivo | O que tem |
|---|---|
| `AUDITORIA.md`, `auditoria.json` | a auditoria de todo dia: o parecer de cada arquivo, com a assinatura dele |
| `desacordos.json` | onde os dois agentes discordam |
| `validacao.pdf`, `VALIDACAO.md` | o relatório |
| `validacao.json` | todos os números |
| `eventos.csv` | o catálogo de eventos, com o total e a cobertura de cada instrumento, o suspeito e a causa |
| `excluidos.csv` | os eventos fora de cada par, com o motivo |
| `entradas.csv` | os NetCDFs lidos, com a assinatura e a versão que os gerou |
| `casos.jsonl` | o raciocínio de cada evento |
| `recomendacoes.json`, `decisoes.jsonl` | o que ele recomenda e o que as pessoas decidiram, com os minutos |
| `TESTE_2027.md`, `teste_2027.json` | as previsões para 2027 e o que se mediu |
| `eventos/` | as figuras pedidas com `--evento` |
