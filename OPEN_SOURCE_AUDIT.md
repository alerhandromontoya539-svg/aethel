# OPEN_SOURCE_AUDIT.md

## 1. Resumo Executivo
Esta auditoria investigou o ecossistema open-source de 2026 para identificar componentes capazes de acelerar o desenvolvimento da Aethel. O cenário atual é dominado pela convergência para o **Model Context Protocol (MCP)** e pela maturidade de soluções **local-first**. Aethel possui um núcleo de memória determinística robusto, mas pode ganhar escala significativa ao adotar padrões de integração Android/Robótica e motores de voz otimizados que surgiram recentemente. A recomendação principal é a transição para uma arquitetura baseada em MCP para ferramentas e a adoção de memórias baseadas em "Method of Loci" para aumentar a precisão de recuperação sem depender exclusivamente de LLMs.

## 2. Projetos Encontrados e Repositórios

### Memória e RAG
- **MemPalace** (`https://github.com/milla-jovovich/mempalace`): Memória local verbatim com hierarquia espacial.
- **agentmemory** (`https://github.com/rohitg00/agentmemory`): Captura de memória com zero intervenção via hooks.
- **Dakera** (`https://github.com/dakera-ai/dakera`): Servidor de memória em Rust com alta precisão temporal.
- **Letta (MemGPT)** (`https://github.com/letta-ai/letta`): Gerenciamento de contexto inspirado em SO.

### Voz e Comunicação
- **OpenSpeechAPI** (`https://github.com/wingsfly/OpenSpeechAPI`): Interface unificada para STT/TTS (Whisper, Kokoro, Piper).
- **Kokoro TTS** (`https://github.com/hexgrad/kokoro`): TTS ultra-rápido para CPU.
- **Faster-Whisper** (`https://github.com/SYSTRAN/faster-whisper`): Implementação otimizada do Whisper.

### Android e Interfaces
- **Termux-MCP** (`https://github.com/termuxgpt/termux-mcp`): Servidor MCP para controle de Android via Termux.
- **Tasker MCP Server** (`https://github.com/dceluis/tasker-mcp`): Automação Android via Tasker e MCP.

### Robótica e Hardware
- **AgenticROS / ROSClaw** (`https://github.com/agenticros/agenticros`): Ponte entre agentes autônomos e ROS 2.
- **rosaOS** (`https://rosaos.ai`): Sistema operacional agente para具身智能 (Embodied AI).

## 3. Comparação Técnica

| Recurso | Aethel (Atual) | Candidato Open-Source | Vantagem do Candidato |
| :--- | :--- | :--- | :--- |
| **Memória** | SQLite Temporal Determinístico | **MemPalace** | Recall de 96.6%, organização espacial (Loci). |
| **Voz (TTS)** | Interface Mock (Piper/Whisper) | **Kokoro** | Velocidade em CPU e naturalidade superior. |
| **Android** | PWA/API Local básica | **Termux-MCP** | 120+ ferramentas nativas (SMS, sensores, etc). |
| **Robótica** | Contrato ROS 2 (Simulado) | **AgenticROS** | Integração testada com rclpy e Nav2. |
| **Tooling** | Custom JSON-RPC | **MCP (Standard)** | Ecossistema vasto de ferramentas plug-and-play. |

## 4. Licenças
A maioria dos projetos selecionados utiliza licenças permissivas (**MIT** ou **Apache 2.0**), o que é compatível com a natureza da Aethel. 
- **MemPalace:** MIT.
- **Termux-MCP:** MIT.
- **OpenSpeechAPI:** MIT/Apache.
- **Letta:** Apache 2.0.
- **Dakera:** Apache 2.0 (Open-core).

## 5. Compatibilidade com a Aethel
- **Windows 11:** Todos os projetos de memória e voz rodam nativamente ou via WSL2/Docker. Kokoro e Piper são excelentes para o hardware local da Aethel.
- **Python:** Aethel é 100% Python. MemPalace, OpenSpeechAPI e Letta possuem SDKs Python maduros.
- **Offline:** MemPalace e Kokoro são projetados especificamente para operação zero-cloud, alinhando-se à identidade da Aethel.

## 6. Possíveis Substituições e Adaptações
- **SUBSTITUIR:** O pipeline de voz atual pelo **OpenSpeechAPI**. Ele simplifica a gestão de múltiplos backends (Whisper/Kokoro) e reduz o código boilerplate em `voice_pipeline.py`.
- **ADAPTAR:** Integrar o **MemPalace** como uma camada de "Memória de Longo Prazo" (Archival Storage), mantendo o SQLite atual da Aethel para "Memória de Curto Prazo/Epistêmica" determinística.
- **APROVEITAR:** Usar o **Termux-MCP** para a interface Android, evitando desenvolver drivers manuais para cada função do telefone.

## 7. Componentes que devem permanecer próprios
- **Personalidade e Identidade:** O motor de personalidade da Aethel (`personality.py`) e sua constituição devem ser preservados para manter a voz única da agente.
- **Análise Semântica Determinística:** A lógica de `agent.py` para distinguir sujeito/intenção/autorização é um diferencial de segurança da Aethel e não deve ser substituída por summarizers genéricos que perdem nuance.
- **Roteador de Privacidade:** O controle granular de o que vai para nuvem vs. local (`model_router.py`) deve permanecer sob controle total do núcleo da Aethel.

## 8. Arquitetura Híbrida Recomendada

Propõe-se uma arquitetura baseada em **MCP (Model Context Protocol)** como barramento central de ferramentas:

1. **Núcleo Aethel (Orquestrador):** Mantém a personalidade, análise de intenção e segurança.
2. **Barramento MCP:** Conecta o núcleo a "Palácios de Memória" (MemPalace), "Corpo Android" (Termux-MCP) e "Corpo Robótico" (AgenticROS).
3. **Camada de Percepção:** Utiliza modelos locais otimizados via OpenSpeechAPI para voz e OpenCV/YOLO para visão.

## 9. Ordem de Integração
1. **Fase 1 (Voz):** Substituir mocks de voz por OpenSpeechAPI + Kokoro (Ganho imediato de interação).
2. **Fase 2 (Android):** Implementar cliente MCP na Aethel para conectar ao Termux-MCP (Expansão para mobile).
3. **Fase 3 (Memória):** Adicionar MemPalace como backend de recall histórico (Melhoria de inteligência).
4. **Fase 4 (Robótica):** Ativar bridge ROS 2 via AgenticROS.

## 10. Riscos e Dificuldades
- **Fragmentação de MCP:** Embora seja um padrão, diferentes servidores MCP podem ter qualidades variadas de documentação.
- **Latência:** A orquestração de múltiplos serviços locais pode pressionar a CPU/RAM se não for gerida com a fila assíncrona da Aethel.
- **Sandboxing:** A integração com ferramentas externas (Android/Shell) exige a conclusão do Pillar 5 (Sandbox) para evitar execução de comandos maliciosos gerados por modelos menores.

## Ranking Top 10 Projetos Promissores

1.  **MemPalace:** Melhor precisão de memória local verbatim.
2.  **Termux-MCP:** Solução definitiva para controle Android.
3.  **Kokoro TTS:** Voz humana ultra-rápida sem GPU.
4.  **OpenSpeechAPI:** Gestão simplificada de STT/TTS.
5.  **AgenticROS:** Padrão para具身智能 (Embodied AI).
6.  **agentmemory:** Monitoramento passivo de aprendizado.
7.  **Dakera:** Memória Rust de alta performance.
8.  **Letta:** Gestão avançada de janelas de contexto.
9.  **rosaOS:** Referência para arquitetura de kernel agente.
10. **Faster-Whisper:** O padrão ouro para STT local.
