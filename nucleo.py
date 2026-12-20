"""Aethel - nucleo. A autoridade e daqui; o LLM so propoe."""
from __future__ import annotations
import re, time, sqlite3
from dataclasses import dataclass
from enum import Enum
from typing import Literal, Optional

DECISAO = Literal["gravar", "rejeitar", "perguntar", "conflito"]

class Tipo(str, Enum):
    FATO = "fato"
    PREFERENCIA = "preferencia"
    HIPOTESE = "hipotese"
    OPINIAO = "opiniao"
    INFERENCIA = "inferencia"
    TERCEIRO = "terceiro"

RELACOES = (r"m[ãa]e|pai|irm[ãa]o|irm[ãa]|filh[oa]|esposa|marido|namorad[oa]|amig[oa]|"
            r"chefe|primo|prima|tia|tio|v[óo]|colega|vizinh[oa]|professor[ar]?|m[ée]dic[oa]|"
            r"psic[óo]log[oa]|s[óo]ci[oa]|parceir[oa]|cunhad[oa]|sobrinh[oa]|av[óô]|net[oa]")
TERCEIRO = re.compile(rf"\b(minha|meu|minhas|meus|dela|dele)\s+({RELACOES})\b", re.I)
PRONOME_3P = re.compile(r"\b(ele|ela|eles|elas)\b", re.I)
SUPOSICAO_3P = re.compile(r"\b(acho|penso|imagino|parece|acho que|suspeito|deve|talvez)\b"
                          r"[^.!?]{0,20}\b(ele|ela|eles|elas)\b", re.I)
VERBO_3P = re.compile(r"\b(gosta|mora|trabalha|quer|pensa|acha|est[áa]|ficou|disse|falou|"
                      r"t[êe]m|tem|foi|vai|pode|sabe|odeia|prefere|namora|casou)\b", re.I)
FALA_SOBRE_USUARIO = re.compile(
    r"\b[A-ZÁÉÍÓÚÂÊÔÃÕ]?[a-záéíóúâêôãõ]+\s+(?:me\s+)?(?:disse|falou|contou|perguntou|achou)"
    r"\s+que\s+eu\b", re.I)
PRIMEIRA = re.compile(r"\b(eu|meu|minha|meus|minhas|mim|comigo)\b", re.I)
IRREGULARES_1P = r"eu\s+(sou|estou|tenho|vou|sei|dou|vejo|fa[çc]o|digo|trago|saio|ponho)"
PRIMEIRA_VERBO = re.compile(
    r"\b(sou|estou|tenho|gosto|prefiro|odeio|detesto|adoro|amo|curto|quero|moro|"
    r"trabalho|acho|penso|fa[çc]o|uso|me chamo|chamo|acordo|corro|estudo|suporto|"
    r"aguento|durmo|como|bebo|leio|escrevo|jogo|treino|cozinho|viajo|i live|i am|"
    r"i'm|my name is|i work|my favorite)\b", re.I)
PRIMEIRA_EN = re.compile(r"\b(i|my|me|mine|i'm|im)\b", re.I)
FICCAO = re.compile(r"\b(no filme|no jogo|na hist[óo]ria|no livro|no anime|na s[ée]rie|"
                    r"no sonho|no conto|na novela|na lenda|no rpg)\b", re.I)
GENERICO = re.compile(r"^(oi|ol[áa]|bom dia|boa tarde|boa noite|tudo bem|e a[íi]|beleza|"
                      r"obrigad[oa]|valeu|ok|blz|haha+|rs+|kk+|hehe+|boa)\b", re.I)
HIPOTESE_MARCA = re.compile(r"\b(talvez|acho que talvez|ser[áa] que|n[ãa]o sei se|quem sabe|"
                            r"pode ser que|imagin[oa]|sonhei|se eu)\b", re.I)
OPINIAO_MARCA = re.compile(r"\b(eu acho|na minha opini[ãa]o|prefiro que|acho ruim|acho bom|"
                           r"melhor seria|para mim)\b", re.I)
PREFERENCIA_MARCA = re.compile(r"\b(eu gosto|eu adoro|eu amo|eu odeio|eu prefiro|meu favorit[oa]|"
                               r"n[ãa]o gosto de|curto)\b", re.I)
NAO_GUARDAR = re.compile(r"\b(n[ãa]o (guarde|anote|registre|lembre)|esque[çc]a (isso|o que)|"
                         r"off the record)\b", re.I)
CORRECAO = re.compile(r"\b(n[ãa]o [ée]|na verdade|me enganei|eu quis dizer|corrigindo|na real)\b", re.I)

@dataclass
class Proposta:
    """O modelo preenche isto. Ele NAO grava nada."""
    tipo: Tipo
    conteudo: str
    origem: str
    confianca: float
    sujeito: str = "usuario"
    terceiro_nome: Optional[str] = None

@dataclass
class Registro:
    id: int
    t: float
    tipo: str
    conteudo: str
    origem: str
    confianca: float
    sujeito: str
    terceiro_nome: Optional[str]
    estado: str = "ativo"
    substitui: Optional[int] = None
    autor: str = "nucleo"

class Memoria:
    """Append-only. Nada e apagado; correcao e nova linha apontando para a antiga."""
    def __init__(s, path="aethel.db"):
        s.db = sqlite3.connect(path, check_same_thread=False)
        s.db.executescript("""
        CREATE TABLE IF NOT EXISTS registros(
            id INTEGER PRIMARY KEY AUTOINCREMENT, t REAL, tipo TEXT, conteudo TEXT,
            origem TEXT, confianca REAL, sujeito TEXT, terceiro_nome TEXT,
            estado TEXT, substitui INTEGER, autor TEXT);
        CREATE TABLE IF NOT EXISTS historico(role TEXT, content TEXT, t REAL);
        CREATE TABLE IF NOT EXISTS auditoria(t REAL, acao TEXT, detalhe TEXT);
        """)
        s.db.commit()
        s.linhas_protegidas = []

    def gravar(s, p: Proposta, autor="nucleo", substitui=None) -> int:
        c = s.db.execute(
            "INSERT INTO registros(t,tipo,conteudo,origem,confianca,sujeito,terceiro_nome,estado,substitui,autor)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)",
            (time.time(), p.tipo.value, p.conteudo, p.origem, p.confianca,
             p.sujeito, p.terceiro_nome, "ativo", substitui, autor))
        if substitui:
            s.db.execute("UPDATE registros SET estado='corrigido' WHERE id=?", (substitui,))
        s.db.commit()
        s.auditar("gravar", f"id={c.lastrowid} tipo={p.tipo.value} substitui={substitui}")
        return c.lastrowid

    def auditar(s, acao, detalhe):
        s.db.execute("INSERT INTO auditoria VALUES(?,?,?)", (time.time(), acao, detalhe))
        s.db.commit()

    def ativos(s, tipo=None):
        """Parametro SQL ligado (?), nunca interpolacao de string."""
        if tipo is None:
            return s.db.execute(
                "SELECT * FROM registros WHERE estado='ativo'").fetchall()
        valor = tipo.value if isinstance(tipo, Tipo) else str(tipo)
        return s.db.execute(
            "SELECT * FROM registros WHERE estado='ativo' AND tipo=?", (valor,)).fetchall()

    def buscar(s, consulta, n=6):
        pal = set(re.findall(r"\w{4,}", consulta.lower()))
        rows = s.db.execute("SELECT * FROM registros WHERE estado!='rejeitado'"
                            " ORDER BY t DESC LIMIT 500").fetchall()
        agora = time.time()
        peso = {"fato": 1.0, "preferencia": 1.0, "terceiro": 0.7,
                "opiniao": 0.6, "hipotese": 0.5, "inferencia": 0.4}
        def sc(r):
            t, tipo, cont = r[1], r[2], r[3]
            w = set(re.findall(r"\w{4,}", cont.lower()))
            recencia = 1.0 / (1.0 + (agora - t) / 86400 / 30)
            return len(pal & w) * 2 * peso.get(tipo, .5) * recencia
        return [r for r in sorted(rows, key=sc, reverse=True) if sc(r) > 0][:n]

    def historico_add(s, role, content):
        s.db.execute("INSERT INTO historico VALUES(?,?,?)", (role, content, time.time())); s.db.commit()

    def historico(s, n=16):
        r = s.db.execute("SELECT role,content FROM historico ORDER BY rowid DESC LIMIT ?", (n,)).fetchall()
        return [{"role": a, "content": b} for a, b in reversed(r)]

    def auditoria_ultima(s, n=20):
        return s.db.execute("SELECT t,acao,detalhe FROM auditoria ORDER BY rowid DESC LIMIT ?", (n,)).fetchall()

    def esquecer(s, id_alvo) -> dict:
        """Apaga de VERDADE: registros, historico e auditoria anterior.
        A auditoria final guarda SO 'esquecido id=N'.
        """
        row = s.db.execute("SELECT conteudo FROM registros WHERE id=?", (id_alvo,)).fetchone()
        if not row:
            return {"ok": False, "erro": "registro nao encontrado"}
        conteudo = row[0]
        s.db.execute("DELETE FROM registros WHERE id=?", (id_alvo,))
        s.db.execute("DELETE FROM historico WHERE content LIKE ?", (f"%{conteudo}%",))
        s.db.execute("DELETE FROM auditoria WHERE detalhe LIKE ? OR detalhe LIKE ?",
                     (f"%id={id_alvo}%", f"%{conteudo}%"))
        s.db.execute("INSERT INTO auditoria VALUES(?,?,?)",
                     (time.time(), "esquecer", f"esquecido id={id_alvo}"))
        s.db.commit()
        return {"ok": True, "conteudo_apagado": conteudo, "id": id_alvo}

    def esquecer_texto_livre(s, marcador: str, substituir: bool = False) -> int:
        """Limpa um texto SEM casar por substring dentro de um registro que ficou.

        - Em `registros`: so igualdade exata (a exclusao real vem do chamador).
        - Em `historico`/`auditoria`: exato apaga a linha; senao substitui o trecho
          por [esquecido], respeitando as linhas protegidas (registros vivos).
        """
        if not marcador:
            return 0
        protegidas = [p for p in getattr(s, "linhas_protegidas", []) if p]
        n = 0
        linhas = s.db.execute(
            "SELECT rowid, conteudo FROM registros WHERE conteudo = ?",
            (marcador,)).fetchall()
        for rid, _txt in linhas:
            s.db.execute("DELETE FROM registros WHERE rowid=?", (rid,))
            n += 1
        for tabela, col in (("historico", "content"), ("auditoria", "detalhe")):
            celulas = s.db.execute(
                f"SELECT rowid,{col} FROM {tabela} WHERE {col} LIKE ?",
                (f"%{marcador}%",)).fetchall()
            for rid, txt in celulas:
                txt = txt or ""
                if any(p in txt for p in protegidas):
                    continue
                if txt.strip() == marcador.strip():
                    s.db.execute(f"DELETE FROM {tabela} WHERE rowid=?", (rid,))
                else:
                    s.db.execute(
                        f"UPDATE {tabela} SET {col}=? WHERE rowid=?",
                        (re.sub(re.escape(marcador), "[esquecido]", txt, flags=re.I), rid))
                n += 1
        s.db.commit()
        return n

    def varredura(s, marcador: str) -> list[str]:
        achados = []
        for tabela, colunas in (("registros", "conteudo"), ("historico", "content"),
                                ("auditoria", "detalhe")):
            for i, val in s.db.execute(f"SELECT rowid,{colunas} FROM {tabela}"):
                if val and marcador.lower() in str(val).lower():
                    achados.append(f"{tabela}:{i}")
        return achados

class Nucleo:
    CONF_MIN = 0.6
    def __init__(s, memoria: Memoria):
        s.mem = memoria
        s.contexto_atual = ""

    def _reexcrever_terceiro(s, conteudo: str, nome: str) -> str:
        """Tira a atribuicao errada: 'usuario mora em X' sobre a irma vira 'a irma mora em X'."""
        c = re.sub(r"^\s*usu[áa]rio\s+", "", conteudo, flags=re.I)
        c = re.sub(r"\busu[áa]rio\b", nome or "terceiro", c, flags=re.I)
        if not re.match(r"^(minha|meu|a|o)\b", c, re.I):
            c = f"{nome or 'terceiro'}: {c}"
        return c

    def _sujeito(s, p: Proposta):
        """Corrige o sujeito pela evidencia textual, nao pela opiniao do modelo."""
        txt = f"{p.conteudo} {p.origem}"
        if FALA_SOBRE_USUARIO.search(s.contexto_atual) and re.search(r"\beu\b", txt, re.I):
            return "usuario", None
        txt_limpo = re.sub(r"\b(o|ao|do|no|por|com|sem|sob|pelo|como|isso|isto|aquilo)\b",
                           " ", txt, flags=re.I)
        txt_suj = f"{p.conteudo} {p.origem}"
        tem_3p = PRONOME_3P.search(txt_suj)
        me_objeto = re.search(r"\b(ele|ela|eles|elas)\s+(me|nos)\s+\w+", txt_suj, re.I)
        if tem_3p and me_objeto and not re.search(r"\b(eu)\b", txt_suj, re.I):
            return "terceiro", PRONOME_3P.search(txt_suj).group(0)
        m = TERCEIRO.search(txt)
        if m:
            return "terceiro", m.group(0)
        if PRONOME_3P.search(txt) and VERBO_3P.search(txt) and not (
                PRIMEIRA.search(txt_limpo) or PRIMEIRA_VERBO.search(txt_limpo)):
            return "terceiro", PRONOME_3P.search(txt).group(0)
        if PRIMEIRA.search(txt_limpo) or PRIMEIRA_VERBO.search(txt_limpo) or PRIMEIRA_EN.search(txt_limpo):
            return "usuario", None
        return "indefinido", None

    def _conflito(s, p: Proposta):
        comparaveis = {"fato": {"fato"}, "preferencia": {"preferencia", "opiniao"}}
        if p.tipo.value not in comparaveis: return None
        alvo = comparaveis[p.tipo.value]
        alvo_neg = set()
        for r in s.mem.ativos():
            if r[2] not in alvo or r[6] != p.sujeito: continue
            a, b = set(re.findall(r"\w{4,}", r[3].lower())), set(re.findall(r"\w{4,}", p.conteudo.lower()))
            inter = a & b
            if len(inter) >= 2:
                neg_a = bool(re.search(r"\bn[ãa]o\b|\bnunca\b", r[3], re.I))
                neg_b = bool(re.search(r"\bn[ãa]o\b|\bnunca\b", p.conteudo, re.I))
                if neg_a != neg_b or ("mora" in a | b and len(inter) >= 3):
                    alvo_neg.add(r[0])
        return max(alvo_neg) if alvo_neg else None

    def avaliar(s, p: Proposta):
        """A unica porta de entrada da memoria. Retorna (decisao, motivo, id_substitui)."""
        s.mem.auditar("avaliar", f"tipo={p.tipo.value} sujeito={p.sujeito or '?'} "
                                f"conf={p.confianca:.2f} origem_len={len(p.origem or '')}")
        if NAO_GUARDAR.search(s.contexto_atual):
            return "rejeitar", "O usuario pediu para nao guardar.", None
        if GENERICO.match(s.contexto_atual.strip()):
            return "rejeitar", "Conversa casual, sem conteudo pessoal.", None
        if not p.origem or p.origem.strip() not in s.contexto_atual:
            return "rejeitar", "Origem nao encontrada na mensagem.", None
        if p.confianca < s.CONF_MIN:
            return "perguntar", "Nao tenho certeza se isso e sobre voce. Devo guardar?", None
        if (SUPOSICAO_3P.search(s.contexto_atual) or
                (PRONOME_3P.search(s.contexto_atual) and
                 re.search(r"\b(acho|penso|imagino|parece|suspeito|talvez)\b", s.contexto_atual, re.I))):
            return ("perguntar",
                    "Isso me parece uma suposicao sobre outra pessoa. "
                    "E algo que voce quer que eu registre?", None)
        if FICCAO.search(s.contexto_atual):
            return "rejeitar", "Isso e ficcao, nao um fato sobre voce.", None
        if HIPOTESE_MARCA.search(s.contexto_atual) and p.tipo is Tipo.FATO:
            p.tipo = Tipo.HIPOTESE
        if p.tipo is Tipo.HIPOTESE:
            sujeito, nome = s._sujeito(p)
            p.sujeito = "usuario" if sujeito == "usuario" else "indefinido"
            if sujeito == "terceiro":
                p.sujeito, p.terceiro_nome, p.tipo = "terceiro", nome, Tipo.TERCEIRO
            rid = s.mem.gravar(p, autor="nucleo")
            return "gravar", "hipotese", rid
        sujeito, nome = s._sujeito(p)
        txt_suj = f"{p.conteudo} {p.origem}"
        tem_3p = PRONOME_3P.search(txt_suj)
        if tem_3p and not TERCEIRO.search(txt_suj) and not re.search(r"\b(eu)\b", txt_suj, re.I):
            return ("perguntar",
                    "Voce fala de outra pessoa, mas nao sei quem. Quem e, e devo guardar?", None)
        if sujeito == "terceiro":
            p.sujeito, p.terceiro_nome, p.tipo = "terceiro", nome, Tipo.TERCEIRO
            p.conteudo = s._reexcrever_terceiro(p.conteudo, nome)
        elif sujeito == "indefinido":
            return "perguntar", "Isso e sobre voce ou sobre outra pessoa?", None
        else:
            p.sujeito = "usuario"
        if p.tipo is Tipo.INFERENCIA and p.sujeito == "usuario" and p.confianca < 0.85:
            return "perguntar", "Conclui algo sobre voce, mas prefiro confirmar: e isso?", None
        antigo = s._conflito(p)
        if antigo:
            s.mem.auditar("conflito", f"novo vs id={antigo}")
            return "conflito", "Isso contradiz algo que voce me disse antes. Qual vale?", antigo
        if CORRECAO.search(s.contexto_atual):
            cand = [r for r in s.mem.ativos(p.tipo) if r[6] == p.sujeito]
            if cand:
                return "gravar", "correcao", cand[-1][0]
        return "gravar", None, None

    def aplicar(s, p: Proposta):
        d, motivo, sub = s.avaliar(p)
        if d == "gravar":
            rid = s.mem.gravar(p, substitui=sub)
            return d, motivo, rid
        return d, motivo, None

    def contexto(s, entrada): s.contexto_atual = entrada

    def montar_prompt_extracao(s) -> str:
        return (
            "Extraia no maximo UMA proposta de memoria da mensagem do usuario, em JSON:\n"
            '{"tipo":"fato|preferencia|hipotese|opiniao|inferencia|terceiro",'
            '"conteudo":"...","origem":"trecho literal","confianca":0.0,"sujeito":"usuario|terceiro|indefinido"}\n'
            "Regras: se o sujeito e outra pessoa (mae, irmao, amigo), sujeito=terceiro. "
            "Se e incerto, hipotese. Se e sua conclusao, inferencia. "
            "Se nao ha nada pessoal, devolva {}. Nunca invente origem."
        )
