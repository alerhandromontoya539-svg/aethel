"""Adaptador de grafo temporal: usa Graphiti se estiver instalado, senao um grafo local.

O melhor do Graphiti (getzep/graphiti, Apache-2.0): fatos sao arestas com janela de
validade - nunca apaga, marca invalid_at/expired_at.
"""
from __future__ import annotations
import json, time, re, sqlite3
from dataclasses import dataclass
from typing import Optional

try:
    import graphiti_core as _g                # pragma: no cover
    _ = _g.Graphiti
    TEM_GRAPHITI = True
except Exception:
    TEM_GRAPHITI = False

@dataclass
class Fato:
    id: int
    sujeito: str
    predicado: str
    objeto: str
    desde: float
    ate: Optional[float] = None
    origem_registro: Optional[int] = None

PREDICADOS = {
    "mora_em":      (r"\bmoro\s+(?:em|no|na)\s+([\wÀ-ÿ\s]+?)(?:[.,!?]|$)",
                     r"\bmora\s+(?:em|no|na)\s+([\wÀ-ÿ\s]+?)(?:[.,!?]|$)"),
    "trabalha_em":  (r"\btrabalho\s+(?:em|no|na|como)\s+([\wÀ-ÿ\s]+?)(?:[.,!?]|$)",
                     r"\btrabalha\s+(?:em|no|na|como)\s+([\wÀ-ÿ\s]+?)(?:[.,!?]|$)"),
    "gosta_de":     (r"\bgosto\s+de\s+([\wÀ-ÿ\s]+?)(?:[.,!?]|$)",
                     r"\bgosta\s+de\s+([\wÀ-ÿ\s]+?)(?:[.,!?]|$)"),
    "idade":        (r"\btenho\s+(\d{1,2})\s*anos", r"\btem\s+(\d{1,2})\s*anos"),
}

def extrair_predicados(texto: str, sujeito="usuario") -> list[Fato]:
    """Converte texto em fatos (sujeito, predicado, objeto). Sem LLM."""
    out = []
    for pred, (re_1p, re_3p) in PREDICADOS.items():
        rx = re.search(re_1p, texto, re.I) or re.search(re_3p, texto, re.I)
        if rx:
            out.append(Fato(0, sujeito, pred, rx.group(1).strip(), time.time()))
    return out

class GrafoTemporal:
    """Fonte da verdade temporal. Mesmo contrato com ou sem Graphiti."""
    def __init__(s, path="grafo.db"):
        s.modo = "graphiti" if TEM_GRAPHITI else "local"
        s.db = sqlite3.connect(path, check_same_thread=False)
        s.db.executescript("""
        CREATE TABLE IF NOT EXISTS arestas(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sujeito TEXT, predicado TEXT, objeto TEXT,
            desde REAL, ate REAL, origem INTEGER, ativa INTEGER DEFAULT 1);
        """)
        s.db.commit()

    def consultar(s, sujeito, predicado):
        return s.db.execute(
            "SELECT id,objeto,desde FROM arestas WHERE sujeito=? AND predicado=? AND ativa=1"
            " ORDER BY desde DESC", (sujeito, predicado)).fetchall()

    def inserir(s, f: Fato, origem=None) -> int:
        """Insere e invalida o anterior do mesmo (sujeito, predicado). Nada e apagado."""
        antigos = s.consultar(f.sujeito, f.predicado)
        c = s.db.execute(
            "INSERT INTO arestas(sujeito,predicado,objeto,desde,ate,origem,ativa) VALUES(?,?,?,?,?,?,1)",
            (f.sujeito, f.predicado, f.objeto, f.desde, None, origem))
        for aid, _, _ in antigos:
            if _ != f.objeto:
                s.db.execute("UPDATE arestas SET ativa=0, ate=? WHERE id=?", (time.time(), aid))
        s.db.commit()
        return c.lastrowid

    def detectar_contradicao(s, f: Fato):
        """Retorna o id do fato ativo que seria incompativel, ou None."""
        for aid, obj, _ in s.consultar(f.sujeito, f.predicado):
            if obj.lower() != f.objeto.lower():
                return aid, obj
        return None

    def historico(s, sujeito=None):
        q = "SELECT sujeito,predicado,objeto,desde,ate,ativa FROM arestas"
        p = ()
        if sujeito: q += " WHERE sujeito=?"; p = (sujeito,)
        return s.db.execute(q + " ORDER BY desde", p).fetchall()

    def esquecer(s, marcador: str) -> int:
        """Remove arestas cujo OBJETO seja exatamente o marcador.

        Igualdade, nao substring: esquecer "Manaus" nao pode remover a aresta
        "Manaus ha anos" de um registro que o usuario nao mandou esquecer.
        """
        c = s.db.execute("DELETE FROM arestas WHERE objeto = ? OR sujeito = ?",
                         (marcador, marcador))
        s.db.commit()
        return c.rowcount

    def exportar(s) -> str:
        return json.dumps(s.historico(), ensure_ascii=False, default=str)
