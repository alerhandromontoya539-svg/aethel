"""Modulo UNICO de permissoes, privacidade e redacao.

Substitui politicas.py (apagado) e privacidade.py (agora shim de compatibilidade).
So biblioteca padrao.

Decisoes tomadas:
- fail-closed: acao desconhecida, caminho nao resolvido ou duvida => nega.
- A protecao principal de execucao e aprovacao + raiz resolvida + timeout + sem shell.
  A lista negra (PROIBIDOS) e camada EXTRA, nunca a principal.
- Redacao por contexto: so troca nomes proprios quando ha marcador de nome
  ("me chamo", "meu amigo", "conheci") ou quando o nome esta na lista conhecida.
  NAO troca toda palavra capitalizada.
"""
from __future__ import annotations
import re, time
from pathlib import Path
from enum import Enum

class Nivel(str, Enum):
    LIVRE = "livre"
    APROVAR = "aprovar"
    BLOQUEADO = "bloqueado"

CLASSE = {
    "ler_memoria":         Nivel.LIVRE,
    "refletir":            Nivel.LIVRE,
    "organizar":           Nivel.LIVRE,
    "listar_pasta":        Nivel.LIVRE,
    "ler_arquivo":         Nivel.LIVRE,
    "pesquisar_web":       Nivel.APROVAR,
    "usar_modelo_externo": Nivel.APROVAR,
    "executar_comando":    Nivel.APROVAR,
    "publicar":            Nivel.APROVAR,
    "enviar_mensagem":     Nivel.APROVAR,
    "gastar":              Nivel.APROVAR,
    "alterar_sistema":     Nivel.BLOQUEADO,
    "mover_hardware":      Nivel.BLOQUEADO,
}

PADROES = [
    ("[cpf]",     re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")),
    ("[cnpj]",    re.compile(r"\b\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}\b")),
    ("[cartao]",  re.compile(r"\b(?:\d{4}[ .-]?){3}\d{4}\b")),
    ("[tel]",     re.compile(r"(?:\+55\s?)?(?:\(?0?\d{2}\)?[\s.-]?)?9?\d{4}[\s.-]?\d{4}\b")),
    ("[email]",   re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
    ("[url]",     re.compile(r"\bhttps?://\S+")),
    ("[data]",    re.compile(r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b")),
]

MARCADOR_NOME = re.compile(
    r"\b(me chamo|meu nome é|meu nome e|chamo-me|sou o|sou a|"
    r"meu amigo|minha amiga|meu colega|minha colega|conheci|"
    r"falei com|conversei com|encontrei|meu irmão|minha irmã|"
    r"meu pai|minha mãe|meu filho|minha filha|meu chefe|minha chefe)\s+"
    r"([A-ZÁÉÍÓÚÂÊÔÃÕ][a-záéíóúâêôãõ]+(?:\s+[A-ZÁÉÍÓÚÂÊÔÃÕ][a-záéíóúâêôãõ]+)?)",
    re.I)
MARCADOR_FALA = re.compile(
    r"\b([A-ZÁÉÍÓÚÂÊÔÃÕ][a-záéíóúâêôãõ]{2,})\s+(?:me\s+)?(?:disse|falou|contou|perguntou|ligou|mandou)\b")

def redigir(texto: str, nomes_conhecidos=()) -> str:
    """Remove dados pessoais do texto antes de qualquer envio externo."""
    t = texto
    for rotulo, rx in PADROES:
        t = rx.sub(rotulo, t)
    for nome in nomes_conhecidos:
        if nome and len(nome) > 2:
            t = re.sub(rf"\b{re.escape(nome)}\b", "[nome]", t)
    t = MARCADOR_NOME.sub(lambda m: m.group(1) + " [nome]", t)
    t = MARCADOR_FALA.sub(lambda m: "[nome] " + m.group(0).split(None, 1)[1], t)
    return t

def caminho_seguro(raiz, alvo, escrita=False, pastas_escrita=("aethel_mem", "static")):
    """Resolve o caminho (symlinks incluidos) e confere se esta na raiz.

    Usa Path.resolve() + is_relative_to em vez de startswith, o que pega:
      - '../' que escapa da raiz
      - symlink que aponta para fora
      - pasta irma com prefixo parecido
    """
    raiz = Path(raiz).resolve()
    try:
        p = (raiz / (alvo or ".")).resolve()
    except (OSError, RuntimeError) as e:
        return False, f"caminho invalido: {e}", raiz
    if not p.is_relative_to(raiz):
        return False, "fora da pasta autorizada", p
    if escrita:
        rel = p.relative_to(raiz)
        topo = rel.parts[0] if rel.parts else ""
        if topo not in pastas_escrita:
            return False, f"escrita permitida so em {list(pastas_escrita)}", p
    return True, "ok", p

class Privacidade:
    def __init__(s, raiz=".", teto_diario_usd=0.0, pastas_escrita=("aethel_mem", "static"),
                 confirmador=None, nomes_conhecidos=()):
        s.raiz = str(Path(raiz).resolve())
        s.teto = float(teto_diario_usd)
        s.gasto = 0.0
        s.dia = time.strftime("%Y-%m-%d")
        s.pastas_escrita = tuple(pastas_escrita)
        s.confirmar = confirmador or (lambda acao, motivo: False)
        s.nomes = tuple(nomes_conhecidos)
        s.pausado = False
        s.log = []

    def _virar_dia(s):
        hoje = time.strftime("%Y-%m-%d")
        if hoje != s.dia:
            s.dia, s.gasto = hoje, 0.0

    def caminho_permitido(s, caminho, escrita=False):
        ok, motivo, p = caminho_seguro(s.raiz, caminho, escrita, s.pastas_escrita)
        return ok, motivo

    def pedir(s, acao, motivo, custo=0.0):
        """fail-closed: acao desconhecida => nega. Tudo registrado."""
        s._virar_dia()
        nivel = CLASSE.get(acao)
        if s.pausado:
            s._log(acao, False, "pausado"); return False, "sistema pausado (botao de parada)"
        if nivel is None or nivel is Nivel.BLOQUEADO:
            s._log(acao, False, "classe bloqueada/desconhecida")
            return False, f"'{acao}' exige mudanca explicita no codigo"
        if nivel is Nivel.LIVRE:
            s._log(acao, True, "livre"); return True, None
        if custo and (s.gasto + custo > s.teto):
            s._log(acao, False, "teto de gasto")
            return False, f"teto diario de US$ {s.teto:.2f} atingido"
        ok = bool(s.confirmar(acao, motivo))
        if ok and custo:
            s.gasto += custo
        s._log(acao, ok, motivo, custo)
        return ok, (None if ok else "precisa da sua autorizacao")

    def _log(s, acao, ok, motivo="", custo=0.0):
        s.log.append({"t": time.time(), "acao": acao, "ok": ok, "motivo": motivo, "custo": custo})

    def parar(s):
        s.pausado = True
        s.log.append({"t": time.time(), "acao": "PARADA", "ok": False})

    def para_externo(s, texto):
        return redigir(texto, s.nomes)
