"""Aethel no PC: le livremente dentro da raiz, executa SO com aprovacao.

- `caminho_seguro` (permissoes.py): Path.resolve() + is_relative_to, pega ../,
  symlink e pasta irma com prefixo igual.
- `executar` NAO tem parametro autorizado: a aprovacao vem SEMPRE do callback
  `aprovar(cmd, motivo)`, que recebe o comando exato.
- Lista negra e camada EXTRA. A protecao principal e: aprovacao + raiz + timeout
  + sem shell (shlex.split, sem shell=True).
- Allowlist opcional de binarios. Toda tentativa e registrada, inclusive negadas.
"""
from __future__ import annotations
import os, subprocess, shlex, time
from pathlib import Path
from permissoes import caminho_seguro

PROIBIDOS = (
    "rm -rf /", "mkfs", "dd if=", ":(){", "> /dev/sd", "chmod -R 777 /",
    "curl | bash", "curl|bash", "wget | sh", "wget|sh", "sudo", "shutdown",
    "reboot", "userdel", "passwd", "history -c", "nc -l", "/dev/tcp",
)

class AcoesPC:
    def __init__(s, raiz=".", aprovar=None, allowlist=None, timeout=30):
        s.raiz = str(Path(raiz).resolve())
        s.aprovar = aprovar or (lambda cmd, motivo: False)
        s.allowlist = set(allowlist) if allowlist else None
        s.timeout = timeout
        s.historico = []

    def _resolver(s, caminho, escrita=False):
        return caminho_seguro(s.raiz, caminho, escrita)

    def ler(s, caminho):
        ok, motivo, p = s._resolver(caminho)
        if not ok: return {"erro": motivo}
        try:
            return {"conteudo": p.read_text(encoding="utf-8", errors="replace")[:8000]}
        except Exception as e:
            return {"erro": str(e)}

    def listar(s, caminho="."):
        ok, motivo, p = s._resolver(caminho)
        if not ok: return {"erro": motivo}
        try:
            return {"itens": sorted(os.listdir(p))[:200]}
        except Exception as e:
            return {"erro": str(e)}

    def buscar(s, termo, caminho="."):
        ok, motivo, p = s._resolver(caminho)
        if not ok: return {"erro": motivo}
        achados = []
        for base, dirs, arqs in os.walk(p):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d != "node_modules"]
            for a in arqs:
                cam = Path(base) / a
                try:
                    if cam.stat().st_size > 2_000_000: continue
                    for i, ln in enumerate(cam.open(encoding="utf-8", errors="ignore"), 1):
                        if termo.lower() in ln.lower():
                            achados.append(f"{cam.relative_to(s.raiz)}:{i}: {ln.strip()[:120]}")
                            if len(achados) >= 40: return {"achados": achados}
                except Exception:
                    continue
        return {"achados": achados}

    def propostas(s, objetivo: str) -> list[dict]:
        o = objetivo.lower()
        if any(k in o for k in ("organizar", "listar", "o que tem", "arquivos")):
            return [{"cmd": "ls -la", "motivo": "ver o conteudo da pasta", "altera": False}]
        if "espaço" in o or "disco" in o:
            return [{"cmd": "df -h", "motivo": "ver espaco em disco", "altera": False}]
        if "processo" in o or "cpu" in o or "memória" in o:
            return [{"cmd": "ps aux", "motivo": "ver processos", "altera": False}]
        if "versão" in o or "python" in o:
            return [{"cmd": "python3 --version", "motivo": "checar a versao", "altera": False}]
        return [{"cmd": "ls -la", "motivo": "nao entendi; comeco listando", "altera": False}]

    def decidir(s, objetivo: str) -> dict:
        plano = []
        for p in s.propostas(objetivo):
            leve = not p["altera"]
            plano.append({**p, "seguro": leve,
                          "acao": "executo (so leitura)" if leve else "peco sua autorizacao"})
        return {"objetivo": objetivo, "plano": plano,
                "nota": "Nada executado ainda. Leitura eu faco; o resto espera voce."}

    def _proibido(s, cmd: str) -> bool:
        baixo = cmd.lower()
        return any(p in baixo for p in PROIBIDOS)

    def _binario_permitido(s, cmd: str) -> bool:
        if s.allowlist is None:
            return True
        try:
            prog = shlex.split(cmd)[0]
        except (ValueError, IndexError):
            return False
        base = os.path.basename(prog)
        return base in s.allowlist or prog in s.allowlist

    def executar(s, cmd: str, motivo="") -> dict:
        """Sem aprovacao explicita, nao executa. Nunca usa shell. Registra tudo."""
        registro = {"t": time.time(), "cmd": cmd, "motivo": motivo}
        if s._proibido(cmd):
            registro.update(ok=False, razao="padrao proibido")
            s.historico.append(registro)
            return {"ok": False, "erro": "comando irreversivel ou perigoso; nunca executo"}
        if not s._binario_permitido(cmd):
            registro.update(ok=False, razao="fora da allowlist")
            s.historico.append(registro)
            return {"ok": False, "erro": "binario fora da allowlist autorizada"}
        if not bool(s.aprovar(cmd, motivo)):
            registro.update(ok=False, razao="sem aprovacao")
            s.historico.append(registro)
            return {"ok": False, "erro": "aguardando sua autorizacao"}
        try:
            argv = shlex.split(cmd)
            r = subprocess.run(argv, capture_output=True, text=True,
                               cwd=s.raiz, timeout=s.timeout)
            out = {"ok": r.returncode == 0, "codigo": r.returncode,
                   "saida": r.stdout[:4000], "erro": r.stderr[:2000]}
        except subprocess.TimeoutExpired:
            out = {"ok": False, "erro": f"tempo excedido ({s.timeout}s)"}
        except Exception as e:
            out = {"ok": False, "erro": str(e)}
        registro.update(ok=out.get("ok"), saida=(out.get("saida") or "")[:200])
        s.historico.append(registro)
        return out
