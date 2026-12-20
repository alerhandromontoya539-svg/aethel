"""Memoria versionada em arquivos Markdown + Git - o melhor do Letta (letta-ai/letta).

Identidade e memoria viram arquivos legiveis e versionados: da para voltar a qualquer
versao anterior, inspecionar sem codigo e trocar de modelo sem perder nada.
Sem git instalado, usa um backend proprio de versoes locais.
"""
from __future__ import annotations
import os, subprocess, time, shutil

class MemoriaGit:
    def __init__(s, raiz="aethel_mem"):
        s.raiz = raiz
        s.tem_git = shutil.which("git") is not None
        os.makedirs(raiz, exist_ok=True)
        if s.tem_git and not os.path.isdir(os.path.join(raiz, ".git")):
            s._git("init", "-q")
            s._git("config", "user.email", "aethel@local")
            s._git("config", "user.name", "Aethel")
        elif not s.tem_git:
            os.makedirs(os.path.join(raiz, ".versoes"), exist_ok=True)
            s._contador = 0

    def _git(s, *a):
        if not s.tem_git: return ""
        return subprocess.run(["git", "-C", s.raiz, *a], capture_output=True, text=True).stdout

    def escrever(s, arquivo, conteudo, motivo="atualizacao"):
        cam = os.path.join(s.raiz, arquivo)
        os.makedirs(os.path.dirname(cam) or s.raiz, exist_ok=True)
        anterior = open(cam, encoding="utf-8").read() if os.path.exists(cam) else ""
        open(cam, "w", encoding="utf-8").write(conteudo)
        if s.tem_git:
            s._git("add", "-A")
            s._git("commit", "-q", "-m", f"{motivo} [{time.strftime('%Y-%m-%d %H:%M')}]")
        else:
            s._contador += 1
            snap = os.path.join(s.raiz, ".versoes", f"{time.strftime('%Y%m%d-%H%M%S')}-{s._contador:04d}-"
                              + arquivo.replace(os.sep, "_"))
            open(snap, "w", encoding="utf-8").write(anterior)
        return cam

    def anexar(s, arquivo, linha, motivo="memoria"):
        cam = os.path.join(s.raiz, arquivo)
        antigo = open(cam, encoding="utf-8").read() if os.path.exists(cam) else ""
        return s.escrever(arquivo, antigo.rstrip("\n") + "\n" + linha + "\n", motivo)

    def ler(s, arquivo):
        cam = os.path.join(s.raiz, arquivo)
        return open(cam, encoding="utf-8").read() if os.path.exists(cam) else ""

    def esquecer_conteudo(s, marcador: str) -> dict:
        """Remove linhas que contenham o marcador, preservando o resto do arquivo."""
        alvo = marcador.lower()
        removidos = []
        for base, _dirs, arqs in os.walk(s.raiz):
            for a in arqs:
                cam = os.path.join(base, a)
                try:
                    with open(cam, encoding="utf-8", errors="replace") as fh:
                        txt = fh.read()
                except OSError:
                    continue
                if alvo in txt.lower():
                    mantidas = [l for l in txt.split("\n") if alvo not in l.lower()]
                    with open(cam, "w", encoding="utf-8") as fh:
                        fh.write("\n".join(mantidas))
                    removidos.append(os.path.relpath(cam, s.raiz))
        if s.tem_git:
            s._git("add", "-A")
            s._git("commit", "-q", "-m", "esquecer: remocao de conteudo")
        return {"removidos": removidos}

    def versoes(s, arquivo=None, n=20):
        if s.tem_git:
            a = ["log", f"-{n}", "--pretty=%h|%ai|%s"]
            if arquivo: a += ["--", arquivo]
            return [l for l in s._git(*a).strip().split("\n") if l]
        d = os.path.join(s.raiz, ".versoes")
        alvo = arquivo.replace(os.sep, "_") if arquivo else ""
        fs = sorted(f for f in os.listdir(d) if alvo in f)
        return list(reversed(fs))[:n]

    def voltar(s, commit, arquivo=None):
        """Retorna a versao anterior (o 'voltar a versao anterior' do documento)."""
        if s.tem_git:
            a = ["show", f"{commit}:{arquivo}"] if arquivo else ["show", commit]
            return s._git(*a)
        cam = os.path.join(s.raiz, ".versoes", commit)
        return open(cam, encoding="utf-8").read() if os.path.exists(cam) else ""
