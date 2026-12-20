"""Voz: prosodia variada, pausas naturais.

Edge TTS usa vozes gravadas por pessoas (nao concatenativas). O que soa artificial e
a prosodia plana. Aqui: quebra em frases, varia ritmo/tom por tipo de frase, e insere
respiros.

NAO foi ouvida: nenhum audio foi gerado neste ambiente (sem rede, sem saida de som).
"""
from __future__ import annotations
import re, asyncio, shutil, subprocess

VOZES = {
    "suave":    "pt-BR-FranciscaNeural",
    "serena":   "pt-BR-ThalitaNeural",
    "narradora":"pt-BR-FranciscaNeural",
}
VOZ = VOZES["serena"]

def frasear(texto: str) -> list[str]:
    """Quebra em unidades respiraveis: frase, virgula longa, ponto e virgula."""
    texto = re.sub(r"\s+", " ", texto).strip()
    partes = re.split(r"(?<=[.!?…])\s+|(?<=;)\s+", texto)
    out = []
    for p in partes:
        p = p.strip()
        if not p: continue
        if len(p) > 180:
            sub = re.split(r",\s+", p)
            acc = ""
            for s in sub:
                if len(acc) + len(s) < 120: acc = (acc + ", " + s).strip(", ") if acc else s
                else: out.append(acc + ","); acc = s
            if acc: out.append(acc)
        else:
            out.append(p)
    return out

def prosodia(frase: str) -> tuple[str, str, str]:
    """Ritmo, tom e pausa por tipo de frase. E isto que tira o som de robo."""
    if frase.endswith("?"):
        return "+2%", "+18Hz", "       "
    if frase.endswith("!"):
        return "+10%", "+26Hz", "   "
    if re.search(r"\b(mas|porém|contudo|entretanto)\b", frase, re.I):
        return "-4%", "+4Hz", "           "
    if len(frase) < 22:
        return "+5%", "+10Hz", "  "
    return "+6%", "+14Hz", "    "

async def _fala(frase: str, voz: str) -> bytes:
    import edge_tts
    rate, pitch, pausa = prosodia(frase)
    audio = b""
    async for c in edge_tts.Communicate(frase + pausa, voz, rate=rate, pitch=pitch).stream():
        if c["type"] == "audio": audio += c["data"]
    return audio

async def sintetizar(texto: str, voz: str = VOZ) -> bytes:
    """Concatena as frases com respiros - soa como alguem falando, nao lendo."""
    partes = frasear(texto)[:12]
    if not partes: return b""
    pedacos = []
    for f in partes:
        try: pedacos.append(await _fala(f, voz))
        except Exception as e: print("TTS:", e); break
    return b"".join(pedacos)

def sintetizar_sync(texto: str, voz: str = VOZ) -> bytes:
    return asyncio.run(sintetizar(texto, voz))

def listar_vozes():
    if shutil.which("edge-tts") is None: return ["(edge-tts nao instalado)"]
    r = subprocess.run(["edge-tts","--list-voices"], capture_output=True, text=True).stdout
    return [l for l in r.split("\n") if "pt-BR" in l]

if __name__ == "__main__":
    print("Unidades de fala:", frasear("Ola! Voce esta ai? Eu estava pensando em algo, mas talvez nao seja importante."))
    for f in frasear("Ola! Voce esta ai? Eu estava pensando em algo, mas talvez nao seja importante."):
        print("  ", repr(f), "->", prosodia(f)[:2])
