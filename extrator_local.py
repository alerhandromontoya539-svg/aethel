"""Extrator local por regras - modo offline DE VERDADE.

Sem LLM, este extrator gera Proposta com origem LITERAL a partir de padroes
deterministicos em portugues. So biblioteca padrao.
"""
from __future__ import annotations
import re
from nucleo import Proposta, Tipo

REGRAS = [
    (Tipo.FATO, 0.95, re.compile(r"\b(?:eu\s+)?(moro|vivo)\s+(?:em|no|na)\s+([\wÀ-ÿ'’\s]{2,40})", re.I)),
    (Tipo.FATO, 0.90, re.compile(r"\b(?:eu\s+)?sou\s+de\s+([\wÀ-ÿ'’\s]{2,40})", re.I)),
    (Tipo.FATO, 0.92, re.compile(r"\b(?:eu\s+)?trabalho\s+(?:em|no|na|como)\s+([\wÀ-ÿ'’\s]{2,40})", re.I)),
    (Tipo.FATO, 0.95, re.compile(r"\b(?:eu\s+)?tenho\s+(\d{1,2})\s*anos\b", re.I)),
    (Tipo.FATO, 0.90, re.compile(r"\bme\s+chamo\s+([\wÀ-ÿ'’\s]{2,40})", re.I)),
    (Tipo.PREFERENCIA, 0.95, re.compile(r"\b(?:eu\s+)?(gosto|adoro|amo)\s+de\s+([\wÀ-ÿ'’\s]{2,40})", re.I)),
    (Tipo.PREFERENCIA, 0.93, re.compile(r"\b(?:eu\s+)?prefiro\s+([\wÀ-ÿ'’\s]{2,40})", re.I)),
    (Tipo.PREFERENCIA, 0.93, re.compile(r"\b(?:eu\s+)?(odeio|detesto|não gosto de)\s+([\wÀ-ÿ'’\s]{2,40})", re.I)),
    (Tipo.TERCEIRO, 0.90, re.compile(r"\b(minha|meu)\s+(\w+)\s+(mora|trabalha|gosta|tem|é)\s+(?:em|no|na|de|com)?\s*([\wÀ-ÿ'’\s]{2,40})", re.I)),
]

INCERTO = re.compile(r"\b(talvez|acho que|ser[áa] que|n[ãa]o sei se|quem sabe|pode ser que|se eu)\b", re.I)
OPINATIVO = re.compile(r"\b(eu acho|na minha opini[ãa]o|para mim|melhor seria|acho que)\b", re.I)

def _limpar(trecho: str) -> str:
    return re.sub(r"\s{2,}", " ", trecho).strip(" .,!?;:")

def extrair_local(mensagem: str) -> Proposta | None:
    """Devolve UMA Proposta com origem literal, ou None se nao houver nada pessoal."""
    if not mensagem or not mensagem.strip():
        return None
    texto = mensagem.strip()
    for tipo, conf, rx in REGRAS:
        m = rx.search(texto)
        if not m:
            continue
        grupo = m.group(0).strip()
        conteudo = _limpar(grupo)
        if not conteudo or len(conteudo) < 4:
            continue
        if INCERTO.search(texto):
            tipo, conf = Tipo.HIPOTESE, min(conf, 0.80)
        elif OPINATIVO.search(texto) and tipo is Tipo.FATO:
            tipo, conf = Tipo.OPINIAO, min(conf, 0.75)
        return Proposta(tipo, conteudo, grupo, conf, "indefinido")
    return None
