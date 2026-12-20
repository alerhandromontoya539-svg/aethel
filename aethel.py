"""AETHEL - sistema integrado.

O que veio de onde:
  Graphiti (getzep)      -> grafo temporal: fatos com janela de validade, nada e apagado
  Letta (letta-ai)       -> memoria em Markdown versionada por Git, volta a versoes anteriores
  The Harness (Evolving) -> quatro travas: permissao por pasta, aprovacao, teto de gasto, parada
  Nucleo proprio         -> classificacao de tipo E SUJEITO antes de qualquer gravacao
"""
from __future__ import annotations
import os, json, time, random, re
from nucleo import Memoria, Nucleo, Proposta, Tipo
from grafo_temporal import GrafoTemporal, extrair_predicados
from memoria_git import MemoriaGit
from identidades import Identidades
from extrator_local import extrair_local


# Stopwords e verbos comuns do portugues: NUNCA sao alvo de limpeza.
COMUNS = {
    "eu", "tu", "ele", "ela", "nos", "nos", "vos", "eles", "elas", "me", "te", "se",
    "meu", "minha", "meus", "minhas", "seu", "sua", "seus", "suas", "dele", "dela",
    "que", "qual", "quem", "onde", "como", "quando", "porque", "por", "para", "com",
    "sem", "sob", "sobre", "entre", "ate", "ate", "desde", "em", "no", "na", "nos",
    "nas", "do", "da", "dos", "das", "um", "uma", "uns", "umas", "ao", "aos", "a",
    "e", "ou", "mas", "porem", "porem", "contudo", "entretanto", "entao", "entao",
    "nao", "nao", "sim", "muito", "mais", "menos", "bem", "mal", "ja", "ja", "ainda",
    "sempre", "nunca", "tambem", "tambem", "so", "so", "aqui", "ali", "la", "la",
    "isso", "isto", "aquilo", "este", "esta", "esse", "essa", "aquele", "aquela",
    "sou", "estou", "estava", "tenho", "tinha", "vou", "vai", "foi", "era", "ser",
    "estar", "ter", "haver", "fazer", "faco", "faco", "fiz", "digo", "disse", "sei",
    "sabia", "gosto", "gostava", "prefiro", "preferia", "odeio", "detesto", "adoro",
    "amo", "curto", "quero", "queria", "moro", "morava", "trabalho", "trabalhava",
    "acho", "achava", "penso", "pensava", "uso", "usava", "acordo", "corro", "estudo",
    "suporto", "aguento", "durmo", "como", "bebo", "leio", "escrevo", "jogo", "treino",
    "cozinho", "viajo", "preciso", "posso", "devo", "consigo", "vejo", "dou", "saio",
    "ponho", "trago", "perto", "longe", "casa", "dia", "noite", "manha", "manha",
    "tarde", "ano", "anos", "mes", "mes", "meses", "hora", "horas", "coisa", "coisas",
    "gente", "pessoa", "pessoas", "tudo", "nada", "algo", "algum", "alguma", "todo",
    "toda", "todos", "todas", "outro", "outra", "mesmo", "mesma", "exemplo", "fato",
}


def _termos_distintivos(conteudo: str, outros: str) -> set:
    """Termos que individualizam ESTE registro.

    Regra de ouro: se o termo aparece em outro registro que o usuario NAO mandou
    esquecer, ele NAO e alvo. Tambem ficam fora verbos e stopwords comuns.
    """
    if not conteudo:
        return set()
    outros_baixo = (outros or "").lower()
    distintivos = set()
    for m in re.finditer(r"(?<!^)(?<![.!?]\s)\b([A-ZÀ-Ý][a-zà-ÿ]{2,})\b", conteudo):
        termo = m.group(1)
        if termo.lower() in COMUNS:
            continue
        if termo.lower() in outros_baixo:
            continue
        distintivos.add(termo)
    for m in re.finditer(r"\b\d{2,}\b", conteudo):
        if m.group(0) not in outros_baixo:
            distintivos.add(m.group(0))
    for m in re.finditer(r"\b[A-Za-zÀ-ÿ]{4,}\b", conteudo):
        termo = m.group(0)
        if termo.lower() in COMUNS:
            continue
        if termo.lower() in outros_baixo:
            continue
        distintivos.add(termo)
    return distintivos


class Aethel:
    def __init__(s, autorizar_externo=False, teto_usd=0.0, usar_llm=None):
        s.ids = Identidades(); s.mem = Memoria()
        s.nucleo = Nucleo(s.mem)
        s.grafo = GrafoTemporal()
        s.git = MemoriaGit()
        s.priv = Privacidade(teto_diario_usd=teto_usd)
        s.autorizar_externo = autorizar_externo
        if usar_llm is None:
            usar_llm = bool(os.getenv("GROQ_API_KEY")) and autorizar_externo
        s.usar_llm = usar_llm
        s._cli = None
        if s.usar_llm:
            from groq import Groq; s._cli = Groq(api_key=os.getenv("GROQ_API_KEY"))

    def extrair(s, entrada):
        if not s.usar_llm:
            return extrair_local(entrada)
        txt = s._saida_externa([{"role": "system", "content": s.nucleo.montar_prompt_extracao()},
                                {"role": "user", "content": entrada}], temperatura=0.0)
        try:
            d = json.loads(txt or "{}")
        except (json.JSONDecodeError, TypeError):
            s.mem.auditar("erro_extracao", "resposta nao-JSON"); return None
        if not d or not d.get("conteudo"): return None
        try: tipo = Tipo(d.get("tipo", "fato"))
        except ValueError: tipo = Tipo.HIPOTESE
        return Proposta(tipo, d["conteudo"], d.get("origem", ""),
                        float(d.get("confianca", 0.5)), d.get("sujeito", "usuario"))

    def processar(s, entrada):
        s.nucleo.contexto(entrada)
        p = s.extrair(entrada)
        decisao = motivo = rid = None
        if p:
            decisao, motivo, rid = s.nucleo.aplicar(p)
            if decisao == "gravar":
                s._replicar(p, rid, entrada)
        s.mem.historico_add("user", entrada)
        resp = (("[pensativa] " if decisao == "perguntar" else "[surpresa] ") + motivo
                if decisao in ("perguntar", "conflito")
                else s.responder(entrada, decisao))
        s.mem.historico_add("assistant", resp)
        return resp, decisao, motivo

    def _saida_externa(s, msgs: list, temperatura: float = 0.9) -> str:
        """Unico caminho de texto para fora da maquina: autorizacao + redacao."""
        nome = s.ids.atual()["nome"]
        ok, motivo = s.priv.pedir("usar_modelo_externo", "conversar")
        if not ok:
            return (f"[{nome.lower()}] Para usar o modelo externo eu preciso da sua "
                    "autorizacao - o texto sairia desta maquina. (use /modelo)")
        if s._cli is None:
            return (f"[{nome.lower()}] Sem cliente de modelo externo configurado. "
                    "Use /modelo para ver o estado, ou --modelo ollama.")
        from permissoes import redigir
        limpas = [{"role": m["role"], "content": redigir(m.get("content", ""), s.priv.nomes)}
                  for m in msgs]
        try:
            return s._cli.chat.completions.create(
                model=os.getenv("MODELO", "llama-3.3-70b-versatile"),
                messages=limpas, temperature=temperatura).choices[0].message.content
        except Exception as e:
            erro = type(e).__name__
            texto = str(e).lower()
            if "notfound" in erro.lower() or ("model" in texto and "not" in texto):
                return (f"[{nome.lower()}] O modelo '{os.getenv('MODELO', '?')}' nao "
                        "existe na sua conta. Veja os ids atuais em "
                        "console.groq.com/docs/models e ajuste MODELO no .env. "
                        "Sigo em modo local.")
            if "connection" in erro.lower() or "timeout" in erro.lower():
                return f"[{nome.lower()}] Sem conexao com o servico. Sigo em modo local."
            if "auth" in erro.lower() or "permission" in erro.lower() or "401" in erro:
                return (f"[{nome.lower()}] A chave foi recusada. Confira GROQ_API_KEY "
                        "no .env. Sigo em modo local.")
            return f"[{nome.lower()}] O modelo falhou ({erro}). Sigo em modo local."

    def responder(s, entrada, decisao=None):
        if not s.usar_llm:
            return ("[neutro] Estou sem modelo de linguagem agora. Consulto minha memoria "
                    "local e o grafo temporal; para conversar preciso de um modelo autorizado.")
        lemb = s.mem.buscar(entrada)
        mem_txt = "\n".join(f"- [{r[2]}/{r[6]}] {r[3]}" for r in lemb) or "(vazio)"
        msgs = [{"role": "system", "content": s.ids.prompt() +
                 f"\n\nMemoria governada:\n{mem_txt}"}] + s.mem.historico(12)
        msgs.append({"role": "user", "content": entrada})
        return s._saida_externa(msgs)

    def _arquivo_mem(s):
        return s.ids.atual()["arquivo_mem"]

    def _replicar(s, p, rid, entrada):
        """Espelha na memoria DA IDENTIDADE ATIVA. Identidades nao se misturam."""
        for f in extrair_predicados(p.conteudo, sujeito=p.sujeito):
            f.origem_registro = rid
            s.grafo.inserir(f, origem=rid)
        base = s._arquivo_mem()
        if p.sujeito == "terceiro":
            arquivo = f"{base}.terceiros/{p.terceiro_nome or 'outros'}.md"
        else:
            arquivo = f"{base}.{p.tipo.value}.md"
        linha = (f"- ({time.strftime('%Y-%m-%d')}) [{p.sujeito}] {p.conteudo} "
                 f"«{p.origem}» conf={p.confianca:.2f}")
        if not s.priv.pedir("organizar", "gravar memoria local")[0]:
            return
        ok, _ = s.priv.caminho_permitido("aethel_mem/" + arquivo, escrita=True)
        if ok:
            s.git.anexar(arquivo, linha, motivo=f"{p.tipo.value}/{p.sujeito}")

    def checar_contradicao_grafo(s, conteudo, sujeito="usuario"):
        for f in extrair_predicados(conteudo, sujeito=sujeito):
            c = s.grafo.detectar_contradicao(f)
            if c: return c[0], c[1], f.predicado
        return None

    def trocar_identidade(s, chave):
        ok, msg = s.ids.trocar(chave)
        if ok:
            s.mem.auditar("troca_identidade", chave)
        return ok, msg

    def resumo_de_si(s):
        inf = [r for r in s.mem.ativos(Tipo.INFERENCIA)]
        return {"identidade": s.ids.atual()["nome"],
                "tracos": s.ids.atual()["tracos"],
                "inferencias": [i[3] for i in inf[-5:]],
                "nota": "inferencias sao conclusoes minhas, nao fatos sobre voce"}

    def resumo_do_usuario(s):
        return {"fatos": [r[3] for r in s.mem.ativos(Tipo.FATO) if r[6] == "usuario"],
                "preferencias": [r[3] for r in s.mem.ativos(Tipo.PREFERENCIA)]}

    def listar_memoria(s):
        return [{"id": r[0], "tipo": r[2], "sujeito": r[6], "conteudo": r[3],
                 "origem": r[4], "conf": r[5]} for r in s.mem.ativos()]

    def corrigir(s, id_antigo, novo_conteudo, origem=""):
        rows = s.mem.db.execute("SELECT tipo,sujeito FROM registros WHERE id=?",
                                (id_antigo,)).fetchone()
        if not rows:
            return False, "registro nao encontrado"
        tipo = Tipo(rows[0])
        p = Proposta(tipo, novo_conteudo, origem or novo_conteudo, 0.95, rows[1])
        d, m, rid = s.nucleo.aplicar(p)
        if d == "gravar":
            s.mem.db.execute("UPDATE registros SET estado='corrigido' WHERE id=?", (id_antigo,))
            s.mem.db.commit()
            s.mem.auditar("correcao", f"{id_antigo} -> {rid}")
            return True, f"corrigido: {id_antigo} -> {rid} (antigo preservado)"
        return False, m or "nao foi possivel corrigir"

    def esquecer(s, id_alvo, confirmar=False):
        """Unica exclusao real do sistema, e e COMPLETA por si so."""
        if not confirmar:
            return False, "esquecer exige confirmacao explicita do usuario"
        row = s.mem.db.execute(
            "SELECT conteudo, tipo, sujeito FROM registros WHERE id=?", (id_alvo,)).fetchone()
        if not row:
            return False, "registro nao encontrado"
        conteudo = row[0] or ""
        linhagem, fila = {id_alvo}, [id_alvo]
        while fila:
            atual = fila.pop()
            for (i,) in s.mem.db.execute(
                    "SELECT id FROM registros WHERE substitui=? OR id IN "
                    "(SELECT substitui FROM registros WHERE id=?)", (atual, atual)):
                if i not in linhagem:
                    linhagem.add(i); fila.append(i)
        for i in linhagem:
            s.mem.db.execute("DELETE FROM registros WHERE id=?", (i,))
        s.mem.db.commit()
        alvos = {conteudo}
        origem = ""
        try:
            org = s.mem.db.execute("SELECT origem FROM registros WHERE id=?",
                                   (id_alvo,)).fetchone()
            if org and org[0]:
                origem = org[0]
                alvos.add(origem)
        except Exception:
            pass
        outros_rows = s.mem.db.execute("SELECT * FROM registros").fetchall()
        outros = " ".join((r[3] or "") + " " + (r[4] or "") for r in outros_rows)
        for termo in _termos_distintivos(conteudo, outros):
            alvos.add(termo)
        for alvo in alvos:
            try:
                s.git.esquecer_conteudo(alvo)
            except Exception as e:
                s.mem.auditar("esquecer_falha", f"espelho/{len(alvo)}: {type(e).__name__}")
        objetos = set(alvos)
        for f in extrair_predicados(conteudo, sujeito=(row[2] or "usuario")):
            objetos.add(f.objeto)
        for pred in re.findall(r"\b[A-Za-zÀ-ÿ]{2,}\b", conteudo or ""):
            objetos.add(pred)
        for alvo in objetos:
            try:
                s.grafo.esquecer(alvo)
            except Exception as e:
                s.mem.auditar("esquecer_falha", f"grafo/{len(alvo)}: {type(e).__name__}")
        s.mem.linhas_protegidas = [r[3] for r in s.mem.db.execute(
            "SELECT * FROM registros").fetchall() if r[3]]
        for alvo in alvos:
            s.mem.esquecer_texto_livre(alvo)
        s.mem.linhas_protegidas = []
        s.mem.auditar("esquecer", f"esquecido id={id_alvo}")
        return True, f"registro {id_alvo} e sua linhagem apagados de verdade"

    def iniciativa(s):
        motivos = random.choice([
            "Retomar algo que ficou sem resposta.",
            "Compartilhar uma conclusao minha, marcada como inferencia.",
            "Perguntar sobre algo incerto no grafo.",
            "Propor organizar a memoria local.",
        ])
        s.mem.auditar("iniciativa", motivos)
        return s.processar(f"(PENSAMENTO INTERNO) {motivos}")[0]

    def refletir(s):
        h = "\n".join(f"{r[0]}: {r[1]}" for r in s.mem.historico(30))
        if not h: return None
        r = ("Observei as conversas e ainda nao tenho conclusao confiavel." if not s.usar_llm
             else s._saida_externa([{"role": "system", "content": s.ids.prompt()},
                     {"role": "user", "content": "Em 3 frases, o que voce concluiu?\n"+h}]))
        p = Proposta(Tipo.INFERENCIA, r, r[:60], 0.55, "aethel")
        return s.nucleo.aplicar(p)

    def estado(s):
        return {"identidade": s.ids.atual()["nome"],
                "registros": len(s.mem.ativos()),
                "fatos_grafo": len(s.grafo.historico()),
                "versoes_git": len(s.git.versoes(n=100)),
                "gasto_usd": round(s.priv.gasto, 4),
                "pausado": s.priv.pausado}

    def voltar_versao(s, commit, arquivo):
        return s.git.voltar(commit, arquivo)


if __name__ == "__main__":
    from cli import main as _cli_main
    _cli_main()
