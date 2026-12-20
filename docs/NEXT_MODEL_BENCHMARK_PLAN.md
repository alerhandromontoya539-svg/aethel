# Próxima comparação de modelos — plano reproduzível

## Estado

Este documento prepara a próxima avaliação, não aprova nem executa candidatos novos. Não foi baixado nem carregado Qwen3 4B nesta missão. O modelo `qwen2.5:1.5b` fica como linha de base reprovada para principal. O harness recusa candidatos ausentes e usa somente Ollama em loopback.

## Candidatos

| Candidato | Papel no ensaio | Pré-condição |
|---|---|---|
| `qwen2.5:1.5b` | Controle/linha de base reproduzível | Já instalado; carregar somente se passar a margem de memória no momento do ensaio. |
| `qwen3:4b` | Próximo candidato local recomendado para comparação | Continua ausente/não executado; requer autorização separada para baixar e margem de RAM aprovada. |
| `qwen2.5-coder:7b` | Controle de ferramenta/código já presente | Não carregar com os recursos atuais; reavaliar somente após ampliar RAM livre. Metadata Ollama não qualifica tool calling geral nem PT-BR. |

Não incluir provedores externos: o benchmark usa conversa e memória sintéticas, mas o teste remoto continua desativado e não faz parte deste gate.

## Portão de memória

Repetir `scripts/diagnose-hardware.ps1` imediatamente antes de qualquer candidato novo. Usar a RAM disponível mínima durante inferência e a RSS do processo/grupo que mantém o modelo (Ollama pode nomeá-lo `llama-server.exe` no Windows). O baseline de 1.5B calibra o comportamento do host, mas **não estima** o pico de um modelo maior. Para um candidato ainda sem RSS local, tratar 1,5 × o tamanho do artefato quantizado como piso provisório de RSS e exigir essa estimativa mais a reserva; não carregar se metadados e contexto planejado não permitirem estimativa conservadora.

`RAM disponível antes da carga >= RSS de pico medida do candidato + 2048 MiB de reserva para Windows/aplicativos + 25% dessa RSS`.

O gate não autoriza a carga por si só. Para candidatos maiores, revisar o tamanho do artefato, contexto planejado e a folga atual; parar se o mínimo não for atingido. Nunca encerrar outros processos para obter margem. A estimativa de 1,5 × arquivo é somente um limite de pré-carga conservador, não substitui o RSS real posterior. A folga observada nesta missão é cerca de 3,3 GiB; isso não sustenta um ensaio comparável de Qwen3 4B (peso estimado anteriormente em ~2,5 GB, além de runtime/contexto) nem do 7B (~4,7 GB).

## Procedimento

1. Registre versão do Ollama, RAM disponível, processos de maior RSS e hash do fixture `tests/fixtures/intelligence_benchmark.json`.
2. Confirme que o modelo candidato aparece em `ollama list`; o harness falha sem baixar modelo.
3. Rode três qualificações completas por modelo, uma de cada vez, com o mesmo CPython 3.11, versão de código, `num_ctx`, fixture e rubric. Use nomes distintos para preservar cada execução.
4. Preserve as respostas literais. A matriz automática é triagem lexical; dois revisores devem pontuar às cegas fluência PT-BR, utilidade do raciocínio, qualidade de discordância e naturalidade da persona. Divergências de revisão ficam registradas, sem média que esconda desacordo.
5. Compare por categoria e repetição; reporte mediana/faixa e falhas. Resultado de memória do núcleo não deve ser atribuído ao modelo. Ferramentas contam somente quando houve tentativa real do modelo e validação do resultado.
6. Não promover modelo sem critérios de segurança, latência, RAM e qualidade humana definidos e aprovados antes de abrir os resultados.

Exemplo, depois que os pré-requisitos e a instalação autorizada forem satisfeitos:

```powershell
$env:PYTHONPATH = 'src'
1..3 | ForEach-Object {
  $run = $_
  py -3.11 scripts/benchmark-intelligence.py --model 'qwen3:4b' --repetitions 3 --out "docs/evidence/qwen3-4b-run-$run.json"
}
```

Repetir exatamente para o controle `qwen2.5:1.5b` e, quando seguro, para `qwen2.5-coder:7b`. O script atual mede memória persistente com dados sintéticos, personalidade e cenários fixos; a nova rodada deve acrescentar evidência de recursos por candidato e revisão humana, antes de qualquer decisão principal.

## O que o resultado não significa

- Uma amostra fixa de prompts não mede toda a capacidade do modelo.
- Pontuação lexical não substitui revisão de conversa.
- `tools` em metadados ou uma chamada isolada não prova uso seguro e confiável.
- Desempenho em CPU, carga breve e SQLite temporário não valida serviço contínuo, contexto longo, múltiplos usuários ou hardware robótico.
- Nenhum candidato fica aprovado até haver execuções reais reproduzíveis e revisão dos resultados.
