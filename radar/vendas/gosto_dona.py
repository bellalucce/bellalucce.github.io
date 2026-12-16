"""Gosto da dona na ORDEM da fila do grupo (15/12/2026 21h, dona: "vc prefere pasta de dente do que uma bolsa bonita
dessa?????" / "não é possível que até agora vc não aprendeu nada das coisas que eu considero boas coisas").

Só muda a ORDEM (quem sobe e quem desce na fila); quem barra (segurança, réplica, proibido) segue sendo o curador e os
revisores. As palavras ficam em config/gosto_dona.json para ela ajustar. Nível = maior peso positivo que bateu no título
+ menor peso negativo que bateu (perfume masculino: +2 −2 = neutro). Memória: 05-Memoria/gosto-da-dona-grupo-1512.md.
"""
from __future__ import annotations

import json
import re

from vendas import config

ARQ = config.CONFIG / "gosto_dona.json"
_cache: dict = {"mtime": None, "cfg": None}


def _cfg() -> dict:
    """Lê o JSON (recarrega se o arquivo mudar); arquivo ausente ou quebrado = desligado."""
    try:
        mt = ARQ.stat().st_mtime
    except OSError:
        return {"ligado": False, "grupos": [], "pontos_por_nivel": 0}
    if _cache["mtime"] != mt:
        try:
            raw = json.loads(ARQ.read_text(encoding="utf-8"))
            grupos = [{"nome": g.get("nome", ""), "peso": float(g.get("peso") or 0),
                       "re": re.compile(g["palavras"], re.I)}
                      for g in raw.get("grupos", []) if g.get("palavras") and float(g.get("peso") or 0)]
            _cache["cfg"] = {"ligado": bool(raw.get("ligado", True)), "grupos": grupos,
                             "pontos_por_nivel": float(raw.get("pontos_por_nivel", 6))}
        except (ValueError, OSError, re.error, TypeError):
            _cache["cfg"] = {"ligado": False, "grupos": [], "pontos_por_nivel": 0}
        _cache["mtime"] = mt
    return _cache["cfg"]


def nivel(o: dict | str) -> int:
    """Inteiro: > 0 = ela gosta (sobe), < 0 = utilitário sem apelo (desce), 0 = neutro."""
    cfg = _cfg()
    if not cfg["ligado"]:
        return 0
    t = o if isinstance(o, str) else (o.get("titulo") or "")
    pesos = [g["peso"] for g in cfg["grupos"] if g["re"].search(t)]
    alto = max((p for p in pesos if p > 0), default=0)
    baixo = min((p for p in pesos if p < 0), default=0)
    return int(round(alto + baixo))


def pontos(o: dict) -> float:
    """Pontos somados ao score (pontuar)."""
    return nivel(o) * _cfg()["pontos_por_nivel"]


def motivo(o: dict | str) -> str:
    """Nomes dos grupos que bateram (para explicar na simulação)."""
    t = o if isinstance(o, str) else (o.get("titulo") or "")
    return "; ".join(g["nome"].split(" (")[0] for g in _cfg()["grupos"] if g["re"].search(t))
