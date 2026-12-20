# Seleção do modelo principal — auditoria de 2026-10-30

## Decisão

**Nenhum modelo está qualificado para ser a inteligência principal da Aethel.** O `qwen2.5:1.5b` é o único candidato que foi executado nesta avaliação. Ele permanece útil como auxiliar local para respostas estreitas, mas falha nos requisitos de ferramentas e personalidade. O roteador, a memória SQLite e as políticas locais continuam sendo a autoridade sobre privacidade e memória.

O próximo candidato local a avaliar é **Qwen3 4B**, condicionado a memória física com folga suficiente e a autorização separada para obter o peso. Esta é uma prioridade de teste baseada na pesquisa de fornecedor registrada anteriormente, não uma recomendação de produção nem resultado medido. O Qwen2.5 Coder 7B já está instalado, mas não foi carregado: há 3,05 GiB livres no inventário desta sessão, contra 4,7 GB de arquivo, antes do custo de execução e contexto. Não é seguro inferi-lo nesta máquina agora.

## Ranking por prontidão de evidência

| Posição | Modelo/rota | O que foi medido | Estado da decisão |
|---|---|---|---|
| 1 | `qwen2.5:1.5b` local | Inferência CPU real, 3 repetições de operações de memória, correção/reinício, personalidade multi-turno e bateria de seleção v1.4. Resultados em `docs/evidence/model-selection-qwen2.5-1.5b-final-v1.4-2026-10-30.json`. | Único executável com evidência recente; **reprovado como principal**, manter apenas como auxiliar/fallback estreito. |
| 2 | `qwen3:4b` local | Nenhuma inferência. Pesquisa prévia em `MODEL_ROUTER_RESEARCH.md` registra as alegações de raciocínio, ferramentas, idiomas, contexto de 256K e arquivo de 2,5 GB da ficha Ollama. | Próximo candidato para um teste controlado se houver RAM e autorização para baixar. Licença não conferida offline nesta missão. |
| 3 | `qwen2.5-coder:7b` local | Está no disco (4,7 GB); metadados locais: 7,6B, Q4_K_M, contexto 32K, capability `tools`, tag de idioma `[en]`, licença Apache-2.0. Não houve inferência. | Não classificar sua qualidade. Não carregar com a folga atual; o rótulo `tools` não comprova uso confiável, e `[en]` não é avaliação de português. |
| 4 | `qwen/qwen3.8-27b` via Groq | Apenas alegações registradas na pesquisa anterior; sem seleção real, chamada, latência, custo ou teste PT-BR da Aethel. | Hipótese remota para comparação futura; integração permanece desativada e sem credenciais. Licença não verificada nesta sessão. |
| 5 | `openai/gpt-oss-20b` via Groq | Apenas métricas/alegações de fornecedor registradas na pesquisa anterior; sem execução Aethel ou latência ponta a ponta. | Hipótese remota, não escolha atual. Licença não verificada nesta sessão. |

As posições 2–5 são um ranking de **prontidão para investigação**, não de capacidade comprovada. Nenhum provedor externo foi chamado. Os números de benchmarks/throughput dos dois candidatos Groq no documento de pesquisa são alegações do fornecedor, não comparáveis às medições de CPU local.

## Comparação técnica

| Critério | Qwen2.5 1.5B | Qwen2.5 Coder 7B | Qwen3 4B | Groq Qwen3.8 27B | Groq GPT-OSS 20B |
|---|---|---|---|---|---|
| Raciocínio na Aethel | Medido na nova bateria; consultar resultados. Baixa capacidade geral já demonstrada por falhas em conversa e ferramentas. | Não medido. | Não medido; ficha pré-consultada anuncia raciocínio. | Não medido; alegação de fornecedor. | Não medido; alegação de fornecedor. |
| Ferramentas | `remember_information` anterior: 2/3; `memory_search`: 0/5. A bateria repetida atual atualiza esses valores. | Metadata local diz `tools`; comportamento desconhecido. | Capacidade declarada pela família; comportamento nos schemas Aethel desconhecido. | Tool calling/parallelização anunciados pelo fornecedor; sem teste. | Tool calling/JSON anunciados; sem teste. |
| Português brasileiro | Conversas reais medidas; respostas inconsistentes. Indicadores lexicais são somente triagem. | Desconhecido; metadata do pacote traz `[en]`, não prova ausência nem qualidade em PT-BR. | Sem teste PT-BR; alegação multilíngue pré-consultada. | Sem teste PT-BR; ficha anterior anuncia multilingual. | Sem score PT-BR específico registrado. |
| Conversa longa e contexto | Contexto configurado em 4096 tokens durante a nova bateria. Consistência de longo prazo não aprovada. | Janela anunciada nos metadados locais: 32768; consistência não medida. | Ficha anterior anunciava 256K; consistência não medida. | Não medida nesta aplicação. | Não medida nesta aplicação. |
| Personalidade/argumentação | Conversa real reprova critérios de personalidade e desacordo; conferir JSON. | Não medido. | Não medido. | Não medido. | Não medido. |
| Latência / recursos | Medidos no host abaixo; CPU, sem VRAM. | Não medidos; não carregado. | Estimativa de RAM não suficiente para afirmar execução segura; latência desconhecida. | Throughput anunciado não é latência ponta a ponta; sem custo/chamada. | Throughput anunciado não é latência ponta a ponta; sem custo/chamada. |
| Execução/licença | Local, Q4_K_M, Apache-2.0 confirmado pela metadata local do Ollama. | Local, Q4_K_M, Apache-2.0 confirmado pela metadata local. | Execução local é a opção descrita na pesquisa anterior; licença não verificada nesta sessão. | Serviço externo Groq; licença do peso/modelo não verificada nesta sessão. | Serviço externo Groq; licença do peso/modelo não verificada nesta sessão. |

## Resultados e recursos

O JSON de evidência agrega a bateria fixa de dez categorias. O harness reaproveita os scripts existentes para memória e personalidade e grava sub-relatórios com timestamp; os dados usam fatos sintéticos em SQLite temporário. **4/10 categorias passaram** no último ensaio: compreensão do contexto dentro de uma conversa, correção de memória pelo núcleo, continuidade após reinício e um teste lexical básico de PT-BR. Falharam raciocínio lógico, cálculo, uso de ferramentas pelo modelo, planejamento sob restrições, personalidade e desacordo fundamentado. A variabilidade entre execuções também é material: uma execução intermediária acertou o cálculo, mas a final respondeu `40 - 13 * 2 - 8 = 15`; o resultado final usa o rubric v1.4, que exige “sobram R$ 6” e foi unit-testado contra esse falso positivo. O score de PT-BR indica apenas marcadores linguísticos: a qualidade textual ainda precisa de revisão humana. O relatório não aprova o modelo.

As medidas de recurso são da amostra curta de inferência em CPU neste Ryzen 7 5700U, 11,35 GiB RAM visível, sem VRAM. A RAM livre estava em 3,3 GiB ao iniciar o servidor e caiu durante a geração; Ollama reportou 1,2 GB para o processo do modelo. Nas 15 chamadas da qualificação de memória, latência 1,039–21,278 s (mediana 3,581 s), pico RSS do grupo Ollama 1.305,1 MiB e CPU média 32,22% da capacidade lógica do host. Na bateria final de conversa, a faixa foi 2,115–14,771 s, mediana 5,283 s. Estes números não são teste térmico sustentado nem medida estável de tokens/s.

## Personalidade persistente

Os registros persistentes e preferências continuam no núcleo SQLite e sobrevivem à troca/reabertura coberta pelos testes. A expressão do modelo não corresponde à identidade esperada de forma estável: a amostra salva contém empatia genérica, desacordo incompleto, invenções contextuais e piada não atendida. Humor e confiança devem surgir de respostas pertinentes, não de bordões repetidos; o rubric lexical não mede espontaneidade ou qualidade literária. Revisão humana das transcrições continua necessária.

## Limites desta auditoria

- Nenhuma busca de rede, chamada externa, credencial, ativação Groq, download ou gasto foi realizado nesta missão. Ollama foi executado com `OLLAMA_NO_CLOUD=1`, ligado somente a `127.0.0.1`, e encerrado após as medições.
- As URLs oficiais e claims de fornecedores em `MODEL_ROUTER_RESEARCH.md` foram consultados anteriormente. Sem rede agora, versões, disponibilidade, licenças dos candidatos não instalados e especificações comerciais não foram revalidadas; campos não suportados localmente ficam explicitamente desconhecidos.
- Não foi carregado o Qwen Coder 7B; não se extrapolam qualidade ou latência a partir de tamanho e metadata.
- Uma resposta lexicalmente correta em poucos prompts não qualifica raciocínio geral, personalidade ou segurança operacional.

## Próximas etapas

1. Manter memória e gravação/correção sob controle do núcleo local; não depender do modelo para buscar fatos. A bateria final repetiu gravação/leitura entre subprocessos e consulta/correção por SQLite com resultados exatos, enquanto o modelo continuou falhando em `memory_search` (0/5) e só chamou `remember_information` em 1/3 tentativas.
2. Aumentar a RAM disponível antes de inferir qualquer candidato acima do 1.5B.
3. Quando autorizado, verificar versão, licença, quantização, procedência e requisitos do Qwen3 4B; obter o modelo somente após a margem de RAM ser confirmada.
4. Rodar o mesmo harness e as mesmas conversas no candidato novo, com prompts sintéticos e avaliação humana cega lado a lado.
5. Só então escolher um principal. Para teste remoto futuro, requer autorização específica para provedor, dados sintéticos exatos, credencial e teto de gasto; não enviar histórico ou memória.
