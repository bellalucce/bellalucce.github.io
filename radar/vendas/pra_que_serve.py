"""Produto coreano/em inglês só sai com UMA linha em português dizendo o que é e pra que serve.

16/12 19h08 (dona, post «Lilyeve Growturn Caffeine Peptide Brush Ampoule 100ml»: "Quando colocar produto coreano vc
precisa pesquisar e ver oq é, eu não entendi pra que serve"). Regra: título de marca coreana, ou que só diz o tipo
em inglês ("Serum", "Ampoule", "Toner"), sai com a linha «💡 O que é: …». Sem a linha, a oferta NÃO sai (vai para o fim).

A linha é escrita pelo MODELO LOCAL (Ollama; regra de tokens da dona: local primeiro) a partir do título + descrição
quando a oferta trouxer (sinais: descricao/caracteristicas) e fica em dados/achadinhos/pra_que_serve.json, por id.
O servidor não roda modelo: só LÊ esse arquivo (vai junto com o estado, nuvem.ARQS_ESTADO). Quem escreve é o PC
(`python -m vendas.pra_que_serve --fila`). Nunca promete efeito médico: a linha passa em `linha_ok`.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from vendas import config

ARQ = config.DADOS / "achadinhos" / "pra_que_serve.json"
ARQ_MARCAS = config.CONFIG / "marcas_coreanas.json"
MARCAS_PADRAO = ["Lilyeve", "Medicube", "COSRX", "Anua", "Beauty of Joseon", "Skin1004", "Round Lab", "Torriden",
                 "Numbuzin", "Some By Mi", "Laneige", "Innisfree", "Klairs", "Isntree", "Axis-Y", "Mixsoon", "Abib",
                 "Dr.G", "Etude", "Missha", "Mediheal", "Biodance", "d'Alba", "Ma:nyo", "Tirtir", "Rom&nd",
                 "Peripera", "Clio", "Holika", "Banila", "Madagascar Centella", "Celimax", "Purito", "Tocobo",
                 "Sulwhasoo", "Haruharu", "Beplain", "Dr. Jart", "Glory of Seoul"]
# o tipo só em inglês: se o título tem uma destas e nenhuma do português abaixo, ninguém sabe o que é
TIPO_INGLES = re.compile(r"(?i)\b(?:serum|ampoule|essence|toner|cleanser|cleansing|sun ?(?:cream|screen|stick)|"
                         r"suncream|sheet|pads?|patch|mist|emulsion|booster|scalp)\b")
TIPO_PT = re.compile(r"(?i)\b(?:sérum|soro|t[ôo]nico|hidratante|protetor|shampoo|xampu|condicionador|m[áa]scara|creme|"
                     r"lo[çc][ãa]o|sabonete|esfoliante|demaquilante|[óo]leo|batom|base|corretivo|bruma|b[áa]lsamo|"
                     r"limpeza|[áa]gua|esponja|ampola|facial|corporal|capilar|rosto|pele|cabelos?|bast[ãa]o|primer|"
                     r"anti\w*|bb|cc|olheiras|tratamento|labial|esmalte|unhas?|sobrancelhas?|[óo]leos|barba|banho|"
                     r"c[íi]lios|delineador|desodorante|iluminador|bronzer|kit|reparador)\b")
PROMESSA = re.compile(r"(?i)\b(?:cura|curar|trata|tratar|tratamento|elimina|eliminar|acaba com|clareia|clarear|"
                      r"rejuvenesce|antirrugas?|remove|previne|combate|cresce|crescer|crescimento|queda|calv[íi]cie|"
                      r"garante|comprovad\w+|dermatol\w+|anvisa|rem[ée]dio|medicinal|milagre)\b")
INGLES_SOLTO = {"the", "and", "for", "with", "serum", "ampoule", "essence", "cream", "mask", "toner", "scalp", "brush",
                "caffeine", "peptide", "hair", "skin", "care"}
MAX_POR_MINUTO = 4  # geração sob demanda (barrada_na_hora chama muito): o resto espera o preenchimento da fila
_sob_demanda = {"n": 0, "t": 0.0}
_rx: dict = {}


def marcas() -> list[str]:
    try:
        lista = json.loads(ARQ_MARCAS.read_text(encoding="utf-8-sig")).get("marcas") or []
        if lista:
            return [str(m) for m in lista]
    except (OSError, ValueError, AttributeError):
        pass
    return MARCAS_PADRAO


def _regex_marcas() -> re.Pattern:
    ms = marcas()
    if _rx.get("n") != len(ms):
        corpo = "|".join(re.escape(m).replace(r"\ ", r"[\s-]?") for m in ms)
        _rx.update(n=len(ms), rx=re.compile(r"(?<!\w)(?:" + corpo + r")(?!\w)", re.I))
    return _rx["rx"]


def eh_coreano(o: dict) -> bool:
    t = o.get("titulo") or ""
    return bool(_regex_marcas().search(t) or re.search(r"(?i)\bk-?beauty\b|\bcorean[oa]s?\b", t))


def precisa(o: dict) -> bool:
    """Marca coreana, ou título que só diz o tipo em inglês (sem nenhuma palavra do tipo em português)."""
    if o.get("grupo") not in (None, "beleza", "cabelo"):
        return False
    t = o.get("titulo") or ""
    if _regex_marcas().search(t):
        return not TIPO_PT.search(t)  # "Óleo de limpeza Anua…", "Missha protetor solar…": o título já diz o que é
    if re.search(r"(?i)k-?beauty|corean[oa]s?", t):
        return not TIPO_PT.search(t)  # "Kit Linha Coreana … Sérum": o próprio título já diz o que é
    return bool(TIPO_INGLES.search(t) and not TIPO_PT.search(t))


def _cache() -> dict:
    try:
        d = json.loads(ARQ.read_text(encoding="utf-8-sig"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _grava(d: dict) -> None:
    ARQ.parent.mkdir(parents=True, exist_ok=True)
    tmp = ARQ.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(ARQ)


def linha_ok(linha: str) -> bool:
    """Uma linha só, curta, em português simples, sem promessa médica e sem inglês solto."""
    s = (linha or "").strip()
    if not (25 <= len(s) <= 140) or "\n" in s or PROMESSA.search(s):
        return False
    pal = re.findall(r"[a-zà-ú']+", s.lower())
    return sum(1 for p in pal if p in INGLES_SOLTO) < 2


def da_oferta(o: dict) -> str:
    """A linha pronta no cache (só se ainda passa nas regras); '' se não tem."""
    c = _cache().get(str(o.get("id") or ""))
    return c["linha"].strip() if isinstance(c, dict) and linha_ok(c.get("linha") or "") else ""


def falta(o: dict) -> bool:
    """True = a oferta precisa da linha e não tem: não sai (fica para o fim da fila). No PC tenta gerar na hora (poucas
    por minuto); no servidor, sem modelo, só lê o cache."""
    if not precisa(o) or da_oferta(o):
        return False
    c = _cache().get(str(o.get("id") or ""))
    if isinstance(c, dict) and c.get("incerto_ate", 0) > time.time():
        return True  # o modelo não soube há pouco: não insiste a cada chamada
    agora = time.time()
    if agora - _sob_demanda["t"] > 60:
        _sob_demanda.update(n=0, t=agora)
    if _sob_demanda["n"] >= MAX_POR_MINUTO:
        return True
    _sob_demanda["n"] += 1
    try:
        return not gerar(o)
    except Exception:  # noqa: BLE001 — sem modelo (servidor) = fica sem a linha, não sai
        return True


def _texto_pagina(o: dict) -> str:
    """Descrição que a oferta já traz (Océane/ficha). Shopee Afiliados não traz (só o painel, proibido varrer)."""
    s = o.get("sinais")
    if isinstance(s, str):
        try:
            s = json.loads(s)
        except ValueError:
            s = {}
    s = s if isinstance(s, dict) else {}
    partes = [v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
              for k in ("descricao", "caracteristicas", "descricao_pagina") if (v := s.get(k))]
    return " ".join(partes)[:900]


SISTEMA = ("Você escreve UMA linha em português do Brasil para um grupo de WhatsApp de achadinhos, dizendo o que é o "
           "produto e pra que serve, em palavras simples, para quem nunca ouviu falar. Use só o que o título ou a "
           "descrição dizem (ex.: 'Brush Ampoule' = ampola com aplicador de escovinha; 'Caffeine' = cafeína; "
           "'Scalp' = couro cabeludo; 'Sunscreen' = protetor solar). NUNCA prometa tratamento, cura, crescimento, "
           "queda, clareamento ou efeito médico: use 'ajuda a', 'cuida de', 'dá'. Se não der para saber o tipo do "
           "produto com segurança, responda sabe=false e linha vazia. Exemplo: 'Tônico pro couro cabeludo com cafeína, "
           "em ampola com aplicador de escovinha'. Máximo 110 caracteres, sem emoji, sem aspas, sem palavras em inglês.")
SCHEMA = {"type": "object", "properties": {"sabe": {"type": "boolean"}, "linha": {"type": "string"}},
          "required": ["sabe", "linha"]}


def gerar(o: dict, modelo: str | None = None) -> str:
    """Pede ao modelo local, confere e grava. '' = incerto ou modelo fora do ar (fora do ar não grava nada)."""
    from vendas import revisor_local
    titulo = o.get("titulo") or ""
    pagina = _texto_pagina(o)
    pedido = f"Título: {titulo}\nLoja: {o.get('loja') or ''}" + (f"\nDescrição da página: {pagina}" if pagina else "")
    r = revisor_local.perguntar(SISTEMA, pedido, SCHEMA, modelo=modelo or revisor_local.MODELO, timeout=90.0,
                                num_predict=160)
    if not r:
        return ""
    linha = re.sub(r"^[\s💡•–-]*(?:o que é:)?\s*", "", str(r.get("linha") or ""), flags=re.I).strip().strip('"“”').rstrip(". ")
    linha = linha[:1].upper() + linha[1:]
    d = _cache()
    reg = {"titulo": titulo, "quando": time.strftime("%Y-%m-%d %H:%M")}
    if r.get("sabe") and linha_ok(linha):
        d[str(o.get("id") or "")] = {**reg, "linha": linha, "fonte": "modelo local + " + ("descrição" if pagina else "título")}
        _grava(d)
        return linha
    d[str(o.get("id") or "")] = {**reg, "linha": "", "fonte": "incerto", "incerto_ate": time.time() + 6 * 3600}
    _grava(d)
    return ""


# ---- 16/12 19h08 (dona: "nem que seja só traduzir uma parte do nome / PEPTÍDEO ALGUMA COISA"): o NOME também ganha as
# palavras-chave em português. Dicionário fixo em config/traducao_nome.json; só o que ele não cobre vai ao modelo local.
ARQ_DICIONARIO = config.CONFIG / "traducao_nome.json"
ARQ_DICIONARIO_COPIA = Path(__file__).with_name("traducao_nome.json")  # cópia que viaja com o código (o servidor não tem config/ na hora)
ARQ_PALAVRAS = config.DADOS / "achadinhos" / "traducao_palavras.json"  # cache do modelo local (vai ao servidor)
_TAMANHO = re.compile(r"(?i)^(?:\d+(?:[.,]\d+)?(?:ml|g|kg|l|oz|un|pcs|ea|x)|spf\s?\d+\+*|pa\+{1,4}|\d+x\d*)$")
_SAI = re.compile(r"^[^\w]+$")


def _dicionario() -> dict:
    for arq in (ARQ_DICIONARIO, ARQ_DICIONARIO_COPIA):
        try:
            d = json.loads(arq.read_text(encoding="utf-8-sig"))
            if isinstance(d, dict) and d:
                return d
        except (OSError, ValueError):
            continue
    return {}


def _palavras_modelo() -> dict:
    try:
        d = json.loads(ARQ_PALAVRAS.read_text(encoding="utf-8-sig"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _tokens(titulo: str) -> list[str]:
    t = re.sub(r"(?i)(\d)\s+(ml|g|kg|oz)", r"", titulo)
    t = re.sub(r"(?i)(spf)\s+(\d)", r"", t)
    t = re.sub(r"[(),;]", " ", t)
    return [x for x in t.split() if x and not _SAI.match(x)]


def analisar(titulo: str, dic: dict | None = None) -> dict:
    """Parte o título em nome (marca + linha), palavras do dicionário por tipo e sobras (palavras que ele não cobre)."""
    dic = dic or _dicionario()
    cats = {c: dic.get(c) or {} for c in ("tipo", "adjetivo", "ingrediente", "alvo", "forma")}
    ignorar = {str(x).lower() for x in dic.get("ignorar") or []}
    toks = _tokens(titulo)
    baixo = [re.sub(r"^[^\w]+|[^\w]+$", "", x.lower()) for x in toks]
    marca = _regex_marcas().search(titulo)
    marca_txt = marca.group(0).lower().split() if marca else []
    maxn = max((len(k.split()) for c in cats.values() for k in c), default=1)
    achados = {c: [] for c in cats}
    nome, sobras, extras = [], [], []
    visto_conhecido, i, grupo = False, 0, []

    def fecha_grupo():
        if grupo:
            sobras.append(" ".join(grupo))
            grupo.clear()

    while i < len(toks):
        w = baixo[i]
        if marca_txt and baixo[i:i + len(marca_txt)] == marca_txt:  # a marca é sempre parte do nome
            if visto_conhecido:
                fecha_grupo()
            nome.extend(toks[i:i + len(marca_txt)])
            i += len(marca_txt)
            continue
        if _TAMANHO.match(toks[i]) or (visto_conhecido and re.match(r"^\d+(?:[.,]\d+)?%?$", toks[i])):
            fecha_grupo()
            extras.append(toks[i].upper() if re.match(r"(?i)^(spf|pa)", toks[i]) else toks[i])
            i += 1
            continue
        casou = None
        for n in range(min(maxn, len(toks) - i), 0, -1):
            chave = " ".join(baixo[i:i + n])
            for c, m in cats.items():
                if chave in m:
                    casou = (c, m[chave], n)
                    break
            if casou:
                break
        if casou:
            fecha_grupo()
            visto_conhecido = True
            if casou[1] not in achados[casou[0]]:
                achados[casou[0]].append(casou[1])
            i += casou[2]
            continue
        if w in ignorar or not w:
            fecha_grupo()
            i += 1
            continue
        (grupo if visto_conhecido else nome).append(toks[i])
        i += 1
    fecha_grupo()
    return {"nome": nome, "achados": achados, "sobras": sobras, "extras": extras}


def _junta(itens: list[str]) -> str:
    return itens[0] if len(itens) == 1 else ", ".join(itens[:-1]) + " e " + itens[-1]


def _sobras_traduzidas(sobras: list[str], usa_modelo: bool) -> list[str]:
    """Palavras fora do dicionário: cache do modelo local; sem cache, tenta o modelo (PC) e senão fica como veio."""
    cache = _palavras_modelo()
    saida = []
    for s in sobras:
        chave = s.lower()
        if chave in cache and cache[chave]:
            saida.append(cache[chave])
            continue
        tr = ""
        if usa_modelo:
            try:
                tr = _gera_palavra(s)
            except Exception:  # noqa: BLE001 — sem modelo (servidor): a palavra fica como veio
                tr = ""
        saida.append(tr or s)
    return saida


def _gera_palavra(palavra: str) -> str:
    """Modelo local traduz só a sobra (ex.: 'Heartleaf' → 'houttuynia'); guarda no cache. '' = não soube."""
    from vendas import revisor_local
    sistema = ("Você traduz o pedaço de nome de produto de cosmético (coreano/inglês) para português do Brasil, bem curto, "
               "em minúsculas. Se for nome próprio, marca ou ingrediente sem tradução usual, devolva igual. Se não souber, "
               "sabe=false. Sem explicação.")
    r = revisor_local.perguntar(sistema, f"Pedaço: {palavra}", {"type": "object", "properties": {
        "sabe": {"type": "boolean"}, "traducao": {"type": "string"}}, "required": ["sabe", "traducao"]},
        timeout=60.0, num_predict=40)
    if not r or not r.get("sabe"):
        return ""
    tr = str(r.get("traducao") or "").strip().strip('"“”').rstrip(". ")
    if not tr or len(tr) > 40 or "\n" in tr or PROMESSA.search(tr):
        return ""
    cache = _palavras_modelo()
    cache[palavra.lower()] = tr
    ARQ_PALAVRAS.parent.mkdir(parents=True, exist_ok=True)
    tmp = ARQ_PALAVRAS.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(ARQ_PALAVRAS)
    return tr


def nome_com_traducao(titulo: str, usa_modelo: bool = False) -> str:
    """«Lilyeve Growturn Caffeine Peptide Brush Ampoule 100ml» → «Lilyeve Growturn – Ampola com Cafeína e Peptídeo
    para o couro cabeludo (com escovinha), 100ml». Sem nada do dicionário no título, devolve o título como veio."""
    a = analisar(titulo)
    ac = a["achados"]
    if not (ac["tipo"] or ac["ingrediente"] or ac["alvo"] or ac["forma"]):
        return titulo
    ing = [x[:1].upper() + x[1:] for x in ac["ingrediente"]] +           [x[:1].upper() + x[1:] for x in _sobras_traduzidas(a["sobras"], usa_modelo)]
    pt = _junta([x[:1].upper() + x[1:] for x in ac["tipo"]]) if ac["tipo"] else ""
    if ac["adjetivo"]:
        pt = (pt + " " if pt else "Produto ") + _junta(ac["adjetivo"])
    if ing:
        pt = (pt + " com " if pt else "Com ") + _junta(ing)
    if ac["alvo"]:
        pt = (pt + " para " if pt else "Para ") + _junta(ac["alvo"])
    if ac["forma"]:
        pt += (" " if pt else "") + "(com " + _junta(ac["forma"]) + ")"
    if a["extras"]:
        pt += ", " + ", ".join(a["extras"])
    nome = " ".join(a["nome"]).strip()
    final = f"{nome} – {pt}" if nome else pt
    return final if len(final) <= 190 else titulo


def linha_do_post(o: dict) -> str:
    """Linha pronta para a legenda: «💡 O que é: …» ('' quando a oferta não precisa ou não tem)."""
    if not precisa(o):
        return ""
    s = da_oferta(o)
    return f"💡 O que é: {s}" if s else ""


def preencher(ofertas: list[dict], limite: int = 40) -> dict:
    """PC: escreve a linha das ofertas que precisam e ainda não têm."""
    r = {"feitas": 0, "incertas": 0, "ja_tinham": 0}
    for o in ofertas:
        if not precisa(o):
            continue
        if da_oferta(o):
            r["ja_tinham"] += 1
        elif r["feitas"] + r["incertas"] < limite:
            r["feitas" if gerar(o) else "incertas"] += 1
        nome_com_traducao(o.get("titulo") or "", usa_modelo=True)  # guarda no cache as palavras fora do dicionário
    return r


if __name__ == "__main__":
    import argparse
    from vendas import achadinhos, db
    ap = argparse.ArgumentParser(description="Linha 'o que é' dos produtos coreanos/em inglês")
    ap.add_argument("--fila", action="store_true", help="preenche as ofertas aprovadas das últimas 48 h")
    ap.add_argument("--id", action="append", default=[], help="gera para este id")
    ap.add_argument("--limite", type=int, default=40)
    a = ap.parse_args()
    ofs = [dict(x) for i in a.id for x in db.consultar("SELECT * FROM ofertas WHERE id = ?", (i,))]
    for o in ofs:
        gerar(o)
    if a.fila:
        ofs = [dict(x) for x in achadinhos.melhores(48, 20000)]
        print(preencher(ofs, a.limite))
    for o in ofs:
        if precisa(o):
            print(o["id"], "|", (o["titulo"] or "")[:60], "|", da_oferta(o) or "— sem linha")
