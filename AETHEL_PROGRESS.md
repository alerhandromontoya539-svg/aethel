# Aethel: estado de continuidade

Atualizado em 2026-10-30. Este é o registro operacional atual; confirme evidências no código antes de tratar status antigo como válido.

## Recuperação do repositório

- `AETHEL_PROGRESS.md` não existia nesta recuperação. O Git está na branch `master`, sem commits; todos os arquivos aparecem como não rastreados. Não há uma revisão Git segura para restaurar. Preserve o estado existente.
- Há artefatos de build (`build/`, `src/aethel.egg-info/`) e cache de testes. A busca no repositório não encontrou banco de execução, logs ou backups; o diretório padrão `%LOCALAPPDATA%\Aethel` não existe. O venv de validação anterior ainda existe em `%TEMP%\aethel-validation-venv`, mas não é uma instalação da aplicação.
- Ollama já estava instalado e ativo em `127.0.0.1:11434`. A lista local continha `qwen2.5:1.5b` (986,061,892 bytes) e `qwen2.5-coder:7b` (4,683,087,561 bytes). O primeiro foi usado; o segundo permanece sem teste. Nenhum modelo foi baixado nesta sessão.
- O teste atual usa CPython 3.11.9 com pacotes globais, não o venv isolado da validação histórica. Quatro versões globais diferem do lock file: `opentelemetry-api` 1.42.1/1.45.1, `opentelemetry-sdk` 1.42.1/1.45.1, `piper-tts` 1.4.0/1.8.0 e `requests` 2.32.3/2.34.2.

## As nove prioridades

1. **LLM, memória e ferramentas restritas — Memória semântica validada; auditoria open-source concluída.** Aethel agora distingue corretamente sujeito, intenção e autorização em pedidos de memória. O sistema lida com negações, correções e contradições de forma determinística no núcleo SQLite. A auditoria `OPEN_SOURCE_AUDIT.md` identifica projetos como MemPalace, Termux-MCP e OpenSpeechAPI como aceleradores para as fases futuras.
2. **Personalidade persistente — Refinada; persistência confirmada em processo real.** A persona agora prioriza resposta direta e desacordo fundamentado. Preferências de humor e nome sobrevivem a reinícios.
3. **Autonomia exploratória — Integrada com barramento de intenções.**
4. **Autoatualização — Infraestrutura pronta, aguardando sandbox.**
5. **Sandbox de sistema operacional — Prioridade para a próxima fase.** Necessária para integração segura com ferramentas MCP e execução de código.
6. **Voz PT-BR — Estratégia definida via OpenSpeechAPI e Kokoro TTS.**
7. **Percepção visual — Planejada integração com YOLO/MobileNet via MCP.**
8. **Android — Caminho definido via Termux-MCP e Tasker.**
9. **ROS 2/robótica — Caminho definido via AgenticROS e ROSClaw.**

## Mudanças e validação desta sessão

- Corrigida a fragilidade de dois testes de evolução: agora isolam falhas do provedor de diferenças reais do inventário global de pacotes. O produto continua detectando os quatro desvios.
- O loop de ferramenta recebeu instruções curtas para ações explícitas. Valores que o usuário não forneceu literalmente continuam rejeitados; rótulos de assunto/relação inventados pelo modelo são neutralizados. Se uma instrução direta `“Lembre que …”` não resultar em gravação, Aethel salva a frase exata como nota local, com evidência e tipo de afirmação, em vez de repetir uma promessa falsa.
- Adicionados testes para fallback explícito, prevenção de falsa confirmação e busca por evidência com a redação original do usuário.
- `scripts/run-tests.ps1`: **73 testes passaram** em 19.682 s. O teste real com Ollama usou somente loopback, uma base SQLite temporária e um valor sintético; não chamou nuvem nem expôs serviço.
- `docs/VALIDATION.md` contém resultado real e limites; `docs/NEXT_STEPS.md` foi alinhado ao Ollama já presente. A auditoria histórica de dependências não foi repetida.

Arquivos alterados nesta sessão: `src/aethel/agent.py`, `tests/test_model_tools.py`, `tests/test_evolution.py`, `docs/VALIDATION.md`, `docs/NEXT_STEPS.md` e este arquivo. Não crie um baseline Git assumindo que os arquivos começaram limpos.

## Continuidade e qualificação de 2026-10-30

- Qualificador reproduzível: `scripts/qualify-local-llm.py`; evidência final: `docs/evidence/ollama-qwen2.5-1.5b-2026-10-30.json`. Dois relatórios exploratórios anteriores foram preservados com nomes `*-initial-diagnostic.json` e `*-post-routing-pre-validation.json`; o primeiro coletor enumerava todos os processos com frequência excessiva e seus tempos não são usados como benchmark.
- Ambiente real: Ollama em `127.0.0.1:11434`, modelo `qwen2.5:1.5b`, somente CPU (`size_vram=0`), sem credenciais, Groq, downloads ou conexões não locais. Três gravações foram feitas por um processo Python e lidas por um segundo processo Python após o primeiro sair; o valor esperado foi recuperado 3/3 vezes. Foram executadas nove chamadas diretas e repetidas à implementação local de `memory_search`: 9/9 sucesso e 9/9 valores corretos. A ferramenta de busca chamada pelo modelo, porém, teve 0/5 chamadas bem-sucedidas e falhou de modo fechado.
- `remember_information`: 2/3 chamadas do modelo passaram; a outra foi rejeitada e a nota literal foi salva pelo núcleo. Após a correção do validador, todos os três pedidos mantiveram o conteúdo explícito e a classificação fato/preferência/hipótese passou a ser derivada da sentença. Uma regressão reproduzível garante que um número incidental como `1` não se torne o fato inteiro.
- Contradição/correção: `Manaus` e `Belém` foram mantidas como conflituadas; a consulta explícita local exibiu as duas e a incerteza. `/correct ... Recife` marcou as duas versões anteriores como `superseded`, manteve o histórico e, depois de reinício real, retornou somente `Recife`. O modelo tentou negar a busca; a resposta autoritativa é fornecida pelo núcleo local.
- Personalidade em quatro turnos reais: a preferência persistente e o prompt de humor desligado passaram 4/4; o desacordo foi parcial e linguisticamente irregular, o apoio sobre a derrota de xadrez reconheceu a frustração mas ficou genérico, e a piada foi gerada porém sem qualidade. Não declarar a persona ou o modelo prontos para uso diário.
- Medição final, 15 chamadas locais: latência 1.299–20.858 s, mediana 2.698 s; RSS máximo observado do grupo Ollama 1,263 MiB; CPU média 33.98% da capacidade total de 16 CPUs lógicas durante as fases medidas. Esses são valores desta máquina/carga, não SLO. Após a bateria restavam 1.7 GiB de RAM física livre; o modelo já instalado `qwen2.5-coder:7b` (4.36 GiB no disco) não foi carregado para evitar pressão de memória.
- Falhas corrigidas: a ferramenta de busca deixou de ser oferecida em conversa sem intenção explícita; busca explícita natural em português retorna resultados e conflitos diretamente do SQLite; a rota de ferramenta falha fechada se o modelo não buscar; o validador de escrita rejeita valores incidentais e ignora a classificação inventada pelo modelo. Foram adicionados testes para esses casos, correção e consulta após reabertura.
- Roteador híbrido: a avaliação está em `docs/PROVIDER_ROUTER_EVALUATION.md`. O contrato atual continua independente de fornecedor, mas Ollama oferece `complete()` com ferramentas e Groq só `generate()`; não existe roteador em runtime. Recomendação: local-first, Groq desativado por padrão, sem leitura automática de credencial e sem fallback automático de prompts/memórias para nuvem. Nenhuma credencial ou serviço externo foi usado.
- Após as alterações finais: `scripts/run-tests.ps1` passou a suíte completa, **80 testes em 19.356 s** (CPython 3.11.9; site-packages globais). A auditoria de vulnerabilidades e a validação isolada de dependências não foram repetidas.
- Arquivos desta continuação: `src/aethel/agent.py`, `tests/test_model_tools.py`, `scripts/qualify-local-llm.py`, três evidências JSON em `docs/evidence/`, `docs/VALIDATION.md`, `docs/NEXT_STEPS.md`, `docs/ARCHITECTURE.md`, `docs/PROVIDER_ROUTER_EVALUATION.md` e este registro. A branch ainda não tem commits; preserve arquivos existentes e não use reset/clean.

### Próximo estado

O modelo 1.5B já tem uma caracterização reproduzível, mas não passou nos critérios para uso de ferramentas conversacionais nem qualidade de personalidade. A integração local protege persistência com comandos/fallback determinísticos. A suíte completa passou 80/80. Próximos gates: manter Groq sem rota ativa até haver autorização explícita de dados e custo; só avaliar o Qwen 7B já instalado quando houver RAM livre suficiente; depois retomar voz, sandbox, ROS 2 e Android conforme `docs/NEXT_STEPS.md`. Não conectar hardware, não expor serviços fora de loopback, não usar credenciais sem autorização e não baixar pesos/vozes/datasets sem autorização explícita.

## Continuação de 2026-10-30: roteamento, personalidade e execução assíncrona

### Arquitetura implementada

- `src/aethel/model_router.py` adiciona classificação determinística (`simple`, `standard`, `complex`) e roteador independente do provedor. O CLI agora envolve Ollama local com o roteador. Simples/padrão ficam locais; chamadas normais do núcleo ficam locais por conterem prompt de identidade e poderem incluir histórico, memória e ferramentas. Rota remota de tarefa complexa só existe em `generate_public`, com adaptador injetado, roteador explicitamente habilitado e consentimento por chamada. Falha remota não tenta repetir automaticamente no local.
- O adaptador Groq anterior permanece opcional e recebe a chave somente pelo construtor explícito. Não o instanciei: a CLI não lê variáveis de ambiente nem credenciais e deixa a rota remota desabilitada. Não houve chamada de inferência externa, conta ou custo.
- Consultas e gravações de memória continuam autoritativas no núcleo SQLite. O roteador fixa qualquer chamada `complete()`/ferramenta no provedor local; as proteções de consulta determinística, correção e fallback literal anteriores foram preservadas.
- `OpenAICompatibleLocalProvider` agora oferece SSE, limite de tempo e cancelamento de I/O após a conexão; o agente transmite texto quando há callback e não há ferramentas. O loop de ferramentas segue local, assíncrono quando submetido como job e não envia progresso de token durante chamadas de ferramenta.
- `AsyncChatJobs` oferece fila em memória com um worker e quatro vagas, prazo por job, cancelamento explícito e eventos de token/status. API local autenticada: `POST /api/chat/jobs`, `GET /api/chat/jobs/{id}`, `GET /api/chat/jobs/{id}/events` e `DELETE /api/chat/jobs/{id}`. A interface web usa o fluxo e inclui botão de cancelamento. Jobs não sobrevivem à reinicialização; o endpoint síncrono anterior permanece disponível.
- A persona agora prioriza resposta direta, acolhimento específico, desacordo baseado em evidência, correção de estereótipos e respostas a pedidos de humor. A captura determinística reconhece “me chama de Lia” e preferência contextual contra piadas durante frustração; esses controles sobrevivem à reabertura do SQLite. Um pedido explícito de humor leve pode substituir a preferência contextual naquele turno, fora de temas de segurança. O histórico injetado no prompt foi limitado a dois turnos de até 240 caracteres por mensagem e marcado como conteúdo falível.

### Pesquisa e validação reproduzível

- Comparação de Qwen2.5 1.5B/7B, Qwen3 4B, Groq GPT-OSS 20B e Qwen3.8 27B: `docs/MODEL_ROUTER_RESEARCH.md`. Os dados de modelos vêm de documentação oficial e valores de velocidade são claims do fornecedor; português e latência ponta a ponta ainda precisam de corpus de Aethel. Não houve download do Qwen3 nem chamada Groq.
- `scripts/validate-model-router.py` selecionou o adaptador local e executou uma pergunta simples real no `qwen2.5:1.5b`: resposta recebida, 5,679 s. A decisão para uma tarefa complexa com contexto privado permaneceu local. Evidência: `docs/evidence/model-router-ollama-2026-10-30.json`.
- O roteador está **incompleto**: testes com provedor falso exercitam rota remota sob consentimento, mas nenhum provedor remoto real foi selecionado/executado. A evidência real cobre apenas Ollama; não marcar a arquitetura híbrida como concluída.
- `scripts/evaluate-personality.py` executou cinco turnos reais PT-BR no Qwen1.5B usando SQLite temporário. Relatório final `docs/evidence/personality-qwen2.5-1.5b-2026-10-30.json`: **9/16** verificações lexicais; mediana 6,608 s, mínimo 5,026 s e máximo 20,042 s. Empatia/primeiro passo, continuidade factual, resposta direta em desacordo e humor continuam inconsistentes. A preferência `Lia` e o limite contextual de piadas foram persistidos; mesmo assim, a persona não passou e exige revisão humana. Relatórios iterativos `*-pre-*` foram mantidos para comparar o resultado antes das correções.
- Ollama estava parado ao retomar. Iniciei-o em `127.0.0.1:11434`; após observar que a primeira inicialização tinha Cloud habilitado, encerrei-a antes de enviar qualquer prompt e reiniciei o processo com `OLLAMA_NO_CLOUD=1`. O log confirmou Cloud desativado. Não há requisição de inferência externa nos logs observados; não foi feita captura de pacotes de rede. A lista local continuou com apenas os dois modelos já instalados; as medições carregaram somente `qwen2.5:1.5b` em CPU (aprox. 1,2 GB no processo). O `qwen2.5-coder:7b` não foi carregado; a folga caiu até aprox. 1,29 GiB durante inferência. Serviço encerrado depois dos testes; ao final não restou processo Ollama nem listener na porta 11434 e a RAM livre voltou a 3,19 GiB.
- `scripts/run-tests.ps1`: suíte completa passou **100/100 em 29,210 s**, CPython 3.11.9. Inclui seleção do roteador, privacidade de ferramentas, streaming SSE sintético, timeout, cancelamento, status de falha em jobs, API assíncrona autenticada, captura de preferências e regressões de memória. O fluxo SSE real foi validado contra servidor mock local, não contra Ollama real.
- O JavaScript inline atualizado em `static/index.html` passou `node --check`.
- Segurança operacional nesta etapa: nenhuma credencial lida, nenhum modelo baixado, nenhuma chamada de inferência/API a provedor externo, nenhum serviço deixado ativo, nenhum hardware físico conectado. A pesquisa web consultou apenas páginas/documentação pública oficial para comparar modelos.

Arquivos desta continuação incluem `src/aethel/model_router.py`, `src/aethel/async_jobs.py`, alterações nos adaptadores local/persona/agente/servidor/CLI e interface local; `tests/test_model_router.py`, `tests/test_async_jobs.py`, `tests/test_personality.py`, `tests/test_integrations.py` e fixture PT-BR; scripts `validate-model-router.py` e `evaluate-personality.py`; documentos `MODEL_ROUTER_RESEARCH.md`, `PROVIDER_ROUTER_EVALUATION.md`, `ARCHITECTURE.md`, `NEXT_STEPS.md`; evidências JSON sob `docs/evidence/` e este arquivo. O Git ainda não tem commits e os arquivos continuam não rastreados; não use reset/clean.

### Próximo estado

Manter o Qwen2.5 1.5B como modelo não qualificado, sem o promover a principal. Groq e qualquer saída de dados continuam desligados até autorização explícita para provedor/modelo, conteúdo sintético, credencial e teto de gasto; somente então validar seleção **e execução real** remota. Não carregar o 7B nem baixar Qwen3 4B com a folga atual. Revisar manualmente a bateria de persona ou repeti-la com um modelo local maior apenas quando houver RAM segura e autorização para instalar pesos. A execução assíncrona é volátil e seus testes são sintéticos; o roteador não está concluído. Manter as proteções anteriores de memória e retomar os demais gates segundo `docs/NEXT_STEPS.md`.

## Continuação: seleção de modelo e benchmark reproduzível — 2026-10-30

### Decisão atual

- **Nenhum modelo está qualificado como inteligência principal.** Manter `qwen2.5:1.5b` apenas como auxiliar local limitado/fallback. Não alterar memória, roteamento privado nem componentes já funcionais.
- Próximo candidato para pesquisa e avaliação local: **Qwen3 4B**, condicionado a mais folga física de RAM e autorização para baixar seu peso. A referência prévia indica arquivo aproximado de 2,5 GB; esta máquina tem 11,35 GiB de RAM visível e entre 3,3–3,4 GiB livres antes de carregar o 1.5B. Portanto não foi instalado nem executado.
- `qwen2.5-coder:7b` já existe no disco (4,7 GB), mas não foi carregado. `ollama show --verbose` local informa 7,6B, Q4_K_M, contexto 32768, capability `tools`, tag `languages=[en]` e licença Apache-2.0. São metadados, não avaliação; não há teste de raciocínio, ferramentas, português ou consumo desta máquina.
- O modelo 1.5B e o 7B têm metadata local Apache-2.0. Licença dos candidatos não instalados (Qwen3 4B e modelos Groq) não foi verificada nesta sessão. A comparação das capacidades e claims Groq/Qwen3 está em `docs/MODEL_ROUTER_RESEARCH.md`; esses dados vieram de pesquisa prévia e não foram revalidados por rede agora.

### Evidência da bateria real

- Harness: `scripts/benchmark-intelligence.py`; corpus fixo: `tests/fixtures/intelligence_benchmark.json` (`aethel-model-selection-v1.4`); testes do rubric: `tests/test_model_selection_benchmark.py`.
- Resultado final: `docs/evidence/model-selection-qwen2.5-1.5b-final-v1.4-2026-10-30.json`. Agrega memória/persona em `docs/evidence/memory-qualification-20261030T111437Z.json` e `docs/evidence/personality-qualification-20261030T111437Z.json`. Relatório comparativo/decisão: `docs/MODEL_SELECTION_REPORT.md`.
- O modelo passou **4/10 categorias** no último ensaio: contexto em conversa curta, operações de memória controladas pelo núcleo, continuidade após reinício do processo e triagem lexical básica de PT-BR. Falhou em raciocínio, problema aritmético, uso do modelo para ferramentas, planejamento sob restrições, personalidade e discordância fundamentada. Algumas execuções intermediárias variaram, inclusive acertando o cálculo; o último resultado v1.4 errou (`40 - 13 * 2 - 8 = 15`) e é o score reportado. Logo, nem essa amostra de seis prompts é consistente.
- Memória: gravações sintéticas exatas sobreviveram em processos separados (3/3); `memory_search` direto do núcleo acertou 9/9; conflitos Manaus/Belém foram preservados, `/correct` deixou Recife ativo e a correção sobreviveu ao reinício. O modelo chamou `remember_information` corretamente 1/3 vezes e `memory_search` 0/5. A gravação/correção/leitura determinística são evidência do **núcleo**, não da competência do LLM.
- Continuidade de preferência entre processos passou. Persona: 11/16 verificações lexicais em cinco turnos (triagem somente), desacordo sem evidência suficiente; qualidade humana continua reprovada/pendente. PT-BR passou apenas pelo marcador lexical, não por avaliação de fluência/qualidade; a resposta real ao prompt foi prolixa e precisa de revisão.
- Recursos medidos para as 15 chamadas da qualificação local: 1,039–21,278 s, mediana 3,581 s; pico RSS do grupo Ollama 1.305,1 MiB; CPU média 32,22% da máquina lógica de 16 CPUs; GPU/VRAM zero. Bateria textual final: 2,115–14,771 s, mediana 5,283 s. Amostra curta CPU, não representa carga térmica sustentada.
- O primeiro rubric de cálculo foi corrigido depois de detectar um falso positivo (`R$ 9` continha o dígito “6” em `R$ 26`). A v1.4 exige a expressão do saldo correto e tem regressão unitária. As versões iniciais de evidência foram preservadas; somente v1.4 é o resultado final citado.

### Privacidade e ambiente de execução

- Sem navegação de rede, chamadas a provedores externos, Groq, credenciais, downloads, gastos, hardware físico ou serviço exposto. Ollama foi iniciado manualmente em `127.0.0.1:11434` com `OLLAMA_NO_CLOUD=1`; os logs registraram somente requisições de loopback e o processo/listener foi encerrado após os ensaios. Não houve captura de pacotes, portanto a evidência é de configuração e logs do processo, não inspeção de tráfego da máquina.
- A auditoria do harness encontrou que a primeira execução exploratória do script antigo copiava todo o ambiente do processo para subprocessos locais. Não consultamos nem imprimimos nomes/valores de credenciais e nenhum provedor os usou, mas a herança era desnecessariamente ampla. Corrigido antes das evidências finais: `scripts/qualify-local-llm.py` e `scripts/benchmark-intelligence.py` agora passam somente uma lista explícita de variáveis de sistema/runtime e fixam o destino Ollama local/Cloud desligado. Os relatórios finais citados foram gerados depois dessa correção; relatórios exploratórios anteriores permanecem preservados e não são a referência final.

### Testes e continuidade

- `scripts/run-tests.ps1`: suíte completa **105/105 passou em 28,135 s** (CPython 3.11.9), incluindo cinco testes novos do rubric (diacríticos, exatidão, ordem/segurança de plano e verificação separada de PT-BR). A execução intermediária falhou nos exemplos de teste do rubric; os exemplos/termos foram alinhados e a execução completa subsequente passou.
- `git diff --check` e `py_compile` foram executados durante a alteração do harness. Não foi feito download, instalação, mudança em memória de usuário, commit, reset ou limpeza de dados.
- Próximo passo: manter 1.5B apenas como auxiliar, sem declarar modelo principal. Só avançar Qwen3 4B após margem de RAM suficiente e autorização de download; rodar v1.4 lado a lado e revisar manualmente conversas PT-BR. Candidatos Groq permanecem desativados, sem chamadas ou credenciais. Preservar estado Git atual sem commits.

## Continuação: núcleo de memória e diagnóstico de recursos — 2026-10-30

### Orquestração de memória

- O núcleo executa diretamente consulta, gravação explícita, correção e recall, sem depender de chamadas espontâneas de ferramentas pelo LLM. A busca local é somente leitura; uma consulta pessoal é respondida com registros SQLite e seus estados. Correções explícitas invalidam a versão corrente e preservam histórico/evidência; declarações novas contraditórias permanecem como conflito, sem correção implícita.
- A escrita natural exige forma explícita de gravação (`lembre/guarde/registre/salve... que`). Conversas casuais não viram memória. Afirmações pessoais estruturadas usam apenas conteúdo dado pelo usuário; frases não pessoais ficam como `declaração do usuário`, em vez de receber sujeito pessoal inferido. Fatos, preferências, hipóteses, inferências, opiniões e observações têm rótulos distintos e a busca mantém rótulos/estados visíveis.
- Corrigido um falso positivo no comando negativo: `não lembre/guarde/registre...` agora não grava. A consulta natural também reconhece “What did I tell you...”; intenções sobre elefantes/memória humana continuam sendo perguntas temáticas para o LLM.
- Testes focados de memória e ferramentas: **23/23 passaram**. Incluem providers doubles contadores para provar que ações explícitas não fazem chamada ao modelo, conteúdo explícito, negação de gravação, classificação, correção, ambiguidade sem mutação, conflitos e leitura após reabrir o mesmo SQLite. A inferência Ollama real nesta etapa serviu só à medição de hardware, não à avaliação de intenções.

### Avaliação de intenções e limitações

- Corpus fixo de 22 exemplos PT-BR/EN: `tests/fixtures/memory_intent_cases.json`; script reproduzível: `scripts/evaluate-memory-intents.py`; resultado: `docs/evidence/memory-intent-evaluation-2026-10-30.json`.
- Nesta fixture revisada: gravação explícita TP=6, FP=0, TN=16, FN=0; busca pessoal TP=5, FP=0, TN=17, FN=0; intenção de correção TP=3, FP=0, TN=19, FN=0; parsing de correção nos três pedidos TP=2, FP=0, TN=1, FN=0. A falha inicial na variante inglesa foi corrigida antes do relatório final.
- Esses números caracterizam os exemplos escritos/revisados para cobrir padrões conhecidos; não são acurácia geral de linguagem natural nem desempenho do LLM. Variações, contexto longo, ironia e negação fora dos padrões ainda podem falhar; interpretação aberta de ambiguidades não foi qualificada. Continuar pedindo clarificação sem gravação quando a correção não trouxer campo e valor exatos.

### Recursos de hardware e modelo carregado

- Evidência reproduzível: `scripts/diagnose-hardware.ps1` / `scripts/diagnose-hardware.py`; saída: `docs/evidence/hardware-resource-profile-2026-10-30.json`. Medições: 12 s em repouso, uma inferência local sintética e 5 s com o modelo residente. O servidor foi iniciado pelo script em `127.0.0.1:11434`, com `OLLAMA_NO_CLOUD=1` e ambiente mínimo; o modelo foi descarregado e o servidor iniciado pelo script foi encerrado. A porta ficou sem listener e não restaram processos Ollama/llama-server.
- Host: 16 CPUs lógicas e aproximadamente 11,35 GiB de RAM física. Em repouso: CPU média 4,53% (pico 16,6%); RAM disponível média 3.462,7 MiB, mínima 3.456,9 MiB. Maiores RSS: `ChatGPT.exe` 688,8 MiB, OneDrive 421,1 MiB, MsMpEng 382,3 MiB, WebView2 339,5/322,0 MiB, Explorer 325,5 MiB, WhatsApp 292,2 MiB e MemCompression 249,4 MiB. Nenhum processo foi encerrado.
- Carregado somente o modelo instalado `qwen2.5:1.5b`, em CPU, contexto 2048; não carregou o 7B nem baixou/carregou Qwen3. Uma soma sintética levou 3.222,7 ms (carga 1.921,6 ms; geração 697,8 ms; 16 tokens). Durante inferência, uma amostra registrou CPU total 18,3% e RAM disponível 3.129,6 MiB. Com o modelo residente, `llama-server.exe` chegou a 1.059,8 MiB RSS; nos 5 s seguintes a CPU média foi 3,1% e a RAM disponível mínima foi 2.367,8 MiB.
- Margem proposta: exigir RAM disponível antes da carga ≥ RSS de pico medido do próprio candidato + 2.048 MiB de reserva para Windows/aplicativos + 25% dessa RSS. Para repetir o 1.5B, isso equivale a pelo menos 3.372,8 MiB; a menor folga observada antes da carga excedeu o limite em apenas ~84 MiB. Essa margem é estreita e varia com processos do usuário. Não extrapolar a RSS do 1.5B para Qwen3 4B ou 7B; com ~3,4 GiB disponíveis, ambos permanecem sem carga.
- O maior consumidor persistente nesta amostra foi ChatGPT, seguido por OneDrive e Microsoft Defender. São retratos momentâneos, não perfil térmico ou de carga longa. Uma inferência sintética única não qualifica throughput sustentado.

### Próxima avaliação comparativa

- Plano em `docs/NEXT_MODEL_BENCHMARK_PLAN.md`. Reutiliza o benchmark fixo `tests/fixtures/intelligence_benchmark.json`, harness `scripts/benchmark-intelligence.py`, repetições, SQLite sintético, revisão humana cega e relatório de recursos por candidato.
- Comparadores preparados: `qwen2.5:1.5b` como controle reprovado, `qwen3:4b` como candidato ainda não obtido/executado, e `qwen2.5-coder:7b` como comparador local bloqueado pela RAM. Qwen3 requer autorização separada para baixar; esta missão não baixou modelos. Nenhum candidato está aprovado antes da execução local repetida e revisão humana.
- Groq permanece desativado: nenhuma credencial lida, nenhuma chamada externa, nenhuma memória/histórico transmitido. Não houve hardware físico nem serviço exposto.

### Validação total e continuidade

- `scripts/run-tests.ps1`: suíte completa **115/115 passou em 49,931 s** (CPython 3.11). A suíte cobre código determinístico local e doubles; não valida Qwen3, 7B, persona em conversa ao vivo ou inferência remota.
- Validação adicional: `py_compile` nos scripts novos e `json.tool` para as duas evidências. A primeira execução do diagnóstico parou antes de iniciar Ollama por faltar caminhos de sistema do Windows no ambiente mínimo; o script foi corrigido e a execução final completou. Não alterou nem encerrou processos de terceiros.
- Arquivos desta continuação: `src/aethel/agent.py`, `tests/test_memory_orchestration.py`, `tests/fixtures/memory_intent_cases.json`, `scripts/evaluate-memory-intents.py`, `scripts/diagnose-hardware.py`, `scripts/diagnose-hardware.ps1`, `docs/NEXT_MODEL_BENCHMARK_PLAN.md`, as duas evidências JSON e este registro.

### Estado seguinte

O núcleo de memória passou testes locais sem dependência de tool calling espontâneo, mas o resultado perfeito da fixture intencional não qualifica linguagem aberta. Nenhum modelo foi aprovado como principal. Antes de benchmark maior, repetir o perfil de hardware e exigir margem própria do candidato; a RAM atual não sustenta com folga Qwen3 4B ou Qwen2.5-Coder 7B conforme o portão conservador. Manter Groq desligado e memória local. Demais lacunas seguem em `docs/NEXT_STEPS.md` (sandbox OS, voz real, detecção semântica, Android real e ROS 2/simulação integrada).

## Continuação: robustez da memória em linguagem natural — 2026-10-30

### Escopo e separação dos conjuntos

- Lido integralmente o estado registrado acima e auditados a implementação atual de `src/aethel/agent.py`, a bateria de desenvolvimento, seus relatórios iterativos, o harness core/live, os testes de memória/ferramentas e o estado local do Ollama. A bateria anterior de 22 frases já era descrita como corpus revisado, não evidência de linguagem aberta.
- A fixture `tests/fixtures/memory_robustness_development.json` manteve 40 casos. Repetição final: 40/40 ações exatas; mutação TP=16, FP=0, TN=24, FN=0; esclarecimento TP=12, FP=0, TN=28, FN=0; recall TP=4, FP=0, TN=36, FN=0. Isso mede uma amostra escrita para desenvolvimento e não estima desempenho geral.
- Criada a fixture independente `tests/fixtures/memory_robustness_validation.json`, congelada antes da execução, com 30 mensagens novas e dados fictícios. Inclui linguagem indireta/coloquial, erros, opt-out, hipóteses, ficção, terceiros, recall, correção, contradição, ambiguidade, correferência e intenções compostas. Nenhuma regra ou prompt foi alterado depois de observar o resultado final.

### Resultado do holdout congelado

- Evidência do núcleo: `docs/evidence/memory-robustness-validation-core.json`. Harness `scripts/evaluate-memory-robustness.py`; uma base SQLite temporária isolada por caso; AethelAgent real e núcleo determinístico; sem provider, sem rede e sem banco do usuário. SHA-256 do corpus: `03F40C3A1CE6FF9EB86851958186AA8912C6707949695EBC19FBDCD8F9BE6C35`.
- Acurácia de ação exata: **16/30 (53,3%)**, portanto o critério de aprovação não foi atingido. Houve 14 casos divergentes. Para qualquer mutação de memória: TP=3, FP=1, TN=19, FN=7; precisão=0,75, revocação=0,30, F1=0,429. Para pedido de esclarecimento: TP=4, FP=0, TN=20, FN=6; precisão=1,00, revocação=0,40, F1=0,571. Para recall: TP=2, FP=0, TN=28, FN=0; precisão/ revocação=1,00 em apenas dois casos positivos.
- O falso positivo crítico foi `val_ambiguous_subject`: “Guarda que ela prefere viajar de trem” virou registro `fact` com valor “ela prefere viajar de trem” e origem `explicit natural-language user request`, apesar do referente ser terceiro/ambíguo. Outros erros: não gravar formulações novas de gravação indireta, hipóteses e opinião explícitas; não reconhecer correção com “retifica”; classificar contradição como gravação comum; e não pedir esclarecimento para terceiro, sujeito ambíguo, recall vago, pedido de gravação deíctico e mensagens com vários fatos/operações. Não ajustar regras com base neste holdout; o próximo desenvolvimento deve usar exemplos próprios e uma validação futura ainda não vista.
- Os casos de opt-out deste holdout não produziram mutações. A bateria de desenvolvimento também confirma opt-out ausente de eventos/checkpoint. Isso não neutraliza o falso positivo de atribuição a terceiro nem qualifica segurança geral.

### Integração com LLM local e recursos

- A avaliação com Ollama real **não foi executada**. O preflight registrou 3.205,0 MiB de RAM disponível, abaixo do limite conservador de 3.372,8 MiB previamente medido para carregar somente o `qwen2.5:1.5b` instalado. O modelo não foi iniciado; nenhum processo foi encerrado. Não havia listener em 127.0.0.1:11434 nem processo `ollama.exe`/`llama-server.exe` no instante do registro.
- `docs/evidence/memory-robustness-validation-live-preflight.json` registra `blocked_before_model_start`, zero chamadas e nenhuma integração executada. O harness preparado `scripts/evaluate-memory-robustness-live.py` distingue o núcleo de uma proposta sombra do LLM, mas não há evidência real desta missão: não afirmar integração real, resultado do Qwen, nem competência do modelo. Provider doubles e harness determinístico não substituem essa integração.
- Sem Groq/provedor externo, credenciais, downloads, transmissão de memória/histórico, alteração de memória real ou hardware físico. O modelo local não recebeu a fixture nesta etapa.

### Suíte e continuidade

- `scripts/run-tests.ps1`: suíte completa **120/120 passou em 31,263 s**, CPython 3.11.9. Testes focados de memória/ferramentas: 28/28. Harnesses compilaram com `py_compile`; `git diff --check` passou antes da documentação.
- Artefatos finais: `tests/fixtures/memory_robustness_validation.json`, `docs/evidence/memory-robustness-validation-core.json` e `docs/evidence/memory-robustness-validation-live-preflight.json`. O relatório final de desenvolvimento foi repetido em `docs/evidence/memory-robustness-development-final.json`; relatórios exploratórios foram preservados.
- **Decisão:** a orquestração não está aprovada para variedade de linguagem natural. O resultado perfeito no corpus conhecido não generalizou; houve falsos negativos e um falso positivo de origem que gravou no SQLite sintético. A avaliação real do LLM está pendente por RAM insuficiente. Antes de nova validação, ampliar desenvolvimento com frases novas, corrigir intenção ambígua/atribuição a terceiros somente nesse desenvolvimento e revisar as alterações sem reutilizar este holdout como alvo de ajuste. Depois, congelar outro holdout; executar integração real apenas quando a margem prévia de RAM satisfizer o limite e a privacidade continuar garantida.
