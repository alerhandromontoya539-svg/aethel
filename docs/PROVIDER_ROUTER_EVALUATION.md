# Roteador de modelos Ollama/Groq

## Implementado nesta etapa

- `ModelRouter` classifica solicitações em simples, padrão ou complexas. O contrato de geração segue independente de fornecedor; `complete()` e `stream()` são capacidades opcionais preservadas pelo adaptador local.
- Ollama é sempre local, inclusive em solicitações simples/padrão. Uma solicitação complexa só pode selecionar outro provedor quando o roteador foi habilitado explicitamente, recebeu um adaptador injetado e a chamada pública recebeu consentimento explícito.
- Chamadas normais de `AethelAgent` carregam instruções de identidade e podem incluir histórico, memórias e esquemas de ferramenta. O roteador fixa esse caminho no provedor local mesmo quando um provedor remoto está configurado/habilitado.
- Groq não é instanciado na CLI. Nenhuma credencial é lida, nenhuma variável de ambiente consultada, nenhum fallback automático criado e nenhuma chamada externa feita. O adaptador existente continua exigindo a chave explicitamente passada por um chamador autorizado.
- `generate_public()` é a única rota remota: recebe apenas um prompt, sem system prompt, memória, histórico ou ferramentas. A unidade falsa verifica seleção e execução remota sob consentimento; a evidência real desta etapa cobre apenas Ollama.
- `scripts/validate-model-router.py` exercita uma seleção real e uma geração pelo Ollama local. `docs/evidence/model-router-ollama-2026-10-30.json` conserva o resultado.

## Estado de validação

`tests/test_model_router.py` cobre níveis de complexidade, seleção local/remota, consentimento por chamada, contexto privado, ferramentas e provedor indisponível. `tests/test_integrations.py` e `tests/test_async_jobs.py` cobrem SSE local, timeout, cancelamento e endpoints assíncronos autenticados em servidores de teste loopback. Os testes de roteador usam fakes; não são evidência de execução Groq.

**O roteador híbrido permanece incompleto:** falta validação real de seleção e execução de um provedor remoto. Ela não foi feita porque a autorização de credenciais, dados e gastos continua ausente. A pesquisa comparativa dos candidatos está em [`MODEL_ROUTER_RESEARCH.md`](MODEL_ROUTER_RESEARCH.md).
