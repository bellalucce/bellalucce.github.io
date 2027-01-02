"""Radar de achadinhos: acha as MELHORES promoções (Amazon, Mercado Livre, Shopee e outras) a cada 20 min, sem gastar
o limite do Claude (roda pela tarefa do Windows "Hermes - achadinhos"). Estudo e decisões:
cerebro/50-Decisoes/2026-09-29-Grupo-de-achadinhos.md

Fontes (só páginas públicas permitidas no robots.txt, poucas requisições por ciclo):
- Promobit (comunidade que vota as ofertas; cobre Amazon/ML/Shopee/Magalu…): páginas "em alta", "recentes" e categorias
  do nosso foco. Sinais de qualidade: TOP_OFFER, avaliações "great/amazing", curtidas, cliques, % de desconto.
- Mercado Livre: NÃO raspar — o robots.txt do ML proíbe robôs de IA (ClaudeBot/GPTBot "Disallow: /"). ML entra pelo
  painel oficial de afiliados. Amazon idem (robots proíbe ClaudeBot): ofertas da Amazon vêm pela Promobit ou PA-API.
- (depois do cadastro do usuário) Shopee Afiliados Open API — productOfferV2 oficial, com comissão.
O link da loja é resolvido só para as ofertas aprovadas; o código de afiliado de terceiros é removido e trocado pelo
nosso quando existir (config/segredos.json → "afiliados": {"amazon_tag": "...", ...}).
"""
import functools
import html as _html
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx

from vendas import config, db, ganchos, gosto_dona, pra_que_serve

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0 Safari/537.36", "Accept-Language": "pt-BR,pt;q=0.9"}
PROMOBIT = "https://www.promobit.com.br"
PAGINAS_PROMOBIT = ["/promocoes/em-alta/", "/promocoes/recentes/", "/promocoes/perfumes-e-beleza/",
                    "/promocoes/moda-e-calcados-femininos/", "/promocoes/saude-e-higiene/",
                    "/promocoes/utensilios-domesticos/", "/promocoes/casa-e-construcao/", "/promocoes/menor-preco/",
                    "/promocoes/loja/magazine-luiza/",  # Magalu (pedido do usuário; o site da Magalu bloqueia robôs)
                    # 30/09: resto da linha do grupo (bebê, fitness) e joias/relógios (tipo de oferta "premium" dos grupos)
                    "/promocoes/bebes-e-criancas/", "/promocoes/suplementos-e-fitness/", "/promocoes/relogios-e-joias/",
                    # 30/09 04h: lojas de beleza (linha principal do grupo) — teste: 24/20/7/6 aprovadas por página
                    "/promocoes/loja/beleza-na-web/", "/promocoes/loja/sephora/", "/promocoes/loja/epoca-cosmeticos/",
                    "/promocoes/loja/natura/",
                    # 30/09 15h (dona: vídeos de GRIFE → o grupo precisa ter grife de verdade): Farfetch = luxo
                    # (Ray-Ban de R$ 1.030 por R$ 515 no teste); Dafiti/Zattini/Amazon/Magalu/Vivara não trouxeram produto
                    "/promocoes/loja/farfetch/",
                    # 01/10: The Beauty Box (grupo Boticário) = perfume importado de grife (teste: 8 de 32 eram grife)
                    "/promocoes/loja/the-beauty-box/"]

# categoria da fonte → grupo mostrado na vitrine
GRUPOS = {
    "beleza": ["perfumes-e-beleza", "saude-e-higiene", "beleza", "perfume", "maquiagem"],
    "moda": ["moda-e-calcados-femininos", "moda-e-calcados-masculinos", "relogios-e-joias", "mochilas-e-malas"],
    "casa": ["casa-e-construcao", "moveis-e-decoracao", "cama-mesa-e-banho", "utensilios-domesticos",
             "eletroportateis", "eletrodomesticos", "ferramentas-e-jardim"],
    "eletronicos": ["eletronicos-audio-e-video", "informatica", "smartphones-tablets-e-telefones", "games",
                    "cameras-filmadoras-e-drones"],
    "mercado": ["supermercado-e-delivery", "bebidas"],
    "infantil": ["bebes-e-criancas", "brinquedos-e-hobbies"],
    "esporte": ["esporte-e-lazer", "suplementos-e-fitness"],
    "pet": ["petshop"],
}
PALAVRAS = {  # para o ML, que não diz a categoria na página de ofertas
    "beleza": r"perfume|batom|gloss|maquiag|base |rímel|rimel|sérum|serum|creme|hidratante|protetor solar|shampoo|condicionador|"
              r"skincare|máscara facial|mascara facial|esmalte|secador|chapinha|escova|delineador|paleta|blush|colônia|body splash|"
              r"p[óo] (?:compacto|facial|solto)|powder|\bpact\b|cushion|"  # 01/10: "innisfree… powder pact" caía em outros
              # 13/10 (dona mandou a máscara labial da Eudora que a coleta deixou em "outros"): tudo de lábio é beleza
              r"labial|labiais|\blips?\b|"
              # 13/10 (dona: "vê se tem mais coisa q é de beleza e não tá entrando como beleza"): em 7 dias, ~170 ofertas de
              # olho/rosto, skincare, corpo, unha e cabelo ficaram em "outros" (Shopee e ML). Cada termo foi testado contra os
              # títulos reais do banco; as âncoras tiram o que NÃO é beleza (piercing, corretivo escolar, primer de tinta,
              # máscara de dormir/solda, gel de limpeza de teclado, viseira, roupa com FPS, sabonete de bebê, unha de pet)
              r"c[íi]lios|(?<!piercing )(?<!piercing de )(?<!piercing para )so[mb]{1,2}rancelha|curvex|"
              r"corretivo(?! (?:postural|de postura|ortop|de solo|em fita|escolar))"
              r"(?!.*(?:\bbic\b|papelaria|\bfita\b|toque m[áa]gico|faber|mercur|errorex))|"
              r"(?<!tinta )(?<!fundo )\bprimer\b(?! (?:automotivo|universal|ep[óo]xi|pu\b|para (?:parede|metal|madeira|pl[áa]stico)))|"
              r"iluminador(?:es)? (?:l[íi]quido|facial|em p[óo]|em bast[ãa]o|compacto|cremoso|corporal|stick)|"
              r"contorno (?:facial|l[íi]quido|em bast[ãa]o|cremoso)|bronzer|bronzeador|"
              r"sombras? (?:l[íi]quida|matte|cremosa|compacta|em p[óo]|para olhos|de olhos)|eyeliner|l[áa]pis (?:para|de|p/) olhos?|"
              r"^(?!.*penteadeira).*?\bmake ?up\b|esponjas? de p[óo]|kabuki|\b[bc]{2} cream\b|"
              r"demaquil|micelar|esfoliante|\bbalm\b|"
              r"\bbrum(?:a|inha)s? (?:fixador|facial|matte|nutri|selante|spray|rosa mosqueta|volumizador|hidratante|refrescante|ilumin)|"
              # máscara sozinha só com volume/peso no título (de cílios, de cabelo): "máscara de dormir/fantasia" fica fora
              r"m[áa]sc[áa]ras?\b(?! (?:descart|cir[úu]rgic|pff2|n95|kn95|de (?:dormir|prote[çc][ãa]o|solda|mergulho|carnaval)))"
              r"(?=.*\d ?(?:ml|g|kg)\b)|"
              r"m[áa]sc[áa]ras? de (?:hidrata|tratamento|nutri|reconstru)|"
              r"gel de limpeza(?!.*(?:teclado|automotiv|carro|painel|notebook|multiuso|poeira))|limpeza de pele|cleans(?:ing|er)|skin care|"
              r"protetor facia(?:l|is)(?!.*(?:viseira|\bepi\b|acr[íi]lic|ro[çc]adeira|solda|shield|capacete))|"
              r"(?:fluido|t[ôo]nico|limpeza|massageador|sauna|vaporizador|argila|tratamento) facia(?:l|is)|prot\.? solar|"
              # FPS só junto de ml/g (protetor em stick/fluido) e nunca em roupa, chapéu ou guarda-sol
              r"^(?!.*(?:camis|blusa|chap[ée]u|bon[ée]|guarda-?(?:sol|chuva)|sombrinha|roupa|manguito|luva|tecido|biqu[íi]ni)).*?"
              r"(?:\bfps ?\d.*\d ?(?:ml|g)\b|\d ?(?:ml|g)\b.*\bfps ?\d)|"
              r"antissinais|anti-?idade|anti-?rugas|\bacne\b|melasma|\bestrias\b|"
              r"retinol|niacinamida|[áa]cido (?:hialur[ôo]nico|glic[óo]lico|salic[íi]lico)|centella|panthenol|pantenol|ampoule|\bscalp\b|"
              r"\blo[çc][ãa]o\b|(?:hidrante|manteiga|[óo]leos?) corpora(?:l|is)|[óo]leos? (?:reparador|de tratamento)|"
              r"[óo]leos? vegeta(?:l|is) (?:de )?(?:rosa mosqueta|r[íi]cino|am[êe]ndoa|argan|coco|jojoba|semente|abacate|alecrim)|"
              r"bio-?oil|rosa mosqueta|"
              r"^(?!.*(?:\bbaby\b|pampers|pom pom)).*?(?<!porta )(?<!porta-)(?<!para )(?<!de )sabonete(?!ira)|antitranspirante|"
              r"desodorantes? (?:aeros+ol|roll-?on|spray|stick|em creme|col[ôo]nia|corporal)|^(?:kit )?(?:\d+ )?desodorante|"
              r"\bunhas?\b(?! (?:(?:de|para|dos?) )?(?:c[ãa]es|cachorros?|gatos?|pets?)\b)|manicure|pedicure|cut[íi]cula|top coat|"
              r"nail (?:art|drill)|"
              r"depilador|depila[çc][ãa]o|redutor de pelos|\bgua ?sha\b|henna|\bcachos\b|^(?!.*\bgumm).*?\bhair\b|pomada modeladora|"
              r"sun (?:fluid|cream|stick|serum|gel|milk|essence)|sunscreen|lola cosmetics|cadiveu|forever liss|kerasys|tsubaki|"
              r"\bamend\b|\bbra[ée]\b|darrow|cerave|\bnivea\b|neostrata|adcos|granado|eudora|botic[áa]rio|"
              r"sheglam|too faced|maybelline|niina secrets|franciny ehlke|real techniques|lattafa|^(?!cd\b).*?lanc[ôo]me",
    "moda": r"tênis|tenis|camiseta|blusa|vestido|calça|calca|bolsa|sandália|sandalia|jaqueta|moletom|relógio|relogio|óculos|mochila|biquíni|"
            r"blazer|saia|regata|cropped|shorts?|bermuda|macacão|cardigan|sapatilha|rasteir|"  # 01/10 (Rafa): blazer caía em outros
            # 06/10 (Eva, vitrine fiel): joia/bijuteria e calçado fofo da divulgação caíam em "outros" e nunca entravam no grupo
            r"\bbrincos?\b|\bcolar(?:es)?\b|bijuteria|semijoia|gargantilha|choker|pulseira|bracelete|\btiara\b|presilha|"
            r"\bmules?\b|scarpin|tamanco|mary ?jane|"
            # 09/10 (dona: "bolsa, sapato, acessório, pijama e tal"): pijama/roupa de dormir, cinto e calçado
            r"\bpijamas?\b|\bcamisolas?\b|baby[- ]?doll|short[- ]?doll|\bcintos?\b|papete|anabela",
    "casa": r"panela|colchão|colchao|toalha|lençol|lencol|travesseiro|aspirador|air fryer|fritadeira|liquidificador|cafeteira|"
            r"organizador|cortina|tapete|jogo de cama|potes|faqueiro|ventilador|micro-ondas|geladeira|fogão",
    "eletronicos": r"smart ?tv|notebook|(?<!renova[çc][ãa]o )celular|smartphone|fone|headset|monitor|tablet|carregador|ssd|mouse|teclado|caixa de som|câmera|camera",
    "mercado": r"café|cafe|leite|cerveja|vinho|chocolate|sabão|detergente|papel higiênico|fralda",
    "esporte": r"creatina|whey|pré-treino|halter|esteira|bicicleta|academia|suplemento|colágeno",
}
PALAVRAS["eletronicos"] += r"|motorola|samsung|iphone|xiaomi|redmi|galaxy|kindle|echo dot|alexa|smartwatch|playstation|xbox"
# 08/11 03h (inspetor da escola LoRA): "Lapis Olhos Esfumador" e "Inoar… Super Ampola" ficavam em "outros" e o curador pulava
PALAVRAS["beleza"] += r"|l[áa]pis (?:de )?olhos?|esfumador|\bampolas?\b"
# 15/11 00h20 (Claude; regra da dona 05/11 "homem, mulher, casa" para as cópias): na conferência de 14/11, 210 ofertas
# das referências caíram em "fora do que vendemos" e várias eram do nicho: moda íntima (sutiã/cueca Lupo, lingerie,
# body feminino, meias), chinelo, mala, e casa (jogo americano, cesta, lixeira, mesa de cabeceira, papel de parede, rack)
PALAVRAS["moda"] += (r"|lingerie|calcinhas?|suti[ãa]s?|cuecas?|\bmeias?\b(?! cal[çc]a)|\bbody\b(?! (?:splash|spray|"
                     r"oil|lotion|hidrat|cream|creme|wash|scrub))|chinelos?|\bmalas?\b|pochete|carteira (?:feminina|masculina)")
PALAVRAS["casa"] += (r"|jogo americano|sousplat|\bcestas?\b|lixeira|mesa de cabeceira|criado[- ]mudo|papel de parede|"
                     r"aparador|\brack\b|espregui[çc]adeira|\bbandejas?\b|t[áa]bua de (?:corte|frios)|banquetas?|"
                     r"prateleira|lumin[áa]ria|abajur|\bvasos? (?:decorativ|de planta|para planta)|porta[- ]retrato|"
                     r"pisca[- ]pisca|enfeites? de natal|[áa]rvore de natal|decora[çc][ãa]o|jogo de toalhas|"
                     r"jogo de (?:pratos|copos|ta[çc]as|talheres)|\bta[çc]as\b|organizadora?s?\b")
# 15/11 01h15 (Claude; mesma regra das cópias): de 14 a 15/11 ainda caíam em "outros" (e fora da cópia) beleza de marca
# (L'Oréal Elseve, Hada Labo, Mari Maria, Wella Oil Reflections, OBgE) e casa (taça, vela, vaso de parede, manta,
# presépio/enfeite de natal, bowls, sanduicheira) e boné/viseira
PALAVRAS["beleza"] += (r"|[óo]leos? de limpeza|\boil control\b|\bfinisher\b|iluminador(?:es)? bast[ãa]o|efeito teia|"
                       r"\bcapilar(?:es)?\b|\belseve\b|l'?or[ée]al paris|k[ée]rastase|\bkeune\b|\bwella\b|\bredken\b|"
                       r"\bjoico\b|\btruss\b|\bhaskell\b|salon line|hada labo|mari ?maria|\bvult\b|ruby rose|\bobge\b|"
                       r"oil reflections")
PALAVRAS["moda"] += r"|\bbon[ée]s?\b|\bviseira\b(?!.*(?:solda|\bepi\b|prote[çc][ãa]o facial|acr[íi]lic))|chap[ée]u"
PALAVRAS["casa"] += (r"|\bta[çc]as?\b|\bvelas? (?:decorativ|arom[áa]tic|perfumad)|cachep[ôo]|vasos? de parede|"
                     r"natalin[oa]s?\b|pres[ée]pio|papai noel|quadros? (?:decorativ|com moldura|a[34]\b)|peseira|"
                     r"\bmantas?\b(?! (?:t[ée]rmica|asf[áa]ltica|l[íi]quida|acr[íi]lica para))|edredom|cobertor|"
                     r"almofadas?(?! (?:de carimbo|para carimbo))|\bbowls?\b|tigelas?|assadeira|forma de bolo|"
                     r"cortador(?:es)? de biscoito|sanduicheira|torradeira|batedeira|chaleira el[ée]trica|\btalheres\b")
# 13/11 (Claude 09/10, Caixa): "Wella … Shamp 250ml + Cond 200ml" ficava em "outros" pela abreviação
PALAVRAS["beleza"] += r"|\bshamp\b|\bcond\b(?=\s*\d)"
# 20/11 05h55 (Claude, varredura das "outros" fora do nicho): pincel de rosto/maquiagem, brow lamination, lash lifting,
# depilatório e a linha Tododia (Natura) ficavam em "outros"; pincel automotivo segue fora (sem rosto/maquiagem)
PALAVRAS["beleza"] += (r"|pincel (?:profissional )?(?:grande |pequeno )?(?:para |de )?(?:rosto|maquiagem|base|blush|sombra|"
                       r"p[óo]|corretivo|contorno|esfumar)|\bmacrilan\b|brow lamination|lash lifting|depilat[óo]ri|\btododia\b")
# Linha do grupo (usuário, 29/09 noite): beleza/cabelo/perfume primeiro; fitness, casa viral e bebê; moda; pet só de
# marca popular. Peso somado ao score — segue uma linha em vez de "aleatório".
PESO_GRUPO = {"beleza": 10, "cabelo": 10, "perfume": 9, "esporte": 7, "casa": 6, "infantil": 6, "moda": 5, "pet": 3,
              "eletronicos": 0}
CABELO = re.compile(r"shampoo|xampu|condicionador|m[áa]scara capilar|capilar|cabelo|secador(?! de (?:lou[çc]a|pratos?))|chapinha|prancha(?! abdominal)|babyliss|"
                    r"escova (secadora|alisadora|rotativa)|modelador de cachos|finalizador|leave-?in|[óo]leo capilar|"
                    r"t[ôo]nico capilar|progressiva|tintura|coloraç|anti-?queda|acidificante|bif[áa]sic|"
                   r"k[ée]rastase|\bshamp\b|\bsh\.? ?\+ ?cond\b|\bcond\b(?=[^|]{0,40}\b(?:\d+ ?ml|\d+ ?l)\b)|"
                   r"wella (?:professionals|invigo|fusion|oil reflections|nutri)|"
                   # 07/11 (HERMES): kits de cabelo do ML sem "shampoo" no título caíam em "outros" e a Mila local
                   # acusava "fora do nicho" (Kit Dacca Cauterização, Kit Fattore Fórmula 12 em 1, Kit Prohair)
                   r"cauteriza[çc]|p[óo]s[- ]?qu[íi]mica|\bdacca\b|\bfattore\b|\bprohair\b|\bsha ?\+ ?con\b|"
                   # 20/11 05h20 (Caixa HERMES, inspetor da escola): «Protetor Térmico Liss Express Felps» caía em
                   # "outros" e o curador ensinava "fora do nicho"; protetor de panela/forno/notebook segue fora
                   r"protetor t[ée]rmico(?! (?:para |de |p/ )?(?:panelas?|forno|mesa|cozinha|notebook|celular|motor|"
                   r"escapamento|fog[ãa]o|churrasqueira))|\bfelps\b|"
                   # 20/11 05h55 (Claude, varredura das "outros" que saíam fora do nicho): alisante, henê, reparador de
                   # pontas, Uniq One, cacheador e pente de fitagem são cabelo
                   r"alisante|\bhen[êe]\b|\bembelleze\b|reparador de pontas|uniq one|cacheador|instacachos|"
                   r"pente (?:para |de )?(?:fitagem|cabelo|cachos)|todecacho",
                   re.I)  # 01/10: Lola Rapunzel; 03/10: bifásico Dove = cabelo; 06/10: Kérastase Masque; 10/10: "Shamp + Cond" (Wella caiu em "outros")
FITNESS = re.compile(r"bicicleta ergom|esteira|legging|top fitness|conjunto fitness|academia|halter|anilha|el[áa]stico de "
                     r"exerc|colchonete|yoga|pilates|whey|creatina|pr[ée]-?treino|squeeze|coqueteleira|corda de pular|"
                     r"suplemento em p|hipercal|carboidrat|albumina|bioimped|pasta de amendoim|barra de prote|"
                     r"termog[êe]nic|probi[óo]tic|\bprotein\b|isolate", re.I)
# 15/10 (dona: "olha o nome… nome do grupo… quem deixou isso passar?"): a Rafa pôs a anotação dela no --texto do pedido
# e 6 posts saíram com "RAFA: REFERÊNCIA PROMOS & CUPONS #2 15/10 11:57 — …". Nunca no post: nome de agente com ":",
# "referência", nome de grupo de referência/concorrente, "#2"/"#051".
NOTA_INTERNA = re.compile(r"(?i)\b(?:rafa|bia|beto|rita|nina|odete|cora|dani|mila|eva|marcos|tati|zélia|thaís|duda)\s*:|"
                          r"refer[êe]ncia|universo (?:das )?promos|promos ?& ?cupons|clube delas|entre mulheres|"
                          r"promos da ca\b|poor paty|#\d{1,3}\b")
BEBE = re.compile(r"fralda|len[çc]o umedecido|\bbeb[êe]s?\b|infantil|mamadeira|chupeta|carrinho de beb|body infantil|"
                  r"banheira|trocador|kit ber[çc]o|brinquedo", re.I)
# pet: só o que vende muito e serve para qualquer bicho (nada de remédio nem ração específica)
PET_POPULAR = re.compile(r"whiskas|pedigree|golden|premier|gran plus|special (dog|cat)|friskies|dog chow|cat chow|"
                         r"areia (sanit|higi)|tapete higi|arranhador|caminha|cama pet|comedouro|bebedouro|fonte para gato|"
                         r"brinquedo (pet|para (c[ãa]es|gatos))|coleira|peitoral", re.I)
FORA = re.compile(  # fora da linha do grupo (pedido do usuário): automotivo, remédios, peças, industrial
    r"automotiv|para-?brisa|palheta|taramps|m[óo]dulo (amplificador|de pot[êe]ncia)|som automotivo|alto-?falante automot|"
    r"pneu|[óo]leo (de )?motor|aditivo|farol|retrovisor|som para carro|"
    # 30/09 (auditoria do site): shampoo DE CARRO caía em "cabelo"; bike/patinete elétrico e soprador em "infantil"
    r"vonixx|lava[- ]?autos?|(?<!infantil )(?<!cadeirinha )para carros?\b|veicular|bike el[ée]trica|"
    r"patinete el[ée]tric|carregador (de )?bike|soprador|\bgamer\b|drone|"
    # suplemento em cápsula parece remédio (usuário: nada de remédio); colágeno/whey em pó continuam
    # (cápsula de café — Dolce Gusto/Nespresso — é achadinho de cozinha, não remédio)
    r"^(?!.*(caf[ée]\b|dolce gusto|nespresso|tr[êe]s cora))(.*?)(\d+ ?c[áa]psulas|\bem c[áa]psulas?\b|\d+ ?(c[áa]ps|tabs?|tabletes)\b)|"
    r"coenzima|c[úu]rcuma|metilcobalamina|vitamina b ?\d|melatonina|seringa|insulina|agulha|compress[ãa]o \d|raspador (de )?l[íi]ngua|"
    # Lei 11.265/2006 (NBCAL): proibido PROMOVER mamadeira, bico, chupeta, fórmula infantil e afins
    r"mamadeira|chupeta|bicos? (de mamadeira|ortod|de silicone)|protetor de mamilo|f[óo]rmula infantil|leite infantil|"
    r"composto l[áa]cteo|\bnan (supreme|comfor|pro)|aptamil|nestog[êe]no|milnutri|papinha|"
    r"simparic|bravecto|nexgard|credeli|verm[íi]fugo|antipulgas|medicamento|rem[ée]dio|comprimidos? de|"
    r"ra[çc][ãa]o .*(renal|urin|gastro|hipoalerg|obes|hep[áa]t|terap|veterin|diet)|"
    r"placa de v[íi]deo|processador (intel|amd|ryzen|core)|placa-?m[ãa]e|mem[óo]ria ram|fonte atx|gabinete gamer|"
    r"rolamento|parafuso|disjuntor|cabo flex|fio el[ée]tric|v[áa]lvula|mangueira de press|motor el[ée]tric|"
    # 01/12 15h (dona: "controle remoto, cara, saiu assim de um nicho que a gente nunca esteve"; post do ML 13h04
    # "Kit 3 Controle Remoto Universal… Portão Eletrônico… Cerca Elétrica"): segurança de casa/portão fica fora
    r"controle remoto|port[ãa]o (?:eletr|autom)|cerca el[ée]tric|alarme (?:residencial|de seguran|sem fio)|interfone|"
    r"fechadura (?:eletr|digital|biom)|c[âa]mera (?:de seguran|ip\b|wi-?fi)|sensor de presen|"
    r"livro|apostila|camiseta de time|uniforme (escolar|de time|profissional|militar)|"
    r"inalador|nebulizador|ox[íi]metro|medidor de press|aparelho de press|term[ôo]metro cl[íi]nic|glicos|palmilha", re.I)
STOP = {"de", "da", "do", "das", "dos", "com", "para", "e", "em", "a", "o", "kit", "c", "p", "sem", "novo", "nova",
        "original", "promo", "oferta", "unidade", "un", "pcs", "peças", "pecas", "the"}


def chave_produto(titulo: str) -> str:
    """'Kit 2 Alicates de Cutícula Inox' → 'alicates cuticula': tipo do produto (2 primeiras palavras relevantes),
    para mostrar só o MELHOR de cada tipo (pedido do usuário: 'não precisa de 4, escolhe o melhor')."""
    import unicodedata
    t = unicodedata.normalize("NFKD", titulo.lower()).encode("ascii", "ignore").decode()
    pal = [p for p in re.findall(r"[a-z]+", t) if p not in STOP and len(p) > 2]
    # 09/10 (mix com 3 de moda em 10): "Bolsa Feminina Transversal…" e "Bolsa Feminina Tote…" eram o MESMO tipo
    # ("bolsa feminina") → só 1 bolsa a cada 48 h. Na moda o "feminina/casual/elegante" não diz o tipo — sai da chave
    # 13/10 (dona: "perfume morreu… quero mais bolsas… falta acessório, pulseira"): com 2 palavras, "perfume feminino",
    # "body splash" e "bolsa transversal" eram UM tipo só → 1 post barrava todos os parecidos por 2 dias (13 perfumes
    # aprovados, 0 na fila; 11 bolsas, 2 na fila). Moda: 3 palavras (bolsa + 2 que descrevem). Perfume: a chave é o
    # NOME do perfume (marca/linha), não a palavra "perfume"
    if pal and pal[0] in NOME_MODA:
        pal = [p for p in pal if p not in GENERICO_MODA] or pal
        return " ".join(pal[:3])
    if _PERFUME_CHAVE.search(t) and not re.search(r"capilar|cabelo|\bhair\b", t):
        nome = [p for p in pal if p not in GENERICO_PERFUME]
        if nome:
            return "perfume " + " ".join(nome[:2])
    return " ".join(pal[:2])


_PERFUME_CHAVE = re.compile(r"\bperfumes?\b|body splash|body mist|eau de|\bparfum\b|deo colonia|\bcolonia\b")
GENERICO_PERFUME = {"perfume", "perfumes", "feminino", "feminina", "masculino", "unissex", "body", "splash", "mist",
                    "eau", "parfum", "toilette", "colonia", "deo", "desodorante", "edp", "edt", "spray", "fragrancia",
                    "importado", "arabe", "corporal", "women", "woman", "for", "her"}
NOME_MODA = {"bolsa", "bolsas", "sandalia", "sandalias", "tenis", "sapato", "sapatos", "sapatilha", "rasteirinha",
             "rasteira", "mule", "tamanco", "scarpin", "relogio", "oculos", "colar", "brinco", "brincos", "pijama",
             "camisola", "cinto", "cintos", "presilha", "chinelo", "papete", "pulseira", "corrente", "conjunto"}
GENERICO_MODA = {"feminino", "feminina", "femininos", "femininas", "mulher", "moda", "casual", "elegante", "luxo",
                 "adulto", "blogueira", "confortavel", "leve", "lancamento", "promocao", "barato", "estiloso"}


_MERCADO: dict = {}  # cache por processo: [(tokens, preço)] das ofertas vistas nos últimos 7 dias


def _tokens_produto(titulo: str) -> set[str]:
    """Todas as palavras relevantes do título + tamanho colado ("100 ml" → "100ml")."""
    import unicodedata
    t = unicodedata.normalize("NFKD", (titulo or "").lower()).encode("ascii", "ignore").decode()
    t = re.sub(r"(\d+)[.,](\d+)\s*(ml|g|kg|l)\b", r"\1x\2\3", t)  # "1,5 L" → "1x5l" (uma palavra só)
    t = re.sub(r"(\d+)\s*(ml|g|kg|l)\b", r"\1\2", t)
    return {p for p in re.findall(r"[a-z0-9]+", t) if p not in STOP and len(p) > 2 and not p.isdigit()}


def acima_do_mercado(o: dict, limite: float = 1.4) -> bool:
    """02/10 (Beto): loja OFICIAL não garante preço honesto — Yara Lattafa a R$ 342 na loja oficial da Shopee, contra
    R$ 155–210 no ML (5–10 mil vendidos). Produto = as 2 palavras MAIS RARAS do título no banco ("yara", "lattafa") +
    o tamanho; "por" mais de 40% acima da MEDIANA das ≥ 3 outras ofertas com essas palavras = não vai para o grupo."""
    med = mediana_mercado(o)
    return med is not None and (o.get("preco") or 0) > limite * med


def mediana_mercado(o: dict) -> float | None:
    """Mediana do preço do MESMO produto (mesmas palavras raras + mesmo tamanho, sem kit) nas outras ofertas dos
    últimos 7 dias; None se não dá para comparar (< 3 outras)."""
    from collections import Counter
    from statistics import median
    if not o.get("preco"):
        return None
    if "lista" not in _MERCADO:
        _MERCADO["lista"] = [(_tokens_produto(r["titulo"]), r["preco"]) for r in db.consultar(
            "SELECT titulo, preco FROM ofertas WHERE preco > 0 AND visto_em >= datetime('now','localtime','-7 days')")]
        _MERCADO["df"] = Counter(p for tk, _ in _MERCADO["lista"] for p in tk)
        idx: dict[str, list[int]] = {}
        for i, (t2, _) in enumerate(_MERCADO["lista"]):
            for p in t2:
                idx.setdefault(p, []).append(i)
        _MERCADO["idx"] = idx  # palavra → ofertas (busca pela palavra mais rara: instantâneo)
    if re.search(r"\bkit\d*\b|\bcombo\b|\bconjunto\b|\b\d+\s*(?:un|unid|p[çc]s|pe[çc]as)\b", o.get("titulo") or "", re.I):
        return None  # kit/quantidade: não dá para comparar com o avulso
    tk = _tokens_produto(o.get("titulo") or "")
    tam = {p for p in tk if re.fullmatch(r"\d+(?:x\d+)?(?:ml|g|kg|l)", p)}
    if not tam:
        return None  # sem tamanho (roupa, acessório…): "curto" × "longo" confunde; só compara o que tem ml/g/L
    raras = sorted((p for p in tk - tam if not re.search(r"\d", p) and _MERCADO["df"].get(p, 0) >= 3),
                   key=lambda p: _MERCADO["df"][p])[:2]
    if len(raras) < 2:
        return None  # sem palavras que identifiquem o produto
    chave = set(raras) | tam
    lista = _MERCADO["lista"]
    outros = [lista[i][1] for i in _MERCADO["idx"].get(raras[0], []) if chave <= lista[i][0] and lista[i][1] != o["preco"]]
    return median(outros) if len(outros) >= 3 else None


def sem_repetidos(ofs: list[dict], por_tipo: int = 1, chave=None) -> list[dict]:
    """Mantém a ordem (melhores primeiro) e só `por_tipo` oferta(s) de cada tipo de produto (`chave(o)` troca a
    conta do tipo — a fila do grupo usa chave_variedade)."""
    vistos: dict[str, int] = {}
    out = []
    for o in ofs:
        k = chave(o) if chave else chave_produto(o.get("titulo") or "")
        if vistos.get(k, 0) < por_tipo:
            vistos[k] = vistos.get(k, 0) + 1
            out.append(o)
    return out


def _tabela() -> None:
    with db.conectar() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS ofertas (
            id TEXT PRIMARY KEY,               -- fonte:id
            fonte TEXT, loja TEXT, titulo TEXT, grupo TEXT,
            preco REAL, preco_antigo REAL, desconto INTEGER, cupom TEXT,
            foto TEXT, link_fonte TEXT, link_loja TEXT,
            nota REAL, vendidos TEXT, sinais TEXT, score REAL,
            aprovada INTEGER DEFAULT 0,
            visto_em TEXT, atualizado_em TEXT, publicado_em TEXT
        );""")
        if "link_tentado_em" not in {r[1] for r in con.execute("PRAGMA table_info(ofertas)")}:
            # link da loja que não deu para resolver (ex.: meli.la de terceiros): não tenta de novo por 24 h
            con.execute("ALTER TABLE ofertas ADD COLUMN link_tentado_em TEXT")
        # histórico próprio (30/09, estudo de achadinhos): menor preço visto por dia → "desconto de verdade?" e selo
        # "menor preço em N dias", como Promobit/Keepa mostram
        con.execute("CREATE TABLE IF NOT EXISTS ofertas_precos (id TEXT, dia TEXT, preco REAL, PRIMARY KEY (id, dia))")
        # 05/10: a tabela passa de dezenas de milhares de linhas (feed da Shopee) e Início/fila/servidor consultam
        # por data de post, aprovação e fonte a toda hora — sem índice era varredura completa em cada consulta
        con.execute("CREATE INDEX IF NOT EXISTS ix_ofertas_publicado ON ofertas(publicado_em)")
        con.execute("CREATE INDEX IF NOT EXISTS ix_ofertas_aprovada ON ofertas(aprovada, atualizado_em)")
        con.execute("CREATE INDEX IF NOT EXISTS ix_ofertas_fonte ON ofertas(fonte)")


def _guardar_precos(con, pares) -> None:
    """pares = [(id_oferta, preco)]; fica o MENOR preço do dia."""
    con.executemany("""INSERT INTO ofertas_precos (id, dia, preco) VALUES (?, date('now','localtime'), ?)
                       ON CONFLICT(id, dia) DO UPDATE SET preco = MIN(preco, excluded.preco)""",
                    [(i, p) for i, p in pares if p])


HIST_MIN_DIAS = 7  # abaixo disso "menor preço" não quer dizer nada


def historico(id_oferta: str, dias: int = 30) -> dict | None:
    """Preços dos dias ANTERIORES a hoje (até `dias`): {'dias', 'minimo', 'maximo'}; None sem histórico."""
    r = db.consultar("""SELECT COUNT(*) dias, MIN(preco) minimo, MAX(preco) maximo FROM ofertas_precos
                        WHERE id = ? AND dia < date('now','localtime') AND dia >= date('now','localtime', ?)""",
                     (id_oferta, f"-{dias} days"))[0]
    return r if r["dias"] else None


HIST_EXTERNO: dict | None = None  # na nuvem o banco nasce vazio: {id: [dias, minimo]} que o PC manda (historico.json)


def minimos(dias: int = 30) -> dict:
    """{id: [dias, minimo]} das ofertas com HIST_MIN_DIAS+ dias de histórico ANTES de hoje (selo do site)."""
    if HIST_EXTERNO is not None:
        return HIST_EXTERNO
    return {r["id"]: [r["dias"], r["minimo"]] for r in db.consultar(
        """SELECT id, COUNT(*) dias, MIN(preco) minimo FROM ofertas_precos WHERE dia < date('now','localtime')
           AND dia >= date('now','localtime', ?) GROUP BY id HAVING COUNT(*) >= ?""", (f"-{dias} days", HIST_MIN_DIAS))}


def selo_preco(o: dict) -> str:
    """'📉 Menor preço em N dias' só com HIST_MIN_DIAS+ de histórico e preço ABAIXO do menor anterior; senão ''."""
    h = historico(o["id"]) if o.get("id") and o.get("preco") else None
    if not h or h["dias"] < HIST_MIN_DIAS or o["preco"] >= h["minimo"]:
        return ""
    return f"📉 Menor preço em {h['dias']} dias no nosso radar"


def _grupo(slug_ou_titulo: str) -> str:
    s = (slug_ou_titulo or "").lower()
    for g, slugs in GRUPOS.items():
        if s in slugs:
            return g
    for g, pat in PALAVRAS.items():
        if re.search(pat, s):
            return g
    return "outros"


PERFUME = re.compile(r"perfume|\bcol[ôo]nias?\b|body splash|"
                     r"(?<!desodorante )(?<!antitranspirante )body spray|eau de|parfum|deo col|\bed[pt]\b",
                     re.I)  # 06/10: "212 NYC Body Spray" (perfume) caía em beleza; desodorante body spray não


BEM_ESTAR = re.compile(r"vitamin|multivitam|suplement|col[áa]geno|whey|creatina|[ôo]mega ?3", re.I)
PET = re.compile(r"para (c[ãa]es|cachorros?|gatos?|pets?|felinos?|caninos?)|\bpet\b|\bra[çc][ãa]o\b|arranhador|"
                 r"caixa de areia|areia sanit|coleira|comedouro|cama de cachorro|casinha de cachorro", re.I)
CAMA_BANHO = re.compile(r"travesseiro|almofada|len[çc]ol|edredom|toalha|cobertor|manta de sof|tapete|"
                        r"papel higi[êe]nico|umidificador|balan[çc]a|"
                        # 28/10 (dona: "ferro de passar? nas promos"): "Ferro… Base de Alumínio" caía em beleza pelo "base "
                        r"ferro (?:de passar|a vapor|a seco)|passadeira|vaporizador (?:de|para) roupas?|"
                        r"t[áa]bua de passar", re.I)  # casa (antes caíam em "beleza")


# 23/12 (fogão "Esmaltec" de R$ 520 na fila como beleza: "esmalte" casa dentro de "Esmaltec"; sofá "Linho Creme", lavadora "E
# Secadora"): quando o PRODUTO, no começo do título, é móvel ou eletro, é casa. O que vem depois (cor, marca, uso) não muda.
ELETRO_MOVEL = re.compile(r"^\W*(?:[\w\-]+\W+){0,2}?(?:fog[ãa]o|cooktop|geladeira|refrigerador|freezer|lavadora|lava e seca|"
                          r"micro-?ondas|depurador|coifa|sof[áa]|colch[ãa]o|guarda-roupa|ventilador|climatizador|"
                          r"ar-condicionado|air ?fryer|fritadeira|liquidificador|batedeira|rob[ôo] aspirador|aspirador de p[óo]|"
                          r"panelas?|cafeteira)\b(?!.*(?:maquiagem|skin ?care|cosm[ée]tic|brinquedo|infantil|boneca|depila|unha|manicure))", re.I)
_NAO_E_O_ELETRO = re.compile(r"^\W*(?:\w+\W+){0,2}?(?:capa|caminha|base|suporte|kit|organizador|escova|protetor|limpa|pe[çc]a|p[ée]|filtro|"
                             r"adesivo|tapete|forma|para|p/)\b", re.I)


def _grupo_final(g: str, titulo: str) -> str:
    """A categoria pelo título; eletro e móvel que uma palavra solta jogou em beleza, cabelo ou perfume volta para casa."""
    r = _grupo_pelo_titulo(g, titulo)
    if r in ("beleza", "cabelo", "perfume") and ELETRO_MOVEL.search(titulo or "") and not _NAO_E_O_ELETRO.search(titulo or ""):
        return "casa"
    return r


def _grupo_pelo_titulo(g: str, titulo: str) -> str:
    """Refina a categoria pelo título: perfume vira aba própria; categoria genérica tenta pelas palavras."""
    # 13/11 (Rita 09/10: "perfume de roupa (Comfort) na categoria perfume"): cheiro de roupa/casa é CASA (o aroma de casa
    # bonita que a dona liberou em 07/10), não perfume de gente — senão sai com gancho e teto de perfume
    if re.search(r"(?i)perfumes? (?:para|de|p/) (?:roupas?|tecidos?|ambientes?|carros?)|home spray|aromatizador|"
                 r"[áa]gua de passar", titulo or ""):
        return "casa"
    if PERFUME.search(titulo or "") and not re.search(r"expositor|organizador|porta[- ]|sem (?:perfume|fragr[âa]ncia)|"
                                                       r"lan[çc]a[- ]perfume",  # 01/10: Lança Perfume = marca de roupa
                                                       titulo or "", re.I):  # 01/10 (Marcos): "Loção… Sem Perfume"
        return "perfume"
    if g == "perfume":  # gravado como perfume por engano (Lança Perfume, "sem perfume") → refaz pelas palavras
        g2 = _grupo(re.sub(r"(?i)lan[çc]a[- ]perfume|sem perfume", " ", titulo or ""))
        g = g2 if g2 in GRUPOS_OK else "outros"
    if re.search(r"smart ?watch|smart ?band|mi ?band|rel[óo]gio inteligente", titulo or "", re.I):
        return "eletronicos"  # 01/10 (Marcos): smartwatch/Mi Band ocupavam vaga de moda
    if re.search(r"cushion|tocobo", titulo or "", re.I):
        return "beleza"  # 01/10 (Marcos): "Almofada TOCOBO" é base cushion, não almofada de casa
    if re.search(r"porta[- ]?joias?|caixa de joias|porta[- ]?br?inco|porta[- ]?bijuteria", titulo or "", re.I):
        return "moda"  # 06/10 (Eva): porta-joias é acessório da vitrine, não "casa" (a regra feminina só deixa moda passar)
    if CABELO.search(titulo or ""):
        return "cabelo"
    if FITNESS.search(titulo or "") and not MARCAS_SKINCARE.search(titulo or ""):
        return "esporte"  # 15/10: "Haruharu… Probiotics Barrier Essence" (pedido da dona) caía em esporte
    if PET.search(titulo or ""):
        return "pet"      # item de bicho em casa/moda/infantil escapava da regra "pet só de marca popular"
    if BEBE.search(titulo or ""):
        return "infantil"  # vale para qualquer g: antes só alguns → infantil↔casa alternava a cada ciclo
    if BEM_ESTAR.search(titulo or ""):
        return "beleza"   # bem-estar fica junto de beleza (a loja da Promobit às vezes classifica errado)
    if CAMA_BANHO.search(titulo or ""):
        return "casa"
    if g in ("outros", "mercado", "esporte", "pet", "casa") and MARCAS_SKINCARE.search(titulo or ""):
        return "beleza"  # 01/10 (Rafa): "Principia Kit Essencial GL-03…" caía em outros
    if g in ("outros", "mercado", "esporte", "pet"):
        g2 = _grupo(titulo)
        return g2 if g2 in GRUPOS_OK else g
    return g


# ---------------- fontes ----------------
LINK_OU_FONE = re.compile(r"(?i)\b(?:https?://|www\.)\S+|\b[\w-]+(?:\.[\w-]+)*\.(?:com|net|org|ly|io|me|to|br|co|gl|app|link|"
                          r"site|xyz|info|shop|store)(?:\.br)?(?:/\S*)?\b|(?<![\w.])(?:\+?55\s?)?\(?\d{2}\)?\s?9?\d{4}[-\s]\d{4}(?!\d)|"
                          r"[\w.+-]+@[\w-]+\.[\w.]+")
# 06/10 (revisora da nuvem): "212 VIP Black … De: R$ 1048,90 Por" (sem o preço do "Por") ficava no título
PRECO_NO_TITULO = re.compile(r"\s+De:?\s*R\$\s*[\d.,]+(?:\s*Por:?.*)?$|\s+Selo:?\s*\d*\s*$", re.I)


CORES = (r"(?:preto|preta|branco|branca|marrom|nude|bege|rosa|azul|vermelho|vermelha|verde|amarelo|cinza|caramelo|"
         r"vinho|lil[áa]s|roxo|off ?white|chocolate|creme|dourado|dourada|prata|prateado|prateada|ouro|grafite|granito)")
# 01/10 (Nina): variação sem a palavra "Cor" no fim ("Bege Liso 40", "Médio Preto Liso Ouro", "Prateado Azul")
VARIACAO_FIM = re.compile(rf"(?:\s+(?:{CORES}|lis[oa]|estampad[oa]|m[ée]dio|pequen[oa]|grande|PP|GG|XG|\d{{2}}))+\s*$",
                          re.I)


# 22/12 14h04 (saiu no grupo "… Óleo Capilar 100 ml (Packaging May Vary)"): aviso de embalagem e rótulo em inglês que a
# loja cola no nome. O aviso sai; a quantidade vira português. Nome de linha ("Color", "Hair", "Men") é marca e fica.
_AVISO_INGLES = (r"(?:(?:the\s+)?(?:(?:product|item)\s+)?(?:packag(?:e|ing)|colou?rs?|designs?|styles?|labels?|appearance|contents?)"
                 r"(?:\s*(?:/|and|or|&)\s*(?:packag(?:e|ing)|colou?rs?|designs?|styles?|labels?))?\s+(?:may|might|can|will)\s+"
                 r"(?:vary|differ|change)|assorted(?:\s+colou?rs?)?|colou?rs?\s+vary|(?:standard|imported|international)\s+"
                 r"(?:edition|version|packaging)|brand\s+new|free\s+shipping|imported\s+from\s+\w+)")
_INGLES_TITULO = [
    (re.compile(rf"(?i)\s*[\[(]\s*{_AVISO_INGLES}\s*[\])]"), ""),
    (re.compile(rf"(?i)\s*[-–|,;]\s*{_AVISO_INGLES}\s*$"), ""),
    (re.compile(r"(?i)\s+(?:product\s+)?packaging\s+may\s+(?:vary|differ|change)\b"), ""),
    (re.compile(r"(?i)[\[(]\s*(?:(?:pack|set|kit)\s+(?:of|de)\s+(\d{1,2})|(\d{1,2})[\s-]*(?:pack|count|pcs|pieces))\s*[\])]"),
     lambda m: f"({m.group(1) or m.group(2)} unidades)"),
    (re.compile(r"(?i)\b(?:pack|set)\s+of\s+(\d{1,2})\b"), r"\1 unidades"),
    (re.compile(r"(?i)\btravel[\s-]+size\b"), "Tamanho Viagem"),
]


def sem_ingles_da_loja(t: str) -> str:
    for rx, por in _INGLES_TITULO:
        t = rx.sub(por, t)
    return t


def limpar_titulo(t: str) -> str:
    """30/09: títulos da Beleza na Web vêm com o preço colado ("... 200ml De: R$ 481,90 Por: R$ 279,90 Selo: 4") →
    no post saía o preço duas vezes e um "Selo: 4" sem sentido."""
    t = sem_ingles_da_loja(PRECO_NO_TITULO.sub("", (t or "").strip())).strip(" -–|")
    # 30/09 segurança: título vem da comunidade (Promobit) → link/telefone no título viraria link clicável no grupo
    # (golpe). O único link do post é o da loja, conferido por pagina_de_produto().
    t = re.sub(r"\s{2,}", " ", LINK_OU_FONE.sub(" ", t)).strip(" -–|:")
    t = re.sub(r"\b([LlDd])[`´‘’](?=[A-Za-zÀ-ÿ])", r"\1'", t)  # 13/11 (Rita 09/10): "L`oreal" → "L'oreal"
    # 01/10 (revisão do grupo): "[OFFICIAL] Epais…", "…Original Blogueira Promoção" — rótulo/palavra de anúncio no nome
    t = re.sub(r"^\s*[\[(【](?:official|oficial|original|hot|new|novo|promo\w*|sale)[\])】]\s*", "", t, flags=re.I)
    # 01/10 (Marcos): "…Original Blogueira Promoção Envio Da Coreia" — palavra de anúncio no MEIO também
    t = re.sub(r"\s+(?:blogueira|promo[çc][ãa]o|envio (?:da|do|de) (?:coreia|china|brasil)|envio r[áa]pido|"
               r"envio imediato|pronta entrega|frete gr[áa]tis|marca de luxo|top de linha|"
               r"top marca(?: de)? luxo|marca de topo)\b", "", t, flags=re.I)  # 02/10 (Marcos): CURREN "Top Marca Luxo"
    t = re.sub(r"\s+[Bb]y\s+[A-Z][\w']+\s*$", "", t).strip(" -–|:,")  # 02/10 (Marcos): "… Body Splash By Amaxxon" (loja)
    # 06/10 (Rita): código de variação no começo/fim ("006 Gloss…", "… Vult 1/2/3") e letra solta de tradução ("g Fosco…")
    t = re.sub(r"^(?:0\d{1,2}|[a-z])\s+(?=[A-Za-zÀ-ÿ])", "", t)
    # 06/10 noite (Rita): código da loja/SKU no começo ("ANA1108 Kit…", "ANA1108-12 Kits…", "42741 Creme…"), medida
    # americana colada ("30g/1.0FL.OZ| Clareamento…", "150mL/5.07 Fl.Oz") e palavra cortada pela fonte ("Aço Ino")
    # 12/10: ano abrindo o título ("2023 Óculos de sol feminino…") também é etiqueta do anúncio
    # 15/11 (Claude): marca com número no nome ("SKIN1004 Madagascar Cica…") não é código da loja — saía o nome da marca
    t = re.sub(r"^(?!SKIN1004\b)(?:[A-Z]{2,5}\d{3,}(?:\s*-\s*\d{1,3})?|\d{5,}|20[12]\d)\s+(?=[A-Za-zÀ-ÿ])", "", t)
    t = re.sub(r"\s*[/,]?\s*\d+(?:[.,]\d+)?\s*fl\.?\s*oz\b\.?\s*\|?", " ", t, flags=re.I)
    t = re.sub(r"\s+([,)])", r"\1", re.sub(r"\s{2,}", " ", t)).strip(" -–|:,")
    t = re.sub(r"(?i)\b(a[çc]o) ino\b", r"\1 Inox", t)
    t = re.sub(r"\s+\d{1,2}(?:/\d{1,2})+\s*$", "", t).strip(" -–|:,")
    # 24/11 (escola: o inspetor barrou «Base … Cover Fix Fps 30 27g D9»): código de tom/variação colado depois da medida
    # ("27g D9", "30ml B7") é código do vendedor; sai. Só depois de uma medida, para não cortar nome como "Galaxy S9".
    t = re.sub(r"(\d+(?:[.,]\d+)?\s?(?:g|ml|mg|kg|l))\s+[A-Z]{1,2}\d{1,3}\s*$", r"\1", t, flags=re.I).strip(" -–|:,")
    # 08/10 (Beto: Yara Moi "… 100ml Lipx" vetado e de volta): "Lipx"/"Com Nf" = etiqueta do vendedor do ML, não nome
    t = re.sub(r"(?:\s+(?:lan[çc]amento|original|oferta|barato|top|lipx|(?:com|c/)\s*nf(?:-?e)?|nota fiscal))+\s*$", "", t,
               flags=re.I).strip(" -–|:")
    # 01/10 (Nina): ML cola atributos da variação no fim ("… Cor-1 M", "… Padrão", "- Cor Preto Tamanho M")
    t = re.sub(r"(?:\s*[-|/]?\s*(?:\b(?:cor|tamanho|tam|voltagem)\b[\s:\-]+[\w-]+|\bmodelo\b[\s:\-]+\w*\d[\w-]*)"
               r"(?:\s+(?:PP|P|M|G|GG|XG|\d{2}))?)+\s*$", "", t, flags=re.I)  # "Modelo Ciganinha" fica; "Modelo X12" sai
    t = re.sub(r"(?:\s+(?:padr[ãa]o|[A-Z]{1,2}\d{2,}[-\w]*|cor-?\d+(?:\s+[PMG]{1,2})?))+\s*$", "", t, flags=re.I).strip(" -–|:/")
    # 01/10 (Rita): cores da variação ligadas por "+" com o tamanho solto no fim ("… Comfy Preto+marrom+nude M")
    t = re.sub(rf"\s*[-–]?\s*(?:{CORES}\+)+{CORES}(?:\s+(?:PP|P|M|G|GG|XG|\d{{2}}))?\s*$", "", t, flags=re.I).strip(" -–|:/")
    t = re.sub(r"\s+\bcor\b[\s:\-]+(?:[A-Za-zÀ-ÿ-]+\s*){1,2}$", "", t, flags=re.I).strip(" -–|:/")  # "Cor Preto Granito"
    m = VARIACAO_FIM.search(t)
    if m and len(m.group(0).split()) >= 2 and re.search(CORES, m.group(0), re.I) and len(t[:m.start()].split()) >= 3:
        t = t[:m.start()].strip(" -–|:/")
    # SKU antes da marca ("… Corporal SKB001 - Koasis") e ficha técnica entre barras ("… RPM | 5 Modos | USB | IPX7")
    t = re.sub(r"\s+\b[A-Z]{2,4}\d{3,}[A-Z\d]*\b\s*(?=[-–]\s)", " ", t).strip()
    if t.count("|") >= 2 and len(t.split("|")[0].split()) >= 3:
        t = t.split("|")[0].strip(" -–|:/")
    # 10/10 (Rita, auditoria da fila inteira — produto bom vetado só pelo título): grito de anúncio no começo
    # ("PROMOÇAO!! Sapatilha…", "Lançamento Da Moda…"), "!!", ano/"importado 2024", 1 barra só com legenda de venda
    # depois ("Lápis… (Preto) | Definição e Precisão") e grade de numeração no fim ("… 34 Ao 40")
    t = re.sub(r"^\s*(?:promo[çc][ãa]o|oferta|lan[çc]amento(?: da moda)?|novidade|queima(?: de estoque)?)\b[\s!:.\-–]*",
               "", t, flags=re.I)
    t = re.sub(r"\s*!{1,}", "", t)
    t = re.sub(r"\s+(?:importad[oa]\s+)?20[2-3]\d\b(?!\s*(?:ml|g|un|w)\b)", "", t, flags=re.I)
    if t.count("|") == 1 and len(t.split("|")[0].split()) >= 4:
        t = t.split("|")[0]
    t = re.sub(r"\s+(?:n[ºo°.]?\s*)?\d{2}\s+(?:ao?|at[ée])\s+\d{2}\s*$", "", t, flags=re.I)
    # 17/11 (Claude; escola: o inspetor barrou "… depilar e depilação cod 1610" e "… Edelweiss e Raiz de…" como post bom):
    # código do anúncio escrito no fim ("cod 1610", "Código: 4521", "Ref. 7006-0061") e título que a loja já manda
    # cortado com reticências → fecha no último separador (", ", " - ", " e ", " com ", " para ", " + ")
    t = re.sub(r"(?:\s*[-–|,]?\s*\b(?:c[óo]d(?:igo)?|ref(?:er[êe]ncia)?)\b\.?\s*:?\s*(?:n[ºo°.]\s*)?[\w-]*\d[\w-]*)+\s*$",
               "", t, flags=re.I).strip(" -–|:/,")
    t = _sem_reticencias(t)
    # 13/11 (itens abertos da Rita de 09 a 11/10, conferidos de novo): código de modelo com hífen no fim ("Fivela
    # 052-040"), numeração brasileira com cor no fim ("Casual Branco/preto 38 Br") e preposição solta que sobra depois
    # de tirar a grade ("Rasteira … Confortavel do 34 ao 39" → "… Confortavel do")
    t = re.sub(r"\s+\d{2,4}-\d{2,4}\s*$", "", t)
    t = re.sub(r"\s+\d{2}\s*br\s*$", "", t, flags=re.I)
    # 20/11 02h43 (Claude; alerta da Rita/Nina de 19/11 16h38: "HARUHARU … Toner 150ml, 300ml / 4 Options"): a lista de
    # opções do anúncio ("/ 4 Options") e a lista de tamanhos ("150ml, 300ml") diziam um preço só para vários tamanhos
    # → saem as duas; o post fica sem tamanho em vez de prometer um que talvez não seja o do preço
    # ("Paleta 12 Cores" fica: "cores"/"modelos" é parte do produto; só sai a contagem de opções do anúncio)
    t = re.sub(r"\s*[/|,-]?\s*\(?\d+\s*options?\)?\s*$|\s*[/|]\s*\(?\d+\s*(?:op[çc][õo]es|varia[çc][õo]es)\)?\s*$", "",
               t, flags=re.I).strip(" -–|:/,")
    t = re.sub(r"\s*,?\s*\b\d+(?:[.,]\d+)?\s*(ml|g|kg|l)\b(?:\s*[,/]\s*\d+(?:[.,]\d+)?\s*\1\b)+", "", t,
               flags=re.I).strip(" -–|:/,")
    if len(t.split()) >= 4:
        t = re.sub(rf"\s+{CORES}(?:\s*/\s*{CORES})+\s*$", "", t, flags=re.I)
    # 26/11 04h29 (Claude; a Rita local acusou e os posts SAÍRAM assim no grupo em 24 e 25/11): marca colada 2 vezes
    # ("EudoraEudora Sérum…") e atributo do ML colado no fim ("… 100ml Volume da unidade"). O código de modelo de
    # aparelho ("… 2000W SCN-01", "ES-50") FICA: decisão de 17/11 (test_titulo_codigo_reticencias_1711).
    t = re.sub(r"\b([A-Z][a-zà-ÿ]{3,})\1\b", r"\1", t)
    t = re.sub(r"\s+(?:volume|conte[úu]do|quantidade) (?:da|de) unidade\s*$", "", t, flags=re.I)
    # 12/12 (Claude; escola: o inspetor barrou «Escova Secadora Mondial InfraRed ES-01-IR 1200W 3» como post bom — a
    # Magalu manda o título cortado de "3 temperaturas"): dígito solto no fim, logo depois de uma medida, sai.
    t = re.sub(r"(\d+(?:[.,]\d+)?\s?(?:w|v|ml|g|kg|l|cm|mm))\s+\d\s*$", r"\1", t, flags=re.I)
    t = re.sub(r"(?:\s+(?:do|da|de|dos|das|ao|e|com|para|p/|em|no|na|tam))+\s*$", "", t, flags=re.I)
    t = re.sub(r"\s{2,}", " ", t).strip(" -–|:/,")
    t = sem_lista_de_palavras(t)
    # marca repetida colada ("Crrju Crju"): tira a 2ª palavra quase igual à anterior — 06/10 (Rita): a IGUAL com
    # maiúscula é parte do nome ("Amor Amor" virava "Amor Cacharel"; "Bora Bora") → fica
    ps = t.split()
    t = " ".join(p for i, p in enumerate(ps) if i == 0 or (p == ps[i - 1] and p[:1].isupper())
                 or re.sub(r"(.)\1", r"\1", p.lower()) != re.sub(r"(.)\1", r"\1", ps[i - 1].lower()))
    letras = [c for c in t if c.isalpha()]
    if len(t) > 20 and letras and sum(c.isupper() for c in letras) / len(letras) > 0.85:
        t = _sem_gritar(t)  # título TODO EM MAIÚSCULAS parece spam no grupo
    # 20/11 02h59 (Claude; 6 cópias da referência de 19/11 barradas por "título começa em minúscula", como "etude house
    # my lash serum 9g"): a 1ª letra maiúscula conserta; antes a oferta saía da fila
    if t[:1].islower():
        t = t[:1].upper() + t[1:]
    return t


def cortar(t: str, n: int) -> str:
    """01/10 (Marcos): "…Natu", "…Cravej" — corta no fim da palavra (e sem "de/com/para" sobrando no fim)."""
    # 13/11 (Rita 13/10, item aberto): cauda depois do último hífen que só repete palavras do começo ("Base Liquida Hidra
    # Glow 30ml - Niina Secrets - Base Liquida") sai, caiba ou não
    if (pedacos := re.split(r"\s+[-–]\s+", t)) and len(pedacos) >= 2:
        cauda, comeco = pedacos[-1].lower().split(), " - ".join(pedacos[:-1]).lower().split()
        if cauda and len(cauda) <= 4 and all(p in comeco for p in cauda):
            t = re.split(r"\s+[-–]\s+(?=[^-–]*$)", t)[0]
    original = t
    if len(t) <= n:
        return t
    # 08/10 (Rita: Eucerin "… 200ml, Anti-Pigment, Clareador Joelho, Coxa…"): título longo com LISTA de atributos depois
    # de vírgula (Amazon/ML) → fica o nome até a 1ª vírgula que fecha o produto (≥ 4 palavras; "Lancôme, La Vie est
    # Belle EDP, …" junta a marca), + o tamanho se ele só aparece depois
    partes = re.split(r"\s*,\s+", t)
    if len(partes) >= 2:
        nome = partes[0]
        for p in partes[1:-1]:
            if len(nome.split()) >= 4:
                break
            nome += ", " + p
        if len(nome.split()) >= 4 and len(nome) >= 25 and len(nome) <= n:
            if not TAMANHO_TITULO.search(nome) and (tam := TAMANHO_TITULO.search(t[len(nome):])) \
                    and len(nome) + len(tam.group(0)) < n:
                nome += " " + tam.group(0)
            # 11/10 (Rita, 3× em 10/10: "Creme Hidratante Facial Antirugas Diurno 49g" — era Revitalift L'Oréal Paris,
            # com a MARCA depois da vírgula): sem a marca o post perde o que dá confiança → volta o pedaço que tem a
            # marca (se curto e couber) ou só o nome da marca
            if not _marca_em(nome):
                resto = [p for p in partes if p not in nome.split(", ") and _marca_em(p)]
                if resto:
                    pedaco = resto[0].strip()
                    if len(pedaco.split()) <= 5 and len(nome) + 2 + len(pedaco) <= n:
                        nome += ", " + pedaco
                    elif (m := _marca_em(pedaco)) and len(nome) + 1 + len(m.group(0)) <= n:
                        nome += " " + m.group(0)
            return _fim_limpo(nome)
    t = t[:n + 1].rsplit(" ", 1)[0] if " " in t[:n + 1] else t[:n]
    if t.count("(") > t.count(")"):  # 06/10 (Rita): "… Kit (3" — parêntese aberto pelo corte
        t = t[:t.rfind("(")]
    # 06/10 noite (Rita): cortar onde a frase fecha — no último separador (", " " - " " | " " + ") se ele está na 2ª
    # metade ("… Para Mulheres Meninas , Conjunto" → "… Para Mulheres Meninas")
    seps = [m.start() for m in re.finditer(r"\s*(?:,|\s[-–|+])\s", t)]
    if seps and seps[-1] >= n * 0.5:
        t = t[:seps[-1]]
    else:
        # 08/10 (Rita: óleo de banho "… 200ml Nutrição Intensa Rosa Mosqueta Vitamina E Pele"): título-sopa sem
        # separador → fecha logo depois do TAMANHO ("… Beleza Brasileira 200ml"), se ele não está no comecinho
        tams = [m for m in TAMANHO_TITULO.finditer(t) if m.end() >= n * 0.35]
        if tams and len(t[tams[-1].end():].split()) >= 2:
            t = t[:tams[-1].end()]
    # 26/11 04h40 (Claude; a Rita local acusou e saiu no grupo em 25/11: "… Efeito Teia Para Resgate" — o original segue
    # "de Massa com Peptídeos…"): o corte deixou "para/com/sem + 1 palavra" de uma frase que continuava → sai a frase
    resto = original[len(t):].lstrip()
    m_frase = re.search(r"\s+(?:para|pra|com|sem|contra)\s+\S+(\s+(?:de|da|do|das|dos|e|com|a|ao))?$", t, re.I)
    # 26/11 05h04 (revisor Sonnet): "Sem Fio"/"Com Fio" é atributo do produto (fone, mouse), não frase pela metade
    if m_frase and re.match(r"\s+(?:sem|com)\s+fios?\b", m_frase.group(0), re.I):
        m_frase = None
    if m_frase and m_frase.start() >= n * 0.5 and (
            m_frase.group(1) or re.match(r"(?:de|da|do|das|dos|e|com|a|ao)\b", resto, re.I)):
        t = t[:m_frase.start()]
    t = _fim_limpo(t)
    # 13/11 (Rita 10/10, item aberto: "Kérastase Chronologiste R$ 386 virou 'Máscara Capilar Regeneradora… 200ml'"): a
    # marca vinha no FIM, sem vírgula, e o corte a perdeu → volta só o nome da marca, se couber
    fim3 = " ".join(original.split()[-3:])
    m = _marca_em(fim3) if not _marca_em(t) else None
    if m and _marca_em(fim3[m.end():]):  # 2+ marcas no fim = lista de compatíveis ("Electrolux Brastemp Consul")
        m = None
    antes = original[:len(original) - len(fim3) + m.start()].split()[-1:] if m else []
    if m and not (antes and re.fullmatch(r"(?i)para|p/|com|compat[íi]vel|modo|tipo|estilo|linha", antes[0])):
        # (13/11, medido em 6000 títulos: "compatível com Samsung", "Capa … Electrolux" não são a marca do produto)
        base, marca = t, m.group(0)
        while len(base) + 1 + len(marca) > n and " " in base:
            base = base.rsplit(" ", 1)[0]
        if len(base.split()) >= 3:  # sem nome de produto sobrando, fica como estava
            t = f"{_fim_limpo(base)} {marca}"
    return t


TAMANHO_TITULO = re.compile(r"(?i)(?<![\w,.])\d+(?:[.,]\d+)?\s?(?:ml|g|kg|l|oz)(?!\w)")


def _marca_em(texto: str):
    """Marca conhecida no texto (MARCAS, MARCAS_SKINCARE ou MARCA_EXTRA) como PALAVRA inteira, ou None
    ("Natural" não é a Natura; "Dovela" não é a Dove)."""
    texto = texto or ""
    for rx in (MARCAS, MARCAS_SKINCARE, MARCA_EXTRA):
        for m in rx.finditer(texto):
            antes = texto[m.start() - 1] if m.start() else " "
            depois = texto[m.end()] if m.end() < len(texto) else " "
            if not antes.isalnum() and not depois.isalnum():
                return m
    return None


def _sem_reticencias(t: str) -> str:
    """17/11: "… Células de Edelweiss e Raiz de…" (a loja cortou) → "… Células de Edelweiss"."""
    if not re.search(r"(?:…|\.{3})\s*$", t or ""):
        return t
    t = re.sub(r"\s*(?:…|\.{3})\s*$", "", t)
    seps = [m.start() for m in re.finditer(r"\s*,\s+|\s+(?:[-–+]|e|com|para)\s+", t, flags=re.I)]
    seps = [s for s in seps if len(t[:s].split()) >= 4]
    if seps:
        return _fim_limpo(t[:seps[-1]])
    return _fim_limpo(t)


def _fim_limpo(t: str) -> str:
    """Sem palavra que pede continuação no fim ("Delicado Não" [Escurece], "… Sem" [Acetona], "… Tipo")."""
    if re.search(r"(?i)\bvit(?:amina|\.)?\s?E$", t):  # "… com Vitamina E": o "E" é o nome da vitamina
        return t.strip(" ,;-–|:/(")
    return re.sub(r"(?:\s+(?:de|da|do|das|dos|e|com|para|pra|em|no|na|nos|nas|ao|aos|à|às|a|o|os|as|um|uma|que|n[ãa]o|"
                  r"sem|muito|mais|super|tipo|estilo|ou|p/|c/|\+|-|–|/))+\s*$", "", t, flags=re.I).strip(" ,;-–|:/(")


SIGLAS = {"edp", "edt", "edc", "fps", "uv", "led", "usb", "tv", "hd", "pc", "ph", "bb", "cc"}
MIUDAS = {"de", "da", "do", "das", "dos", "e", "com", "para", "em", "no", "na", "a", "o", "p/", "c/"}


def _sem_gritar(t: str) -> str:
    out = []
    for i, w in enumerate(t.lower().split()):
        if w in SIGLAS:
            out.append(w.upper())
        elif re.fullmatch(r"\d+(?:[.,]\d+)?(?:ml|g|kg|l|w|mm|cm)?", w) or (i and w in MIUDAS) or w in ("ml", "g", "kg"):
            out.append(w)
        else:
            out.append(w[:1].upper() + w[1:])
    return " ".join(out)


def _promobit(caminho: str, cli: httpx.Client) -> list[dict]:
    h = cli.get(PROMOBIT + caminho).text
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', h, re.S)
    if not m:
        return []
    achados: dict[int, dict] = {}

    def varrer(o):
        if isinstance(o, dict):
            if "offerTitle" in o and "offerId" in o:
                achados[o["offerId"]] = o
            for v in o.values():
                varrer(v)
        elif isinstance(o, list):
            for v in o:
                varrer(v)
    varrer(json.loads(m.group(1)))
    out = []
    for o in achados.values():
        r = o.get("ratings") or {}
        antigo = o.get("offerOldPrice") or None
        preco = o.get("offerPrice")
        desc = o.get("offerDiscontPercentage") or (round(100 * (1 - preco / antigo)) if antigo and preco else 0)
        sinais = {"tipo": o.get("offerPriceType"),  # NORMAL = produto; STARTING_AT/COUPON/FREE = lista, cupom, propaganda
                  "top": o.get("offerStatusName") == "TOP_OFFER", "destaque": bool(o.get("offerIsHighlight")),
                  "otima": (r.get("great") or 0) + 2 * (r.get("amazing") or 0), "ruim": r.get("bad") or 0,
                  "curtidas": o.get("offerLikes") or 0, "cliques": o.get("offerClicks") or 0}
        out.append({
            "id": f"promobit:{o['offerId']}", "fonte": "promobit", "loja": o.get("storeName"),
            "titulo": limpar_titulo(_html.unescape(o.get("offerTitle") or "")),
            "grupo": _grupo_final(_grupo(o.get("categorySlug") or o.get("offerTitle") or ""), o.get("offerTitle") or ""),
            "preco": preco, "preco_antigo": antigo, "desconto": int(desc or 0), "cupom": cupom_valido(o.get("offerCoupon")),
            "foto": f"https://i.promobit.com.br/400{o['offerPhoto']}" if o.get("offerPhoto") else None,
            "link_fonte": f"{PROMOBIT}/Redirect/to/{o['offerId']}/", "sinais": sinais,
            "publicada_fonte": o.get("offerPublished")})
    return out


# ---------------- qualidade ----------------
AMAZON_PCT = {"beleza": 13, "cabelo": 13, "perfume": 13, "moda": 11}  # tabela do Associados BR (10/10 e 04/11)


def pct_comissao(o: dict) -> float:
    """Comissão em PERCENTUAL (0 a 40). O ML grava inteiro (24), a Shopee grava fração (0,28): os dois viram %."""
    s = o.get("sinais")
    if isinstance(s, str):
        try:
            s = json.loads(s or "{}")
        except ValueError:
            s = {}
    try:
        c = float((s or {}).get("comissao") or 0)
    except (TypeError, ValueError):
        c = 0.0
    if 0 < c <= 1:
        c *= 100
    if not c and (str(o.get("id") or "").startswith("amz") or "amazon" in str(o.get("loja") or "").lower()):
        c = AMAZON_PCT.get(o.get("grupo"), 8)
    return min(c, 40.0)


def ganho_afiliado(o: dict) -> float:
    """R$ que a loja ganha por venda = preço x comissão (04/11, pedido da dona: 'maior retorno para afiliado')."""
    try:
        return round(float(o.get("preco") or 0) * pct_comissao(o) / 100, 2)
    except (TypeError, ValueError):
        return 0.0


VENDIDO_PCT_POST = 30   # abaixo disso o contador não impressiona: não sai no post


def _vendido_pct(s) -> int:
    try:
        v = int((s or {}).get("vendido_pct") or 0) if isinstance(s, dict) else 0
    except (TypeError, ValueError):
        return 0
    return v if 0 < v <= 100 else 0


def _peso_vendido(s) -> float:
    """18/11 (dona: as promoções com contador "quantas já compraram / quanto falta pra esgotar" são as melhores)."""
    v = _vendido_pct(s)
    return 12 if v >= 60 else 8 if v >= VENDIDO_PCT_POST else 4 if v else 0


def linha_vendido(s) -> str:
    """'🔥 *87% já vendido*' para a legenda. A porcentagem só sobe até a oferta acabar, então "já" segue verdade."""
    v = _vendido_pct(s)
    return f"🔥 *{v}% já vendido*" if v >= VENDIDO_PCT_POST else ""


def pontuar(o: dict) -> float:
    """0–100. Só entra na vitrine/grupo o que é promoção boa DE VERDADE (pedido do usuário)."""
    s, d = o.get("sinais") or {}, o.get("desconto") or 0
    p = min(d, 70) * 0.8                                   # desconto real pesa mais
    p += 20 if s.get("top") else 0
    p += min(s.get("otima", 0), 6) * 4 - s.get("ruim", 0) * 6
    p += min(s.get("curtidas", 0), 30) * 0.5 + min(s.get("cliques", 0), 1000) / 100
    p += 8 if s.get("oficial") else 0
    p += 6 if (o.get("nota") or 0) >= 4.6 else 0
    vend = s.get("vendidos_num", 0) or (1000 if "mil" in (o.get("vendidos") or "") else 0)
    p += 16 if vend >= 50000 else 12 if vend >= 10000 else 8 if vend >= 5000 else 4 if vend >= 1000 else 0  # viral
    p += _peso_vendido(s)                                  # 18/11: oferta com contador "x% vendido" (dona: as melhores)
    destaque = s.get("destaque")  # ML: texto ("MAIS VENDIDO"); Promobit: sim/não
    p += 5 if isinstance(destaque, str) and re.search(r"MAIS VENDIDO|IMPERD", destaque, re.I) else 0
    p += min(pct_comissao(o), 20) * 0.4                    # comissão maior = mais ganho para a loja (ML % inteiro, Shopee fração)
    p += min(ganho_afiliado(o), 45) / 45 * 10              # 04/11: retorno em R$ por venda (preço x %), até +10
    p += PESO_GRUPO.get(o.get("grupo"), 0)                 # segue a linha do grupo
    p += 8 if MARCAS.search(o.get("titulo") or "") else 0  # marca conhecida (o que os grupos grandes mais postam)
    p += 4 if 20 <= (o.get("preco") or 0) <= 120 else 0    # faixa de preço que mais sai nos grupos
    titulo = o.get("titulo") or ""
    # 04/11 (dona: "comece a incluir roupas masculinas e acessórios"): masculino tem 3 vagas em 10 → sem penalidade
    p += 4 if re.search(r"feminin|mulher", titulo, re.I) else 0
    p += 10 if EM_ALTA.search(titulo) else 0               # 01/10 (dona): "mais promoção de coisas que estão em alta"
    p += gosto_dona.pontos(o)                              # 15/12 (dona: "prefere pasta de dente a uma bolsa bonita?")
    return round(max(0.0, min(100.0, p)), 1)


def _mais_vendidos_na_frente() -> set:
    """23/12 (dona): ids dos mais vendidos com melhor comissão. Protegido: módulo ausente ou com erro = ordem de antes."""
    try:
        from vendas import mais_vendidos
        return mais_vendidos.frente()
    except Exception:  # noqa: BLE001 — a preferência nunca para a rodada
        return set()


def chave_ordem_fila(o: dict, frente: set | frozenset = frozenset()) -> tuple:
    """Ordem dentro de cada vaga da fila: antes de tudo os mais_vendidos (23/12); 1º o que as referências postaram, 2º o GOSTO da dona (15/12: bolsa bonita antes
    de pasta de dente; config/gosto_dona.json), 3º marca conhecida, 4º comissão maior, 5º mais R$ por venda."""
    return (o["id"] not in _mais_vendidos_na_frente(), o["id"] not in frente, -gosto_dona.nivel(o), not marca_conhecida(o), -faixa_comissao(o),
            -min(int(ganho_afiliado(o) // 15), 2))


# 01/10 (dona: "quero mais promoção de coisas que estão em alta"): o que está viral em beleza no Brasil agora
# (TikTok Shop/ELLE/Beleza na Web, out/2026) — revisar 1×/mês: cerebro/10-Mercado/2026-10-01-Em-alta-beleza.md
EM_ALTA = re.compile(
    r"vitamina c|[áa]cido hialur[ôo]nico|baba de caracol|snail|mucin|protetor solar com cor|protetor com cor|"
    r"m[áa]scara de argila|argila|patch(?:es)? (?:de |para )?espinha|pimple|lip ?oil|[óo]leo labial|gloss|"
    r"blush (?:l[íi]quido|cremoso|em bast[ãa]o)|body splash|body mist|hair mist|perfume [áa]rabe|lattafa|"
    r"escova secadora|escova alisadora|l[âa]mina (?:facial|de sobrancelha)|dermaplan|rolo de (?:jade|quartzo)|"
    r"gua ?sha|niacinamida|retinol|rare beauty|sol de janeiro|glow recipe|e\.?l\.?f\.? cosmetics|\belf\b|missha|"
    r"forever liss|wepink|boca rosa|sallve|principia|\bcreamy\b|cosrx|\banua\b|skin ?1004|beauty of joseon|medicube|tirtir",
    re.I)


MASCULINO = re.compile(r"masculin|\bmen\b|\bhomem\b|cueca|\bboxer\b|barbear|\bbarbas?\b|p[óo]s[- ]barba|"
                       r"m[áa]quina de (acabamento|corte|cortar)|aparador de pelos|barbeador|testosteron|"
                       r"cortador de cabelo|groom|trimmer|clipper|"
                       # 30/09: perfumes masculinos famosos que não dizem "masculino" no título (Lattafa Asad caiu no vídeo)
                       r"\basad\b|fakhar black|club de nuit intense man|\bsauvage\b|bleu de chanel|\b1 million\b|"
                       r"\binvictus\b|\beros\b|\bstronger with you\b|\bpour homme\b|\bfor him\b|\bhomme\b|"
                       # 02/10 (Mila): Azzaro Wanted (masculino; "Wanted Girl" é feminino) passava como grife
                       r"azzaro wanted(?! girl)|the most wanted|acqua di gi[oò]|\ble male\b|"
                       # 05/10 (dona: "corrija todas as frases"): Habit Rouge saiu "CHEIROSA O DIA INTEIRO, AMIGA"
                       r"habit rouge|\buomo\b|boss bottled|\bphantom\b|\bbad boy\b|\bpolo (black|blue|red|sport)\b|"
                       # 08/10 noite (Rita/Beto: Ralph's Club, Malbec e Eudora H saíam com "CHEIROSA O DIA INTEIRO"):
                       # LINHAS masculinas nacionais e de grife que não dizem "masculino" no título. Kaiak tem versão
                       # feminina ("Kaiak Sonar Feminino") — o "feminino" no título libera (eh_masculino)
                       r"ralph'?s club|\bmalbec\b|\beudora h\b|\bkaiak\b|\bquasar\b|\bzaad\b|\barbo\b|\buomini\b|"
                       r"\bclub 6\b|\bportinari\b|\bthe blend\b|coffee man|\bman\b|\bmale\b|\bgentleman\b|luna rossa|"
                       r"\bfahrenheit\b|terre d.?herm[èe]s|spicebomb|\btoy boy\b|dylan blue|\baventus\b|\bhawas\b|"
                       r"bharara king|\b9 ?pm\b|"
                       # 09/10 (treino): "Paco Rabanne One Million" saiu no grupo — só "1 Million" era pego.
                       # "Lady Million"/"Million Gold for Her" são femininos (não entram)
                       r"\bone million\b(?! (lucky )?(for her|woman))|\bmillion (parfum|prive|priv[ée]|elixir|royal)\b", re.I)


def cupom_valido(c: str | None) -> str | None:
    """Cupom só se parecer código de verdade (a fonte às vezes manda texto como 'do anúncio')."""
    c = (c or "").strip()
    # 08/10: o NOSSO cupom de programa vem com o valor ("BELLALUCCE (10% OFF)", Océane) — o reavaliar() apagava
    cod = re.sub(r"\s+\(\d{1,2}% OFF\)$", "", c)
    return c if re.fullmatch(r"[A-Za-z0-9_-]{3,24}", cod) and not re.fullmatch(r"(?i)cupom|desconto|anuncio", cod) else None


# Regras do usuário (29/09): SÓ anúncio de UM produto, link direto da página do produto, até ~R$ 500, categorias
# moda/beleza/perfume/casa/eletrônicos/infantil. Nada de viagem, cupom solto, "entre no grupo", listas ("ACHADOS X"),
# aba "outros" — e NUNCA link com afiliado de terceiros.
GRUPOS_OK = ("beleza", "cabelo", "perfume", "moda", "casa", "eletronicos", "infantil", "esporte", "pet")
# teto por categoria (o público é principalmente feminino: perfume caro ok, geladeira não). O usuário deixou claro que
# R$ 500 era exemplo: promoção boa (≥ 50% off) pode passar até 1,5× o teto.
PRECO_MAX = {"perfume": 1500, "beleza": 1000, "cabelo": 1000, "moda": 1000, "casa": 600, "eletronicos": 800,
             "infantil": 600, "esporte": 1500, "pet": 400}  # esporte até 1.500: bicicleta ergométrica (usuário)
VOLUMOSOS = re.compile(r"geladeira|refrigerador|freezer|conservador|fog[ãa]o|cooktop|forno el[ée]tri|m[áa]quina de lavar|"
                       r"lava e seca|lavadora|lava[- ]lou[çc]a|secadora de roupa|ar[- ]condicionado|smart ?tv|televis|"
                       r"\btv \d|colch[ãa]o|sof[áa]|guarda[- ]roupa|cama box|bicicleta (?!ergom)|pneu|"
                       # 01/10: móvel de banheiro/cozinha (gabinete com cuba, armário aéreo) — fora do tom do grupo
                       r"gabinete .*(cuba|banheiro|pia)|arm[áa]rio (de |para )?(banheiro|cozinha|a[ée]reo)|\bcuba\b|"
                       # material de obra/ferramenta: nada a ver com o público do grupo
                       r"manta l[íi]quida|impermeabiliz|bomba (pressurizadora|d.?[áa]gua)|refletor|holofote|argamassa|"
                       # 11/11 07h21 (Claude, visto ao vivo na Doce Beleza): "cimento" solto pegava "Crescimento" e
                       # "Fortalecimento" (Shampoo Haskell Mandioca Força Crescimento, linha Cavalo Forte) e a oferta de
                       # cabelo caía como material de obra. Agora só a palavra que COMEÇA em "cimento".
                       r"\bcimento|furadeira|parafusadeira|motosserra|compressor de ar", re.I)
# 01/10 (Rafa): "Maleta de Maquiagem… de Viagem" era barrada — viagem só é spam quando é PACOTE/destino, não produto
SPAM = re.compile(r"cupo(m|ns)|pacote|pacote de viagem|viagens? (?:para|pra|nacional|internacional|com)|passage|hotel|"
                  r"\bvoo|assinatura|receb(a|er) |grupo d|whatsapp|telegram|"
                  r"achados|sele[çc][ãa]o|todo o site|frete gr[áa]tis|cashback|cart[ãa]o de|cr[ée]dito|gift ?card|"
                  r"vale[- ]presente|streaming|\bplano |liberad|imperd[íi]vel dia|at[ée] \d+% off em|"
                  # política/religião/armas: nada que divida o público do grupo
                  r"\blula\b|bolsonar|\bpt\b|partido|presidente|elei[çc][ãa]o|pol[íi]tic|airsoft|arma de press", re.I)
PAGINA_PRODUTO = [  # loja → padrão de URL de página de UM produto (loja fora da lista = rejeitada)
    r"amazon\.com\.br/(?:.*/)?(?:dp|gp/product)/[A-Z0-9]{10}",
    r"shopee\.com\.br/(?:product/\d+/\d+|.+-i\.\d+\.\d+)",
    r"mercadolivre\.com\.br/(?:.+/p/MLB\d+|MLB-?\d{6,})|produto\.mercadolivre\.com\.br/MLB-\d+",
    r"magazineluiza\.com\.br/.+/p/\w+/", r"(?:netshoes|zattini|centauro)\.com\.br/(?:p/|.+-[A-Z0-9]{3}-\d{4}-\d{3})",
    r"kabum\.com\.br/produto/\d+", r"(?:americanas|submarino|shoptime)\.com\.br/produto/\d+",
    r"(?:casasbahia|pontofrio|extra)\.com\.br/.+/p/\d+", r"aliexpress\.com/item/\d+", r"sephora\.com\.br/.+\.html",
    r"belezanaweb\.com\.br/[a-z0-9-]+/?$", r"beautybox\.com\.br/[a-z0-9-]+/?$",  # The Beauty Box: grife (01/10)
    r"dafiti\.com\.br/.+-\d+\.html", r"renner\.com\.br/.+/p/\d+",
    r"boticario\.com\.br/[a-z0-9-]+/?$", r"natura\.com\.br/p/", r"epocacosmeticos\.com\.br/[a-z0-9-]+/p",
    r"vivara\.com\.br/[a-z0-9-]+/p", r"pandora\.(?:com\.br|net)/.+\.html",  # joias (sem comissão até o cadastro na Awin)
    r"farfetch\.com/br/shopping/[a-z]+/[a-z0-9-]+-item-\d+\.aspx",  # luxo (30/09)
    r"docebeleza\.com\.br/products/[a-z0-9-]+/?$",  # 05/10: Doce Beleza (Awin, aprovada) — link_afiliado põe o link Awin
    r"evas\.com\.br/[a-z0-9]+(?:-[a-z0-9]+){2,}/?$",  # 15/11: Evas (Awin, aprovada; integracoes/evas.py)
    # 08/10: Océane (#SQUAD/Flip) — VTEX "/<slug>/p"; linha Mariana Saad NUNCA (robots.txt /*saad* e fora do programa)
    r"oceane\.com\.br/(?![a-z0-9-]*saad)[a-z0-9-]+/p(?:[?#]|$)",
    # 09/10: Shein pela Lomadee (fonte lomadee_shein) — só aprovada com o NOSSO lmdee.link em sinais (aprovada())
    r"br\.shein\.com/(?:[^?#]*?-)?p-\d+(?:-cat-\d+)?\.html",
]
AFILIADO_TERCEIRO = re.compile(r"[?&](tag|promoter_id|partner_id|matt_tool|matt_word|utm_[a-z]+|aff[a-z_]*|affiliate|"
                               r"clickid|smtt|pid|lp|ref|sp_atk|mmp_pid)=|divulgador|meli\.la|s\.shopee|shope\.ee|amzn\.to|link\.amazon|amzlinks\.in|"
                               r"linksynergy|awin|/social/|afiliad|onelink|bit\.ly|tidd\.ly|promobit", re.I)


def tem_afiliado_terceiro(url: str | None) -> bool:
    """True se o link (antes de pormos o NOSSO código) ainda carrega qualquer sinal de afiliado/rastreio de outros."""
    return bool(url) and bool(AFILIADO_TERCEIRO.search(url))


# 01/10 (Rita): hospitalar/íntimo/promessa de tratamento não combina com o grupo de achadinhos
SENSIVEL = re.compile(r"(?i)cadeira de rodas|hospitalar|ortop[ée]dic|pulseira (?:m[ée]dica|de identifica)|autis|"
                      r"fralda geri[áa]trica|sonda|bolsa de colostomia|preservativo|lubrificante [íi]ntimo|vibrador|"
                      r"sex ?shop|redutor (?:de )?(?:celulite|medidas|gordura|barriga|abd[ôo]men)|emagrec|"
                      r"queima de gordura|antiacne|anti-acne|empina|balaclava|touca ninja|"  # (Nina 01/10)
                      # cinta/roupa modeladora sim; "escova modeladora", "pasta modeladora" de barba não (verificador 01/10)
                      r"(?:cinta|calcinha|body|bermuda|shorts?|camiseta|regata|faixa|meia|cueca|macac[ãa]o|"
                      r"cal[çc]a|legging|lingerie)\s+(?:\w+\s+)?modeladora|modeladora\s+(?:de\s+)?(?:barriga|cintura|abd)|"
                      r"clareador (?:[íi]ntimo|de virilha)|calv[íi]cie|disfun[çc]")
# 04/10 (revisora da nuvem: 33 vetos em 2 rodadas; dona: "o grupo não pode cair a qualidade") — o que ela mais vetava
# vira regra no código, que roda no servidor 24 h sem gastar token e sem depender do PC: suplemento de academia
# (creatina/whey/barra de proteína) e item técnico/esquisito não é achadinho para "mulher que ama comprar".
# Cosmético com o nome (tônico capilar "Whey Amino") passa — COSMETICO é conferido em fora_do_perfil.
FORA_PERFIL = re.compile(r"(?i)creatina|\bwhey\b|pr[ée]-?treino|\bbcaa\b|termog[êe]nic|hipercal[óo]ric|albumina|"
                         r"barra (?:de )?prote[íi]na|protein bar|bioimped|faqueiro|desafio da corda|"
                         # 04/10 (dona: "isso não quero" — kit de pentes "+ aleatório"): brinde/cor ALEATÓRIA = produto
                         # genérico de marketplace; pente/kit de penteado não é achadinho
                         r"aleat[óo]ri|sortid|\bpentes?\b|penteados?\b")


def fora_do_perfil(titulo: str) -> bool:
    return bool(FORA_PERFIL.search(titulo or "")) and not COSMETICO.search(titulo or "")


DE_MAX = 2.0  # 04/10 (revisora da nuvem): "De" acima de 2× o "Por" = desconto de vitrine (era 4×)
DE_CONFERIDO_MAX = 3.0  # 13/10: "de" igual em dois sites (sinal de_conferido)


def sinais_de(o: dict) -> dict:
    """Sinais da oferta como dict (no banco é texto JSON). 08/10 (revisão): vazio, "null", lista ou JSON quebrado = {} —
    antes o json.loads solto derrubava a legenda e, com ela, a rodada inteira do grupo (o robô não tem try em volta)."""
    s = o.get("sinais")
    if isinstance(s, str):
        try:
            s = json.loads(s) if s.strip() else {}
        except ValueError:
            s = {}
    return s if isinstance(s, dict) else {}


# 14/10 (dona: "Nem que esteja inflado o valor, você vai pôr… Tira essa regra… Eu só quero que a pessoa entre e o valor
# que eu publiquei seja o valor que ela vai comprar"): o "De" inflado NÃO barra mais nada nem esconde o "De" riscado.
# O que continua valendo: o "Por" publicado = o preço que a pessoa paga (link vivo, preço conferido).
DE_INFLADO_LIBERADO = False  # 26/10 noite dona: "Quero promoções honestas… não ter promoção inflada" → trava de volta


def de_inflado(o: dict) -> bool:
    """"De" mais de 2× o preço, fora de loja oficial (a oficial tem o "De" de tabela da marca).
    13/10: "de" CONFERIDO em outro site (Magalu × site da própria Época, mesmo preço de tabela) aguenta até 3× — a coleta
    do Magalu perdeu hidratante Vult de R$ 25,99 por R$ 9,99 e batom Océane de R$ 60,90 por R$ 26,95 com "de" igual nos dois.
    14/10: desligado pela dona (DE_INFLADO_LIBERADO) — sempre False."""
    if DE_INFLADO_LIBERADO:
        return False
    s = sinais_de(o)
    de, por = o.get("preco_antigo") or 0, o.get("preco") or 0
    # 28/11 23h52 (Claude, regra da dona de 26/10 "promoções honestas"): o "De" de tabela só vale na loja da PRÓPRIA
    # marca. Revendedora da área oficial da Shopee (koksara, Evas, Poderosa Beleza…) passava com "De" de 4× (Keune
    # "De R$ 499,58 por R$ 119,90" no grupo às 21h33): eram 249 ofertas em 3 dias.
    if de > (DE_CONFERIDO_MAX if s.get("de_conferido") else DE_MAX) * por > 0 and not loja_oficial_da_marca(o):
        return True
    # 13/11 (Beto 09–13/10, 6×; dona 26/10 "promoções honestas"): na Shopee e no ML, "De" EXATAMENTE 2× com menos de
    # 3 dias de histórico é o padrão do De inflado (~1% das ofertas de 48 h)
    return bool(por > 0 and abs(de / por - 2) < 0.011 and not s.get("oficial") and not s.get("de_conferido")
                and str(o.get("id") or "").startswith(("shpaf:", "mlaf:")) and dias_de_historico(o.get("id")) < 3)


_HIST: dict = {}


def dias_de_historico(id_oferta: str | None) -> int:
    """Em quantos dias (últimos 30) o preço da oferta foi visto (ofertas_precos). Lido 1 vez por processo."""
    if "dias" not in _HIST:
        try:
            _HIST["dias"] = {r["id"]: r["n"] for r in db.consultar(
                "SELECT id, COUNT(*) n FROM ofertas_precos WHERE dia >= date('now','-30 days') GROUP BY id")}
        except Exception:  # noqa: BLE001 — sem banco: não barra por isso
            return 99
    return _HIST["dias"].get(id_oferta or "", 0)


INGLES =re.compile(r"(?i)\b(?:for|with|and|women|woman|men|lady|girls?|waterproof|long[- ]lasting|makeup|lipstick|"
                    r"set|pcs|color|natural|matte|face|eye|lip|lips|new|hot|sale|fashion|style|quality|high|"
                    r"portable|wireless|mini|cute|luxury|brand|original|"
                    # 01/10 (verificador): "Boncept Waterproof Eyeliner 2 Colors" saiu às 21h15
                    r"colors|eyeliner|eyeshadow|tint|liquid|cream|types?|ea|\d+(?:types?|ea|colors?))\b")
LIXO_TRADUCAO = re.compile(r"(?i)[，、【】]|[一-鿿]|\bdos homens\b|\bdas mulheres\b|portas rel[óo]gios|"
                           r"marca de luxo|\bnovo estilo\b|\bmoda nova\b|\w+waterproof|prova d\W?water|"
                           r"cosm[ée]ticos \d+ cores|para deslocamento|\bde arte de\b|"  # (Nina/Rita 01/10)
                           r"skin[- ]friendly|\bsponge\b|"  # 13/11 (Beto 10/10): "Sponge Puff Skin-friendly"
                           r"\brel gios?\b")  # 13/11 (Rita 06/10): "Relógios" com o acento comido
# 01/10 (Nina): peça vendida com o nome do aparelho na frente ("Cortador De Cabelo Kemei 2299 Pentes Guia" por R$ 29,99
# = só os pentes) → o gancho e a foto vendem o aparelho. Aparelho nas 4 primeiras palavras + peça/refil depois = fora.
APARELHO = re.compile(r"(?i)^(?:\S+\s+){0,3}?(?:cortador|m[áa]quina de (?:cortar|corte|barbear)|aparador|barbeador|"
                      r"secador|chapinha|prancha|escova (?:rotativa|secadora|alisadora)|babyliss|depilador|"
                      r"liquidificador|aspirador|cafeteira|air ?fryer|fritadeira|purificador|umidificador)\b")
PECA = re.compile(r"(?i)\b(?:pentes? (?:guias?|de encaixe|limitadores?)|(?:kit|jogo) (?:de )?pentes|refil|refis|"
                  r"l[âa]minas? (?:de reposi[çc][ãa]o|extras?|sobressalentes?)|cabe[çc]a de reposi[çc][ãa]o|"
                  r"pe[çc]as? de reposi[çc][ãa]o|s[óo] (?:o |a )?(?:pente|l[âa]mina|base|capa))\b")


def so_peca(titulo: str) -> bool:
    m = APARELHO.search(titulo or "") and PECA.search(titulo or "")
    # "Máquina Kemei Com 4 Pentes Guia" = aparelho que ACOMPANHA os pentes → passa
    return bool(m) and not re.search(r"(?i)(?:\bcom|\bacompanha|\+|\bmais|\be)(?:\s+\d+)?\s*$", titulo[:m.start()])


def titulo_ruim(titulo: str) -> bool:
    """01/10 (Rita): título de marketplace chinês com lixo de tradução, caractere chinês ou quase todo em inglês."""
    if LIXO_TRADUCAO.search(titulo or ""):
        return True
    palavras = re.findall(r"[A-Za-zÀ-ÿ]{3,}", titulo or "")
    if re.search(r"(?i)\b\d+(?:ea|types?|pcs)\b", titulo or ""):  # "dermask 1ea 11types": unidade em inglês colada
        return True
    ingl = [w for w in INGLES.findall(titulo or "") if not (w.lower() == "cream" and re.search(r"(?i)\bcreme\b", titulo))]
    return len(palavras) >= 4 and len(ingl) / len(palavras) >= 0.4


def sem_lista_de_palavras(t: str) -> str:
    """01/10 (Rita): título-lista de palavra-chave ("Mochila Térmica… Almoço, Mochila De Trabalho…, Mochila Para
    Notebook"; "CURREN Relógio Dourado Feminino Relógio com Pulseira… Relógio Feminino") → corta antes da 2ª vez que a
    palavra (3+ vezes no título) começa uma frase nova. "Gel de Limpeza", "Ativador de Cachos" (depois de de/para/com)
    é descrição, não lista — fica."""
    ps = t.split()
    chaves = [re.sub(r"\W", "", p).lower() for p in ps]
    repetidas = [c for c in dict.fromkeys(chaves) if len(c) >= 4 and c not in MIUDAS
                 and c not in ("para", "kit", "unidades") and chaves.count(c) >= 3 and chaves.index(c) <= 3]
    if not repetidas:
        return t
    w = repetidas[0]  # a palavra principal (aparece primeiro no título)
    i2 = [i for i, c in enumerate(chaves) if c == w][1]
    if i2 < 4 or chaves[i2 - 1] in MIUDAS:
        return t
    return re.sub(r"(?:\s+(?:de|da|do|e|com|para|em|\+|-|–|/))+\s*$", "", " ".join(ps[:i2]), flags=re.I).strip(" ,;-–|:/(")


CALCADO = re.compile(r"(?i)sand[áa]lia|rasteir|tamanco|chinelo|sapat|t[êe]nis|\bbotas?\b|\bmules?\b|scarpin|papete|"
                     r"anabela|\bslides?\b|babuche|pantufa|mocassim")


def fora_da_linha(titulo: str) -> bool:
    """FORA, menos a "palmilha" que só DESCREVE um calçado ("Rasteirinha Feminina Confortável Palmilha Fofinha" —
    09/10 noite: 6 sandálias boas da busca de moda da Shopee eram reprovadas); palmilha avulsa continua fora."""
    t = titulo or ""
    return any(not (m.group(0).lower() == "palmilha" and CALCADO.search(t[:m.start()])) for m in FORA.finditer(t))


def eh_produto(o: dict) -> bool:
    """Só anúncio de 1 produto, com página de produto, preço até PRECO_MAX e categoria permitida."""
    s = o.get("sinais") or {}
    if isinstance(s, str):
        s = json.loads(s or "{}")
    if s.get("tipo") and s["tipo"] != "NORMAL":
        return False
    if (o.get("loja") or "") in ("Promobit", "Decolar", "Booking", "Hurb", "123 Milhas", "MaxMilhas"):
        return False
    titulo = o.get("titulo") or ""
    if o.get("grupo") not in GRUPOS_OK or SPAM.search(titulo) or VOLUMOSOS.search(titulo) or fora_da_linha(titulo):
        return False
    if SENSIVEL.search(titulo) or titulo_ruim(titulo) or so_peca(titulo):  # 01/10 (Rita/Nina: 16 de 40 vetadas)
        return False
    if fora_do_perfil_grupo(titulo):  # 30/12: suplemento e faqueiro abertos (dona 21/12)
        return False
    if o.get("grupo") == "pet" and not PET_POPULAR.search(titulo):  # pet: só marca/item popular
        return False
    teto = PRECO_MAX[o["grupo"]] * (1.5 if (o.get("desconto") or 0) >= 50 else 1)
    if LUXO.search(titulo):  # 30/09 (dona): grife é a vitrine do grupo (vídeos de divulgação) — bolsa de marca passa de R$ 1.000
        teto *= 2
    if not (o.get("preco") and 1 <= o["preco"] <= teto):
        return False
    link = o.get("link_loja")
    if link is not None and (tem_afiliado_terceiro(link) or not pagina_de_produto(link)):
        return False
    return True


def pagina_de_produto(link: str) -> bool:
    """O DOMÍNIO tem que ser da loja (antes 'https://x.com/?u=produto.mercadolivre.com.br/MLB-1' passava)."""
    return any(re.match(r"https?://(?:[\w-]+\.)*(?:" + p + ")", link) for p in PAGINA_PRODUTO)


# 30/09: marcas muito falsificadas no marketplace. 07/10: + marcas do Acervo da dona — "Rare Beauty" a R$ 25 em loja comum
# da Shopee foi ao grupo 06/10 (réplica: o original só vende na Sephora, Soft Pinch R$ 149+); SHEGLAM e rhode idem
# 09/10 noite: "Novo Batom Matte Mac 3.5g… Matte Mac Kiss" (R$ 55, loja comum) veio na busca por tipo — maquiagem de grife
# que o marketplace copia entra na mesma regra (só loja oficial / nota e vendas altas)
FALSIFICAVEL = re.compile(rf"k[ée]rastase|rare\s*beauty|\brhode\b|she\s?glam|{ganchos.KB}|"
                          r"(?<![\w.])m\.?a\.?c\b(?! ?(?:book|mini|os\b))|\bnars\b|fenty|huda beauty|urban decay|"
                          r"charlotte tilbury|anastasia beverly", re.I)


VALIDADE = re.compile(r"(?i)(?:exp|val(?:idade)?|venc\w*)\.?\s*[:.]?\s*(?:(20\d\d)[./-](\d{1,2})[./-](\d{1,2})|"
                      r"(\d{1,2})[./-](\d{1,2})[./-](20\d\d)|(\d{1,2})[./-](20\d\d))")


def vencendo(titulo: str, folga_dias: int = 60) -> bool:
    """01/10 (Mila): saiu sérum "(exp . 2026.09.04)" — título com validade já passada ou a menos de 2 meses = não posta."""
    m = VALIDADE.search(titulo or "")
    if not m:
        return False
    g = m.groups()
    try:
        if g[0]:
            v = date(int(g[0]), int(g[1]), int(g[2]))
        elif g[5]:
            v = date(int(g[5]), int(g[4]), int(g[3]))
        else:
            v = date(int(g[7]), int(g[6]), 28)
    except ValueError:
        return False
    return (v - date.today()).days < folga_dias


VENDA_DIRETA = re.compile(r"(?i)\bavon\b")  # Jequiti testada 26/10: quase só infantil (Cebolinha, Hello Kitty)


def natal_boa_marketplace(o: dict) -> bool:
    """30/10 (Especial de Natal das 18h, 31/10–25/12; Hermes: "preciso de Natal também do ML e da Amazon", a fila não
    deixa um marketplace passar de metade em 8 posts): decoração/mimo que casa com o filtro da noite (agenda → "noites",
    sem o "evitar") passa pela régua da noite — nota ≥ 4,6, vendidos (Amazon: avaliações) ≥ vendidos_min (2.000),
    desconto ≥ 15% com "De" maior que o preço e preço ≤ R$ 300. Igual ao natal_boa da Shopee (shopee_afiliados)."""
    try:
        from vendas import datas as _dt
        noites = _dt.agenda().get("noites") or []
    except Exception:  # cópia do site sem o módulo/agenda → régua comum
        return False
    s, hoje = o.get("sinais") or {}, date.today().isoformat()
    preco, de = float(o.get("preco") or 0), float(o.get("preco_antigo") or 0)
    try:
        vend = int(float(s.get("vendidos_num") or 0))
    except (TypeError, ValueError):
        vend = 0
    for t in noites:
        try:
            if (hoje <= t.get("ate", "") and _dt.casa(o, t) and float(o.get("nota") or 0) >= 4.6
                    and vend >= int(t.get("vendidos_min", 2000)) and int(o.get("desconto") or 0) >= 15
                    and 0 < preco <= 300 and de > preco):
                return True
        except (TypeError, ValueError, AttributeError, re.error):
            continue
    return False


def aprovada(o: dict) -> bool:
    s, d = o.get("sinais") or {}, o.get("desconto") or 0
    if not eh_produto(o) or vencendo(o.get("titulo") or ""):
        return False
    # 01/10 (relógio Curren "De R$ 670 por R$ 109,99"; Rita: secador/cinto/cadeira > 4×): "De" muito acima do preço é
    # vitrine inflada, não desconto real (04/10: limite 2×, DE_MAX)
    if de_inflado(o):
        return False
    if s.get("ruim", 0) > s.get("otima", 0):
        return False
    # 13/11 18h45 (dona: "Põem um pouco de roupas… coisas mais estilosas"): roupa estilosa (lisa, corte moderno; nunca
    # estampada/brega) tinha só a régua do "resto" (Promobit 55% = "De" inflado) → 29 roupas boas no banco, 2 aprovadas.
    # Régua (do Claude): 30% OFF e marca que a pessoa reconhece (Hering, Zara, Mango, Nike…; na Shopee só loja oficial,
    # que o marketplace é cheio de cópia) ou 20% OFF com nota ≥ 4,6 e 300 vendidos. Na Black o filtro das melhores continua por cima.
    if roupa_estilosa(o) and o["fonte"] in ("promobit", "ml_afiliados", "shopee_afiliados", "amazon_ref"):
        nota, vend = o.get("nota") or 0, s.get("vendidos_num", 0)
        marca = bool(s.get("oficial")) or (o["fonte"] != "shopee_afiliados" and (marca_conhecida(o) or _tem_marca(
            o.get("titulo") or "", listas_marcas())))
        return ((d >= 30 and (marca or bool(s.get("top")) or s.get("otima", 0) >= 3))
                or (d >= 20 and nota >= 4.6 and vend >= 300))  # bem avaliada e vendida: a régua da moda (moda_boa)
    if o.get("grupo") in ("beleza", "cabelo", "perfume") and o["fonte"] == "promobit":  # foco: mais permissivo
        return s.get("top") or d >= 30 or s.get("otima", 0) >= 3 or s.get("curtidas", 0) >= 5
    # "só promoções muito boas": desconto alto + algum sinal de qualidade (loja oficial, nota, voto da comunidade)
    if o["fonte"] == "ml_ofertas":
        return d >= 55 or (d >= 40 and (s.get("oficial") or (o.get("nota") or 0) >= 4.6))
    if o["fonte"] == "awin_docebeleza":  # 05/10: conferida à mão (loja de dermo, "de" = tabela das marcas): ≥ 25% off
        # 27/11: a Doce Beleza FECHOU o programa na Awin (todo link cai em closedMerchant): nada dela é aprovado enquanto
        # doce_beleza_status.fechada(); volta sozinha quando o teste diário do link passar
        from vendas import doce_beleza_status
        if doce_beleza_status.fechada():
            return False
        return d >= 25 and o.get("grupo") in ("beleza", "cabelo", "perfume")
    if o["fonte"] == "awin_evas":  # 15/11 (Claude): promoção OFICIAL da loja na Awin; "De" = o % OFF que a loja declarou
        return d >= 25 and o.get("grupo") in ("beleza", "cabelo", "perfume")
    if o["fonte"] == "magalu_epoca":  # 06/10 (dona): Época no Magalu, "de" conferido no site da própria Época
        # 31/10 (dona: "pode liberar o Magalu"): sem conferência também vale — o "De" inflado já foi barrado acima
        return d >= 25 and o.get("grupo") in ("beleza", "cabelo", "perfume")
    if o["fonte"] == "oceane_afiliados":  # 08/10 (dona): loja oficial da marca, "de" = ListPrice da própria loja (VTEX)
        # "fora" = a rodada seguinte viu o produto sem promoção/sem estoque (integracoes/oceane.py) → sai até voltar
        return d >= 15 and o.get("grupo") in ("beleza", "cabelo", "perfume") and not s.get("fora")
    # 09/10 (dona): Shein SÓ pela Lomadee, só moda e só com o NOSSO lmdee.link (sem ele o post sairia com link direto da
    # Shein, sem monetização) — Shein vinda de outra fonte (Promobit…) nunca
    if SHEIN_PRODUTO.match((o.get("link_loja") or "").split("?")[0]) or o["fonte"] == FONTE_SHEIN:
        return (o["fonte"] == FONTE_SHEIN and o.get("grupo") == "moda" and d >= 15 and not s.get("fora")
                and bool(LINK_LOMADEE.match(s.get("link_lomadee") or "")))
    if o["fonte"] in ("ml_afiliados", "shopee_afiliados", "amazon_ref"):  # sem votos → desconto + nota + vendas
        nota, vend = o.get("nota") or 0, s.get("vendidos_num", 0)
        if s.get("pedido_dona"):  # 09/10: a dona mandou (`achadinhos pedido`) → passa por cima do desconto mínimo
            return True  # 23/10 (dona: "não precisa ser de loja oficial"): nem a trava de loja oficial abaixo vale
        if o["fonte"] != "shopee_afiliados" and natal_boa_marketplace(o):
            return True
        if s.get("origem") == "referencia":
            # 23/10 (dona: "tem que voltar a ver os grupos… não tô vendo nada" / "não precisa ser de loja oficial"): o que
            # os grupos grandes postaram já foi escolhido por gente. Medido: 300 itens deles no sem_par, quase todos
            # reprovados só pelo desconto mínimo ou pela loja não oficial. Vale sem piso de desconto e sem exigir loja
            # oficial; eletrônico e casa cara continuam fora (réplica "tipo X" o Beto/Rita barram na fila).
            return not (o.get("grupo") == "eletronicos" or (o.get("grupo") not in ("beleza", "cabelo", "perfume", "moda")
                                                             and float(o.get("preco") or 0) > 300))
        # Shopee: coreano/Kérastase/maquiagem importada SÓ de loja oficial (Shopee Mall) — o marketplace é cheio de cópia
        # 26/10 (dona: "réplica eu quero… tipo da Brand Collection"): contratipo com a marca do FABRICANTE ("Brand
        # Collection 120 inspirada no 212 VIP Rose Carolina Herrera") não é a grife falsificada → segue a régua comum
        if o["fonte"] == "shopee_afiliados" and (FALSIFICAVEL.search(o.get("titulo") or "")
                                                 or (LUXO.search(o.get("titulo") or "")
                                                     and not contratipo_marca_propria(o.get("titulo") or ""))) \
                and not s.get("oficial"):
            return False
        # Kérastase/coreana: muita falsificação no marketplace e o painel não diz se é loja oficial → só anúncio com
        # nota ≥ 4,7 e +1.000 vendidos (falsificado junta avaliação "não é original"; a loja oficial tem 4,8–4,9 e +10 mil)
        if FALSIFICAVEL.search(o.get("titulo") or "") and not (nota >= 4.7 and vend >= 1000) and not s.get("oficial"):
            return False  # loja OFICIAL (feed "Shopee Oficial BR") já garante o original
        if achadinho_sem_promo(o):  # 13/11 19h40 (dona): barato, bonito e viral do nicho vale sem desconto
            return True
        if o["fonte"] == "shopee_afiliados" and s.get("origem") == "vitrine_fiel":
            # 06/10 (Eva): semelhante do que a divulgação MOSTRA — barato e bonito pesa mais que % de desconto; exige
            # confiança (nota ≥ 4,6 e 100+ vendidos, ou loja oficial). O Beto/Rita ainda revisam a fila antes de postar.
            return bool(s.get("oficial")) or (nota >= 4.6 and vend >= 30)
        if o["fonte"] == "shopee_afiliados" and s.get("origem") == "moda_boa" and o.get("grupo") == "moda":
            # 09/10 noite (funil: moda 1 na fila): a busca de moda feminina de 09/10 (shopee_afiliados.coletar_moda) só
            # traz o que passa em moda_boa — mas aqui a moda ainda era julgada pela régua antiga do "resto" (50% OFF, ou
            # 30% + 1.000 vendas, ou 20% + 10 mil): 85 de 330 boas eram coletadas e reprovadas a cada rodada. A moda do
            # mix 6/3/1 vale pela régua DELA (nota, vendas e desconto mínimos de moda_boa); "De" inflado (> 2×) já
            # saiu acima e o perfil feminino/"De" no post continuam conferidos na fila.
            # 10/10 (site parou 7 h): a cópia do site no GitHub (pages/radar/vendas) NÃO tem a pasta integracoes — o
            # import aqui derrubava o radar/rodar.py com ModuleNotFoundError. Sem o módulo, vale a mesma régua (4,7/500/20)
            try:
                from vendas.integracoes import shopee_afiliados as _sa
                nmin, vmin, dmin = _sa.MODA_NOTA_MIN, _sa.MODA_VENDAS_MIN, _sa.MODA_DESC_MIN
            except ImportError:
                nmin, vmin, dmin = 4.7, 500, 20
            return nota >= nmin and vend >= vmin and d >= dmin
        if o["fonte"] == "shopee_afiliados" and s.get("origem") == "natal_boa":
            # 30/10 (dona: "todo dia especial de Natal… decoração, árvore, mimo"): coletar_natal já filtrou; régua dela
            return nota >= 4.6 and vend >= 2000 and d >= 15
        bom, viral =nota >= 4.6 and vend >= 1000, nota >= 4.5 and vend >= 10000
        # 07/10 (dona: "cadê as maquiagens?" — Rafa: Maybelline Sky High da loja oficial, nota 5, -24%, barrada só por ter
        # menos de 1.000 vendidos): loja OFICIAL bem avaliada já é confiável → conta como "bom"
        bom = bom or (bool(s.get("oficial")) and nota >= 4.5)
        # 13/10 (dona teve de mandar a máscara labial da Eudora, 25% OFF e 607 avaliações — barrada só pelo piso de 1.000):
        # marca que a pessoa reconhece, nota ≥ 4,6 e +100 vendidos já é oferta boa. Só ML e Amazon: no marketplace da
        # Shopee a marca conhecida continua valendo só em loja oficial (cópia); coreano/Kérastase já foram barrados acima
        bom = bom or (o["fonte"] != "shopee_afiliados" and nota >= 4.6 and vend >= 100 and marca_conhecida(o))
        # 26/10 noite (dona: "Avon tmb quero"): Avon é venda direta — na Shopee quem vende é revendedora, não
        # loja oficial, e cópia dessas marcas baratas é rara. Medido: Power Stay -22% nota 4,9 481 vendidos, Avon Care
        # -34% 505 vendidos… todas barradas só pelo piso de 1.000. Revendedora bem avaliada conta como "bom".
        bom = bom or (bool(VENDA_DIRETA.search(o.get("titulo") or "")) and nota >= 4.8 and vend >= 100)
        if o.get("grupo") in ("beleza", "cabelo", "perfume"):   # linha principal do grupo
            # 13/10 23h (dona: "Pode por Mac com 10%"): MAC da loja OFICIAL entra a partir de 10% (as outras seguem em 20%)
            if d >= 10 and s.get("oficial") and re.search(r"\bm\.?a\.?c\b", o.get("titulo") or "", re.I):
                return True
            return d >= 40 or (d >= 20 and bom) or (d >= 15 and viral)
        if o.get("grupo") == "eletronicos":
            return d >= 55 or (d >= 40 and bom)
        return d >= 50 or (d >= 30 and bom) or (d >= 20 and viral)
    return (s.get("top") and (d >= 20 or s.get("otima", 0) >= 3)) or s.get("otima", 0) >= 5 or d >= 55 \
        or (d >= 35 and s.get("curtidas", 0) >= 8)


# 26/10 (dona: "não podemos ficar com baixa há dias"): desde ~20/10 o /Redirect/to/ do Promobit responde 429 — o ciclo
# pedia o link de TODAS as aprovadas sem link (centenas, 1 s entre elas), tomava 429 em todas e marcava cada uma como
# "tentada" por 24 h → nenhuma oferta de ML/Amazon/Magalu do Promobit saiu de 20 a 26/10. Agora: poucos links por ciclo,
# pausa maior, e no 1º 429 para tudo e espera (1 h, dobrando até 12 h) sem marcar a oferta como tentada.
PROMOBIT_LINKS_POR_CICLO, PROMOBIT_PAUSA_S = 8, 4
# 03/11 (Bia, vigia): o 429 continua (28 de 29 sem link) e o ML já sai pela Central de Afiliados → não pede mais
# o /Redirect/to do Promobit para o ML (não insistir num 429)
PROMOBIT_SEM_LINK = ("Mercado Livre",)
_PROMOBIT_PAUSA_ARQ = config.DADOS / "achadinhos" / "promobit_pausa.json"
ML_RESERVA_POR_CICLO = 10  # 09/11: tentativas da reserva (API oficial do ML) por ciclo de coleta


def ml_reserva_link(o: dict, usadas: list) -> tuple[str, float] | None:
    """09/11: oferta do ML do Promobit sem anúncio → a reserva (catálogo da API oficial) tenta achar o link antes de
    descartar. DESLIGADA por padrão ("ml_link_reserva": true em config/achadinhos.json); desligada não chama nada."""
    try:
        from vendas.integracoes import ml_link_reserva as res
        if not res.ligada() or len(usadas) >= ML_RESERVA_POR_CICLO or not ml_pausado():
            return None
        usadas.append(o.get("id"))
        return res.achar_anuncio(o.get("titulo") or "", o.get("preco"))
    except Exception:  # noqa: BLE001 — a reserva nunca derruba a coleta
        return None


class PromobitLimite(Exception):
    """O Promobit respondeu 429 (pedidos demais)."""


def promobit_em_pausa() -> bool:
    try:
        d = json.loads(_PROMOBIT_PAUSA_ARQ.read_text(encoding="utf-8"))
        return datetime.now().isoformat(timespec="seconds") < d.get("ate", "")
    except (OSError, ValueError):
        return False


def promobit_pausar() -> None:
    try:
        horas = min(12, 2 * float(json.loads(_PROMOBIT_PAUSA_ARQ.read_text(encoding="utf-8")).get("horas") or 0.5))
    except (OSError, ValueError):
        horas = 1.0
    ate = (datetime.now() + timedelta(hours=horas)).isoformat(timespec="seconds")
    _PROMOBIT_PAUSA_ARQ.write_text(json.dumps({"ate": ate, "horas": horas}), encoding="utf-8")


def promobit_liberado() -> None:
    """Link resolvido de novo: a próxima pausa volta a começar em 1 h."""
    if _PROMOBIT_PAUSA_ARQ.exists():
        _PROMOBIT_PAUSA_ARQ.unlink(missing_ok=True)


def _link_loja(link_fonte: str, cli: httpx.Client) -> str | None:
    """Promobit /Redirect/to/ID/ → URL real da loja, sem o código de afiliado deles."""
    r = cli.get(link_fonte)
    if r.status_code == 429:
        raise PromobitLimite(link_fonte)
    h = r.text
    m = re.search(r"""href="(https?://(?!www\.promobit)[^"]+)\"""", h) or re.search(r"l = '(https?://[^']+)'", h)
    if not m:
        return None
    return limpar_link(_html.unescape(m.group(1)), cli)


ENCURTADORES = ("meli.la", "s.shopee.com.br", "shope.ee", "amzn.to", "link.amazon", "amzlinks.in",  # 13/10: curto novo
                "tidd.ly", "bit.ly", "onelink.me")
# 08/10: utmi_pc/utmi_cp = código de afiliado de loja VTEX (Océane, Época…) — de TERCEIRO sai aqui; o nosso entra no
# link_afiliado (link_oceane)
RASTREIO = re.compile(r"tag|ref_|matt_[a-z_]+|utm_[a-z]+|utmi_[a-z]+|af_[a-z_]+|smtt|sp_atk|xptdk|mmp_pid|uls_trackid|gads_t_sig|lp|c|"
                      r"pid|clickid|tracking_id|forceInApp|promoter_id|partner_id|seller_id_divulgador")


def limpar_link(url: str, cli: httpx.Client | None = None) -> str | None:
    """Endereço real do produto, SEM afiliado de terceiros (senão a comissão vai pra eles):
    abre encurtadores (meli.la, s.shopee…), extrai o destino de deeplinks (linksynergy murl/u) e tira tag/utm."""
    from urllib.parse import parse_qs, parse_qsl, unquote, urlencode, urlparse, urlsplit, urlunsplit
    u = urlparse(url)
    if "linksynergy" in u.netloc or "awin" in u.netloc:
        q = parse_qs(u.query)
        destino = (q.get("murl") or q.get("ued") or q.get("u") or [None])[0]
        if destino and destino.startswith("http"):
            url = unquote(destino)
    elif any(e in u.netloc for e in ENCURTADORES) and cli is not None:
        # só lê o cabeçalho Location do encurtador — não entra na página da loja (ML/Amazon proíbem robôs de IA)
        for _ in range(5):
            try:
                r = cli.get(url, follow_redirects=False)
            except httpx.HTTPError:
                break
            loc = r.headers.get("location")
            if not (300 <= r.status_code < 400 and loc):
                break
            url = loc if loc.startswith("http") else str(r.url.join(loc))
            if not any(e in urlparse(url).netloc for e in ENCURTADORES):
                break
    # tira parâmetros de rastreio/afiliado de terceiros montando a query de novo (o regex antigo perdia o "?" quando
    # 2+ parâmetros removidos vinham antes de um mantido)
    partes = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(partes.query, keep_blank_values=True) if not RASTREIO.fullmatch(k)
             and not (k == "q" and "belezanaweb" in partes.netloc)  # ?q= da Beleza na Web = rastreio de busca
             and "beautybox.com.br" not in partes.netloc]  # The Beauty Box: a página do produto não usa parâmetro
    url = urlunsplit(partes._replace(query=urlencode(query)))
    url = re.sub(r"/divulgador/oferta/(\w+)/", r"/p/\1/", url)  # Magalu divulgador → página normal do produto
    m = re.search(r"shopee\.com\.br/(?:opaanlp|product)/(\d+)/(\d+)", url)
    if m:
        url = f"https://shopee.com.br/product/{m.group(1)}/{m.group(2)}"
    if "/social/" in url:  # meli.la de terceiros abre uma vitrine deles, não o produto → sem link (não posta)
        return None
    return url


AWIN_DOCEBELEZA = "https://www.awin1.com/cread.php?awinmid=76888&awinaffid=3111704"  # + &ued=<produto codificado>
AWIN_EVAS = "https://www.awin1.com/cread.php?awinmid=125582&awinaffid=3111704"  # 15/11: Evas (integracoes/evas.py)
NAO_PERMITE_WHATSAPP = re.compile(r"mercadolivre\.com\.br/|mercadolibre\.com/", re.I)
# 18/11 18h40 (Claude): loja da Shopee em férias desde 17/11 13h26 → o site e a vitrine levam aos NOSSOS anúncios do ML
ML_LOJA_URL = "https://lista.mercadolivre.com.br/_CustId_1049022478"   # todos os anúncios da Bella Lucce no ML
SHOPEE_LOJA_URL = "https://shopee.com.br/shop/254425847"


def onde_compra(link: str) -> tuple[str, str]:
    """("no Mercado Livre", "pelo Mercado Livre, com o pagamento e a entrega dele") pelo link; senão o mesmo da Shopee."""
    if NAO_PERMITE_WHATSAPP.search(link or ""):
        return "no Mercado Livre", "pelo Mercado Livre, com o pagamento e a entrega dele"
    return "na Shopee", "pela Shopee, com o pagamento e a entrega dela"


def _seguro_botao_loja() -> tuple[str, str]:
    try:
        return botao_nossa_loja()
    except Exception:  # noqa: BLE001 — o botão nunca derruba a vitrine
        return SHOPEE_LOJA_URL, "Nossa loja Bella Lucce na Shopee"


def botao_nossa_loja() -> tuple[str, str]:
    """(url, texto) do botão "Nossa loja" do site: com a Shopee em férias, a lista dos nossos anúncios no ML."""
    from vendas import loja_ferias
    if loja_ferias.em_ferias():
        return ML_LOJA_URL, "Nossa loja Bella Lucce no Mercado Livre"
    return SHOPEE_LOJA_URL, "Nossa loja Bella Lucce na Shopee"
# 07/10 (DONA, por escrito no chat, depois de avisada do risco: "Pode por, já deveria por em tudo… Aceito o risco"):
# o ML Afiliados proíbe WhatsApp/Telegram, mas os grupos de referência usam o link de afiliado do ML e ela decidiu fazer
# igual → o grupo passa a levar o NOSSO link do ML. Para voltar ao link comum (sem etiqueta): False.
ML_AFILIADO_NO_WHATSAPP = True
# 08/10 (dona): Océane — programa #SQUAD na Flip; o link de afiliada é a página do produto com utmi_pc=<nosso código>
OCEANE_UTMI = "BELLALUCCE"
OCEANE_PRODUTO = re.compile(r"https://(?:www\.)?oceane\.com\.br/([a-z0-9-]+)/p(?:[?#].*)?$")


def link_oceane(slug: str) -> str:
    """Link da Océane com o NOSSO código (é o link_loja da fonte oceane_afiliados — o link_afiliado o devolve igual)."""
    return f"https://www.oceane.com.br/{slug.strip('/')}/p?utmi_pc={OCEANE_UTMI}"


# 09/10 (dona): Shein pela Lomadee — o post leva o NOSSO link monetizado (https://lmdee.link/…, canal bellalucce.github.io),
# guardado em sinais["link_lomadee"] da oferta lmdshein:<goods_id> (integracoes/lomadee_shein.py). Sem ele: None (o post
# não sai com link direto da Shein — aprovada() também barra)
FONTE_SHEIN = "lomadee_shein"
SHEIN_PRODUTO = re.compile(r"https://(?:br|m)\.shein\.com/(?:[^?#]*?-)?p-(\d+)(?:-cat-\d+)?\.html$", re.I)
LINK_LOMADEE = re.compile(r"^https://lmdee\.link/[A-Za-z0-9]{4,20}$")


def link_shein(goods_id: str) -> str | None:
    r = db.consultar("SELECT sinais FROM ofertas WHERE id = ?", (f"lmdshein:{goods_id}",))
    lk = sinais_de(dict(r[0])).get("link_lomadee") if r else None
    return lk if lk and LINK_LOMADEE.match(lk) else None


def _curto_oficial(url: str) -> str | None:
    """13/10 (dona: "todos precisam ir encurtados"): link curto OFICIAL já guardado deste produto (meli.la / amzn.to,
    integracoes/links_curtos.py). DESLIGADO por padrão — só com a loja em config/achadinhos.json → "links_curtos".
    Sem curto guardado → None (sai o link comprido de sempre; o grupo não espera por link curto)."""
    try:
        from vendas.integracoes import links_curtos
        return links_curtos.curto(url)
    except Exception:  # noqa: BLE001 — radar na nuvem não leva a integração; link curto nunca derruba o post
        return None


def _oceane_curto(link: str) -> str | None:
    """15/10: link curto NOSSO da Océane já no ar (integracoes/oceane_curto.py). Sem ele → None (vai o comprido)."""
    try:
        from vendas.integracoes import oceane_curto
        return oceane_curto.curto(link)
    except Exception:  # noqa: BLE001 — radar na nuvem não leva a integração; link curto nunca derruba o post
        return None


def link_afiliado(url: str | None, canal: str = "site") -> str | None:
    """Troca pelo NOSSO código de afiliado quando existir (config/segredos.json → afiliados).
    canal="whatsapp": até 07/10 o ML (que PROÍBE WhatsApp/Telegram — mercadolivre.com.br/l/afiliados-pode-compartilhar)
    saía como link comum, SEM a nossa etiqueta; desde 07/10 a dona aceitou o risco (ML_AFILIADO_NO_WHATSAPP)."""
    if not url:
        return None
    if canal == "whatsapp" and NAO_PERMITE_WHATSAPP.search(url) and not ML_AFILIADO_NO_WHATSAPP:
        return url
    if re.match(r"https://(?:www\.)?docebeleza\.com\.br/products/", url):  # 05/10: Awin (mid 76888, nossa conta 3111704)
        from vendas import doce_beleza_status  # 27/11: programa fechado → o link Awin morre em closedMerchant: sem link
        if doce_beleza_status.fechada():
            return None
        from urllib.parse import quote
        return _curto_oficial(url) or f"{AWIN_DOCEBELEZA}&ued={quote(url, safe='')}"  # 13/10: tidd.ly quando houver
    if re.match(r"https://(?:www\.)?evas\.com\.br/[a-z0-9-]+/?$", url):  # 15/11: Evas pela Awin (mid 125582)
        from urllib.parse import quote
        return _curto_oficial(url) or f"{AWIN_EVAS}&ued={quote(url, safe='')}"
    if m := OCEANE_PRODUTO.match(url):  # 08/10: já vem com o nosso utmi_pc → sai igual (outro código → vira o nosso)
        # 15/10 (dona: "pode encurtar a Océane"): no grupo/Telegram, o NOSSO curto bellalucce.github.io/o/<codigo>/ —
        # só se a página já foi vista no ar (integracoes/oceane_curto.py); senão o comprido de sempre. Site: comprido.
        return (canal in ("whatsapp", "telegram") and _oceane_curto(link_oceane(m.group(1)))) or link_oceane(m.group(1))
    if m := SHEIN_PRODUTO.match(url.split("?")[0]):  # 09/10: Shein → o NOSSO lmdee.link (Lomadee) guardado na coleta
        return link_shein(m.group(1))
    af = config.segredos().get("afiliados") or {}
    m = re.search(r"amazon\.com\.br/(?:.*/)?(?:dp|gp/product)/([A-Z0-9]{10})", url)  # /gp/product/ saía sem a tag
    if m and af.get("amazon_tag"):
        return _curto_oficial(url) or f"https://www.amazon.com.br/dp/{m.group(1)}?tag={af['amazon_tag']}"
    m = re.search(r"magazineluiza\.com\.br/.+/p/(\w+)/", url)
    if m and af.get("magalu_loja"):  # Parceiro Magalu: a lojinha do usuário no magazinevoce
        # 13/10 (dona: "todos encurtados… então ache do Magalu"): o Magalu não tem encurtador para o Influenciador, mas
        # o próprio magazinevoce aceita o endereço só com o código (/p/<id>/ com "p" no lugar do nome) e leva à página
        # cheia DENTRO da nossa loja (conferido no Chrome: storeId = a nossa). NÃO usar /magazine<loja>/p/<id>/ direto
        # (sem o "p" do nome): esse cai em /<loja>/… com OUTRO storeId. Sem "www" dá erro de certificado.
        return f"https://www.magazinevoce.com.br/magazine{af['magalu_loja']}/p/p/{m.group(1)}/"
    if re.search(r"mercadolivre\.com\.br/", url) and af.get("ml_tool"):  # ML Afiliados: mesmos parâmetros do meli.la oficial
        base = url.split("#")[0]
        return (_curto_oficial(url)
                or f"{base}{'&' if '?' in base else '?'}matt_word={af.get('ml_etiqueta', 'bellalucce')}&matt_tool={af['ml_tool']}")
    m = re.search(r"shopee\.com\.br/product/\d+/(\d+)", url)
    if m:  # Shopee Afiliados (permite WhatsApp): o link curto da Open API, guardado na coleta
        r = db.consultar("SELECT sinais FROM ofertas WHERE id = ?", (f"shpaf:{m.group(1)}",))
        if r and (curto := json.loads(r[0]["sinais"] or "{}").get("offer_link")):
            return curto
        try:  # 01/10: link curto oficial gerado no painel (integracoes/shopee_links.py)
            from vendas.integracoes import shopee_links
            if curto := shopee_links.curto(url):
                return curto
        except ImportError:  # radar na nuvem do GitHub não leva a integração
            pass
        if curto := _shopee_curto(url):  # produto da Shopee vindo de outra fonte (Promobit): gera o NOSSO link
            return curto
        if af.get("shopee_id"):  # 01/10: link de afiliada no formato da Shopee (testado: chega com an_<nosso id>)
            from urllib.parse import quote
            return (f"https://shope.ee/an_redir?origin_link={quote(url, safe='')}&affiliate_id={af['shopee_id']}"
                    f"&sub_id={'grupo' if canal == 'whatsapp' else canal}")
    return url  # ML: link curto só pela ferramenta do painel


def _shopee_curto(url: str) -> str | None:
    """Link de afiliada da Shopee pela Open API (só com AppID/Senha; cache em dados/achadinhos/shopee_links.json)."""
    try:
        from vendas.integracoes import shopee_afiliados as sa
    except ImportError:  # radar na nuvem do GitHub não leva a integração
        return None
    if not sa.credenciais():
        return None
    from vendas.integracoes import shopee_links
    # 06/10 (Beto): arquivo vazio/pela metade derrubou a prévia das 21h de 05/10 (JSONDecodeError) → cache() devolve {}
    cache = shopee_links.cache()
    if url not in cache:
        try:
            curto = sa.link_curto(url)
        except Exception:  # noqa: BLE001 — sem o link curto, vai o link comum
            return None
        if not (curto and re.match(r"https://s\.shopee\.com\.br/\w+$", curto)):
            return None
        # 07/10 (revisão): junta ao cache relido e grava atômico — antes o {} da leitura pela metade era gravado por
        # cima e o cache inteiro de links curtos sumia
        shopee_links.gravar_pares({url: curto})
        return curto
    return cache[url]


# ---------------- ciclo ----------------
COLETA_TIMEOUT_S, COLETA_FALHAS_SEGUIDAS, COLETA_LINKS_MAX_S = 15, 3, 240


def coletar(log=print) -> dict:
    """1 ciclo (roda a cada 20 min): lê as fontes, pontua, grava, resolve o link só das aprovadas novas."""
    _tabela()
    agora = datetime.now().isoformat(sep=" ", timespec="seconds")
    vistos, erros = [], []
    t_ini = time.monotonic()
    # 27/11 (hermes-radar estourou os 15 min às 22:35): cada fonte tem limite — Promobit para depois de
    # COLETA_FALHAS_SEGUIDAS páginas seguidas com erro (o resto fica para a próxima rodada) e a resolução de links
    # para ao passar de COLETA_LINKS_MAX_S; a rodada loga o tempo de cada fase
    seguidas = 0
    with httpx.Client(headers=UA, timeout=COLETA_TIMEOUT_S, follow_redirects=True) as cli:
        for cam in PAGINAS_PROMOBIT:
            try:
                vistos += _promobit(cam, cli)
                seguidas = 0
            except Exception as e:
                erros.append(f"promobit{cam}: {e}")
                seguidas += 1
                if seguidas >= COLETA_FALHAS_SEGUIDAS:
                    erros.append(f"promobit: {seguidas} páginas seguidas com erro — pulo o resto nesta rodada")
                    break
            time.sleep(1.5)  # educado com o site
        t_pag = time.monotonic() - t_ini
        novos = aprov = 0
        antes = {r["id"]: r for r in db.consultar("SELECT id, link_loja, link_tentado_em FROM ofertas WHERE fonte = 'promobit'")}
        ontem = (datetime.now() - timedelta(hours=24)).isoformat(sep=" ", timespec="seconds")
        linhas, resolvidos, reservas = [], 0, []
        # fase 1 (internet, SEM segurar o banco): pontua e resolve o link só das aprovadas novas
        # com poucos links por ciclo, beleza de marca conhecida pede o link primeiro
        for o in sorted({x["id"]: x for x in vistos}.values(),
                        key=lambda x: (x.get("grupo") not in LINHA_PRINCIPAL, not marca_reconhecida(x))):
            o["score"], ok = pontuar(o), aprovada(o)
            ant = antes.get(o["id"])
            link, tentado = (ant["link_loja"] if ant else None) or o.get("link_loja"), (ant or {}).get("link_tentado_em")
            link = limpar_link(link) if link else None  # link guardado (cache da nuvem) passa pela limpeza atual
            if (ok and not link and o.get("link_fonte", "").startswith(PROMOBIT) and not (tentado and tentado > ontem)
                    and o.get("loja") not in PROMOBIT_SEM_LINK
                    and resolvidos < PROMOBIT_LINKS_POR_CICLO and not promobit_em_pausa()
                    and time.monotonic() - t_ini < COLETA_LINKS_MAX_S):
                resolvidos += 1
                try:
                    link = _link_loja(o["link_fonte"], cli)
                    tentado = None if link else agora
                    if link:
                        promobit_liberado()
                    time.sleep(PROMOBIT_PAUSA_S)
                except PromobitLimite:  # 429: para de pedir link neste ciclo e NÃO marca como tentado (volta depois)
                    promobit_pausar()
                    erros.append("promobit 429: links em pausa")
                except Exception as e:
                    erros.append(f"link {o['id']}: {e}")
                    tentado = agora
            if ok and not link and o.get("loja") in PROMOBIT_SEM_LINK and (par := ml_reserva_link(o, reservas)):
                link, o["preco"] = par  # 09/11: reserva do ML (desligada por padrão)
            if link:  # confere de novo com o link real: página de UM produto e sem afiliado de terceiros
                o["link_loja"] = link
                ok = aprovada(o)
            linhas.append((o["id"], o["fonte"], o.get("loja"), o["titulo"], o["grupo"], o.get("preco"), o.get("preco_antigo"),
                           o.get("desconto"), o.get("cupom"), o.get("foto"), o.get("link_fonte"), link, o.get("nota"),
                           o.get("vendidos"), json.dumps(o.get("sinais"), ensure_ascii=False), o["score"], int(ok),
                           agora, agora, tentado))
            novos += ant is None
            aprov += ok
    # fase 2 (rápida): grava tudo. Linha que já existia (ex.: esqueleto do cache da nuvem, só com o link) é COMPLETADA —
    # antes só preço/score eram atualizados e a oferta ficava sem título/grupo/loja → reprovada (site sem Amazon/Magalu)
    with db.conectar() as con:
        con.executemany("""INSERT INTO ofertas (id, fonte, loja, titulo, grupo, preco, preco_antigo, desconto, cupom, foto,
                             link_fonte, link_loja, nota, vendidos, sinais, score, aprovada, visto_em, atualizado_em,
                             link_tentado_em)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(id) DO UPDATE SET loja=excluded.loja, titulo=excluded.titulo, grupo=excluded.grupo,
                             preco=excluded.preco, preco_antigo=excluded.preco_antigo, desconto=excluded.desconto,
                             cupom=excluded.cupom, foto=COALESCE(excluded.foto, foto), link_fonte=excluded.link_fonte,
                             nota=excluded.nota, vendidos=excluded.vendidos, sinais=excluded.sinais, score=excluded.score,
                             aprovada=excluded.aprovada, link_loja=COALESCE(excluded.link_loja, link_loja),
                             atualizado_em=excluded.atualizado_em, link_tentado_em=excluded.link_tentado_em""", linhas)
        _guardar_precos(con, [(x[0], x[5]) for x in linhas])
    t_grava = time.monotonic() - t_ini
    reavaliar()
    t_reav = time.monotonic() - t_ini
    problemas = auditar()
    res = {"vistas": len(vistos), "novas": novos, "aprovadas": aprov, "auditoria": len(problemas), "erros": erros}
    log(f"achadinhos: {res}")
    log(f"achadinhos: tempos (s): páginas {t_pag:.0f}, até gravar {t_grava:.0f}, reavaliar {t_reav - t_grava:.0f}, "
        f"auditar {time.monotonic() - t_ini - t_reav:.0f}")
    return res


def _vendidos_num(txt: str | None) -> int:
    """'1000' → 1000; '50mil' / '50 mil' → 50000; '+10mil vendidos' → 10000 (18/11: o '+' do cartão do ML dava 0)."""
    m = re.match(r"\s*\+?\s*([\d.,]+)\s*(mil)?", txt or "")
    if not m:
        return 0
    n = float(m.group(1).replace(".", "").replace(",", "."))
    return int(n * (1000 if m.group(2) else 1))


def salvar_ml_afiliados(itens: list[dict], auditar_no_fim: bool = True) -> dict:
    """Ofertas da Central de Afiliados do ML (js/ml_afiliados.js, via receptor). Fonte oficial para afiliados: link =
    página do anúncio + nosso matt_tool (link_afiliado). Mesmo filtro de qualidade das outras fontes."""
    _tabela()
    agora = datetime.now().isoformat(sep=" ", timespec="seconds")
    novos = aprov = 0
    with db.conectar() as con:
        for it in itens:
            titulo = (it.get("titulo") or "").strip()
            if not (it.get("id") and titulo and it.get("preco")):
                continue
            grupo = _grupo_final(it.get("grupo") or _grupo(titulo), titulo)
            vend = _vendidos_num(it.get("vendidos"))
            sinais = {"tipo": "NORMAL", "comissao": it.get("comissao") or 0, "comissao_extra": bool(it.get("comissao_extra")),
                      "destaque": it.get("destaque") or "", "vendidos_num": vend}
            o = {"id": f"mlaf:{it['id']}", "fonte": "ml_afiliados", "loja": "Mercado Livre", "titulo": titulo, "grupo": grupo,
                 "preco": it["preco"], "preco_antigo": it.get("preco_antigo"), "desconto": int(it.get("desconto") or 0),
                 # 30/09 segurança: foto só do CDN do ML (o JS monta assim; nada de caminho local/rede interna)
                 "cupom": None, "foto": it.get("foto") if re.match(r"https://http2\.mlstatic\.com/",
                                                                    it.get("foto") or "") else None,
                 "link_fonte": None, "link_loja": limpar_link(it.get("url")),
                 "nota": it.get("nota"), "vendidos": f"{vend} vendidos" if vend else None, "sinais": sinais}
            sinais["ganho"] = ganho_afiliado(o)  # R$ por venda (preço x %), 04/11
            o["score"], ok = pontuar(o), aprovada(o)
            ant = con.execute("SELECT 1 FROM ofertas WHERE id = ?", (o["id"],)).fetchone()
            con.execute("""INSERT INTO ofertas (id, fonte, loja, titulo, grupo, preco, preco_antigo, desconto, cupom, foto,
                             link_fonte, link_loja, nota, vendidos, sinais, score, aprovada, visto_em, atualizado_em)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(id) DO UPDATE SET preco=excluded.preco, preco_antigo=excluded.preco_antigo,
                             desconto=excluded.desconto, sinais=excluded.sinais, score=excluded.score, grupo=excluded.grupo,
                             aprovada=excluded.aprovada, foto=excluded.foto, nota=excluded.nota, vendidos=excluded.vendidos,
                             atualizado_em=excluded.atualizado_em""",
                        (o["id"], o["fonte"], o["loja"], titulo, grupo, o["preco"], o["preco_antigo"], o["desconto"], None,
                         o["foto"], None, o["link_loja"], o["nota"], o["vendidos"], json.dumps(sinais, ensure_ascii=False),
                         o["score"], int(ok), agora, agora))
            _guardar_precos(con, [(o["id"], o["preco"])])
            novos += ant is None
            aprov += ok
    # 04/11: auditar() leva ~50 s com 11 mil ofertas; a coleta manda lotes de 100 e só audita 1 vez, no fim (o 2º lote
    # chegava depois do corte e a coleta ficava sem "fim")
    problemas = auditar() if auditar_no_fim else []
    return {"salvos": len(itens), "novos": novos, "aprovados": aprov, "auditoria": len(problemas)}


def salvar_shopee_afiliados(itens: list[dict]) -> dict:
    """Ofertas da Open API de Afiliados da Shopee (integracoes/shopee_afiliados.py). link_loja = página do produto;
    o link de afiliada (offerLink, s.shopee…) fica em sinais e entra no post por link_afiliado()."""
    _tabela()
    agora = datetime.now().isoformat(sep=" ", timespec="seconds")
    novos = aprov = 0
    with db.conectar() as con:
        for it in {x["id"]: x for x in itens if x.get("id")}.values():
            titulo = limpar_titulo((it.get("titulo") or "").strip())
            if not (titulo and it.get("preco")):
                continue
            grupo = _grupo_final(it.get("grupo") or _grupo(titulo), titulo)  # feed traz a categoria (Beauty → beleza)
            vend = int(it.get("vendidos") or 0)
            sinais = {"tipo": "NORMAL", "comissao": it.get("comissao") or 0, "vendidos_num": vend,
                      "oficial": bool(it.get("oficial")), "loja_nome": it.get("loja_nome") or "",
                      "offer_link": it.get("offer_link") if re.match(r"https://s\.shopee\.com\.br/\w+$",
                                                                     it.get("offer_link") or "") else None}
            if it.get("origem") and it["origem"] != "moda_boa":
                sinais["origem"] = it["origem"]  # "referencia" = achado do grupo Ofertas Entre Mulheres
            else:  # 06/10 (Eva): o ciclo da Open API reabre o mesmo produto — não perde a marca "vitrine_fiel"
                if it.get("origem"):  # 09/10 noite: "moda_boa" (coletar_moda) — a "vitrine_fiel" de antes ganha
                    sinais["origem"] = it["origem"]
                antes = con.execute("SELECT sinais FROM ofertas WHERE id = ?", (f"shpaf:{it['id']}",)).fetchone()
                try:
                    # 20/11 02h56 (Claude; 46 casadas da referência de 19/11 reprovadas: 7 de beleza/cabelo tinham
                    # perdido a marca): a coleta comum (beleza/marcas) relia o produto que veio dos grupos de referência
                    # e apagava o "referencia" → caía na régua comum (desconto mínimo) e saía de aprovada. Fica também.
                    if antes and json.loads(antes[0] or "{}").get("origem") in ("vitrine_fiel", "referencia", "casa_bonita"):  # 10/12: casa_bonita também fica
                        sinais["origem"] = json.loads(antes[0] or "{}")["origem"]
                except ValueError:
                    pass
            link = it.get("url") if it.get("url") and pagina_de_produto(it["url"]) else None
            foto = it.get("foto") if re.match(r"https://(?:cf|down-br\.img)\.(?:shopee|susercontent)\.com(?:\.br)?/",
                                              it.get("foto") or "") else None
            o = {"id": f"shpaf:{it['id']}", "fonte": "shopee_afiliados", "loja": "Shopee", "titulo": titulo,
                 "grupo": grupo, "preco": it["preco"], "preco_antigo": it.get("preco_antigo"),
                 "desconto": int(it.get("desconto") or 0), "cupom": None, "foto": foto, "link_fonte": None,
                 "link_loja": link, "nota": it.get("nota"), "vendidos": f"{vend} vendidos" if vend else None,
                 "sinais": sinais}
            o["score"], ok = pontuar(o), aprovada(o) and bool(link)
            ant = con.execute("SELECT 1 FROM ofertas WHERE id = ?", (o["id"],)).fetchone()
            con.execute("""INSERT INTO ofertas (id, fonte, loja, titulo, grupo, preco, preco_antigo, desconto, cupom, foto,
                             link_fonte, link_loja, nota, vendidos, sinais, score, aprovada, visto_em, atualizado_em)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(id) DO UPDATE SET preco=excluded.preco, preco_antigo=excluded.preco_antigo,
                             desconto=excluded.desconto, sinais=excluded.sinais, score=excluded.score, grupo=excluded.grupo,
                             aprovada=excluded.aprovada, foto=excluded.foto, nota=excluded.nota, vendidos=excluded.vendidos,
                             link_loja=excluded.link_loja, atualizado_em=excluded.atualizado_em""",
                        (o["id"], o["fonte"], o["loja"], titulo, grupo, o["preco"], o["preco_antigo"], o["desconto"], None,
                         foto, None, link, o["nota"], o["vendidos"], json.dumps(sinais, ensure_ascii=False),
                         o["score"], int(ok), agora, agora))
            _guardar_precos(con, [(o["id"], o["preco"])])
            novos += ant is None
            aprov += ok
    return {"salvos": len(itens), "novos": novos, "aprovados": aprov}


def gravar_ofertas(ofertas: list[dict]) -> dict:
    """08/10: grava no radar ofertas JÁ MONTADAS por uma integração (Océane: integracoes/oceane.py) — pontua, aprova
    (mesmas regras de todas as fontes) e atualiza preço/cupom/foto/link/sinais; visto_em e publicado_em ficam.
    Põe o["score"] e o["aprovada"] em cada oferta. sinais = dict."""
    _tabela()
    agora = datetime.now().isoformat(sep=" ", timespec="seconds")
    novas = aprov = 0
    with db.conectar() as con:
        for o in ofertas:
            o["score"] = pontuar(o)
            o["aprovada"] = ok = bool(aprovada(o))
            ant = con.execute("SELECT 1 FROM ofertas WHERE id = ?", (o["id"],)).fetchone()
            con.execute("""INSERT INTO ofertas (id, fonte, loja, titulo, grupo, preco, preco_antigo, desconto, cupom, foto,
                             link_fonte, link_loja, nota, vendidos, sinais, score, aprovada, visto_em, atualizado_em)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(id) DO UPDATE SET loja=excluded.loja, titulo=excluded.titulo, grupo=excluded.grupo,
                             preco=excluded.preco, preco_antigo=excluded.preco_antigo, desconto=excluded.desconto,
                             cupom=excluded.cupom, foto=excluded.foto, link_loja=excluded.link_loja, nota=excluded.nota,
                             vendidos=excluded.vendidos, sinais=excluded.sinais, score=excluded.score,
                             aprovada=excluded.aprovada, atualizado_em=excluded.atualizado_em""",
                        (o["id"], o["fonte"], o.get("loja"), o["titulo"], o["grupo"], o["preco"], o.get("preco_antigo"),
                         o.get("desconto"), o.get("cupom"), o.get("foto"), o.get("link_fonte"), o.get("link_loja"),
                         o.get("nota"), o.get("vendidos"), json.dumps(o.get("sinais") or {}, ensure_ascii=False),
                         o["score"], int(ok), agora, agora))
            _guardar_precos(con, [(o["id"], o["preco"])])
            novas += ant is None
            aprov += ok
    return {"gravadas": len(ofertas), "novas": novas, "aprovadas": aprov}


def melhores(horas: int = 24, limite: int = 60, grupo: str | None = None) -> list[dict]:
    """Ofertas aprovadas vistas nas últimas `horas`, das melhores para as piores."""
    _tabela()
    sql = """SELECT * FROM ofertas WHERE aprovada = 1 AND atualizado_em >= datetime('now','localtime', ?)"""
    args: list = [f"-{horas} hours"]
    if grupo:
        sql += " AND grupo = ?"
        args.append(grupo)
    sql += " ORDER BY score DESC, atualizado_em DESC LIMIT ?"
    args.append(limite)
    return db.consultar(sql, tuple(args))


# ---------------- vitrine (página com todas as promoções, por categoria) ----------------
NOMES = {"beleza": "Beleza", "cabelo": "Cabelo", "perfume": "Perfumes", "esporte": "Fitness", "casa": "Casa",
         "infantil": "Bebê & Infantil", "moda": "Moda", "pet": "Pet", "eletronicos": "Eletrônicos"}
SITE = config.DADOS / "achadinhos" / "site"
# 11/10 (Vitória: só a /grupo media visita; sem contador não dá para saber se Pinterest/Linktree/Shopee trazem alguém):
# contador grátis e sem cookie (GoatCounter) em todas as páginas montadas. Se o serviço cair, nada quebra.
# 31/10: o CSP das páginas montadas (script-src 'self') BLOQUEAVA o count.js — a principal, a /oceane e a /curadoria
# nunca contaram. Toda página com CONTADOR_SITE precisa de gc.zgo.at no script-src e do goatcounter no connect-src.
# 23/12 (vendas22): ninguém sabia quantas visitas do site iam para a Shopee ou o ML. O toque em link com data-loja vira o
# evento "loja-<produto>-<origem>": a origem sai sempre desta lista, ou é a página onde estava o toque. Nada mais do que
# vier depois do "?" no endereço é enviado (um e-mail ali dona junto). Sem cookie.
ORIGEM_JS = "const o=()=>{try{const m=/^(as-zap|as|pinterest|vitrine|indique|amiga|descricao|instagram|fb|zap|b)(?=$|-|[0-9])/.exec(new URLSearchParams(location.search).get('de')||'');return m?m[1]:''}catch(e){return ''}};"
CONTA_LOJA = "<script>(()=>{" + ORIGEM_JS + """document.addEventListener('click',ev=>{const a=ev.target.closest&&ev.target.closest('a[data-loja]'),g=window.goatcounter;if(!a||!g||!g.count)return;const f=g.get_data;if(f)g.get_data=v=>Object.assign(f(v),{q:''});try{g.count({path:'loja-'+a.dataset.loja+'-'+(o()||location.pathname.split('/')[1]||'inicio'),title:'Foi para a nossa loja: '+a.dataset.loja,referrer:'',event:true})}finally{if(f)g.get_data=f}})})();</script>"""
# Na visita comum o contador lia o endereço inteiro. Antes de ele ler, o endereço fica só com o que a medida usa: o ?de= dos
# nossos links, a fonte (chatgpt.com, ig, FB…) e a campanha da Meta. O resto sai, até da barra de endereço.
LIMPA_JS = r"""(()=>{try{const q=new URLSearchParams(location.search),n=new URLSearchParams(),v=k=>q.get(k)||'';
if(/^(as-zap|as|pinterest|vitrine|indique|amiga|descricao|instagram|facebook|telegram|canal|qr|links|linktree|bf|sorteio-revela|fb(tb)?[0-9]{0,3}|meta([-_][a-z]{1,3})?|(zap|b)-(promocao|presente)[a-z0-9-]{0,40})$/.test(v('de')))n.set('de',v('de'));
const f=['utm_source','ref','src','source'].find(k=>/^(chatgpt\.com|openai|perplexity(\.ai)?|gemini|copilot(\.com)?|ig|fb|an|msg|instagram|facebook|pinterest|google|bing|whatsapp|telegram|tiktok|linktr\.ee|awin)$/i.test(v(k)));if(f)n.set(f,v(f));
if(/^(120[0-9]{15}|52728473175730)$/.test(v('utm_campaign')))n.set('utm_campaign',v('utm_campaign'));
const t=n.toString();if(location.search)history.replaceState(null,'',location.pathname+(t?'?'+t:'')+location.hash)}catch(e){}})();"""
CONTADOR_LIMPO = "<script data-limpa>" + LIMPA_JS + "</script>"
# a página do produto conta a visita com a origem (o contador usa o endereço canônico e perdia o ?de=pinterest)
ORIGEM_PRODUTO = "<script>" + LIMPA_JS + "(()=>{" + ORIGEM_JS + """const de=o(),c=location.pathname+(de?'?de='+de:'');if(de)window.goatcounter=Object.assign(window.goatcounter||{},{path:()=>c})})();</script>"""


def _preco_site(e, preco) -> str:
    """"R$ 19,40 cada (Shopee)": o valor grande e o resto pequeno, embaixo. Numa linha só, o texto cortava no cartão e
    passava da largura do celular na página do produto."""
    m = re.match(r"(.*?R\$\s?[\d.]+(?:,\d\d)?)\s+(.+)", str(preco or ""))
    return f"<b>{e(m[1])}</b><small>{e(m[2])}</small>" if m else f"<b>{e(str(preco or ''))}</b>"


def _sem_repetir(loja: list[dict]) -> list[dict]:
    """O mesmo anúncio aparece uma vez na faixa (config/loja.json traz o Batom 30h e o Pó Max Love duas vezes)."""
    vistos: dict[str, dict] = {}
    for p in loja:
        vistos.setdefault(next(iter((p.get("links") or {}).values()), ""), p)
    return list(vistos.values())


CONTADOR_SITE = '<script data-goatcounter="https://bellalucce.goatcounter.com/count" async src="https://gc.zgo.at/count.js"></script>'


def _brl(v) -> str:
    return f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") if v else ""


def _brl_zap(v) -> str:
    """Preço para o WhatsApp: no celular, "234,12" (5+ dígitos) vira link VERDE de telefone (30/09, dona). Um
    separador invisível (U+2060) depois da vírgula quebra a sequência sem mudar o que se vê."""
    return _brl(v).replace(",", ",⁠")


# ---- 06/10 (dona: "muita oferta repetida, muita que não é do nosso nicho, mal enquadrada, mal otimizada"): a vitrine do
# site usa os MESMOS filtros do grupo (no_perfil_feminino, fora_do_perfil, de_inflado, acima_do_mercado, TETO_TIPO) +
# o que só fazia falta no site: higiene/casa disfarçada de beleza, 1 por produto de verdade, foto boa, ordem boa.
FORA_SITE = re.compile(
    r"(?i)escova dental|creme dental|pasta de dente|fio dental|irrigador|l[íi]ngua|bacia|lava[- ]?roupas|amaciante|"
    # 07/10 (revisão): "ração" sem fronteira tirava do site "Longa Duração", "Reparação", "Coloração" (70 em 72 h);
    # "desodorante" tirava o hidratante/splash da Natura ("Desodorante Hidratante Corporal", "Desodorante Perfume") →
    # só o de axila (aerosol/roll-on/bastão/masculino); "necessaire" de BRINDE ("Corretivo… + Necessaire") fica
    r"guaran[áa]|comprimidos?|c[áa]psulas?|aspirador|antitranspirante|"
    r"desodorante(?=.*(?:aeross?ol|roll[- ]?on|\bstick\b|bast[ãa]o|masculin|\bmen\b))|massageador|"
    r"ventilador|liquidificador|panela|cortina|tapete|\bpet\b|cachorro|\bgato\b|\bra[çc][ãa]o\b|celular|capinha|fones?\b|"
    r"carregador|lanterna|ferramenta|porta[- ]joias|organizador|(?<!\+ )(?<!com )(?<!brinde )necessaire|"
    r"porta[- ]maquiagem|expositor|"
    r"fertilizante|inseticida|detergente|desinfetante|sab[ãa]o em (?:p[óo]|barra)|papel higi[êe]nico|absorvente|fralda|"
    r"\b[íi]nt[íi]m[oa]s?\b|bebida|alimento|col[áa]geno (?:hidrolisado|em p[óo])|\bch[áa] (?:de|para)\b|penteadeira|"
    r"camarim|\bmesa\b|cadeira|arm[áa]rio|prateleira")
SAPATO_FEM = re.compile(r"(?i)\b(?:sapato|sapatilha|sand[áa]lia|rasteira|tamanco|mule|scarpin|papete|anabela|t[êe]nis|bota|"
                        r"mocassim|salto|slide|chinelo)s?\b")
SAPATO_DE_MULHER = re.compile(r"(?i)feminin|mulher|dama|moleca|vizzano|anacapri|arezzo|schutz|santa lolla|capodarte|"
                              r"piccadilly|bottero|beira rio|modare")
PIJAMA_SEDA = re.compile(r"(?i)pijama|camisola|\brobe\b")
JOIA_RX = re.compile(r"(?i)\bcorrentes?\b|pulseiras?|bracelete|\bcolar(?:es)?\b|gargantilha|choker|\ban(?:el|[ée]is)\b|"
                     r"brincos?\b|tornozeleira|pingente|semijoia|\bjoias?\b")
DERMO = re.compile(r"(?i)la roche|vichy|bioderma|cetaphil|av[èe]ne|eucerin|isdin|dermachem|cerave|uriage|ducray|sesderma|"
                   r"mantecorp|skinceuticals|neutrogena|dermage|adcos|dermatol|dermocosm|sensibio|effaclar|cicaplast|"
                   r"anthelios|dermo|biretix|episol|nupill")
PERFUME_RX = re.compile(r"(?i)(?<!sem )perfume|eau de|parfum|body splash|body mist|\bsplash\b|col[ôo]nia|deo col[ôo]nia|"
                        r"\bedp\b|\bedt\b|[áa]rabe|lattafa|armaf|fragr[âa]ncia")
CABELO_RX = re.compile(r"(?i)shampoo|condicionador|capilar|cabelo|leave-?in|secador|chapinha|prancha|escova (?:secadora|"
                       r"modeladora|rotativa|alisadora)|modelador|babyliss|cachos|\bfios\b|tintura|selagem|progressiva|"
                       r"finalizador|reconstru|ampola de tratamento|hair|\bkerastase\b|k[ée]rastase|wella|truss|cadiveu")
LIMPEZA_RX = re.compile(r"(?i)remov|demaquil|micelar|limpeza|sabonete|cleanser|cleansing|espuma de limpeza")
MAKE_RX = re.compile(r"(?i)batom|gloss|\bbase\b|corretivo|r[íi]mel|c[íi]lios|sombra|paleta|blush|iluminador|delineador|"
                     r"l[áa]pis|pinc[ée]is|pincel|esponja|primer|fixador|p[óo] (?:compacto|solto|transl|facial)|translúcido|"
                     r"esmalte|unhas?\b|sobrancelha|maquiagem|contorno(?! (?:d[oa]s? |de )?olhos)|bronzer|\blip\b|"
                     r"lip ?(?:oil|tint|balm)|labial|tint\b|cushion|"
                     r"m[áa]scara de c[íi]lios|make")
# 18/11 23h30 (dona 22h45 "investe na Amazon"; medido: Sundown, Mustela, Darrow, Anasol, Secret e Paixão saíam em "só
# marca conhecida" — marcas de farmácia que toda cliente reconhece)
MARCA_EXTRA = re.compile(r"(?i)\b(?:sundown|mustela|darrow|anasol|secret|paix[aã]o\s+[oó]leo|[oó]leo\s+corporal\s+paix[aã]o)\b|vnox|rommanel|bamoer|curren|bio extratus|cadiveu|acquaflora|jacques janine|truss|lowell|amend|"
                         r"revlon|bra[ée]\b|itallian|trivitt|laikou|natura|botic[áa]rio|vizzano|moleca|anacapri|"
                         r"granado|phebo|nyx|maybelline|vult|kafurux|isoi|lizz|britânia|philco|taiff|mondial")
# 26/10 (dona: "quero só coisa conhecida… não precisa ser marca cara, mas conhecida… uns esmaltes de marca nada a ver…
# marca que tá começando a ficar conhecida tudo bem, mas tem umas que eu nunca vi na vida"): marcas populares e as que
# estão crescendo com influencer. Só marca que a cliente reconhece; o resto não vai para o grupo (SO_MARCA_CONHECIDA).
MARCAS_POPULARES = re.compile(
    r"(?<!\w)(?:oc[ée]ane|risqu[ée]|impala|colorama|ana hickmann|big universo|dailus|vult|ruby rose|ruby kisses|"
    r"mari maria|boca rosa|bruna tavares|\bbt\b|fran by|franciny ehlke|max love|vizzela|melu|macrilan|ricca|kiss new york|"
    r"catharine hill|pink cheeks|sheglam|wepink|wepink|phállebeauty|phallebeauty|luisance|bella femme|playboy|tracta|"
    r"quem disse,? berenice|contém ?1g|contem ?1g|jequiti|mahogany|o botic[áa]rio|eudora|natura|avon|payot|adcos|"
    r"simple organic|sol de janeiro|bath ?& ?body works|victoria.?s secret|rare beauty|fenty|kiko|catrice|nyx|e\.l\.f|"
    r"revlon|essence cosmetics|yenzah|niina secrets|nina secrets|océane|vizzela|klasme|hidrabene|widi care|inoar|"
    r"novex|embelleze|haskell|skala|salon line|lola|forever liss|kerasys|tsubaki|amend|bra[ée]|truss|lowell|"
    r"monange|rexona|protex|palmolive|colgate|oral-?b|gillette|veet|head ?& ?shoulders|seda cocriações|"
    r"arezzo|schutz|santa lolla|vizzano|moleca|beira ?rio|ramarim|piccadilly|usaflex|havaianas|ipanema|melissa|"
    r"grendene|rider|petite jolie|dakota|bebec[êe]|via marte|carmen steffens|anacapri|capodarte|chilli beans|"
    r"vivara|life by vivara|pandora|rommanel|swarovski|michael kors|guess|calvin klein|tommy hilfiger|lacoste|"
    r"colcci|hering|puket|hope|triumph|duloren|lupo|jansport|kipling|vans|converse|all star|fila|olympikus|mizuno|"
    r"asics|new balance|skechers|crocs|nike|adidas|puma|farm rio|zara|"
    r"tramontina|oxford|brinox|electrolux|mondial|brit[âa]nia|philco|arno|walita|cadence|oster|wap|black ?\+? ?decker|"
    r"karsten|buddemeyer|santista|camesa|altenburg|stanley|polishop|taiff|gama italy|lizz|"
    r"cerave|la roche|vichy|nivea|dove|garnier|neutrogena|l.or[ée]al|maybelline|pantene|elseve|wella|"
    r"principia|creamy|sallve|granado|phebo)(?!\w)", re.I)
SO_MARCA_CONHECIDA = True
# 26/10 (dona, sobre o lápis SUAKE "MAIS DE 12 MIL VENDIDOS": "quando for um nível de muitas vendas, você mantém, mesmo
# não sendo algo de marca"): produto sem marca conhecida passa com pelo menos tantas vendas (réplica de grife, não)
MARCA_VENDIDOS_MIN = 10000
# 26/10 (dona: "réplica eu quero… tipo da Brand Collection… permita mais réplica de perfume"): contratipo de perfume com
# marca própria (ANVISA, sem logo de grife) conta como marca conhecida mesmo com "inspirado no…" no título
CONTRATIPO_PERFUME = re.compile(
    r"(?i)(?<!\w)(?:brand collection|lattafa|maison alhambra|armaf|al wataniah|afnan|rasasi|al haramain|"
    r"french avenue|fragrance world|paris elysees|la rive|ciclo cosm[ée]ticos|mahogany|fiorucci)(?!\w)")
# 26/10: a lista editável fica em config/marcas_conhecidas.json (populares, crescendo, contratipo_perfume, nunca); os
# regex acima ficam de base/reserva se o arquivo faltar ou quebrar
MARCAS_ARQ = config.CONFIG / "marcas_conhecidas.json"

# 26/10 (dona): o que a NOSSA loja vende (config/midia.json) — no grupo, com link de outra loja, compete com o nosso preço
PRODUTO_DA_LOJA = re.compile(
    r"max ?love.*(matte|30 ?h|batom liquido)|(matte|30 ?h|batom liquido).*max ?love"
    r"|vivai.*(lip ?balm|ursinho|uniblush|blush)|(lip ?balm|ursinho|uniblush|blush).*vivai"
    r"|febella.*(lip ?balm|gloss|particula|dourad)|(lip ?balm|gloss|particula|dourad).*febella"
    r"|gloss.*ursinho|ursinho.*(gloss|chaveiro)"
    r"|batom magico.*(lua|neve|flor)|batom (magico )?de flor|lua ?& ?neve")


def produto_da_loja(o: dict) -> bool:
    return bool(PRODUTO_DA_LOJA.search(_sem_acento(o.get("titulo") or "")))


def _sem_acento(t: str) -> str:
    """17/11 (Claude): havia duas `_sem_acento` neste arquivo e só a de baixo valia (tirava o apóstrofo curvo: "L’Oréal"
    virava "loreal" e não casava com "L'Oréal" da lista). Agora é uma só: a de baixo (só ASCII, minúscula), com o
    apóstrofo curvo/acento agudo/crase trocado por ' antes."""
    import unicodedata
    t = (t or "").replace("’", "'").replace("‘", "'").replace("´", "'").replace("`", "'")
    return unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode().lower()


def _rx_nomes(nomes: list) -> re.Pattern | None:
    """Lista de nomes → regex de palavra inteira sobre o texto SEM acento ("Boca/Rosa", "Sarahs Beauty" também)."""
    partes = []
    for n in sorted({_sem_acento(str(n)).strip() for n in nomes if str(n).strip()}, key=len, reverse=True):
        p = re.escape(n).replace(r"\ ", " ").replace("'", "'?")
        partes.append(re.sub(r" +", r"[\\s/\\-]*", p))
    return re.compile(r"(?<!\w)(?:" + "|".join(partes) + r")(?!\w)") if partes else None


@functools.lru_cache(maxsize=4)
def _listas_marcas(_mtime: float) -> dict:
    try:
        d = json.loads(MARCAS_ARQ.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    return {k: _rx_nomes(d.get(k) or []) for k in ("populares", "crescendo", "contratipo_perfume")} | {
        "nunca": {_sem_acento(str(n)).strip() for n in d.get("nunca") or []}}


def listas_marcas() -> dict:
    """Regex das listas do config/marcas_conhecidas.json (recarrega se o arquivo mudar)."""
    try:
        mt = MARCAS_ARQ.stat().st_mtime
    except OSError:
        mt = 0.0
    return _listas_marcas(mt)
# "estilo Melissa", "inspirado no Dior": a marca no título não é a marca do produto
NAO_E_A_MARCA = re.compile(r"(?i)\btipo\b|estilo |inspirad|similar|r[ée]plica|contratipo|primeira linha|1ª linha|"
                           r"compat[íi]vel com|para (?:iphone|samsung|xiaomi|apple)")
JOIA_TIPO = [(r"brincos?\b", "brinco"), (r"\bcolar(?:es)?\b|gargantilha|choker", "colar"), (r"pulseira|bracelete", "pulseira"),
             (r"\ban(?:el|[ée]is)\b", "anel"), (r"tornozeleira", "tornozeleira"), (r"presilha|piranha|tiara", "presilha")]
ABAS_SITE = [("make", "Make"), ("skincare", "Skincare"), ("dermo", "Dermo"), ("perfume", "Perfume"), ("cabelo", "Cabelo"),
             ("bolsas", "Bolsas & acessórios"), ("sapatos", "Sapatos"), ("pijama", "Pijama de seda"),
             ("ele", "Para ele")]  # 04/11 (dona: "coisas de homem também"): o filtro masculino do site
BONUS_ABA = {"dermo": 6, "skincare": 4, "make": 3, "perfume": 3, "cabelo": 2, "pijama": 0, "bolsas": 0, "sapatos": 0,
             "ele": 0}
SITE_MAX, SITE_MAX_MODA, SITE_MAX_FOTO_PEQUENA = 300, 66, 24
SITE_MAX_ELE = SITE_MAX * 3 // 10  # 04/11: masculino no máx. 3 em 10 também no site (o grupo é 7 delas / 3 deles)
SITE_MARCA_MAX, SITE_TIPO_MAX = 4, 8
_FOTO_SITE_ARQ = config.DADOS / "achadinhos" / "foto_site_px.json"
# abaixo disso a oferta nem entra. Era 280 (só "borrada"); 20/10 (dona: foto ruim = promoção feinha) = o do grupo, 600 px
FOTO_SITE_MIN = 600


def no_nicho_site(o: dict) -> bool:
    """Nicho do site = o do grupo: beleza (make, skincare, dermo), cabelo, perfume, bolsa/joia/óculos/sapato feminino e
    pijama de seda. Casa, eletrônico, infantil, esporte, masculino, ferramenta e alimento ficam de fora."""
    t, g = o.get("titulo") or "", o.get("grupo")
    if FORA_SITE.search(t) or fora_do_perfil(t) or preco_proibido(o):  # 06/10: Vivara sem preço
        return False
    if eh_masculino(o):  # 04/11 (dona: grupo e site com coisas masculinas): só o masculino do perfil (no_perfil_masculino)
        return no_perfil_masculino(o)
    m = FORA_FEMININO.search(t)
    # vitamina C em sérum/creme é skincare (o filtro do grupo só queria barrar suplemento)
    if m and not (m.group(0).lower() == "vitamina" and re.search(r"(?i)s[ée]rum|facial|creme|ampola|booster|pele|rosto", t)):
        return False
    if g in LINHA_PRINCIPAL:
        return True
    if g == "moda":
        return bool(MODA_FEMININA.search(t) or (SAPATO_FEM.search(t) and SAPATO_DE_MULHER.search(t))) \
            and not MODA_FORA.search(t) and (tipo_moda(t) != "acessorio" or not ROUPA_RX.search(t))
    return False


# 20/10 (dona: "tem umas promoções muito feinhas, nada a ver… creme pra não sei o que, mas não tem uma embalagem bonita,
# tem que ser um treco que chama atenção"): o site é VITRINE. Além do nicho, só entra o que é bonito e feminino:
# make/skincare/cabelo/perfume DE MARCA (embalagem que a pessoa reconhece), grifes do Acervo, kit presenteável de marca,
# bolsa/joia/óculos/sapato/pijama com cara de mimo. Fora: creme genérico, farmácia/supermercado, suplemento, utilidade,
# leva-N-unidades, título com preço/"！！！" e foto pequena (< FOTO_MIN_PX). Melhor menos itens bonitos que encher.
MARCA_BONITA = re.compile(
    r"(?i)(?<!\w)(?:"
    # make nacional e importada com embalagem bonita
    r"boca rosa|mari ?maria|bruna tavares|ruby rose|"
    r"ruby kisses|melu|fran by|franciny|liphoney|dailus|vizzela|oc[ée]ane|payot|revlon|maybelline|tirtir|laneige|"
    r"rare\s*beauty|she\s?glam|dior|rhode|fenty|nars|too faced|benefit|clinique|urban decay|huda beauty|"
    r"charlotte tilbury|anastasia|nyx|rom&nd|peripera|quem disse,? berenice|vult|eudora|natura|\buna\b|botic[áa]rio|"
    r"make b\.?|catrice|kiko|sephora|mac cosmetics|max factor|real techniques|fenzza|"
    # skincare de marca (frasco bonito; K-beauty)
    r"principia|creamy|sallve|kokeshi|medicube|anua|cosrx|skin ?1004|madagascar|beauty of joseon|joseon|some ?by ?mi|"
    r"numbuzin|round ?lab|torriden|celimax|arencia|missha|klairs|biodance|mediheal|dr\.? ?jart|isntree|purito|"
    r"innisfree|sulwhasoo|abib|mixsoon|aestura|d'?alba|haruharu|beplain|tocobo|goodal|dr\.? ?althea|seoul 1988|"
    r"la roche|vichy|bioderma|av[èe]ne|isdin|cerave|caudalie|nuxe|skinceuticals|clinique|lanc[ôo]me|shiseido|hada labo|"
    # cabelo de salão
    r"wella|k[ée]rastase|l.or[ée]al profession\w*|redken|joico|moroccanoil|olaplex|truss|bra[ée]|cadiveu|lola|amend|"
    r"keune|schwarzkopf|senscience|taiff|babyliss|gama italy|\bga\.?ma\b|dyson|philips|"
    # perfumaria
    r"lattafa|armaf|al wataniah|maison alhambra|afnan|rasasi|al haramain|victoria.?s secret|bath ?& ?body|"
    r"o\.?u\.?i\b|florata|egeo|lily|moschino|benetton|phebo|granado|aura beauty|jade picon|yara|"
    # moda de marca (passa sem precisar de "palavra de charme")
    r"vizzano|arezzo|schutz|anacapri|santa lolla|capodarte|vnox|rommanel|pandora"
    r")(?!\w)")
FEIO_SITE = re.compile(
    r"(?i)firmador|\btightening\b|\bfirming\b|\bwhitening\b|stretch ?marks?|flacidez|estrias|celulite|bumbum|clare(?:ador|adora|ar|amento)|virilha|axilas?|melasma|"
    r"manchas escuras|\bdark ?spots?\b|psor[íi]ase|coceira|micose|antibacterian|gravidez|remo[çc][ãa]o de rugas|"
    r"verisol|biotina|magn[ée]sio|inositol|sil[íi]cio|coq-?10|\bpotes?\b|"
    r"algod[ãa]o|len[çc]os? de papel|removedor (?:de )?esmalte|magic remover|tiras de banho|anti ?-?poeira|"
    r"prote[çc][ãa]o facial|m[áa]scara (?:facial )?(?:de prote|transparente)|protetor de silicone|\bim[ãa]\b|"
    r"apontador|aparelho|peeling ultrass|toucas?\b|el[áa]stico|descart[áa]vel|lixa|alicate|argila|\bhenna\b|"
    r"\b1\s?(?:kg|l|lt|litro)\b|cresce at[ée]|dentadura|inspira[çc][ãa]o|brand collection|contratipo|attracione|"
    r"porta[- ]?joias?|caixa de armazenamento|R\$\s?\d|！|\b\d+\s*unidades\b|\bkit\s*\d+\s*x\b|\b\d+\s*x\s*creme|\bcombo\b|"
    # creme/loção de corpo (pote de farmácia), refil e antiqueda: não é mimo
    r"(?:hidratante|lo[çc][ãa]o|creme|[óo]leo|esfoliante|sabonete)\s+(?:\w+\s+)?corporal|lo[çc][ãa]o hidratante|"
    r"\brefil\b|antiqueda")
MODA_FEIA = re.compile(
    r"(?i)chinelos?|\beva\b|e\.v\.a|babuche|nuvem|antiderrapante|plus size b[áa]sica|amamenta|\bmalha\b|inverno|\bfrio\b|"
    r"personagens|masculin|imperme[áa]vel|praia|piscina|nylon|sacola|viagem|escrit[óo]rio|\btecido\b|tratorada|oversized")
CHARME = re.compile(
    r"(?i)luxo|elegante|delicad|sofisticad|festa|casamento|formatura|noiva|couro|verniz|metais|dourad|banhad|\bouro\b|"
    r"925|p[ée]rolas?|cristal|strass|zirc[ôo]nia|brilho|cetim|\bseda\b|satin|renda|la[çc]os?\b|tartaruga|"
    r"retr[ôo]|vintage|scarpin|slingback|bico fino|\bsalto\b|\bmules?\b|clutch|ba[úu]\b|estruturad|matelass|tran[çc]ad|"
    r"croco|on[çc]a|leopard|cora[çc][ãa]o|\bflor(?:es)?\b|gatinho")
ACESSORIO_CABELO = re.compile(r"(?i)piranhas?|presilhas?|grampos?|tiaras?|scrunchies?|xuxinhas?|prendedor|hairpin")
GRIFE_ACERVO = re.compile(r"(?i)rare\s*beauty|\brhode\b|she\s?glam|\bdior\b|fenty|huda beauty|charlotte tilbury|\bnars\b|"
                          r"too faced|benefit cosmetics|anastasia beverly")


def bonita_site(o: dict) -> bool:
    """20/10: a oferta tem cara de mimo (ver MARCA_BONITA/FEIO_SITE acima)? Moda sem marca precisa de 1 palavra de charme
    (couro, pérola, dourado, festa…); beleza (make, skincare, dermo, cabelo, perfume) precisa de MARCA bonita."""
    t, g = o.get("titulo") or "", o.get("grupo")
    if FEIO_SITE.search(t):
        return False
    if g == "moda":
        if MODA_FEIA.search(t) or (re.search(r"(?i)\bpares\b", t) and not JOIA_RX.search(t)):  # combo de chinelo, não brinco
            return False
        return bool(CHARME.search(t) or LUXO.search(t) or MARCA_BONITA.search(t))
    if MARCA_BONITA.search(t) or LUXO.search(t) or GRIFE_ACERVO.search(t) or PERFUME_GRIFE.search(t):
        return True
    if o.get("fonte") == "oceane_afiliados":  # Océane é a marca (o título às vezes não diz); a linha teen 4YOU fica fora
        return not OCEANE_FORA_SITE.search(f"{t} {o.get('link_loja') or ''}")
    # piranha/presilha sem marca: só a delicada (pérola, cristal, laço, flor…)
    return bool(ACESSORIO_CABELO.search(t) and CHARME.search(t) and not MODA_FEIA.search(t))


def pontos_beleza(o: dict) -> int:
    """20/10: quanto a oferta 'chama atenção' na vitrine — grife do Acervo > perfume de marca > kit de marca > marca."""
    t = o.get("titulo") or ""
    p = 0
    if LUXO.search(t) or GRIFE_ACERVO.search(t):
        p += 25
    if (o.get("grupo") == "perfume" or PERFUME_RX.search(t)) and (PERFUME_GRIFE.search(t) or MARCA_BONITA.search(t)):
        p += 15
    if re.search(r"(?i)\bkit\b|\bconjunto\b|\bcole[çc][ãa]o\b|\bset\b", t) and MARCA_BONITA.search(t):
        p += 10
    if MARCA_BONITA.search(t):
        p += 10
    return p


def aba_site(o: dict) -> str:
    """Aba do site: make · skincare · dermo · perfume · cabelo · bolsas · sapatos · pijama · ele (masculino, 04/11)."""
    t, g = o.get("titulo") or "", o.get("grupo")
    if eh_masculino(o):
        return "ele"
    if g == "moda":
        if PIJAMA_SEDA.search(t):
            return "pijama"
        # 08/10 (Rita): "Corrente De Tênis"/"Pulseiras De Tênis" (joia tipo tênis) iam para Sapatos
        # (joia ANTES do calçado no título; "Sandália Rasteira com Pingente" continua sapato)
        sap, joia = SAPATO_FEM.search(t), JOIA_RX.search(t)
        if sap and not BOLSA.search(t) and not (joia and joia.start() < sap.start()):
            return "sapatos"
        return "bolsas"
    if kit_capilar(t):  # 08/10 (Rita): kit máscara + perfume capilar é de cabelo
        return "cabelo"
    if g == "perfume" or PERFUME_RX.search(t):
        return "perfume"
    if CABELO_RX.search(t) or g == "cabelo":
        return "cabelo"
    if DERMO.search(t):
        return "dermo"
    if LIMPEZA_RX.search(t):
        return "skincare"
    return "make" if MAKE_RX.search(t) else "skincare"


def marca_site(titulo: str) -> str | None:
    m = MARCAS.search(titulo) or MARCAS_SKINCARE.search(titulo) or MARCA_EXTRA.search(titulo)
    return re.sub(r"\W+", "", m.group(0).lower()) if m else None


def tipo_site(o: dict) -> str | None:
    """Tipo que não pode lotar o site: os do grupo (TIPO_BELEZA/TIPO_DIA) + joia (brinco, colar, pulseira, anel…)."""
    t = o.get("titulo") or ""
    return tipo_repetivel(o) or next((nome for rx, nome in JOIA_TIPO if re.search(rx, t, re.I)), None)


def _tokens_de_produto(titulo: str) -> set[str]:
    """Palavras que IDENTIFICAM o produto: sem tamanho, número, cor ou palavra de vitrine (para achar o mesmo produto em
    outra loja/anúncio com o título reescrito)."""
    ruido = {"feminino", "feminina", "mulher", "mulheres", "profissional", "premium", "original", "kit", "conjunto",
             "unidades", "unidade", "mini", "rosa", "preto", "preta", "branco", "nude", "dourado", "prata", "novo", "nova",
             "promocao", "oferta", "tamanho", "frete", "gratis", "pronta", "entrega", "importado", "cores", "varias"}
    return {p for p in _tokens_produto(titulo) if p not in ruido and not re.fullmatch(r"\d+(?:x\d+)?[a-z]{0,3}", p)}


def _mesmo_produto(a_: set[str], b_: set[str]) -> bool:
    inter = len(a_ & b_)
    if not inter:
        return False
    return inter / len(a_ | b_) >= 0.65 or (min(len(a_), len(b_)) >= 3 and inter / min(len(a_), len(b_)) >= 0.85)


def _dimensoes_imagem(b: bytes) -> tuple[int, int] | None:
    """(largura, altura) lendo só o cabeçalho de PNG/JPEG/WebP — sem Pillow (o radar da nuvem só tem o httpx)."""
    import struct
    if b[:8] == b"\x89PNG\r\n\x1a\n" and len(b) >= 24:
        return struct.unpack(">II", b[16:24])
    if b[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(b):
            if b[i] != 0xFF:
                i += 1
                continue
            m = b[i + 1]
            if m == 0xFF or m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:
                i += 1 if m == 0xFF else 2
                continue
            if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
                h, w = struct.unpack(">HH", b[i + 5:i + 9])
                return w, h
            i += 2 + struct.unpack(">H", b[i + 2:i + 4])[0]
        return None
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        k = b[12:16]
        if k == b"VP8 " and len(b) >= 30:
            w, h = struct.unpack("<HH", b[26:30])
            return w & 0x3FFF, h & 0x3FFF
        if k == b"VP8L" and len(b) >= 25:
            bits = int.from_bytes(b[21:25], "little")
            return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
        if k == b"VP8X" and len(b) >= 30:
            return 1 + int.from_bytes(b[24:27], "little"), 1 + int.from_bytes(b[27:30], "little")
    return None


def _foto_maior(url: str) -> str:
    """Versão grande da MESMA foto (Promobit '/400/' → original; ML '-AB.webp' 448 px → '-F.webp' ~1200 px)."""
    if "i.promobit.com.br/400/" in url:
        return url.replace("/400/", "/", 1)
    return re.sub(r"(mlstatic\.com/)D_Q_NP_2X_(.+)-AB\.webp$", r"\1D_NQ_NP_2X_\2-F.webp", url)


def px_fotos(urls) -> dict[str, int | None]:
    """Maior lado, em px, de cada foto (0 = não abre / 404; None = não deu para saber agora, ex.: sem internet).
    Lê só os primeiros 64 KB; cache em dados/achadinhos/foto_site_px.json (a nuvem guarda no cache do Actions)."""
    urls = [u for u in dict.fromkeys(urls) if u and u.startswith("https://")]
    try:
        cache = json.loads(_FOTO_SITE_ARQ.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        cache = {}
    falta = [u for u in urls if u not in cache]
    if falta:
        from concurrent.futures import ThreadPoolExecutor

        def medir(cli, u):
            try:
                r = cli.get(u, headers={"Range": "bytes=0-65535"})
                if r.status_code in (403, 404, 410):
                    return 0
                if r.status_code not in (200, 206):
                    return None
                d = _dimensoes_imagem(r.content)
                if not d and r.status_code == 206:  # cabeçalho além dos 64 KB (JPEG com muito EXIF)
                    d = _dimensoes_imagem(cli.get(u).content)
                return max(d) if d else None
            except Exception:  # noqa: BLE001 — sem rede: fica "não sei", não "ruim"
                return None
        with httpx.Client(timeout=12, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"}) as cli, \
                ThreadPoolExecutor(12) as ex:
            for u, px in zip(falta, ex.map(lambda x: medir(cli, x), falta)):
                if px is not None:
                    cache[u] = px
        _FOTO_SITE_ARQ.parent.mkdir(parents=True, exist_ok=True)
        if len(cache) > 6000:  # o mais novo fica (dict mantém a ordem de entrada)
            cache = dict(list(cache.items())[-4500:])
        _FOTO_SITE_ARQ.write_text(json.dumps(cache), encoding="utf-8")
    return {u: cache.get(u) for u in urls}


def _escolher_foto(o: dict, px: dict) -> int | None:
    """Põe em o["foto"] a melhor versão da foto e devolve os px dela (None = não sei). Foto pequena da Promobit tenta a do
    mesmo anúncio no ML ou a da página da loja (og:image) antes de desistir."""
    f = o.get("foto") or ""
    achadas = [(px.get(u), u) for u in dict.fromkeys((_foto_maior(f), f)) if u]
    ok = next((x for x in achadas if x[0] and x[0] >= FOTO_MIN_PX), None)
    if ok:
        o["foto"] = ok[1]
        return ok[0]
    melhor = max(achadas, key=lambda x: x[0] or 0) if achadas else (None, f)
    o["foto"] = melhor[1]
    return melhor[0]


def _trocar_foto_pequena(o: dict, tentativas: list) -> int | None:
    """Foto < 600 px: procura a grande (mesmo anúncio no ML; og:image da loja). Devolve px da nova ou None."""
    m = re.search(r"MLB-?(\d{6,})", o.get("link_loja") or "")
    novas = []
    if m:
        novas += [r["foto"] for r in db.consultar("SELECT foto FROM ofertas WHERE id = ? AND foto IS NOT NULL",
                                                  (f"mlaf:MLB{m.group(1)}",))]
    if LOJAS_FOTO.search(o.get("link_loja") or "") and len(tentativas) < 40:
        tentativas.append(1)
        alt = foto_da_loja(o["link_loja"])
        if alt:
            novas.append(alt)
    if not novas:
        return None
    px = px_fotos(novas)
    for u in novas:
        if (px.get(u) or 0) >= FOTO_MIN_PX:
            o["foto"] = u
            return px[u]
    return None


# 29/11 13h00 (Claude; dona 12h52: "nossos links estão funcionando corretamente? Para todos os links de afiliados?"):
# conferidos todos os links do site, 5 ofertas da Beautybox (e 10 links nas páginas de categoria) saíam com o link comum
# da loja, sem marca nossa (não temos programa com ela): o clique não rendia nada. Oferta sem link nosso não entra no site.
MARCA_NOSSA = re.compile(
    r"^https://(?:s\.shopee\.com\.br/\w+|shope\.ee/an_redir\?.*affiliate_id=|meli\.la/\w+|mercadolivre\.com/sec/\w+"
    r"|(?:produto\.|www\.)?mercadolivre\.com\.br/.*matt_word=bellalucce|link\.amazon/\w+|amzn\.to/\w+"
    r"|www\.amazon\.com\.br/.*tag=bellalucce-20|www\.magazinevoce\.com\.br/magazinebellalucce/|www\.awin1\.com/cread\.php\?.*awinaffid=3111704"
    r"|tidd\.ly/\w+|www\.oceane\.com\.br/.*utmi_pc=BELLALUCCE|(?:[\w.-]+\.)?lomadee\.\w+/"
    r"|shopee\.com\.br/shop/254425847|lista\.mercadolivre\.com\.br/_CustId_1049022478)", re.I)


def link_rende(link_loja: str | None) -> bool:
    """O link que o site vai mostrar leva a nossa marca de afiliado (ou é a nossa loja)?"""
    lk = link_afiliado(link_loja) or ""
    return bool(MARCA_NOSSA.match(lk) or (LINK_LOMADEE.match(lk) if lk else False))


def selecionar_vitrine(horas: int = 36) -> list[dict]:
    """As ofertas do site, já na ordem da página: só nicho, 1 por produto (a melhor), foto boa, beleza/dermo na frente."""
    base = [o for o in melhores(horas, 20000) if o["link_loja"] and o.get("foto") and no_nicho_site(o) and not de_inflado(o)
            and bonita_site(o) and link_rende(o["link_loja"])]  # 20/10 (dona: "promoções muito feinhas"): só o que tem cara de mimo
    try:
        base = [o for o in base if not acima_do_mercado(o)]
    except Exception:  # noqa: BLE001 — sem base de preços para comparar: segue
        pass
    px = px_fotos(u for o in base for u in (_foto_maior(o["foto"]), o["foto"]))
    tentativas: list = []
    for o in base:
        o["_px"] = _escolher_foto(o, px)
        if o["_px"] is not None and o["_px"] < FOTO_MIN_PX and "promobit" in o["foto"]:
            o["_px"] = _trocar_foto_pequena(o, tentativas) or o["_px"]
    # foto borrada/quebrada: fora. 20/10 (dona: "foto ruim" entra no "feinho"): o piso do site virou o do grupo (600 px)
    base = [o for o in base if o["_px"] is None or o["_px"] >= FOTO_SITE_MIN]
    for o in base:
        o["_aba"] = aba_site(o)
        # rank = score do radar (desconto real, nota, vendidos, marca) + ajuste da aba + o quanto chama atenção (20/10)
        o["_rank"] = (o.get("score") or 0) + BONUS_ABA[o["_aba"]] + pontos_beleza(o) \
            - (0 if o["_px"] is None or o["_px"] >= FOTO_MIN_PX else 40)
    base.sort(key=lambda o: -o["_rank"])
    sel, toks, marcas, tipos = [], [], {}, {}
    n_moda = n_peq = 0
    for o in base:
        if len(sel) >= SITE_MAX:
            break
        moda = o["grupo"] == "moda"
        pequena = o["_px"] is not None and o["_px"] < FOTO_MIN_PX
        # 20/10: marca "bonita" (Océane, Laneige, Taiff…) também entra no teto por marca — senão uma só enche o site
        mb = MARCA_BONITA.search(o["titulo"])
        marca = "oceane" if o.get("fonte") == "oceane_afiliados" else (
            marca_site(o["titulo"]) or (re.sub(r"\W+", "", _sem_acento(mb.group(0).lower())) if mb else None))
        tipo, tk = tipo_site(o), _tokens_de_produto(o["titulo"])
        teto_tipo = 20 if tipo == "bolsa" else SITE_TIPO_MAX
        if (moda and n_moda >= SITE_MAX_MODA) or (pequena and n_peq >= SITE_MAX_FOTO_PEQUENA):
            continue
        if o["_aba"] == "ele" and sum(x["_aba"] == "ele" for x in sel) >= SITE_MAX_ELE:
            continue
        if marca and marcas.get(marca, 0) >= SITE_MARCA_MAX or tipo and tipos.get(tipo, 0) >= teto_tipo:
            continue
        if any(_mesmo_produto(tk, t2) for t2, a2 in toks if a2 == o["_aba"]):
            continue  # o mesmo produto (outra loja/anúncio): já entrou o melhor
        sel.append(o)
        toks.append((tk, o["_aba"]))
        n_moda += moda
        n_peq += pequena
        if marca:
            marcas[marca] = marcas.get(marca, 0) + 1
        if tipo:
            tipos[tipo] = tipos.get(tipo, 0) + 1
    # ordem da página: beleza/dermo/cabelo/perfume na frente (4 para cada 1 de bolsa/joia/sapato, para não virar só moda)
    bel = [o for o in sel if o["grupo"] != "moda"]
    mod = [o for o in sel if o["grupo"] == "moda"]
    out = []
    while bel or mod:
        out += bel[:4]
        bel = bel[4:]
        out += mod[:1]
        mod = mod[1:]
    return out


# 11/10 (dona: "não tem ninguém clicando no anúncio, o que tá acontecendo"; Vitória): a 1ª dobra da /grupo não mostrava
# nenhuma oferta até o ofertas.json carregar. Agora 3 miniaturas reais vão GRAVADAS no HTML na hora de publicar, antes
# do botão — a pessoa vê o que tem no grupo sem esperar nada. Mesmas travas da grade da página (desconto crível, até
# R$ 150, 1 por marca) e SEM Amazon (preço da Amazon em página exige data e hora) nem Mercado Livre.
FAIXA_GRUPO_INI, FAIXA_GRUPO_FIM = "<!--FAIXA-INI-->", "<!--FAIXA-FIM-->"
_FAIXA_RUIM = re.compile(r"infantil|kids|crian|beb[eê]|r[eé]plica|inspirad|contratipo|"  # 04/11: masculino saiu
                         r"primeira linha|1ª linha|\btipo |brand collection|clareamento|melasma|manchas escuras", re.I)
# 11/10 (revisão): a faixa é a 1ª tela do anúncio pago → marca que a visitante reconhece vem primeiro
_FAIXA_MARCA = re.compile(r"boca rosa|dailus|bruna tavares|\bbt\b|mari maria|ruby rose|melu|payot|vult|yenzah|bioderma|principia|"
                          r"creamy|sallve|eudora|natura|botic[aá]rio|l.or[eé]al|neutrogena|la roche|cerave|nivea|garnier|"
                          r"maybelline|salon line|skala|novex|lola|wella|truss|hidrabene|kokeshi|max love|vizzela|tracta|avon|"
                          r"cetaphil|vichy|darrow|granado|elseve|pantene|haskell|forever liss|widi care|inoar|lowell|"
                          r"bra[eé]\b|cadiveu|dove|quem disse|niina|adcos|ricca|adversa", re.I)
# 20/10 (dona no celular: "só mantendo a Maybelline… e esses três também"): acidificante Amend, protetor ISDIN em
# colagem, creme ISDIN e Pó Banana Fenzza com letreiro saíram da /grupo. Produto de farmácia/tratamento não é vitrine.
SITE_FEIO = re.compile(r"acidificante|protetor solar|fotoprotet|\bisdin\b|ureadin|fenzza|p[óo] banana|\bamend\b|corporal",
                       re.I)


def _num_brl(s) -> float:
    try:
        return float(re.sub(r"[^\d,]", "", str(s or "")).replace(",", ".") or 0)
    except ValueError:
        return 0.0


def miniatura_shopee(url: str) -> str:
    """Foto da Shopee na versão pequena (`_tn`, ~320 px, ~30 KB). 11/10 (auditoria): a /grupo baixava a foto inteira
    (até 508 KB) para mostrar 96 px — 1 MB de imagem numa página de anúncio. Outras lojas: devolve igual."""
    u = str(url or "")
    if re.search(r"https://[^/]*(?:shopee\.com\.br|susercontent\.com)/file/[A-Za-z0-9_-]+$", u) and not u.endswith("_tn"):
        return u + "_tn"
    return u


def escolher_faixa_grupo(dados: list[dict], n: int = 3) -> list[dict]:
    """As `n` ofertas da faixa: `dados` = itens do ofertas.json ({"g","k","l","t","p","a","f"…})."""
    cand = []
    for o in dados or []:
        loja, foto, titulo = str(o.get("l") or ""), str(o.get("f") or ""), str(o.get("t") or "")
        # 11/10 (Cecília): página do anúncio PAGO → Océane fora (o contrato proíbe a marca em mídia paga)
        if not loja or re.search(r"mercado\s*livre|amazon|oc[eé]ane", loja, re.I) or re.search(r"oc[eé]ane", titulo, re.I):
            continue
        if o.get("g") not in ("beleza", "perfume", "cabelo"):
            continue
        if not foto.startswith("https://") or "i.promobit.com.br" in foto or not titulo or _FAIXA_RUIM.search(titulo):
            continue
        p, a = _num_brl(o.get("p")), _num_brl(o.get("a"))
        if not (0 < p < a) or p > 150 or re.search(r"\w\s*/\s*\w", titulo):
            continue
        # 11/10 (Cecília, 2ª rodada): "Kit base + máscara" a R$ 25,99 na 1ª tela — preço de kit/combinação pode ser
        # o da variação mais barata; sem como conferir na loja, kit e "A + B" ficam fora da faixa
        if re.search(r"\bkits?\b|\bconjunto\b|\bcombo\b|\s\+\s", titulo, re.I):  # 19h15: "conjunto"/"kits"/"combo" também
            continue
        # 11/10 (Rita, 4ª rodada): "de" que é EXATAMENTE o dobro do preço (69,98 → 34,99) é o padrão do preço inflado;
        # o mesmo produto estava em outra loja de R$ 32,90 por R$ 29,61. Debaixo de "desconto de verdade" não entra.
        if abs(a / p - 2) < 0.011:
            continue
        if SITE_FEIO.search(titulo):
            continue
        d = round((1 - p / a) * 100)
        # 20/10: grife/marca bonita (Laneige -72%) passa com desconto maior — "De" inflado liberado pela dona em 14/10
        bonito = pontos_beleza({"titulo": titulo, "grupo": o.get("g")}) >= 25
        if 20 <= d <= (75 if bonito else 50):
            cand.append((d, o))
    # 20/10 (dona: "promoções feinhas"): na 1ª tela vem primeiro o que chama atenção — make/perfume e grife — e só
    # depois o maior desconto (antes: acidificante de cabelo e protetor solar na frente do batom)
    cand.sort(key=lambda x: (-(pontos_beleza({"titulo": x[1]["t"], "grupo": x[1].get("g")})
                               + (10 if x[1].get("k") in ("make", "perfume") else 0)), -x[0]))
    # 11/10 (revisão): três selos "-50%" lado a lado parecem desconto inventado → 1ª tentativa com % diferentes;
    # só se não der para fechar as n é que vale repetir a porcentagem.
    # 11/10 18h (revisão no ar): com "% diferentes" a faixa pegou dois itens de R$ 114 — faixa de ACHADINHO primeiro
    # tenta só até R$ 80; o teto de R$ 150 fica como reserva.
    for so_marca, teto, pct_diferente in ((True, 80, True), (True, 80, False), (True, 150, True), (False, 80, True),
                                          (False, 80, False), (False, 150, True), (False, 150, False)):
        out, marcas, tipos, pcts = [], set(), set(), set()
        for d, o in cand:
            achou = _FAIXA_MARCA.search(o["t"])
            # 1 por marca: a marca reconhecida, quando existe (dois "Boca Rosa" com títulos diferentes não passam)
            marca, tipo = (achou.group(0).lower() if achou else o["t"].lower().split()[0]), o.get("k") or o.get("g")
            if so_marca and not achou:
                continue
            if _num_brl(o.get("p")) > teto or marca in marcas or tipo in tipos or (pct_diferente and d in pcts):
                continue
            marcas.add(marca)
            tipos.add(tipo)
            pcts.add(d)
            out.append({**o, "_d": d})
            if len(out) >= n:
                return out
    return []


def embutir_faixa_grupo(pagina, dados: list[dict]) -> int:
    """Regrava, entre os marcadores da /grupo, a faixa "Em promoção hoje" (3 miniaturas que levam ao MESMO convite do
    botão da página). Sem 3 ofertas boas ou sem os marcadores, a faixa fica vazia e o resto da página não muda."""
    from pathlib import Path
    pagina = Path(pagina)
    if not pagina.exists():
        return 0
    html = pagina.read_text(encoding="utf-8")
    if FAIXA_GRUPO_INI not in html or FAIXA_GRUPO_FIM not in html:
        return 0
    convite = re.search(r'href="(https://chat\.whatsapp\.com/[A-Za-z0-9]+)"', html)
    sel = escolher_faixa_grupo(dados) if convite else []
    e = _html.escape
    faixa = ""
    if sel:
        minis = "".join(
            f'<a class="mini" href="{convite.group(1)}"><img src="{e(miniatura_shopee(o["f"]), quote=True)}" '
            f'alt="{e(o["t"][:60], quote=True)}" width="96" height="96" referrerpolicy="no-referrer" '
            # foto que não carrega some sozinha (a miniatura não vira um quadrado quebrado na 1ª tela do anúncio)
            # o selo do desconto fica ABAIXO da foto (em cima dela tampava o nome da marca na embalagem)
            f'onerror="this.parentNode.style.display=\'none\'"><span>por {e(str(o["p"]))}</span><b>-{o["_d"]}%</b></a>'
            for o in sel)
        # 11/10 (painel): a data prova que o grupo está vivo — hora de Brasília (a nuvem roda em UTC)
        hoje = datetime.now(timezone(timedelta(hours=-3))).strftime("%d/%m")
        # "Em promoção hoje" e não "Achados de hoje": são ofertas da vitrine com o preço de hoje, nem todas saíram
        # no grupo neste dia (Rita, 11/10 3ª rodada)
        faixa = (f'<div class="faixa"><span class="rot">Em promoção hoje, {hoje}:</span>'
                 f'<div class="minis">{minis}</div></div>')
    ini, fim = html.index(FAIXA_GRUPO_INI) + len(FAIXA_GRUPO_INI), html.index(FAIXA_GRUPO_FIM)
    pagina.write_text(html[:ini] + faixa + html[fim:], encoding="utf-8")
    return len(sel)


# 26/10 noite (dona: "o site tá muito simples… a gente reformulou a página num tom mais Dark Academy, mais caramelo…
# deixar ele lindo"): visual do site na paleta ampliada do Instagram (Bianca 20/10: café, chocolate, cacau, caramelo,
# latte, creme). 26/10 22h dona: "o fundo seja claro, aí com detalhes de marrom escuro" → fundo creme, detalhes chocolate, filetes dourados, Cormorant itálico nos títulos. Texto pequeno
# em chocolate/cacau (caramelo só em detalhe grande: contraste baixo no creme). Vale para a vitrine e a /oceane/.
SITE_CSS = """:root{--cafe:#21140D;--choc:#3B2116;--cacau:#5E3521;--car:#B9683C;--car2:#8E4B27;--ouro:#C9A36A;--latte:#E2C7A2;--creme:#F4E8D2;--papel:#FBF4E6;--linha:#C9A36A59}
*{box-sizing:border-box}html{background:var(--papel)}
body{margin:0;font-family:'Josefin Sans',system-ui,Segoe UI,Arial,sans-serif;font-weight:400;color:var(--choc);background:var(--papel) linear-gradient(180deg,#F4E8D2 0,#FBF4E6 520px) no-repeat;min-height:100vh}
a{color:inherit}
.serif{font-family:'Cormorant Garamond',Georgia,serif}
.hero{position:relative;text-align:center;padding:30px 16px 26px;background:radial-gradient(90% 70% at 50% 0%,#E2C7A2aa 0,#F4E8D200 70%)}
.hero:after{content:"";position:absolute;left:16px;right:16px;bottom:0;height:5px;border-top:1px solid var(--ouro);border-bottom:1px solid var(--linha)}
.logo{width:78px;height:78px;border-radius:50%;display:block;margin:0 auto 12px;border:1px solid var(--ouro);box-shadow:0 0 0 5px var(--papel),0 0 0 6px var(--ouro),0 10px 24px #3B211633}
.sobre{font-size:10.5px;letter-spacing:.32em;font-weight:600;color:var(--car2);margin:0 0 6px;text-transform:uppercase}
.hero h1{margin:0;font-family:'Cormorant Garamond',Georgia,serif;font-weight:600;font-size:clamp(36px,9vw,58px);line-height:1;color:var(--choc);letter-spacing:.01em}
.hero h1 em{font-style:italic;font-weight:500;color:var(--car2)}
.orn{display:flex;align-items:center;justify-content:center;gap:10px;margin:14px auto 12px;max-width:260px;color:var(--ouro);font-size:12px}
.orn:before,.orn:after{content:"";flex:1;height:1px;background:linear-gradient(90deg,#C9A36A00,var(--ouro),#C9A36A00)}
.lead{margin:0 auto;max-width:520px;font-size:14.5px;line-height:1.55;color:var(--cacau);font-weight:400}
.selos{list-style:none;display:flex;flex-wrap:wrap;justify-content:center;gap:6px 8px;padding:0;margin:14px 0 0}
.selos li{font-size:11px;letter-spacing:.12em;text-transform:uppercase;color:var(--choc);border:1px solid var(--ouro);border-radius:2px;padding:6px 9px 4px;background:#FFFFFF99}
.acoes{display:flex;flex-direction:column;gap:10px;align-items:center;margin-top:18px}
.entrar,.oce{display:block;width:100%;max-width:400px;text-decoration:none;font-weight:600;font-size:13px;letter-spacing:.14em;text-transform:uppercase;border-radius:2px;padding:14px 16px 12px}
.entrar{background:linear-gradient(180deg,#5E3521,#3B2116);color:var(--creme);box-shadow:0 1px 0 #ffffff26 inset,0 10px 22px #3B211640;border:1px solid var(--choc)}
.oce{color:var(--choc);border:1px solid var(--choc);background:transparent}
.passos{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;max-width:760px;margin:22px auto 0;padding:0 16px}
.passos div{text-align:center;padding:12px 6px 10px;border:1px solid var(--ouro);border-radius:2px;background:#FFFFFFb3}
.passos b{display:block;font-family:'Cormorant Garamond',Georgia,serif;font-style:italic;font-weight:600;font-size:22px;color:var(--choc);line-height:1}
.passos span{display:block;margin-top:6px;font-size:11.5px;line-height:1.4;color:var(--cacau);font-weight:400}
h2.sec{font-family:'Cormorant Garamond',Georgia,serif;font-weight:600;font-style:italic;font-size:30px;color:var(--choc);margin:26px 16px 12px;display:flex;align-items:baseline;gap:10px}
h2.sec:after{content:"";flex:1;height:1px;background:linear-gradient(90deg,var(--ouro),#C9A36A00)}
h2.sec i{font-family:'Josefin Sans',sans-serif;font-style:normal;font-size:11px;letter-spacing:.2em;color:var(--car2);text-transform:uppercase}
main{display:grid;grid-template-columns:repeat(auto-fill,minmax(158px,1fr));gap:14px;padding:0 16px 30px;max-width:1240px;margin:0 auto}
.card{background:#fff;color:var(--choc);border-radius:3px;overflow:hidden;text-decoration:none;display:flex;flex-direction:column;border:1px solid #E2C7A2;box-shadow:0 8px 20px #3B21161f}
.img{position:relative;aspect-ratio:1;background:#fff;padding:10px;overflow:hidden;min-height:0;border-bottom:1px solid #E2C7A2}
.img img{display:block;width:100%;height:100%;object-fit:contain;background:#fff}
.selo{position:absolute;top:8px;left:8px;background:var(--choc);color:var(--creme);font-weight:600;font-size:12px;letter-spacing:.06em;padding:5px 8px 3px;border-radius:2px;border:1px solid var(--ouro)}
.loja{font-size:10px;letter-spacing:.16em;text-transform:uppercase;color:var(--car2);padding:10px 11px 0;font-weight:600}
.tit{font-size:13px;padding:0;margin:5px 11px 4px;line-height:1.35;flex:1;color:var(--choc);display:-webkit-box;-webkit-line-clamp:2;line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;min-height:2.7em}
.preco{padding:2px 11px 0;font-family:'Cormorant Garamond',Georgia,serif;font-size:24px;font-weight:700;color:var(--choc);line-height:1.1}
.preco s{display:block;font-family:'Josefin Sans',sans-serif;color:#8A6A55;font-size:12px;font-weight:400;margin-bottom:2px}
.preco b{font-weight:700;white-space:nowrap}
.preco small{display:block;font-family:'Josefin Sans',sans-serif;color:#8A6A55;font-size:12px;font-weight:400;line-height:1.3;margin-top:2px}
.hist{margin:4px 11px 0;font-size:11.5px;font-weight:600;color:#4F6B2E}
.cupom{margin:7px 11px 0;font-size:12px;color:var(--choc);background:#F4E8D2;border:1px dashed var(--car);border-radius:2px;padding:5px 7px}
.btn{margin:11px;background:var(--choc);color:var(--creme);text-align:center;border-radius:2px;padding:11px 8px 9px;font-weight:600;font-size:11.5px;letter-spacing:.16em;text-transform:uppercase;transition:background .2s}
.card:hover .btn,.lnk:hover .btn{background:var(--car2)}
.lnk{display:flex;flex-direction:column;flex:1;text-decoration:none;color:inherit}
.share{margin:-3px 11px 11px;text-align:center;font-size:11px;letter-spacing:.06em;font-weight:600;color:var(--cacau);text-decoration:none}
footer{text-align:center;font-size:11px;line-height:1.6;color:#7A5A44;padding:18px 16px 30px;max-width:760px;margin:0 auto;border-top:1px solid var(--linha)}
.ig{display:block;text-align:center;margin:4px 0 18px;font-family:'Cormorant Garamond',Georgia,serif;font-style:italic;font-size:20px;color:var(--car2);text-decoration:none}
@media (min-width:760px){main{grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:18px}.hero{padding-top:40px}}
@media (max-width:360px){.passos span{font-size:10.5px}.passos b{font-size:19px}}
"""


def vitrine(horas: int = 36) -> str:
    """Gera dados/achadinhos/site/index.html (celular primeiro). Só ofertas aprovadas, com link, do nosso nicho."""
    ofs = selecionar_vitrine(horas)
    abas_ok = [(k, n) for k, n in ABAS_SITE if any(o["_aba"] == k for o in ofs)]
    e = _html.escape
    dados = [{"g": o["grupo"], "k": o["_aba"], "l": o.get("loja") or "", "t": cortar(limpar_titulo(o["titulo"]), 90),
              "p": _brl(o["preco"]), "a": _brl(o["preco_antigo"]) if o.get("preco_antigo") else "",
              "d": o.get("desconto") or 0, "c": o.get("cupom") or "", "f": o.get("foto") or "",
              "u": link_afiliado(o["link_loja"]) or "",
              # 20/10: "b" = quanto chama atenção (pontos_beleza) → a grade da /grupo põe o bonito na frente
              "b": pontos_beleza(o) + (10 if o["_aba"] in ("make", "perfume") else 0)} for o in ofs]
    mins = minimos()
    for o, x in zip(ofs, dados):  # selo "menor preço em N dias" (só quando vale: 7+ dias e abaixo do menor anterior)
        if o["id"] in mins and o["preco"] < mins[o["id"]][1]:
            x["h"] = mins[o["id"]][0]
    (SITE).mkdir(parents=True, exist_ok=True)
    (SITE / "ofertas.json").write_text(json.dumps(dados, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    # a página desenha os cards a partir de ofertas.json (60 por vez); só abas do nicho e só as que têm oferta
    abas = "".join(f'<button data-g="{k}">{n} <i>{sum(1 for o in ofs if o["_aba"] == k)}</i></button>' for k, n in abas_ok)
    agora = datetime.now().strftime("%d/%m %H:%M")
    # faixa "Da nossa loja": produtos da Bella Lucce com estoque (config/loja.json — o PC gera e manda para a nuvem)
    arq_loja = config.CONFIG / "loja.json"
    loja = json.loads(arq_loja.read_text(encoding="utf-8")) if arq_loja.exists() else []
    faixa = ""
    if loja:
        itens_loja = "".join(
            f'<a class="card" data-loja="{_slug_produto(p["nome"])}" href="{e(next(iter(p["links"].values())))}" target="_blank" rel="noopener">'
            f'<div class="img"><img loading="lazy" src="{e(p["foto"])}" alt=""></div><div class="loja">Bella Lucce</div>'
            f'<div class="tit">{e(p["nome"])}</div><div class="preco">{_preco_site(e, p["preco"])}</div>'
            f'<div class="btn">Ver na loja</div></a>' for p in _sem_repetir(loja))
        faixa = f'<section class="nossa"><h2 class="sec">Da nossa loja <i>Bella Lucce</i></h2><div class="trilho">{itens_loja}</div></section>' + CONTA_LOJA
    grupo = canais().get("grupo_whatsapp")
    # 25/11 (Claude, Caixa-de-revisao item 1612): pela /grupo/ com a origem, como as outras páginas (?de=as, ?de=b-…): a
    # /grupo/ conta a entrada por origem e leva ao mesmo grupo; antes a vitrine era a única que ia direto e não contava
    entrar = ('<a class="entrar" href="/grupo/?de=vitrine">Entrar no grupo VIP do WhatsApp · grátis</a>'
              if grupo else "")
    loja_url, loja_txt = _seguro_botao_loja()
    # 26/10 (dona: "Manda p what's da loja"): 1 linha + botão para a /curadoria/ — só aparece com o número da loja
    curadoria = ('<section class="cura"><p>Quer um preço vigiado, um link conferido ou ajuda para achar algo? '
                 'A gente faz de graça, pelo WhatsApp da loja.</p><a class="oce" href="curadoria/">Curadoria grátis '
                 '· Rastreia, Confere, Acha</a></section>' if whatsapp_loja() else "")
    # 30/09 segurança: CSP — o site não carrega nada de fora (só fotos https); se algum texto escapasse do E(), o navegador
    # ainda bloquearia script/formulário/objeto de terceiros.
    pagina = f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'self'; img-src 'self' https: data:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; script-src 'self' 'unsafe-inline' https://gc.zgo.at; connect-src 'self' https://bellalucce.goatcounter.com; object-src 'none'; base-uri 'none'; form-action 'none'"><meta name="referrer" content="strict-origin-when-cross-origin">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Promos VIP | Bella Lucce: promoções de beleza hoje</title>
<link href="https://fonts.googleapis.com/css2?family=Cormorant+Garamond:ital,wght@0,500;0,600;0,700;1,500;1,600&family=Josefin+Sans:wght@300;400;600;700&display=swap" rel="stylesheet">
<link rel="icon" href="favicon.png"><meta property="og:image" content="https://bellalucce.github.io/logo.png">
<meta name="lomadee" content="2324685">
<meta name="google-site-verification" content="_jXfCl5-PGQIyG-U4Y0IMq7SxGHMbmxN6cjvbJZOsJ4">
<link rel="canonical" href="https://bellalucce.github.io/">{_LD_INICIAL}
<meta property="og:title" content="Promos VIP ✨ | Bella Lucce"><meta property="og:type" content="website">
<meta property="og:description" content="Promoções de maquiagem, skincare, dermo, perfume, cabelo e moda, para elas e para eles, com desconto de verdade.">
<meta name="description" content="Promoções de beleza de hoje: maquiagem, skincare, perfume e cabelo da Shopee, Amazon, Mercado Livre e mais. Entre no grupo grátis do WhatsApp.">
<style>
{SITE_CSS}
nav{{display:flex;gap:8px;overflow-x:auto;padding:12px 16px;position:sticky;top:0;z-index:3;background:#FBF4E6f2;backdrop-filter:blur(6px);-webkit-backdrop-filter:blur(6px);border-bottom:1px solid var(--linha);scrollbar-width:none}}nav::-webkit-scrollbar{{display:none}}
nav button{{border:1px solid var(--ouro);background:transparent;color:var(--choc);border-radius:2px;padding:9px 13px 7px;font-weight:600;font-size:11.5px;letter-spacing:.14em;text-transform:uppercase;white-space:nowrap;font-family:inherit;cursor:pointer}}
nav button.on{{background:var(--choc);border-color:var(--choc);color:var(--creme)}}
nav button i{{font-style:normal;font-size:10px;opacity:.75;margin-left:4px;letter-spacing:0}}
.busca{{display:flex;gap:12px;align-items:center;padding:14px 16px 16px;max-width:1240px;margin:0 auto}}.busca input{{flex:1;min-width:0;border:1px solid var(--ouro);border-radius:2px;padding:12px 14px 10px;font-size:14px;background:#fff;color:var(--choc);font-family:inherit}}.busca input::placeholder{{color:#9A7B66}}.busca input:focus{{outline:1px solid var(--ouro)}}.busca span{{font-size:11px;letter-spacing:.12em;text-transform:uppercase;color:var(--cacau);white-space:nowrap}}
#lista>p{{color:var(--cacau);text-align:center;grid-column:1/-1}}
#mais{{display:block;margin:0 auto 30px;border:1px solid var(--choc);background:transparent;color:var(--choc);font-weight:600;border-radius:2px;padding:14px 26px 12px;font-size:12px;letter-spacing:.18em;text-transform:uppercase;font-family:inherit;cursor:pointer}}
.cura{{max-width:520px;margin:18px auto 0;padding:0 16px;text-align:center}}.cura p{{margin:0 0 10px;font-size:13.5px;line-height:1.5;color:var(--cacau)}}.cura .oce{{margin:0 auto}}
.nossa{{max-width:1240px;margin:0 auto}}.trilho{{display:grid;grid-auto-flow:column;grid-auto-columns:minmax(150px,175px);gap:14px;overflow-x:auto;padding:0 16px 14px}}.nossa .btn{{background:var(--car2)}}
</style></head><body>
<header class="hero"><img class="logo" src="logo.png" alt="Bella Lucce"><p class="sobre">Bella Lucce · curadoria de beleza e moda</p><h1>Promos de <em>Beleza</em> VIP</h1><div class="orn">✦</div><p class="lead">Make, skincare, dermo, perfume, cabelo e moda, para elas e para eles, das lojas que você já conhece, com o preço conferido e desconto de verdade.</p><ul class="selos"><li>Preço conferido</li><li>Sem desconto inflado</li><li>Atualizado {agora}</li></ul><div class="acoes">{entrar}<a class="oce" href="{loja_url}" target="_blank" rel="noopener">{loja_txt}</a><a class="oce" href="oceane/">Área Océane · cupom BELLALUCCE 10% off</a></div></header>
<section class="passos"><div><b>Garimpo</b><span>a gente procura nas lojas grandes</span></div><div><b>Confere</b><span>preço, loja e se o desconto é real</span></div><div><b>Você compra</b><span>direto na loja, sem pagar nada a mais</span></div></section>
{curadoria}
{faixa}
<h2 class="sec">Ofertas de hoje</h2>
<nav><button class="on" data-g="">Tudo</button>{abas}</nav>
<div class="busca"><input id="q" type="search" placeholder="Buscar oferta (ex.: sérum, perfume, chapinha)"><span id="n"></span></div>
<main id="lista"><p>Carregando ofertas…</p></main>
<button id="mais">Carregar mais ofertas</button>
<!--PAGINAS-->
<a class="ig" href="https://www.instagram.com/abella.lucce/" target="_blank" rel="noopener">siga @abella.lucce no Instagram</a>
<footer>Preços e cupons podem mudar a qualquer momento (conferidos na data da oferta).</footer>
<script>
let T=[],F=[],N=0,G='',Q='';const P=60,E=s=>String(s).replace(/[&<>"]/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}})[c]);
const semAf=u=>u;  // 07/10: a dona aceitou o risco do link de afiliado do ML no WhatsApp (ML_AFILIADO_NO_WHATSAPP)
const zap=o=>'https://wa.me/?text='+encodeURIComponent(o.t+' por '+o.p+' 👉 '+semAf(o.u)+'\\n\\nMais achadinhos: {SITE_URL}');
const card=(o,i)=>`<div class="card"><a class="lnk" href="${{E(o.u)}}" target="_blank" rel="nofollow sponsored noopener"><div class="img">${{o.f?`<img loading="${{i<8?'eager':'lazy'}}" decoding="async" width="300" height="300" src="${{E(o.f)}}" alt="${{E(o.t)}}" onerror="this.style.visibility='hidden'">`:''}}${{o.d?`<span class="selo">-${{o.d}}%</span>`:''}}</div><div class="loja">${{E(o.l)}}</div><div class="tit">${{E(o.t)}}</div><div class="preco">${{o.a?`<s>${{o.a}}</s>`:''}}<b>${{o.p}}</b></div>${{o.h?`<div class="hist">📉 menor preço em ${{o.h}} dias</div>`:''}}${{o.c?`<div class="cupom">Cupom: <b>${{E(o.c)}}</b></div>`:''}}<div class="btn">Pegar oferta</div></a><a class="share" href="${{E(zap(o))}}" target="_blank" rel="noopener">Compartilhar no WhatsApp</a></div>`;
const filtrar=()=>{{const q=Q.normalize('NFD').replace(/[\\u0300-\\u036f]/g,'').toLowerCase();F=T.filter(o=>(!G||o.k===G)&&(!q||o.t.normalize('NFD').replace(/[\\u0300-\\u036f]/g,'').toLowerCase().includes(q)));N=0;document.getElementById('lista').innerHTML='';mais();document.getElementById('n').textContent=F.length+' ofertas'}};
const mais=()=>{{document.getElementById('lista').insertAdjacentHTML('beforeend',F.slice(N,N+P).map((o,j)=>card(o,N+j)).join('')||(N?'':'<p>Nenhuma oferta aqui agora.</p>'));N+=P;document.getElementById('mais').style.display=N<F.length?'':'none'}};
document.getElementById('mais').onclick=mais;document.getElementById('q').oninput=e=>{{Q=e.target.value;filtrar()}};
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>{{document.querySelectorAll('nav button').forEach(x=>x.classList.toggle('on',x===b));G=b.dataset.g;filtrar()}});
/* 11/10: link que já abre numa aba (pins do Pinterest por tipo de produto): /?aba=<código da aba> */
(()=>{{const a=new URLSearchParams(location.search).get('aba');if(!a)return;const b=[...document.querySelectorAll('nav button')].find(x=>x.dataset.g===a);if(b){{document.querySelectorAll('nav button').forEach(x=>x.classList.toggle('on',x===b));G=a}}}})();
fetch('ofertas.json?v='+Date.now()).then(r=>r.json()).then(d=>{{T=d;filtrar()}});
{LIMPA_JS}
/* 26/11 05h09: visita por origem (?de=pinterest…), como a /amigo-secreto/; o botão do grupo leva a mesma origem */
(()=>{{let de='';try{{de=(new URLSearchParams(location.search).get('de')||'').replace(/[^a-z0-9_-]/gi,'').slice(0,24)}}catch(e){{}}if(!de)return;window.goatcounter={{path:()=>'/?de='+de}};const a=document.querySelector('a.entrar');if(a)a.href='/grupo/?de='+de}})();
</script>
{CONTADOR_SITE}
</body></html>"""
    SITE.mkdir(parents=True, exist_ok=True)
    (SITE / "index.html").write_text(pagina, encoding="utf-8")
    try:  # 09/10: área só da Océane (/oceane/) — erro nela não pode derrubar a vitrine
        pagina_oceane()
    except Exception as ex:  # noqa: BLE001
        print("área Océane falhou:", ex)
    try:  # 31/10 (E3): /amigo-secreto/ — remontada junto com a vitrine; erro nela não pode derrubar a vitrine
        pagina_amigo_secreto(ofs)
    except Exception as ex:  # noqa: BLE001
        print("amigo secreto falhou:", ex)
    try:  # 26/10: /curadoria/ — sem o número da loja não gera nada; erro nela não pode derrubar a vitrine
        pagina_curadoria()
    except Exception as ex:  # noqa: BLE001
        print("curadoria falhou:", ex)
    try:  # 15/11: páginas por categoria (/promocao-perfume/ …) com as ofertas escritas na página, para a busca
        paginas_categoria(dados, grupo)
    except Exception as ex:  # noqa: BLE001
        print("páginas por categoria falharam:", ex)
    try:  # 15/11 04h55 (Claude): página de cada produto da nossa loja (/nossa-loja/<produto>/)
        if paginas_nossa_loja():
            PAGINAS_FEITAS.insert(0, ("nossa-loja", "Nossa loja Bella Lucce"))
    except Exception as ex:  # noqa: BLE001
        print("páginas da nossa loja falharam:", ex)
    try:  # 15/11 03h40 (Claude): a inicial não levava a nenhuma dessas páginas (o Google só as achava pelo sitemap)
        (SITE / "index.html").write_text(_rodape_paginas(_links_paginas(pagina, ofs_amigo=(SITE / "amigo-secreto" / "index.html").exists())),
                                         encoding="utf-8")
    except Exception as ex:  # noqa: BLE001
        print("links das páginas na inicial falharam:", ex)
    return str(SITE / "index.html")


def _faixa_nossa_loja(e, slug: str = "") -> str:
    """15/11 04h05 (Claude): os produtos da nossa loja (config/loja.json, só os com estoque; hoje todos de maquiagem)
    na página de maquiagem e na da Shopee, mesmo cartão da faixa da inicial. Sem o arquivo ou com erro, não sai nada.
    04h30: cada cartão ganha id e entra uma vez no feed (FEED_NOSSA), com link para o cartão na 1ª página que o mostra."""
    try:
        loja = json.loads((config.CONFIG / "loja.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    itens = []
    for p in loja if isinstance(loja, list) else []:
        link = next(iter((p.get("links") or {}).values()), "")
        if slug == "promocao-mercado-livre-beleza":   # 24/11 11h35: a página do ML mostra o anúncio do ML (a loja da Shopee voltou)
            link = (p.get("links") or {}).get("Mercado Livre", "")
        if not (link and p.get("nome") and p.get("foto")):
            continue
        teto = TETO_NOSSA_LOJA.get(slug)
        if teto and not (0 < _as_valor(p.get("preco") or "") <= teto):   # 24/11: só o que cabe no título da página
            continue
        foto = p["foto"] if str(p["foto"]).startswith("http") else f"../{p['foto']}"
        anc = _ancora({"u": link})
        if any(f'id="{anc}"' in x for x in itens):   # 23/12: o mesmo anúncio uma vez só
            continue
        if slug and all(x["guid"] != anc for x in FEED_NOSSA):
            FEED_NOSSA.append({"guid": anc, "link": f"{SITE_URL}/{slug}/#{anc}",
                               "foto": foto if foto.startswith("http") else f"{SITE_URL}/{p['foto']}",
                               "titulo": f"{p['nome']} · Bella Lucce",
                               "desc": f"{p['nome']}: {p.get('preco') or ''}. Da nossa loja Bella Lucce {onde_compra(link)[0]}."})
        itens.append(f'<a class="card" id="{anc}" data-loja="{_slug_produto(p["nome"])}" href="{e(link, quote=True)}" target="_blank" rel="noopener">'
                     f'<div class="img"><img loading="lazy" src="{e(foto, quote=True)}" alt="{e(p["nome"], quote=True)}"></div>'
                     f'<div class="loja">Bella Lucce · nossa loja</div><div class="tit">{e(p["nome"])}</div>'
                     f'<div class="preco">{_preco_site(e, p.get("preco"))}</div><div class="btn">Ver na nossa loja</div></a>')
    if not itens:
        return ""
    return ('<section class="nossa"><h2 class="sec">Da nossa loja <i>Bella Lucce</i></h2>'
            f'<div class="trilho">{"".join(itens)}</div></section>{CONTA_LOJA}\n')


# 22/12 (vendas10b): a página de produto esgotado fica no ar (o pin já publicado não pode cair em "não encontrada").
# vendas/pinterest_postar.py lê esta marca na cópia que vai ao site antes de mandar o pin para a página do produto.
PAGINA_ESGOTADO_FICA = True


def _gravar_loja(radar, lista: list[dict], em_casa=None) -> None:
    """loja.json (o que está à venda) + loja_acabou.json (o que já teve página e saiu da vitrine). `em_casa(nome)` = True
    quando o produto só saiu da vitrine, mas ainda tem peça (janela do foco): a página não diz que acabou."""
    pasta = radar / "config"
    ler = lambda n: json.loads((pasta / n).read_text(encoding="utf-8")) if (pasta / n).exists() else []  # noqa: E731
    try:
        antes, acabou = ler("loja.json"), ler("loja_acabou.json")
    except (OSError, ValueError):
        antes, acabou = [], []
    agora_tem = {_slug_produto(p.get("nome") or "") for p in lista}
    fora = {}
    for p in [*acabou, *antes]:
        slug = _slug_produto(p.get("nome") or "")
        if slug and slug not in agora_tem and p.get("foto"):
            fora[slug] = {"nome": p["nome"], "foto": p["foto"], "links": p.get("links") or {},
                          "em_casa": bool(em_casa and em_casa(p["nome"]))}
    (pasta / "loja_acabou.json").write_text(json.dumps(list(fora.values()), ensure_ascii=False, indent=1), encoding="utf-8")
    (pasta / "loja.json").write_text(json.dumps(lista, ensure_ascii=False, indent=1), encoding="utf-8")


# 23/12 (vendas22): a página do produto só tinha nome, preço e botão: nada do que a pessoa digita ("batom que muda de
# cor", "pó compacto à prova d'água"). (produto do cadastro, como achar no nome, complemento do título, cores no estoque)
_FICHAS = (("batom_30h", r"30h", "matte de longa duração", r"^BML-", r"\bcor (\d+) ([^\d()]+)"),
           ("po_max_love", r"Pó Compacto", "à prova d'água", r"^PO-", r"\bcor (\d+) ([^\d()]+)"),
           ("batom_magico", r"Batom Mágico", "muda de cor, com flor dentro", "", ""),
           ("blush", r"Blush", "blush compacto", "", ""),
           ("gloss_ursinho", r"Gloss Ursinho", "gloss em formato de ursinho", r"^GU-", r"Vivai ()(.+)"),
           ("gloss_gold", r"Gold|partículas douradas", "gloss com glitter dourado", "", ""))


def _com_ficha(lista: list[dict], prods: dict, itens: list[dict] | None = None) -> list[dict]:
    """Junta "texto" e "resumo" a cada produto da vitrine: o que é (config/midia.json → detalhes, sem contagem de cores)
    e, no avulso, as cores com peça agora. Kit: o que vem nele, sem cor. Qualquer erro: a lista sai como estava."""
    try:
        if itens is None:
            from vendas import estoque
            itens = estoque.itens()
        out = []
        for x in lista:
            kit = bool(re.match(r"(?i)kit\b", x["nome"]))
            achou = [f for f in _FICHAS if re.search(f[1], x["nome"])]
            frases = []
            for sku, _, _, codigo, rx in achou if kit else achou[:1]:
                det = ", ".join(t.strip() for t in str((prods.get(sku) or {}).get("detalhes") or "").split(",")
                                if t.strip() and not re.search(r"\bcores\b", t))
                if det:
                    frases.append(det[0].upper() + det[1:].rstrip(".") + ".")
                if kit or not codigo:
                    continue
                cores = [" ".join(p for p in (m.group(2).strip(), f"({m.group(1)})" if m.group(1) else "") if p)
                         for i in itens if re.match(codigo, str(i.get("sku"))) and int(i.get("qtd") or 0) > 0
                         and (m := re.search(rx, str(i.get("nome") or "")))]
                if cores:
                    frases.append("Em estoque: " + (", ".join(cores[:-1]) + " e " if len(cores) > 1 else "") + cores[-1] + ".")
            novo = dict(x)
            if frases:
                novo["texto"] = " ".join(frases)
                if not kit:
                    novo["resumo"] = achou[0][2]
            out.append(novo)
        return out
    except Exception as ex:  # noqa: BLE001 — a ficha é um extra
        print("ficha da vitrine falhou:", type(ex).__name__)
        return lista


def _slug_produto(nome: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFD", nome).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:60].strip("-")


# 31/12: a busca corta título depois de ~60 letras e descrição depois de ~155
SEO_TITULO, SEO_DESC_MIN, SEO_DESC = 60, 70, 155
_SEO_ENCURTA = (r" Perolado", r" Chaveiro(?: Vivai)?", r"(?<=Blush Vivai) UniBlush",
                r" Max Love", r" Líquidos?", r" Febella", r" Compacto")


def seo_titulo(nome: str, marca: str = " · Bella Lucce") -> str:
    """Nome inteiro (com a marca se couber); senão tira as palavras que menos dizem; senão corta na vírgula ou na palavra."""
    nome = " ".join(str(nome).split()).replace("escolhe o trio de cores", "escolhe as cores")
    for t in (nome + marca, nome):
        if len(t) <= SEO_TITULO:
            return t
    m = re.match(r"^(.{20,}?) (?:em|com) [^,:]+(, d[ao] [^,:]+)", nome)   # sai o detalhe do meio, fica a marca
    if m and len(m[1] + m[2]) <= SEO_TITULO:
        return seo_titulo(m[1] + m[2], marca)
    curto = nome
    for rx in _SEO_ENCURTA:
        curto = re.sub(rx, "", curto)
        if len(curto) <= SEO_TITULO:
            return curto + marca if len(curto + marca) <= SEO_TITULO else curto
    virgulas = next((v for s in ":," if (v := [m.start() for m in re.finditer(s, nome[:SEO_TITULO + 1]) if m.start() >= 30])), [])
    curto = nome[:virgulas[-1]] if virgulas else curto[:SEO_TITULO + 1].rsplit(" ", 1)[0]
    curto = re.sub(r"(?i)(?:\s+(?:e|de|da|do|com|em|para|no|na)|\s*[+,:·-])+$", "", curto)
    return curto + marca if len(curto + marca) <= SEO_TITULO else curto


def seo_descricao(texto: str, fim: str = "", complemento: str = "") -> str:
    """De 70 a 155 letras: frases inteiras enquanto couber; `fim` (preço) fica sempre; curta demais ganha o complemento."""
    texto, fim = " ".join(str(texto).split()), fim.strip()
    cheia = f"{texto} {fim}".strip()
    if len(cheia) > SEO_DESC:
        cabe = SEO_DESC - len(fim) - (1 if fim else 0)
        corte = ""
        for frase in re.split(r"(?<=[.;!?])\s+", texto):
            if len(f"{corte} {frase}".strip()) > cabe:
                break
            corte = f"{corte} {frase}".strip()
        corte = re.sub(r";$", ".", corte)
        if len(f"{corte} {fim}".strip()) < SEO_DESC_MIN:
            corte = re.sub(r"(?i)(?:\s+(?:e|de|da|do|com|em|para|no|na|que)|\s*[+,;:·-])+$", "",
                           texto[:cabe].rsplit(" ", 1)[0]) + "…"
        cheia = f"{corte} {fim}".strip()
    if len(cheia) < SEO_DESC_MIN and complemento and len(f"{cheia} {complemento}") <= SEO_DESC:
        cheia = f"{cheia} {complemento}"
    return cheia


def _rodape_paginas(pagina: str) -> str:
    """31/12: páginas que nenhum menu levava (nenhum link interno) ganham um link discreto no pé da inicial."""
    links = [("black-friday-beleza", "Black Friday de beleza"), ("links", "Todos os nossos links")]
    if not epoca_de_natal():   # na época elas já estão no menu de cima
        links += [(v[0], PRESENTE_SEM_DATA[k][0].replace(" hoje", "")) for k, v in PAGINAS_PRESENTE.items()
                  if (SITE / v[0] / "index.html").exists()]
    bloco = ('<p class="mais" style="text-align:center;font-size:12px;line-height:2;padding:0 16px">Veja também: '
             + " · ".join(f'<a style="color:var(--car2)" href="{s}/">{_html.escape(t)}</a>' for s, t in links) + "</p>")
    return pagina.replace("<footer>", bloco + "<footer>", 1)


def _ligar_fora_da_vitrine(base, prods: list[dict], acabou: list[dict]) -> None:
    """31/12: a página de quem saiu da vitrine continua no sitemap e não tinha link nenhum. Cada uma ganha um link no pé de
    uma página de produto (em roda). A lista da loja segue só com o que tem (22/12)."""
    fora = [p for p in acabou if (arq := base / p["slug"] / "index.html").exists()
            and "location.replace(" not in arq.read_text(encoding="utf-8")]
    links: dict[str, list[str]] = {}
    for i, p in enumerate(fora):
        links.setdefault(prods[i % len(prods)]["slug"], []).append(
            f'<a style="color:var(--car2)" href="../{p["slug"]}/">{_html.escape(p["nome"])}</a>')
    for slug, ls in links.items():
        arq = base / slug / "index.html"
        bloco = ('<p class="mais" style="text-align:center;font-size:12px;line-height:2;padding:0 16px">Veja também: '
                 + " · ".join(ls) + "</p>")
        arq.write_text(arq.read_text(encoding="utf-8").replace("<footer>", bloco + "<footer>", 1), encoding="utf-8")


def paginas_nossa_loja(agora: datetime | None = None) -> list[str]:
    """15/11 04h55 (Claude, noite): uma página por produto da NOSSA loja (/nossa-loja/<produto>/) mais a lista
    (/nossa-loja/), com dados estruturados de Produto (preço em reais, em estoque, vendido pela Bella Lucce). Quem
    procura o nome do produto (ex.: "batom mágico lua e neve") cai numa página nossa, com o botão para a nossa loja
    na Shopee. Fonte: config/loja.json (só produtos com estoque, o PC manda). Devolve os slugs feitos."""
    e = _html.escape
    agora = agora or datetime.now(timezone(timedelta(hours=-3)))
    try:
        loja = json.loads((config.CONFIG / "loja.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    prods = []
    for p in loja if isinstance(loja, list) else []:
        link = next(iter((p.get("links") or {}).values()), "")
        if link and p.get("nome") and p.get("foto") and _slug_produto(p["nome"]):
            prods.append({**p, "link": link, "slug": _slug_produto(p["nome"])})
    try:   # 22/12 (vendas10b): quem saiu da vitrine continua com página
        acabou = json.loads((config.CONFIG / "loja_acabou.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        acabou = []
    acabou = [{**p, "slug": _slug_produto(p["nome"])} for p in acabou if p.get("nome") and p.get("foto")]
    acabou = [p for p in acabou if p["slug"] and p["slug"] not in {x["slug"] for x in prods}]
    if not prods and not acabou:
        return []
    base = SITE / "nossa-loja"

    def foto_abs(p: dict) -> str:
        return p["foto"] if str(p["foto"]).startswith("http") else f"{SITE_URL}/{p['foto']}"

    def cabeca(titulo: str, desc: str, url: str, foto: str, ld: dict) -> str:
        ld_txt = json.dumps(ld, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
        if len(titulo) > SEO_TITULO:
            titulo = seo_titulo(ld["name"])
        corpo, sep, preco = desc.partition(" R$ ")
        desc = seo_descricao(corpo, ("R$ " + preco) if sep else "", "Na nossa loja Bella Lucce.")
        return (f'<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">'
                f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(titulo)}</title>'
                f'<link href="https://fonts.googleapis.com/css2?family=Cormorant+Garamond:ital,wght@0,500;0,600;0,700;1,500;1,600&family=Josefin+Sans:wght@300;400;600;700&display=swap" rel="stylesheet">'
                f'<link rel="canonical" href="{url}"><meta name="description" content="{e(desc, quote=True)}">'
                f'<meta property="og:title" content="{e(titulo, quote=True)}"><meta property="og:type" content="product">'
                f'<meta property="og:url" content="{url}"><meta property="og:image" content="{e(foto, quote=True)}">'
                f'<meta property="og:description" content="{e(desc, quote=True)}"><meta property="og:locale" content="pt_BR">'
                f'<meta name="twitter:card" content="summary_large_image">'
                f'<script type="application/ld+json">{ld_txt}</script>'
                f'<style>{SITE_CSS}\n.prod{{max-width:760px;margin:0 auto 30px;padding:0 16px;display:grid;gap:22px;'
                f'grid-template-columns:repeat(auto-fit,minmax(260px,1fr));align-items:center}}.prod img{{width:100%;'
                f'border-radius:4px}}.prod .preco b{{font-size:22px}}.prod p{{line-height:1.6;color:var(--cacau)}}'
                f'.outras{{display:flex;flex-wrap:wrap;gap:8px;justify-content:center;max-width:760px;margin:0 auto 26px;'
                f'padding:0 16px}}.outras .oce{{width:auto;font-size:11px;padding:10px 12px 8px}}</style></head><body>')

    def produto_ld(p: dict, url: str) -> dict:
        ld = {"@context": "https://schema.org", "@type": "Product", "name": p["nome"], "image": foto_abs(p),
              "url": url}  # sem "brand": a marca é Max Love/Vivai/Febella; a Bella Lucce é quem vende (seller)
        if p.get("texto"):
            ld["description"] = p["texto"]
        marcas = set(re.findall(r"Max Love|Vivai|Febella|Lua & Neve", p["nome"]))
        if len(marcas) == 1 and not re.match(r"(?i)kit\b", p["nome"]):   # 23/12: a marca de verdade do produto
            ld["brand"] = {"@type": "Brand", "name": marcas.pop()}
        preco = _preco_num(p.get("preco"))
        if preco:
            ld["offers"] = {"@type": "Offer", "price": f"{preco:.2f}", "priceCurrency": "BRL", "url": p["link"],
                            "availability": "https://schema.org/InStock",
                            "seller": {"@type": "Organization", "name": "Bella Lucce"}}
        return ld

    def rodape(link: str) -> str:   # 18/11: a loja de cada produto pelo link (Shopee em férias → ML)
        loja = "Mercado Livre" if NAO_PERMITE_WHATSAPP.search(link or "") else "Shopee"
        return (f"<footer>Produtos da nossa loja Bella Lucce {onde_compra(link)[0]}: a compra, o pagamento e a entrega "
                f"são feitos pel{'o' if loja == 'Mercado Livre' else 'a'} {loja}. Preço visto em "
                + agora.strftime("%d/%m/%Y") + "; pode mudar, confira na loja.</footer>" + ORIGEM_PRODUTO + CONTA_LOJA + CONTADOR_SITE + "</body></html>")
    feitos = []
    for p in prods:
        url = f"{SITE_URL}/nossa-loja/{p['slug']}/"
        onde, como = onde_compra(p["link"])
        desc = f"{p['nome']}: {p.get('preco') or ''}. Na nossa loja Bella Lucce {onde}."
        if p.get("texto"):   # 23/12: o resultado da busca mostra o que é o produto
            desc = f"{p['nome']}. {p['texto']} {p.get('preco') or ''}."
        titulo_p = p["nome"] + (f": {p['resumo']}" if p.get("resumo") else "") + " · Bella Lucce"
        outros = "".join(f'<a class="oce" href="../{x["slug"]}/">{e(x["nome"])}</a>' for x in prods if x is not p)
        html_p = (cabeca(titulo_p, desc, url, foto_abs(p), produto_ld(p, url))
                  + f'<header class="hero"><a href="../../"><img class="logo" src="../../logo.png" alt="Bella Lucce"></a>'
                  f'<p class="sobre">Bella Lucce · nossa loja</p><h1>{e(p["nome"])}</h1><div class="orn">✦</div></header>'
                  f'<section class="prod"><img src="{e(foto_abs(p), quote=True)}" alt="{e(p["nome"], quote=True)}">'
                  f'<div><div class="preco">{_preco_site(e, p.get("preco"))}</div>'
                  + (f'<p>{e(p["texto"])}</p>' if p.get("texto") else "") +
                  f'<p>Da nossa loja Bella Lucce {onde}. Você compra {como}.</p>'
                  f'<a class="entrar" data-loja="{p["slug"]}" href="{e(p["link"], quote=True)}" target="_blank" rel="noopener">Comprar na nossa loja</a>'
                  f'</div></section><h2 class="sec">Mais da nossa loja</h2><nav class="outras">{outros}'
                  f'<a class="oce" href="../../promocao-maquiagem/">Promoções de maquiagem</a></nav>' + rodape(p["link"]))
        (base / p["slug"]).mkdir(parents=True, exist_ok=True)
        (base / p["slug"] / "index.html").write_text(html_p, encoding="utf-8")
        feitos.append(p["slug"])
    cartao = lambda p, volta: (  # noqa: E731
        f'<a class="card" href="{volta}{p["slug"]}/"><div class="img"><img loading="lazy" src="{e(foto_abs(p), quote=True)}" '
        f'alt="{e(p["nome"], quote=True)}"></div><div class="loja">Bella Lucce · nossa loja</div>'
        f'<div class="tit">{e(p["nome"])}</div><div class="preco">{_preco_site(e, p.get("preco"))}</div>'
        f'<div class="btn">Ver produto</div></a>')
    fim = rodape(prods[0]["link"]) if prods else "<footer>Bella Lucce</footer>" + CONTADOR_LIMPO + CONTADOR_SITE + "</body></html>"
    for p in acabou:   # sem preço, sem oferta "em estoque" e sem botão de compra
        # 23/12 (vendas22): o kit que só trocou de nome (mesmo link de compra) ficava com a página velha dizendo "acabou", com
        # "Kit de Natal" no título. O endereço velho leva para a página nova; kit de Natal que saiu, depois do dia 25, para a lista.
        novo = next((x["slug"] + "/" for x in prods if set((p.get("links") or {}).values()) & set(x["links"].values())), "")
        if prods and (novo or (not epoca_de_natal(agora) and re.search(r"(?i)\bnatal|amigo (secreto|oculto)", p["nome"]))):
            (base / p["slug"]).mkdir(parents=True, exist_ok=True)
            (base / p["slug"] / "index.html").write_text(
                f'<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>Nossa loja Bella Lucce</title>'
                f'<link rel="canonical" href="{SITE_URL}/nossa-loja/{novo}"><script>location.replace("../{novo}"+location.search)</script>'
                f'<meta http-equiv="refresh" content="0;url=../{novo}"></head><body><a href="../{novo}">Ver na nossa loja</a></body></html>',
                encoding="utf-8")
            continue
        url = f"{SITE_URL}/nossa-loja/{p['slug']}/"
        aviso = "Fora da vitrine hoje" if p.get("em_casa") else "Acabou por enquanto"
        tem = "".join(cartao(x, "../") for x in prods)
        desc = f"{p['nome']}: {aviso.lower()}. Veja o que tem na nossa loja Bella Lucce."
        html_p = (cabeca(f"{p['nome']} · Bella Lucce", desc, url, foto_abs(p), produto_ld({**p, "preco": "", "link": url}, url))
                  + f'<header class="hero"><a href="../../"><img class="logo" src="../../logo.png" alt="Bella Lucce"></a>'
                  f'<p class="sobre">Bella Lucce · nossa loja</p><h1>{e(p["nome"])}</h1><div class="orn">✦</div></header>'
                  f'<section class="prod"><img src="{e(foto_abs(p), quote=True)}" alt="{e(p["nome"], quote=True)}">'
                  f'<div><div class="preco"><b>{aviso}</b></div><p>'
                  + ("Olha o que tem na nossa loja agora:" if tem else "Logo tem novidade na nossa loja.")
                  + '</p><a class="entrar" href="../../">Ver as promoções de hoje</a></div></section>'
                  + (f'<h2 class="sec">Tem na nossa loja</h2><main>{tem}</main>' if tem else "") + fim)
        (base / p["slug"]).mkdir(parents=True, exist_ok=True)
        (base / p["slug"] / "index.html").write_text(html_p, encoding="utf-8")
    if not prods:   # radar/rodar.py só copia a pasta quando ela tem índice
        (base / "index.html").write_text('<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">'
                                         '<meta http-equiv="refresh" content="0;url=../"><title>Bella Lucce</title></head>'
                                         '<body><a href="../">Bella Lucce</a></body></html>', encoding="utf-8")
        return []
    url = f"{SITE_URL}/nossa-loja/"
    lista_ld = {"@context": "https://schema.org", "@type": "ItemList", "name": "Nossa loja Bella Lucce",
                "itemListElement": [{"@type": "ListItem", "position": i + 1, "url": f"{url}{p['slug']}/"}
                                    for i, p in enumerate(prods)]}
    cartoes = "".join(
        f'<a class="card" href="{p["slug"]}/"><div class="img"><img loading="lazy" src="{e(foto_abs(p), quote=True)}" '
        f'alt="{e(p["nome"], quote=True)}"></div><div class="loja">Bella Lucce · nossa loja</div>'
        f'<div class="tit">{e(p["nome"])}</div><div class="preco">{_preco_site(e, p.get("preco"))}</div>'
        f'<div class="btn">Ver produto</div></a>' for p in prods)
    (base / "index.html").write_text(
        cabeca("Nossa loja Bella Lucce: maquiagem com preço bom", "Batom, gloss, blush, pó e lip balm da nossa loja "
               f"Bella Lucce {onde_compra(prods[0]['link'])[0]}.", url, foto_abs(prods[0]), lista_ld)
        + '<header class="hero"><a href="../"><img class="logo" src="../logo.png" alt="Bella Lucce"></a>'
        '<p class="sobre">Bella Lucce</p><h1>Nossa loja</h1><div class="orn">✦</div></header>'
        f'<main>{cartoes}</main>' + rodape(prods[0]["link"]), encoding="utf-8")
    _ligar_fora_da_vitrine(base, prods, acabou)
    return feitos


# 15/11 08h35 (Claude): ficha da marca na inicial (WebSite + Organization com logo e Instagram), que o Google usa para
# o nome do site e o logo no resultado; antes a inicial não tinha dado estruturado nenhum
_LD_INICIAL = '<script type="application/ld+json">' + json.dumps({"@context": "https://schema.org", "@graph": [
    {"@type": "WebSite", "@id": "https://bellalucce.github.io/#site", "url": "https://bellalucce.github.io/", "name": "Bella Lucce", "inLanguage": "pt-BR",
     "alternateName": "Bella Lucce Achadinhos", "publisher": {"@id": "https://bellalucce.github.io/#marca"}},
    {"@type": "Organization", "@id": "https://bellalucce.github.io/#marca", "name": "Bella Lucce", "url": "https://bellalucce.github.io/",
     "logo": "https://bellalucce.github.io/logo.png", "sameAs": ["https://www.instagram.com/abella.lucce/"]}]},
    ensure_ascii=False) + '</script>'


def epoca_de_natal(agora: datetime | None = None) -> bool:
    """23/12: Natal e amigo secreto só de 31/10 (a janela do especial de Natal) a 25/12 (hora de Brasília; a nuvem está em UTC). Fora disso saem dos
    menus e títulos; as páginas continuam no mesmo endereço, com texto de presente sem data."""
    agora = agora or datetime.now(timezone(timedelta(hours=-3)))
    return (10, 31) <= (agora.month, agora.day) <= (12, 25)


def _links_paginas(pagina: str, ofs_amigo: bool) -> str:
    """Troca o <!--PAGINAS--> da inicial por links fixos (HTML, sem JavaScript) para as páginas feitas NESTA rodada."""
    e = _html.escape
    links = ([("amigo-secreto", "Amigo secreto: presentes até R$ 30, 50 e 80"),
              ("sorteio-amigo-secreto", "Sorteio de amigo secreto grátis")] if ofs_amigo and epoca_de_natal() else []) + PAGINAS_FEITAS  # 15/11 08h55
    if not links:
        return pagina.replace("<!--PAGINAS-->", "")
    bloco = ('<style>.paginas{display:flex;flex-wrap:wrap;gap:8px;justify-content:center;max-width:760px;'
             'margin:0 auto 26px;padding:0 16px}.paginas .oce{width:auto;font-size:11px;padding:10px 12px 8px}</style>'
             '<nav class="paginas" aria-label="Promoções por assunto e por loja">'
             + "".join(f'<a class="oce" href="{s}/">{e(t.replace(" hoje", ""))}</a>' for s, t in links) + "</nav>")
    return pagina.replace("<!--PAGINAS-->", bloco)


# ---------------- páginas por categoria (/promocao-<categoria>/) ----------------
# 15/11 02h05 (Claude, noite; ordem da dona 14/11 01h39 "achar lugar bom de divulgação"): a página inicial desenha as
# ofertas por JavaScript e é uma página só. Quem procura "promoção de perfume" no Google, no Bing ou na busca do ChatGPT
# cai em página que já traz as ofertas escritas e fala daquele assunto. Mesmo visual da vitrine (SITE_CSS, cartões
# iguais); a página inicial não muda. Só sai página com PAGINA_CAT_MIN ofertas ou mais; o sitemap (radar/rodar.py) lista
# só as que existem. Links de afiliado com rel="nofollow sponsored" (regra dos buscadores para link pago).
PAGINAS_CATEGORIA = {
    "perfume": ("promocao-perfume", "Promoções de perfume hoje",
                "perfumes importados, árabes e nacionais, femininos e masculinos"),
    "make": ("promocao-maquiagem", "Promoções de maquiagem hoje", "base, batom, gloss, máscara de cílios, paletas e pó"),
    "skincare": ("promocao-skincare", "Promoções de skincare hoje", "sérum, hidratante, protetor solar e limpeza de pele"),
    "dermo": ("promocao-dermocosmeticos", "Promoções de dermocosméticos hoje",
              "protetor solar, hidratante e tratamento de farmácia"),
    "cabelo": ("promocao-cabelo", "Promoções de cabelo hoje", "máscara capilar, shampoo, óleo, finalizador e chapinha"),
    "ele": ("promocao-masculino", "Promoções para homem hoje", "perfume masculino, barba, cuidados e moda para ele"),
    "sapatos": ("promocao-sapatos", "Promoções de sapatos hoje", "tênis, sandália, rasteirinha e salto"),
    "bolsas": ("promocao-bolsas", "Promoções de bolsas e acessórios hoje", "bolsas, carteiras, óculos e acessórios"),
}
# 15/11 03h35 (Claude): mesma página, filtrada pela loja ("l" da oferta, nome exato como sai no ofertas.json)
PAGINAS_LOJA = {
    "Shopee": ("promocao-shopee-beleza", "Promoções de beleza na Shopee hoje",
               "maquiagem, skincare, perfume e cabelo com desconto na Shopee"),
    "Mercado Livre": ("promocao-mercado-livre-beleza", "Promoções de beleza no Mercado Livre hoje",
                      "perfume, maquiagem, skincare e cabelo com desconto no Mercado Livre"),
    "Amazon": ("promocao-amazon-beleza", "Promoções de beleza na Amazon hoje",
               "perfume, skincare, maquiagem e cabelo com desconto na Amazon"),
    "Doce Beleza": ("promocao-doce-beleza", "Promoções da Doce Beleza hoje",
                    "dermocosméticos, skincare e cabelo com desconto na Doce Beleza"),
    "Magalu": ("promocao-magalu-beleza", "Promoções de beleza na Magalu hoje",
               "perfume, maquiagem e cuidados com desconto na Magalu"),
}
BELEZA_LOJA = {"perfume", "make", "skincare", "dermo", "cabelo", "ele"}
_MASCULINO = re.compile(r"(?i)masculin|\bmen\b|homme|for him|\bhomem\b|barba")
_CARA_DE_PRESENTE = re.compile(r"(?i)\bkit\b|estojo|coffret|\bperfume|eau de|\bedp\b|\bedt\b|presente|necessaire|paleta")


def _preco_oferta(o: dict) -> float:
    return _preco_num(o.get("p")) or 0.0


# 15/11 05h15 (Claude): Natal chegando, busca "presente de natal para mãe/namorada/homem" sobe a partir de meados de
# novembro. Mesmo molde das categorias; filtro pelo que já vem na oferta (aba, preço, título).
PAGINAS_PRESENTE = {
    "natal-ela": ("presente-de-natal-para-ela", "Presentes de Natal para ela hoje",
                  "perfume, maquiagem, skincare e cabelo para mãe, namorada, irmã e amiga",
                  lambda o: o.get("k") in {"perfume", "make", "skincare", "cabelo", "dermo"}
                  and not _MASCULINO.search(str(o.get("t") or "")) and 0 < _preco_oferta(o) <= 300),
    "natal-ele": ("presente-de-natal-para-ele", "Presentes de Natal para ele hoje",
                  "perfume masculino, barba e cuidados para pai, namorado, marido e irmão",
                  lambda o: (o.get("k") == "ele" or (o.get("k") == "perfume" and _MASCULINO.search(str(o.get("t") or ""))))
                  and 0 < _preco_oferta(o) <= 400),
    "natal-50": ("presente-de-natal-ate-50-reais", "Presentes de Natal até R$ 50 hoje",
                 "lembrancinhas de beleza de marca conhecida para amigo secreto, família e trabalho",
                 lambda o: o.get("k") in BELEZA_LOJA and 0 < _preco_oferta(o) <= 50),
    # 15/11 07h35 (Claude): faixa de cima (R$ 50,01 a 100), sem repetir as da página de R$ 50
    "natal-100": ("presente-de-natal-ate-100-reais", "Presentes de Natal até R$ 100 hoje",
                  "kits, perfumes e maquiagem de marca entre R$ 50 e R$ 100 para mãe, namorada e família",
                  lambda o: o.get("k") in BELEZA_LOJA and 50 < _preco_oferta(o) <= 100),
}
# 23/12: fora da época as 4 páginas seguem no mesmo endereço (link antigo não quebra), sem Natal e fora dos menus
PRESENTE_SEM_DATA = {
    "natal-ela": ("Presentes para ela hoje", "perfume, maquiagem, skincare e cabelo para mãe, namorada, irmã e amiga"),
    "natal-ele": ("Presentes para ele hoje", "perfume masculino, barba e cuidados para pai, namorado, marido e irmão"),
    "natal-50": ("Presentes até R$ 50 hoje", "lembrancinhas de beleza de marca conhecida para família, amigas e trabalho"),
    "natal-100": ("Presentes até R$ 100 hoje", "kits, perfumes e maquiagem de marca entre R$ 50 e R$ 100 para presentear"),
}
PAGINAS_COM_NOSSA_LOJA = {"promocao-maquiagem", "promocao-shopee-beleza"}  # nossos produtos são de maquiagem e da Shopee
# 24/11 11h11 (Claude): com a Shopee em férias os nossos produtos e kits estão no ML, e é época de presente: a faixa
# "Da nossa loja" entra também nas páginas de presente de Natal e na do ML. Página com teto no título mostra só o que
# cabe nele (a de R$ 50 não mostra o kit de R$ 79,90).
PAGINAS_COM_NOSSA_LOJA |= {"presente-de-natal-para-ela", "presente-de-natal-ate-50-reais",
                           "presente-de-natal-ate-100-reais", "promocao-mercado-livre-beleza"}
# 23/12 (vendas22): 16 das 28 visitas que o ChatGPT trouxe em 4 semanas caíram em cabelo, perfume, Amazon e skincare,
# que não mostravam a nossa loja. Nelas a faixa vem depois das 8 primeiras ofertas: o topo segue do que a pessoa veio ver.
NOSSA_LOJA_DEPOIS_DE = 8
PAGINAS_NOSSA_LOJA_NO_MEIO = {"promocao-perfume", "promocao-cabelo", "promocao-skincare", "promocao-dermocosmeticos",
                              "promocao-amazon-beleza", "promocao-magalu-beleza", "promocao-doce-beleza"}
TETO_NOSSA_LOJA = {"presente-de-natal-ate-50-reais": 50.0, "presente-de-natal-ate-100-reais": 100.0}
PAGINAS_FEITAS: list[tuple[str, str]] = []  # (slug, título) escritas na última rodada → links fixos na inicial
PAGINA_CAT_MIN = 4
PAGINA_CAT_MAX = 60


def _cartao_estatico(o: dict, i: int) -> str:
    """O mesmo cartão que o JavaScript da vitrine desenha, já escrito no HTML (o buscador lê sem rodar script)."""
    e = _html.escape
    foto = (f'<img loading="{"eager" if i < 8 else "lazy"}" decoding="async" width="300" height="300" '
            f'src="{e(o["f"], quote=True)}" alt="{e(o["t"], quote=True)}" onerror="this.style.visibility=\'hidden\'">'
            if o.get("f") else "")
    selo = f'<span class="selo">-{int(o["d"])}%</span>' if o.get("d") else ""
    de = f'<s>{e(o["a"])}</s>' if o.get("a") else ""
    hist = f'<div class="hist">📉 menor preço em {int(o["h"])} dias</div>' if o.get("h") else ""
    cupom = f'<div class="cupom">Cupom: <b>{e(o["c"])}</b></div>' if o.get("c") else ""
    return (f'<div class="card" id="{_ancora(o)}"><a class="lnk" href="{e(o["u"], quote=True)}" target="_blank" '
            f'rel="nofollow sponsored noopener"><div class="img">{foto}{selo}</div><div class="loja">{e(o["l"])}</div>'
            f'<div class="tit">{e(o["t"])}</div><div class="preco">{de}<b>{e(o["p"])}</b></div>{hist}{cupom}'
            f'<div class="btn">Pegar oferta</div></a></div>')


def _ancora(o: dict) -> str:
    """Id estável do cartão (o mesmo link de oferta dá sempre o mesmo id): o feed aponta para /<slug>/#<id>."""
    import hashlib
    return "o" + hashlib.sha1(str(o.get("u") or o.get("t") or "").encode("utf-8")).hexdigest()[:10]


FEED_MAX = 40
FEED_AMIGO: list[dict] = []  # preenchida por pagina_amigo_secreto() na mesma rodada da vitrine (vem antes das categorias)
FEED_NOSSA: list[dict] = []  # 15/11 04h30: produtos da nossa loja (faixa das páginas de maquiagem/Shopee), na frente


def feed_rss(por_slug: dict[str, tuple[str, list[dict]]], agora: datetime) -> str:
    """15/11 03h (Claude): RSS 2.0 das ofertas das páginas de categoria, para o "publicar automaticamente de um feed RSS"
    do Pinterest (até 200 pins/dia; o link de cada item tem que ser do domínio reivindicado, por isso aponta para o
    cartão na NOSSA página, e não para a loja). Rodízio pelas categorias, maior desconto primeiro; guid estável."""
    from email.utils import format_datetime
    e = _html.escape
    filas = [(slug, titulo, list(ofs)) for slug, (titulo, ofs) in por_slug.items()]
    itens, i = [], 0
    presentes = list(FEED_NOSSA) + list(FEED_AMIGO)  # nossa loja primeiro: é venda nossa, não comissão
    vistos: set[str] = set()

    def item_presente(p: dict) -> str:
        return (f"<item><title>{e(cortar(p['titulo'], 100))}</title><link>{e(p['link'])}</link>"
                f'<guid isPermaLink="false">{p["guid"]}</guid><pubDate>{format_datetime(agora)}</pubDate>'
                f"<description>{e(p['desc'][:480])}</description>"
                f'<enclosure url="{e(p["foto"], quote=True)}" type="image/jpeg" length="0"/>'
                f'<media:content url="{e(p["foto"], quote=True)}" medium="image"/></item>')
    while len(itens) < FEED_MAX and (any(f[2] for f in filas) or presentes):
        if presentes and (len(itens) % 3 == 2 or not any(f[2] for f in filas)):  # 1 presente a cada 3 itens
            p = presentes.pop(0)
            if p["guid"] not in vistos:
                vistos.add(p["guid"])
                itens.append(item_presente(p))
            continue
        if not filas:
            break
        slug, titulo, ofs = filas[i % len(filas)]
        i += 1
        if not ofs:
            continue
        o = ofs.pop(0)
        if not o.get("f") or _ancora(o) in vistos:
            continue
        vistos.add(_ancora(o))
        link = f"{SITE_URL}/{slug}/#{_ancora(o)}"
        de = f" (de {o['a']})" if o.get("a") else ""
        selo = f" · {int(o['d'])}% OFF" if o.get("d") else ""
        # 15/11 05h40 (Claude): de 1/11 a 24/12 o Pinterest é busca de presente; a palavra entra na descrição do pin
        natal = " Ideia de presente de Natal." if (agora.month == 11 or (agora.month == 12 and agora.day <= 24)) else ""
        desc = (f"{o['t']}: por {o.get('p', '')}{de}{selo} na {o.get('l') or 'loja'}. "
                f"{titulo.replace(' hoje', '')} da Bella Lucce, com o preço conferido.{natal}")
        itens.append(f"<item><title>{e(cortar(o['t'], 100))}</title><link>{e(link)}</link>"
                     f'<guid isPermaLink="false">{_ancora(o)}</guid><pubDate>{format_datetime(agora)}</pubDate>'
                     f"<description>{e(desc[:480])}</description>"
                     f'<enclosure url="{e(o["f"], quote=True)}" type="image/jpeg" length="0"/>'
                     f'<media:content url="{e(o["f"], quote=True)}" medium="image"/></item>')
    return ('<?xml version="1.0" encoding="UTF-8"?><rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/">'
            f"<channel><title>Bella Lucce: promoções de beleza hoje</title><link>{SITE_URL}/</link>"
            "<description>Achadinhos de perfume, maquiagem, skincare e cabelo com o preço conferido.</description>"
            f"<language>pt-BR</language><lastBuildDate>{format_datetime(agora)}</lastBuildDate>{''.join(itens)}"
            "</channel></rss>")


def _preco_num(txt: str) -> float | None:
    """'R$ 1.212,66' → 1212.66; sem número → None."""
    m = re.search(r"(\d{1,3}(?:\.\d{3})*|\d+)(?:,(\d{1,2}))?", str(txt or ""))
    if not m:
        return None
    return float(m.group(1).replace(".", "") + "." + (m.group(2) or "0"))


def _dados_estruturados(url: str, titulo: str, desc: str, ofs: list[dict], agora: datetime) -> str:
    """15/11 02h45 (Claude): JSON-LD da página de categoria, o formato que o Google e o Bing leem para entender a
    página (trilha Início › categoria e a lista de ofertas com preço em reais). Não muda nada do que aparece na tela."""
    itens = []
    for i, o in enumerate(ofs, 1):
        prod: dict = {"@type": "Product", "name": o["t"]}
        if o.get("f"):
            prod["image"] = o["f"]
        preco = _preco_num(o.get("p"))
        if preco:
            prod["offers"] = {"@type": "Offer", "price": f"{preco:.2f}", "priceCurrency": "BRL", "url": o["u"],
                              "availability": "https://schema.org/InStock",
                              **({"seller": {"@type": "Organization", "name": o["l"]}} if o.get("l") else {})}
        itens.append({"@type": "ListItem", "position": i, "item": prod})
    nome = titulo.replace(" hoje", "")
    grafo = {"@context": "https://schema.org", "@graph": [
        {"@type": "CollectionPage", "@id": url, "url": url, "name": titulo, "description": desc, "inLanguage": "pt-BR",
         "dateModified": agora.isoformat(timespec="minutes"),
         "isPartOf": {"@type": "WebSite", "name": "Bella Lucce", "url": f"{SITE_URL}/"},
         "mainEntity": {"@type": "ItemList", "numberOfItems": len(itens), "itemListElement": itens}},
        {"@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Início", "item": f"{SITE_URL}/"},
            {"@type": "ListItem", "position": 2, "name": nome, "item": url}]}]}
    txt = json.dumps(grafo, ensure_ascii=False, separators=(",", ":"))
    txt = txt.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return f'<script type="application/ld+json">{txt}</script>'


def paginas_categoria(dados: list[dict], grupo: str | None = None) -> dict:
    """Grava SITE/<slug>/index.html para cada categoria com ofertas suficientes. Devolve {aba: n_ofertas}.
    Categoria sem o mínimo não ganha página. Nada é apagado: a nuvem monta o site do zero a cada rodada, então
    categoria que caiu abaixo do mínimo simplesmente não vai para o _site nem para o sitemap."""
    e = _html.escape
    feitas: dict[str, int] = {}
    para_feed: dict[str, tuple[str, list[dict]]] = {}
    PAGINAS_FEITAS.clear()
    FEED_NOSSA.clear()
    agora = datetime.now(timezone(timedelta(hours=-3)))
    hoje, hora = agora.strftime("%d/%m/%Y"), agora.strftime("%H:%M")
    por_aba = {k: [o for o in dados if o.get("k") == k and o.get("u")] for k in PAGINAS_CATEGORIA}
    # 15/11 03h35 (Claude): também por loja (/promocao-shopee-beleza/ …): "promoção Shopee hoje" é busca grande
    # só beleza (o título diz "beleza": tênis e bolsa da mesma loja ficam nas páginas deles)
    por_aba.update({"loja:" + l: [o for o in dados if o.get("l") == l and o.get("u") and o.get("k") in BELEZA_LOJA]
                    for l in PAGINAS_LOJA})
    # 15/11 05h15 (Claude): presentes de Natal (para ela / para ele / até R$ 50), mesma página, filtro próprio
    por_aba.update({"esp:" + k: [o for o in dados if o.get("u") and filtro(o)]
                    for k, (_, _, _, filtro) in PAGINAS_PRESENTE.items()})
    natal = epoca_de_natal(agora)
    paginas = {**PAGINAS_CATEGORIA, **{"loja:" + l: v for l, v in PAGINAS_LOJA.items()},
               **{"esp:" + k: v[:3] if natal else (v[0], *PRESENTE_SEM_DATA[k]) for k, v in PAGINAS_PRESENTE.items()}}
    com_pagina = [k for k, v in por_aba.items() if len(v) >= PAGINA_CAT_MIN or (not natal and k.startswith("esp:"))]
    no_menu = [k for k in com_pagina if natal or not k.startswith("esp:")]
    for k, (slug, titulo, assunto) in paginas.items():
        pasta = SITE / slug
        # 15/11 07h05 (Claude): nas de presente, o que se dá de presente (kit, estojo, perfume) vem antes do desconto
        cara_de_presente = (lambda o: bool(_CARA_DE_PRESENTE.search(str(o.get("t") or "")))) if k.startswith("esp:") \
            else (lambda o: False)
        ofs = sorted(por_aba[k], key=lambda o: (not cara_de_presente(o), -(o.get("d") or 0),
                                                -(o.get("b") or 0)))[:PAGINA_CAT_MAX]
        if k not in com_pagina:
            continue
        lojas = sorted({o["l"] for o in ofs if o.get("l")})
        maior = max((int(o.get("d") or 0) for o in ofs), default=0)
        inicio, conferido = f"{len(ofs)} {titulo[0].lower() + titulo[1:]}: {assunto}.", f"Preço conferido em {hoje}."
        em_lojas = f" em {', '.join(lojas[:4])}" if lojas and not k.startswith(("loja:", "esp:")) else ""
        desc = f"{inicio} Até {maior}% OFF{em_lojas}. {conferido}"
        if len(desc) > SEO_DESC:   # 31/12: primeiro saem os nomes das lojas, depois o "Até X% OFF"
            desc = f"{inicio} Até {maior}% OFF. {conferido}"
        if len(desc) > SEO_DESC:
            desc = seo_descricao(inicio, conferido)
        aba = f"{titulo} ({hoje[:5]}) | Bella Lucce"
        if len(aba) > SEO_TITULO:
            aba = f"{titulo} | Bella Lucce"
        outras = "".join(f'<a class="oce" href="../{paginas[x][0]}/">{e(paginas[x][1].replace(" hoje", ""))}</a>'
                         for x in no_menu if x != k)
        if natal and (SITE / "amigo-secreto" / "index.html").exists():  # 15/11 (Claude): época de amigo secreto, link interno
            outras += '<a class="oce" href="../amigo-secreto/">Amigo secreto: presentes até R$ 30, 50 e 80</a>'
            outras += '<a class="oce" href="../sorteio-amigo-secreto/">Sorteio de amigo secreto grátis</a>'  # 15/11 08h55
        # 15/11 06h40 (Claude): pela /grupo/ com a origem (b-<página>), como a /amigo-secreto/ (?de=as): a /grupo/ conta
        # a visita e o toque no convite por origem, então dá para ver qual página da busca traz gente para o grupo
        entrar = (f'<a class="entrar" href="../grupo/?de={e(("b-" + slug)[:24], quote=True)}">'
                  f'Receber no WhatsApp · grupo grátis</a>' if grupo else "")
        cartoes = "".join(_cartao_estatico(o, i) for i, o in enumerate(ofs))
        nossa = _faixa_nossa_loja(e, slug) if slug in PAGINAS_COM_NOSSA_LOJA else ""
        meio = _faixa_nossa_loja(e) if slug in PAGINAS_NOSSA_LOJA_NO_MEIO else ""   # sem slug: não mexe no feed
        if meio:   # ocupa a largura toda da grade; "dense" não deixa buraco antes dela
            cartoes = ("".join(_cartao_estatico(o, i) for i, o in enumerate(ofs[:NOSSA_LOJA_DEPOIS_DE]))
                       + '<style>main{grid-auto-flow:dense}</style><div style="grid-column:1/-1;min-width:0;margin:0 -16px">'
                       + meio + "</div>"
                       + "".join(_cartao_estatico(o, i) for i, o in enumerate(ofs) if i >= NOSSA_LOJA_DEPOIS_DE))
        url = f"{SITE_URL}/{slug}/"
        # 15/11 (Claude): o mesmo "Mandar no WhatsApp" da /amigo-secreto/ (boca a boca de quem chega pela busca)
        from urllib.parse import quote
        zap = "https://wa.me/?text=" + quote(f"{titulo} 💄 {url}?de=zap-{slug}", safe="")
        entrar += (f'<a class="oce" href="{e(zap, quote=True)}" target="_blank" rel="noopener">'
                   f'Mandar esta lista no WhatsApp</a>')
        # 15/11 03h25 (Claude): prévia do link (WhatsApp, Facebook, Pinterest) com a foto da melhor oferta, não o logo
        capa = next((o for o in ofs if str(o.get("f") or "").startswith("https://")), None)
        foto_previa = capa["f"] if capa else f"{SITE_URL}/logo.png"
        alt_previa = capa["t"][:100] if capa else "Bella Lucce"
        pagina = f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'self'; img-src 'self' https: data:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; script-src 'self' 'unsafe-inline' https://gc.zgo.at; connect-src 'self' https://bellalucce.goatcounter.com; object-src 'none'; base-uri 'none'; form-action 'none'"><meta name="referrer" content="strict-origin-when-cross-origin">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(aba)}</title>
<link href="https://fonts.googleapis.com/css2?family=Cormorant+Garamond:ital,wght@0,500;0,600;0,700;1,500;1,600&family=Josefin+Sans:wght@300;400;600;700&display=swap" rel="stylesheet">
<link rel="icon" href="../favicon.png"><link rel="canonical" href="{url}">
<link rel="alternate" type="application/rss+xml" title="Bella Lucce: promoções de beleza hoje" href="{SITE_URL}/feed.xml">
<meta property="og:title" content="{e(titulo, quote=True)} | Bella Lucce"><meta property="og:type" content="website">
<meta property="og:url" content="{url}"><meta property="og:image" content="{e(foto_previa, quote=True)}">
<meta property="og:image:alt" content="{e(alt_previa, quote=True)}"><meta property="og:site_name" content="Bella Lucce"><meta property="og:locale" content="pt_BR">
<meta name="twitter:card" content="summary_large_image"><meta name="twitter:image" content="{e(foto_previa, quote=True)}">
<meta name="description" content="{e(desc, quote=True)}"><meta property="og:description" content="{e(desc, quote=True)}">
{_dados_estruturados(url, titulo, desc, ofs, agora)}
<style>
{SITE_CSS}
.outras{{display:flex;flex-wrap:wrap;gap:8px;justify-content:center;max-width:760px;margin:0 auto 26px;padding:0 16px}}.outras .oce{{width:auto;font-size:11px;padding:10px 12px 8px}}
.migalha{{font-size:11px;letter-spacing:.12em;text-transform:uppercase;text-align:center;margin:14px 0 0}}.migalha a{{color:var(--car2)}}
.nossa{{max-width:1240px;margin:0 auto}}.trilho{{display:grid;grid-auto-flow:column;grid-auto-columns:minmax(150px,175px);gap:14px;overflow-x:auto;padding:0 16px 14px}}.nossa .btn{{background:var(--car2)}}
</style></head><body>
<header class="hero"><a href="../"><img class="logo" src="../logo.png" alt="Bella Lucce"></a><p class="sobre">Bella Lucce · curadoria de beleza e moda</p><h1>{e(titulo)}</h1><div class="orn">✦</div><p class="lead">{len(ofs)} ofertas de {e(assunto)}, das lojas que você já conhece, com o preço conferido e desconto de verdade. Atualizado em {hoje} às {hora}.</p><div class="acoes">{entrar}<a class="oce" href="../">Ver todas as ofertas de hoje</a></div></header>
{nossa}<h2 class="sec">{e(titulo.replace(" hoje", ""))} <i>{hoje[:5]}</i></h2>
<main>{cartoes}</main>
<nav class="outras" aria-label="Outras categorias">{outras}</nav>
<p class="migalha"><a href="../">Início</a> · {e(titulo.replace(" hoje", ""))}</p>
<footer>Preços e cupons podem mudar a qualquer momento (conferidos na data da oferta).</footer>
{CONTADOR_LIMPO}{CONTADOR_SITE}
</body></html>"""
        pasta.mkdir(parents=True, exist_ok=True)
        (pasta / "index.html").write_text(pagina, encoding="utf-8")
        if k in no_menu:
            PAGINAS_FEITAS.append((slug, titulo))
        if k.startswith(("loja:", "esp:")):  # loja e presente repetem ofertas das categorias: fora do feed e da contagem
            continue
        feitas[k] = len(ofs)
        para_feed[slug] = (titulo, ofs)
    if para_feed:
        (SITE / "feed.xml").write_text(feed_rss(para_feed, agora), encoding="utf-8")
    return feitas


# ---------------- área Océane do site (/oceane/) ----------------
# 09/10 (dona: "no site a gente podia criar uma área só da Océane, porque agora eu tenho um cupom"): página só com as
# ofertas da Océane que estão valendo (fonte oceane_afiliados, preço OFICIAL visto há até OCEANE_VALIDADE_H h), Por
# ≤ R$ 90 primeiro (pedido da dona), De/Por da própria loja e o NOSSO link (utmi_pc=BELLALUCCE); no topo o cupom
# BELLALUCCE (10% OFF) com botão de copiar. Fora: Mariana Saad (fora do programa e do robots.txt), validade próxima e
# a linha infantil/teen 4YOU. Regras da marca: sem promessa de resultado, nunca em mídia paga, preço só o oficial.
OCEANE_CUPOM_SITE = "BELLALUCCE"
OCEANE_PRIORIDADE_SITE = 90.0  # = integracoes/oceane.PRECO_PRIORIDADE (a nuvem não tem o pacote integracoes)
OCEANE_FORA_SITE = re.compile(r"(?i)4\s*-?\s*you\b|\bsaad\b|mariana[\s-]*saad|infantil|\bkids?\b|crian[çc]as?|\bbaby\b|"
                              r"\bbeb[êe]s?\b|validade|vencimento")
OCEANE_JS = """<script>
document.querySelectorAll('[data-copiar]').forEach(function (b) {
  b.onclick = function () {
    var c = b.getAttribute('data-copiar'), ok = function () { b.textContent = 'Cupom copiado ✓'; };
    var velho = function () {
      var t = document.createElement('textarea'); t.value = c; document.body.appendChild(t); t.select();
      try { document.execCommand('copy'); ok(); } catch (e) { b.textContent = c; }
      t.remove();
    };
    if (navigator.clipboard) { navigator.clipboard.writeText(c).then(ok, velho); } else { velho(); }
  };
});
</script>"""


def ofertas_oceane(agora: datetime | None = None) -> list[dict]:
    """Ofertas da Océane valendo AGORA para a área do site, já na ordem: Por ≤ R$ 90 primeiro, depois maior desconto."""
    _tabela()
    agora = agora or datetime.now()
    limite = (agora - timedelta(hours=OCEANE_VALIDADE_H)).isoformat(sep=" ", timespec="seconds")
    out = []
    for o in db.consultar("SELECT * FROM ofertas WHERE fonte = 'oceane_afiliados' AND aprovada = 1 "
                          "AND link_loja IS NOT NULL AND atualizado_em >= ?", (limite,)):
        s = sinais_de(o)
        txt = " ".join(str(x or "") for x in (o.get("titulo"), o.get("link_loja"), o.get("foto"), s.get("nome_loja"),
                                              s.get("categoria")))
        if s.get("fora") or OCEANE_FORA_SITE.search(txt) or validade_na_foto(o) or vencendo(o.get("titulo") or ""):
            continue
        por, de = o.get("preco") or 0, o.get("preco_antigo") or 0
        link = link_afiliado(o["link_loja"]) or ""
        if not (por > 0 and de > por and o.get("foto") and f"utmi_pc={OCEANE_UTMI}" in link):
            continue
        out.append({**o, "_link": link})
    out.sort(key=lambda o: (o["preco"] > OCEANE_PRIORIDADE_SITE, -(o.get("desconto") or 0), o["preco"]))
    return out


def pagina_oceane(agora: datetime | None = None) -> str:
    """Gera SITE/oceane/index.html (a nuvem copia para /oceane/). Sem oferta valendo, a página fica só com o cupom."""
    agora = agora or datetime.now()
    ofs = ofertas_oceane(agora)
    e = _html.escape

    def card(o: dict) -> str:
        t = cortar(limpar_titulo(o["titulo"]), 90)
        selo = f'<span class="selo">-{int(o["desconto"])}%</span>' if o.get("desconto") else ""
        return (f'<a class="card" href="{e(o["_link"])}" target="_blank" rel="nofollow sponsored noopener">'
                f'<div class="img"><img loading="lazy" decoding="async" width="300" height="300" src="{e(o["foto"])}" '
                f'alt="{e(t)}">{selo}</div><div class="loja">Océane · loja oficial</div><div class="tit">{e(t)}</div>'
                f'<div class="preco"><s>De {_brl(o["preco_antigo"])}</s><b>Por {_brl(o["preco"])}</b></div>'
                f'<div class="btn">Ver na Océane</div></a>')

    ate = [o for o in ofs if o["preco"] <= OCEANE_PRIORIDADE_SITE]
    acima = [o for o in ofs if o["preco"] > OCEANE_PRIORIDADE_SITE]
    blocos = ""
    if ate:
        blocos += f'<h2 class="sec">Até R$ 90 <i>{len(ate)}</i></h2><main>{"".join(card(o) for o in ate)}</main>'
    if acima:
        blocos += f'<h2 class="sec">Mais ofertas da Océane <i>{len(acima)}</i></h2><main>{"".join(card(o) for o in acima)}</main>'
    if not ofs:
        blocos = ('<p class="vazio">As ofertas da Océane entram aqui toda manhã, com o preço da loja oficial. '
                  'O cupom já vale no site da Océane 👇</p>')
    visto = max((str(o.get("atualizado_em") or "") for o in ofs), default="")
    conferido = (f" · preços da loja conferidos às {visto[11:16]} de {visto[8:10]}/{visto[5:7]}" if len(visto) >= 16
                 else "")
    loja = f"https://www.oceane.com.br/?utmi_pc={OCEANE_UTMI}"
    pagina = f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'self'; img-src 'self' https: data:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; script-src 'self' 'unsafe-inline' https://gc.zgo.at; connect-src 'self' https://bellalucce.goatcounter.com; object-src 'none'; base-uri 'none'; form-action 'none'"><meta name="referrer" content="strict-origin-when-cross-origin">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Área Océane · cupom BELLALUCCE 10% OFF · Bella Lucce</title>
<link href="https://fonts.googleapis.com/css2?family=Cormorant+Garamond:ital,wght@0,500;0,600;0,700;1,500;1,600&family=Josefin+Sans:wght@300;400;600;700&display=swap" rel="stylesheet">
<link rel="icon" href="../favicon.png"><meta property="og:image" content="https://bellalucce.github.io/logo.png">
<link rel="canonical" href="{SITE_URL}/oceane/">
<meta property="og:title" content="Área Océane · cupom BELLALUCCE 10% OFF"><meta property="og:type" content="website">
<meta name="description" content="Ofertas da loja oficial da Océane (maquiagem, skincare e cabelo) e o cupom BELLALUCCE: 10% OFF no site da Océane.">
<style>
{SITE_CSS}
.voltar{{display:inline-block;margin:14px 16px 0;color:var(--car2);font-weight:600;text-decoration:none;font-size:11.5px;letter-spacing:.16em;text-transform:uppercase}}
.hero{{padding-top:16px}}
.cupom{{position:relative;max-width:460px;margin:24px auto 6px;background:#fff;color:var(--choc);border:1px solid var(--ouro);border-radius:3px;padding:20px 18px 18px;text-align:center;box-shadow:0 0 0 5px var(--papel),0 0 0 6px var(--ouro),0 14px 30px #3B211626}}
.cupom b{{display:block;font-family:'Cormorant Garamond',Georgia,serif;font-size:27px;color:var(--choc);line-height:1.15}}.cupom small{{display:block;font-size:12px;color:var(--cacau);margin-top:8px}}
.cupom button{{margin-top:14px;border:0;background:var(--choc);color:var(--creme);font-weight:600;border-radius:2px;padding:13px 22px 11px;font-size:12px;letter-spacing:.16em;text-transform:uppercase;font-family:inherit;cursor:pointer}}
.cupom a{{display:inline-block;margin:12px 0 0 10px;color:var(--car2);font-weight:600;font-size:13px}}
.preco s{{display:block}}
.vazio{{text-align:center;padding:20px 16px;font-size:15px;color:var(--cacau)}}
</style></head><body>
<a class="voltar" href="../">← Todas as ofertas</a>
<header class="hero"><img class="logo" src="../logo.png" alt="Bella Lucce"><p class="sobre">Bella Lucce</p><h1>Área <em>Océane</em></h1><div class="orn">✦</div><p class="lead">Maquiagem, skincare e cabelo da loja oficial da Océane · atualizado {agora:%d/%m %H:%M}{conferido}</p></header>
<section class="cupom"><b>Cupom {OCEANE_CUPOM_SITE}: 10% OFF no site da Océane</b><small>Copie e cole o cupom no carrinho do site da Océane.</small><button type="button" data-copiar="{OCEANE_CUPOM_SITE}">Copiar cupom</button><a href="{e(loja)}" target="_blank" rel="nofollow sponsored noopener">Ir para a Océane →</a></section>
{blocos}
<footer>Preços da loja oficial; podem mudar a qualquer momento — confira no site antes de comprar.</footer>
{OCEANE_JS}
{CONTADOR_LIMPO}{CONTADOR_SITE}
</body></html>"""
    pasta = SITE / "oceane"
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / "index.html").write_text(pagina, encoding="utf-8")
    return str(pasta / "index.html")


# ---------------- lista de amigo secreto (/amigo-secreto/) ----------------
# 31/10 (estratégia E3 aprovada, cerebro/10-Mercado/2026-10-31-Estrategia-compradoras-grupo.md): lista que as membros
# encaminham ao grupo do amigo secreto da família ou da firma. 3 faixas (até R$ 30, 50 e 80); em cada uma vêm primeiro os
# NOSSOS kits/produtos (preço escrito em config/midia.json ou promoção valendo — o PC leva em radar/config/amigo_secreto.json)
# e depois marca conhecida da Shopee com preço visto nas últimas AS_HORAS h e o NOSSO link de afiliada. Montada a cada
# vitrine() (nuvem, ~20 min), nunca estática. No fim, o botão do grupo (/grupo/?de=as, que conta "clique-grupo-as").
AS_FAIXAS = [(30.0, "Até R$ 30", "presentinho"), (50.0, "Até R$ 50", "de R$ 30 a R$ 50"),
             (80.0, "Até R$ 80", "de R$ 50 a R$ 80")]
AS_HORAS = 30
AS_POR_FAIXA = 4
AS_COREANO = re.compile(r"(?i)(?<!\w)(?:celimax|beauty of joseon|skin1004|medicube|anua|cosrx|tirtir|torriden|round lab|"
                        r"laneige|some by mi|biodance|numbuzin|rom&nd|peripera|arencia|innisfree|missha|axis-?y)(?!\w)")
# presente de amigo secreto: nada de farmácia/tratamento/tamanho de salão
AS_FORA = re.compile(r"(?i)prot(?:etor|\.)\s*solar|fotoprotet|\bfps|acidificante|"
                     # tamanho com variação ("30ml,50ml,100ml", "10ml [mini] / 30ml"): o preço é o do menor — na lista
                     # de presente ia parecer o do maior
                     r"\d\s?ml\s*(?:\[[^\]]*\]\s*)?(?:[/,]\s*|\s+)\d+\s?ml|"
                     r"ureadin|antiqueda|anticaspa|absorvente|antitranspirante|desodorante (?:aerosol|roll|antitransp)|\brefil\b|\b(?:500|1000)\s?(?:ml|g)\b|"
                     r"\b1\s?(?:kg|l|litro)\b|caspa|calos|unha encravada|hemorr|íntim|intim")
AS_JS = CONTADOR_LIMPO + """<script>
/* contador grátis (GoatCounter, sem cookie): visita por origem (?de=) e toque em cada item/botão — sem dado pessoal */
(function () {
  var de = "";
  try { de = (new URLSearchParams(location.search).get("de") || "").replace(/[^a-z0-9_-]/gi, "").slice(0, 24); } catch (e) {}
  window.goatcounter = { path: function () { return "/amigo-secreto/" + (de ? "?de=" + de : ""); } };
  document.addEventListener("click", function (ev) {
    try {
      var a = ev.target && ev.target.closest ? ev.target.closest("a[data-c]") : null;
      if (!a || !window.goatcounter || !window.goatcounter.count) return;
      var c = a.getAttribute("data-c");
      window.goatcounter.count({ path: "as-" + c + (de ? "-" + de : ""), title: "Amigo secreto: " + c, event: true });
    } catch (e) {}
  }, true);
})();
</script>"""


def _as_valor(txt: str) -> float:
    """Menor preço escrito no texto ("Kit 2 R$ 18,90 · Kit 3 R$ 24,90" → 18.9; "R$ 14,90 na Shopee (de R$ 24,90)" → 14.9)."""
    vals = [_num_brl(m) for m in re.findall(r"R\$\s?\d[\d.]*,\d\d", str(txt or ""))]
    return min((v for v in vals if v > 0), default=0.0)


# 10/11 23h55 (Claude; dona 05/11: "tá aparecendo um produto que já tá esgotado"): anúncio com estoque 0 NA SHOPEE não
# é anunciado pelo Hermes, mesmo com as peças na gaveta. O Kit 4 itens (58220136127) estava na página de Amigo Secreto
# do site com o anúncio esgotado. Fonte: a leitura mais nova de dados/loja/estoque_shopee_central_*.json (tela Meus
# produtos da Central). Leitura com mais de ESGOTADO_VALE_DIAS dias não vale: na dúvida, anuncia (como era antes).
ESGOTADO_VALE_DIAS = 3
_ITEM_SHOPEE = re.compile(r"shopee\.com\.br/product/\d+/(\d+)")


def esgotados_na_shopee(agora: datetime | None = None, pasta: Path | None = None) -> set[str]:
    """IDs de anúncio da Shopee marcados como esgotados na leitura mais nova da Central (vazio se não há leitura, se
    ela está velha ou quebrada)."""
    agora = agora or datetime.now()
    pasta = pasta or (config.DADOS / "loja")
    try:
        arq = max(pasta.glob("estoque_shopee_central_*.json"), key=lambda p: p.name)
        d = json.loads(arq.read_text(encoding="utf-8"))
        quando = datetime.fromisoformat(str(d.get("quando")).replace(" ", "T"))
    except (OSError, ValueError, TypeError):
        return set()
    if not timedelta(0) <= agora - quando <= timedelta(days=ESGOTADO_VALE_DIAS):
        return set()
    return {str(i.get("id")) for i in d.get("itens") or [] if i.get("esgotado") is True}


def esgotado_na_shopee(links, esgotados: set[str]) -> bool:
    """PURA. `links` = um link ou o dicionário {canal: link} do produto/kit. Link curto (s.shopee) não dá para saber."""
    if not esgotados:
        return False
    urls = links.values() if isinstance(links, dict) else [links]
    return any((m := _ITEM_SHOPEE.search(str(u or ""))) and m.group(1) in esgotados for u in urls)


def kits_amigo_secreto(pasta=None, agora: datetime | None = None) -> list[dict]:
    """PC (precisa de config/midia.json e do estoque do Hermes): os NOSSOS itens da lista, kits primeiro →
    [{chave, nome, preco, valor, link, foto, kit}]. Só Shopee, com estoque, foto e preço que já está escrito (kit) ou a
    promoção valendo (produto); nada acima do teto da última faixa. `pasta` = repositório do site: grava as fotos
    reduzidas em loja/as_<chave>.jpg (a nuvem copia loja/ inteira)."""
    from vendas import midia
    agora = agora or datetime.now()
    cfg = json.loads((config.CONFIG / "midia.json").read_text(encoding="utf-8"))
    prods = cfg.get("produtos") or {}
    itens_est = _estoque_itens()

    def tem(prefixos: list) -> bool:
        return bool(itens_est) and all(any(i["sku"].startswith(p) and i["qtd"] > 0 for i in itens_est) for p in prefixos)

    kits, avulsos, vistos = [], [], set()

    def por(chave: str, nome: str, preco: str, link: str, foto: str, kit: bool) -> None:
        valor = _as_valor(preco)
        loja_ok = "shopee" in link or "mercadolivre.com.br" in link   # 24/11: kit do ML também (Shopee em férias)
        # 29/11 (Claude): o mesmo kit vinha do foco ("item:kit_n1") e dos kits do grupo ("kit:n1") com o MESMO link, e a
        # página mostrava os kits N1-N5 duas vezes; agora o link também conta como repetido
        if chave in vistos or link in vistos or not (link and loja_ok and foto and 0 < valor <= AS_FAIXAS[-1][0]):
            return
        if not (config.RAIZ / foto).is_file():
            return
        vistos.update((chave, link))
        (kits if kit else avulsos).append({"chave": chave, "nome": re.sub(r"\s*\((?:[^()]*Shopee[^()]*)\)\s*$", "", nome),
                                           "preco": re.sub(r"\s*\(Shopee\)\s*$", "", preco).strip(), "valor": valor,
                                           "link": link, "foto": foto, "kit": kit})

    # 24/11 10h49 (Claude; dona 00h48 "crie os kits bonitinhos de amigo secreto no ml"): a página /amigo-secreto/ só
    # levava itens nossos da Shopee, que está em férias desde 17/11; os 3 kits de amigo secreto do ML (R$ 29,90) não
    # apareciam. Entram primeiro os kits do ML do grupo (mesmas travas: estoque, foto, até "grupo_ate"); em férias, os
    # itens da Shopee saem (o link leva a uma loja fechada).
    from vendas import loja_ferias
    ferias = bool(loja_ferias.em_ferias())

    def _kits_ml_do_amigo() -> None:
        try:
            for chave, k in kits_ml_do_grupo(cfg, agora):
                por(chave, k["nome"], k["preco"], k["links"]["Mercado Livre"], k["foto"], True)
        except Exception:  # noqa: BLE001 — falha no estoque do ML não derruba a lista
            pass
    if ferias:
        _kits_ml_do_amigo()
        return _as_fotos(kits, pasta)
    # 24/11 11h35 (Claude; dona 11h28 "volta tudo jogando pra Shopee"): com a Shopee vendendo, os itens da Shopee vão na
    # frente e os kits de amigo secreto do ML entram depois dos kits da Shopee (cada anúncio com o seu estoque)
    esg = esgotados_na_shopee(agora)  # 10/11: anúncio esgotado na Shopee não vai para o site
    if foco := foco_loja(agora, cfg):  # itens do foco já trazem o link CURTO oficial da Shopee
        for chave, p, ok in itens_do_foco(cfg, foco):
            # 18/12: o foco também respeita o esgotado (kit esgotado continuava na lista do amigo secreto)
            if ok and not esgotado_na_shopee(p.get("links") or {}, esg):
                link = next((u for u in (p.get("links") or {}).values() if "shopee" in u), "")
                # 23/12 (caminho da compra): o item "item:..." ia com o preço escrito à mão (gloss Gold a R$ 19,25 com a loja
                # a R$ 17,90); agora vale o da última leitura da Shopee, como na /nossa-loja/
                preco = preco_loja_site(prods[chave] if chave in prods else p, agora)
                por(chave, p.get("nome", chave), preco, link, p.get("foto", ""), chave.startswith("item:"))
    for k in cfg.get("kits_grupo") or []:  # kit do Leve Mais por Menos com anúncio e preço próprios
        if (k.get("ativo") and k.get("preco") and tem(k.get("estoque") or [])
                and not esgotado_na_shopee(k.get("links") or {}, esg)):
            por(f"kit:{k.get('id')}", k["nome"], k["preco"], (k.get("links") or {}).get("Shopee", ""), k.get("foto", ""), True)
    for sku, p in prods.items():  # produto avulso só com a promoção da Shopee valendo
        if promo_valendo(p, agora) and midia.tem_estoque(sku) and not esgotado_na_shopee(p.get("links") or {}, esg):
            por(sku, p["nome"], preco_loja_site(p, agora), (p.get("links") or {}).get("Shopee", ""),
                p.get("foto_grupo") or p.get("foto", ""), False)
    _kits_ml_do_amigo()
    return _as_fotos(kits + avulsos, pasta)


def _foto_no_site(fonte, destino) -> None:
    """24/12: grava a foto reduzida no site quando o CONTEÚDO muda. Por data, trocar para um cartão mais velho deixava o
    anterior no ar (até com cor zerada). Igual: não regrava, e o site não reenvia à toa."""
    import io
    from PIL import Image
    im = Image.open(fonte).convert("RGB")
    im.thumbnail((500, 500))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=85)
    if not destino.exists() or destino.read_bytes() != b.getvalue():
        destino.write_bytes(b.getvalue())


def _as_fotos(out: list[dict], pasta=None) -> list[dict]:
    """Grava as fotos reduzidas em <pasta>/loja/as_<chave>.jpg e troca o caminho (sem pasta: devolve como veio)."""
    if pasta is not None:
        from PIL import Image
        (pasta / "loja").mkdir(exist_ok=True)
        for it in out:
            nome_arq = "as_" + re.sub(r"\W+", "_", it["chave"])
            fonte, destino = config.RAIZ / it["foto"], pasta / "loja" / f"{nome_arq}.jpg"
            _foto_no_site(fonte, destino)
            it["foto"] = f"loja/{nome_arq}.jpg"
    return out


def _link_shopee_nosso(o: dict) -> str:
    """O NOSSO link de afiliada da Shopee (curto da Open API ou an_redir com o nosso id) — senão ""."""
    u = link_afiliado(o.get("link_loja")) or ""
    return u if re.match(r"https://s\.shopee\.com\.br/\w+$", u) or "affiliate_id=" in u else ""


def ofertas_amigo_secreto(ofs: list[dict], agora: datetime | None = None) -> dict[float, list[dict]]:
    """Itens do radar por faixa {teto: [ofertas]}: Shopee, marca conhecida, preço visto nas últimas AS_HORAS h, NOSSO link,
    1 por marca na lista toda, 2 por tipo por faixa, AS_POR_FAIXA por faixa. `ofs` = selecionar_vitrine() (já com as
    travas do site: nicho, bonito, foto ≥ 600 px, "de" crível)."""
    agora = agora or datetime.now()
    limite = (agora - timedelta(hours=AS_HORAS)).isoformat(sep=" ", timespec="seconds")
    cand = []
    for o in ofs:
        t, preco = o.get("titulo") or "", o.get("preco") or 0
        if not (0 < preco <= AS_FAIXAS[-1][0] and str(o.get("atualizado_em") or "") >= limite and o.get("foto")
                and "shopee.com.br" in str(o.get("link_loja") or "") and o.get("fonte") != "oceane_afiliados"):
            continue
        if not (marca_conhecida(o) or MARCA_BONITA.search(t) or GRIFE_ACERVO.search(t)) or _FAIXA_RUIM.search(t) \
                or AS_FORA.search(t) or de_inflado(o):
            continue
        # 31/10: presente tem que ser original — grife, coreano ou desconto ≥ 45% só da loja oficial da marca (a 1ª versão
        # trouxe Laneige 15 ml a R$ 19,99 e "Kit Boca Rosa base + máscara" a R$ 25,99, ambos de revendedora)
        de = o.get("preco_antigo") or 0
        desc = o.get("desconto") or (round(100 * (1 - preco / de)) if de > preco else 0)
        if (LUXO.search(t) or AS_COREANO.search(t) or desc >= 45) and not loja_oficial_da_marca(o):
            continue
        if link := _link_shopee_nosso(o):
            cand.append({**o, "_link": link})
    cand.sort(key=lambda o: -(o["_rank"] if "_rank" in o else (o.get("score") or 0) + pontos_beleza(o)))
    out: dict[float, list[dict]] = {teto: [] for teto, _, _ in AS_FAIXAS}
    marcas, tipos, toks = set(), {}, []
    for o in cand:
        teto = next(t for t, _, _ in AS_FAIXAS if o["preco"] <= t)
        if len(out[teto]) >= AS_POR_FAIXA:
            continue
        mb = MARCA_BONITA.search(o["titulo"])
        marca = marca_site(o["titulo"]) or (re.sub(r"\W+", "", _sem_acento(mb.group(0).lower())) if mb else None)
        tipo, tk = tipo_site(o), _tokens_de_produto(o["titulo"])
        if (marca and marca in marcas) or (tipo and tipos.get((teto, tipo), 0) >= 2) or any(_mesmo_produto(tk, t2) for t2 in toks):
            continue
        out[teto].append(o)
        toks.append(tk)
        if marca:
            marcas.add(marca)
        if tipo:
            tipos[(teto, tipo)] = tipos.get((teto, tipo), 0) + 1
    return out


def pagina_amigo_secreto(ofs: list[dict] | None = None, agora: datetime | None = None) -> str:
    """Gera SITE/amigo-secreto/index.html (a nuvem copia para /amigo-secreto/). Fora da época (26/12 a 31/10) o mesmo
    endereço vira uma lista de presentes sem data."""
    natal = epoca_de_natal(agora)
    agora = agora or datetime.now()
    ofs = selecionar_vitrine() if ofs is None else ofs
    radar = ofertas_amigo_secreto(ofs, agora)
    arq = config.CONFIG / "amigo_secreto.json"  # PC → radar/config (kits_amigo_secreto, no publicar_site)
    try:
        nossos = json.loads(arq.read_text(encoding="utf-8")) if arq.exists() else []
    except ValueError:
        nossos = []
    e = _html.escape
    FEED_AMIGO.clear()  # 15/11 (Claude): os presentes também vão para o feed.xml (Pinterest), com link para o cartão

    def para_feed(link_loja: str, nome: str, preco: str, foto: str, faixa: str) -> str:
        anc = _ancora({"u": link_loja})
        if foto:
            tema = "Presente de amigo secreto" if natal else "Presente"
            FEED_AMIGO.append({"guid": anc, "link": f"{SITE_URL}/amigo-secreto/#{anc}", "foto": foto,
                               "titulo": f"{tema} {faixa.lower()}: {nome}",
                               "desc": f"{nome}: {preco}. Ideia de {tema.lower()} {faixa.lower()}, "
                                       "de marca conhecida, na lista da Bella Lucce."})
        return anc

    def preco_nosso(txt: str) -> str:
        if m := re.match(r"^(R\$ [\d.,]+) na \w+ \(de (R\$ [\d.,]+)\)$", txt):
            return f"<s>De {e(m[2])}</s><b>Por {e(m[1])}</b>"
        return f'<b>{e(txt)}</b>' if len(txt) <= 9 else f'<span class="pt">{e(txt)}</span>'

    def card_nosso(p: dict) -> str:
        foto = p["foto"] if p["foto"].startswith("http") else f"../{p['foto']}"
        c = ("kit-" if p.get("kit") else "loja-") + re.sub(r"[^a-z0-9]+", "-", p["chave"].lower()).strip("-")
        anc = para_feed(p["link"], p["nome"], p["preco"], foto if foto.startswith("http") else f"{SITE_URL}/{p['foto']}",
                        faixa)
        return (f'<a class="card nosso" id="{anc}" href="{e(p["link"])}" target="_blank" rel="noopener" data-c="{e(c)}">'
                f'<div class="img"><img loading="lazy" decoding="async" width="300" height="300" src="{e(foto)}" '
                f'alt="{e(p["nome"])}"></div><div class="loja">Bella Lucce · nossa loja</div><div class="tit">{e(p["nome"])}</div>'
                f'<div class="preco">{preco_nosso(p["preco"])}</div><div class="btn">Ver na nossa loja</div></a>')

    def card_radar(o: dict) -> str:
        t = cortar(limpar_titulo(o["titulo"]), 80)
        de = o.get("preco_antigo") or 0
        # 31/10 (1ª versão no ar): "De R$ 139,75 por R$ 27,95" de vendedor da Shopee passava → "De" e selo só até 2×
        de = de if o["preco"] < de <= 2 * o["preco"] else 0
        selo = f'<span class="selo">-{int(o["desconto"])}%</span>' if o.get("desconto") and de else ""
        visto = str(o.get("atualizado_em") or "")
        visto = f'<div class="visto">preço visto {visto[8:10]}/{visto[5:7]} às {visto[11:16]}</div>' if len(visto) >= 16 else ""
        anc = para_feed(o["_link"], t, _brl(o["preco"]), miniatura_shopee(o["foto"]) if o.get("foto") else "", faixa)
        return (f'<a class="card" id="{anc}" href="{e(o["_link"])}" target="_blank" rel="nofollow sponsored noopener" data-c="shopee">'
                f'<div class="img"><img loading="lazy" decoding="async" width="300" height="300" '
                f'src="{e(miniatura_shopee(o["foto"]))}" alt="{e(t)}" onerror="this.style.visibility=\'hidden\'">{selo}</div>'
                f'<div class="loja">Shopee</div><div class="tit">{e(t)}</div>'
                f'<div class="preco">{f"<s>De {_brl(de)}</s>" if de > o["preco"] else ""}<b>{_brl(o["preco"])}</b></div>'
                f'{visto}<div class="btn">Ver na Shopee</div></a>')

    blocos, n_total, anteriores = "", 0, 0.0
    for teto, nome, sub in AS_FAIXAS:
        faixa = nome
        meus = [p for p in nossos if anteriores < (p.get("valor") or 0) <= teto]
        cards = [card_nosso(p) for p in meus] + [card_radar(o) for o in radar[teto]]
        anteriores = teto
        if not cards:
            continue
        n_total += len(cards)
        blocos += (f'<h2 class="sec" id="ate-{int(teto)}">{nome} <i>{sub}</i></h2><main>{"".join(cards)}</main>')
    if not n_total:
        blocos = '<p class="vazio">A lista é renovada várias vezes por dia com os preços do momento. Volte daqui a pouco 💛</p>'
    from urllib.parse import quote
    zap = "https://wa.me/?text=" + quote(f"Ideias de presente{' pro amigo secreto,' if natal else ''} até R$ 30, R$ 50 e "
                                         f"R$ 80 🎁 {SITE_URL}/amigo-secreto/?de=as-zap", safe="")
    aba = "Lista de amigo secreto" if natal else "Presentes de beleza"
    og_titulo = ("Lista de amigo secreto 🎁 presentes de beleza até R$ 30, 50 e 80" if natal
                 else "Presentes de beleza até R$ 30, 50 e 80 🎁")
    og_desc = ("Maquiagem, skincare, perfume e cabelo de marcas conhecidas, com o preço do momento."
               + (" Manda no grupo do amigo secreto." if natal else ""))
    meta = (("Ideias de presente de amigo secreto" if natal else "Ideias de presente")
            + " até R$ 30, R$ 50 e R$ 80: maquiagem, skincare, perfume e cabelo de marcas conhecidas, com o preço conferido "
              "nas últimas horas.")
    h1 = "Amigo <em>secreto</em>" if natal else "Para <em>presentear</em>"
    lead = ("Presentes de beleza de marcas que todo mundo conhece, separados por valor. "
            + ("Manda esta lista no grupo do amigo secreto da família ou da firma." if natal
               else "Manda esta lista pra quem está escolhendo um presente."))
    sorteio = ('<a class="entrar" href="../sorteio-amigo-secreto/" data-c="sorteio">Fazer o sorteio grátis pelo WhatsApp</a>'
               if natal else "")
    atalhos = "".join(f'<li><a href="#ate-{int(t)}">{n}</a></li>' for t, n, _ in AS_FAIXAS)
    pagina = f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'self'; img-src 'self' https: data:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; script-src 'self' 'unsafe-inline' https://gc.zgo.at; connect-src 'self' https://bellalucce.goatcounter.com; object-src 'none'; base-uri 'none'; form-action 'none'"><meta name="referrer" content="strict-origin-when-cross-origin">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{aba}{':' if natal else ''} {'presentes de beleza ' if natal else ''}até R$ 30, R$ 50 e R$ 80 · Bella Lucce</title>
<link href="https://fonts.googleapis.com/css2?family=Cormorant+Garamond:ital,wght@0,500;0,600;0,700;1,500;1,600&family=Josefin+Sans:wght@300;400;600;700&display=swap" rel="stylesheet">
<link rel="icon" href="../favicon.png"><meta property="og:image" content="{SITE_URL}/logo.png">
<link rel="canonical" href="{SITE_URL}/amigo-secreto/">
<meta property="og:title" content="{og_titulo}"><meta property="og:type" content="website">
<meta property="og:description" content="{og_desc}">
<meta name="description" content="{meta}">
<style>
{SITE_CSS}
.voltar{{display:inline-block;margin:14px 16px 0;color:var(--car2);font-weight:600;text-decoration:none;font-size:11.5px;letter-spacing:.16em;text-transform:uppercase}}
.hero{{padding-top:16px}}
.selos a{{text-decoration:none}}
.acoes .entrar{{max-width:360px}}
.preco s{{display:block}}
.preco .pt{{display:block;font-family:'Josefin Sans',sans-serif;font-size:14px;font-weight:600;line-height:1.35}}
.visto{{margin:4px 11px 0;font-size:11px;color:#7A5A44}}
.nosso{{border-color:var(--ouro)}}.nosso .loja{{color:var(--choc)}}.nosso .btn{{background:var(--car2)}}
.fim{{max-width:520px;margin:6px auto 26px;padding:0 16px;text-align:center}}.fim p{{margin:0 0 12px;font-size:14px;line-height:1.55;color:var(--cacau)}}.fim .entrar{{margin:0 auto}}
.vazio{{text-align:center;padding:20px 16px;font-size:15px;color:var(--cacau)}}
</style></head><body>
<a class="voltar" href="../">← Todas as ofertas</a>
<header class="hero"><img class="logo" src="../logo.png" alt="Bella Lucce"><p class="sobre">Bella Lucce · lista de presentes</p><h1>{h1}</h1><div class="orn">✦</div><p class="lead">{lead}</p><ul class="selos">{atalhos}<li>Atualizado {agora:%d/%m %H:%M}</li></ul><div class="acoes"><a class="entrar" href="{e(zap)}" target="_blank" rel="noopener" data-c="compartilhar">Mandar a lista no WhatsApp</a>{sorteio}</div></header>
{blocos}
<section class="fim"><p>Quer receber promoção de beleza assim todo dia? O grupo é grátis e você sai quando quiser.</p><a class="entrar" href="/grupo/?de=as" data-c="grupo">Entrar no grupo VIP do WhatsApp</a></section>
<footer>Os itens "Bella Lucce · nossa loja" são da nossa loja no Mercado Livre ou na Shopee. Preços vistos nas últimas {AS_HORAS} h; podem mudar a qualquer momento, confira na loja antes de comprar.</footer>
{AS_JS}
{CONTADOR_SITE}
</body></html>"""
    pasta = SITE / "amigo-secreto"
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / "index.html").write_text(pagina, encoding="utf-8")
    return str(pasta / "index.html")


# ---------------- curadoria do site (/curadoria/) ----------------
# 26/10 (dona: "Manda p what's da loja"): 3 serviços grátis — Rastreia (preço vigiado), Confere (loja/original/preço) e
# Acha (sob encomenda). Cada botão abre o WhatsApp DA LOJA com a mensagem pronta para a pessoa completar; os pedidos
# viram registro em `vendas curadoria add`. O número fica em WHATSAPP_LOJA ou em config/achadinhos.json →
# "whatsapp_loja" (a nuvem lê o mesmo arquivo). Sem número: a página não é gerada e a vitrine não mostra o bloco.
WHATSAPP_LOJA = ""
CURADORIA_SERVICOS = [
    ("rastreia", "Rastreia", "Fala o produto que você quer e a gente fica de olho no preço: avisa quando chegar no "
                             "menor e manda um comparativo por semana.",
     "Oi, Bella Lucce! Quero que vocês rastreiem o preço de:\nProduto: \nLink (se tiver): \nQuanto eu queria pagar: "),
    ("confere", "Confere", "Manda o link e a gente diz se a loja é confiável, se o produto parece original e se o "
                           "desconto é de verdade.",
     "Oi, Bella Lucce! Podem conferir este link para mim?\nLink: \nO que me preocupa (loja, original, preço): "),
    ("acha", "Acha", "Descreve o que você procura e a gente encontra opções em lojas confiáveis.",
     "Oi, Bella Lucce! Estou procurando:\nO que é: \nCor, tamanho ou tipo: \nAté quanto quero gastar: "),
]


def whatsapp_loja() -> str:
    """Número do WhatsApp da loja só com dígitos e DDI 55 ("" = não configurado ou inválido)."""
    try:
        num = canais().get("whatsapp_loja") or WHATSAPP_LOJA
    except Exception:  # noqa: BLE001 — config ilegível não pode derrubar a vitrine
        num = WHATSAPP_LOJA
    num = re.sub(r"\D", "", str(num or ""))
    if len(num) in (10, 11):
        num = "55" + num
    return num if len(num) in (12, 13) and num.startswith("55") else ""


def link_curadoria(texto: str, numero: str | None = None) -> str:
    """wa.me do WhatsApp da loja com a mensagem já escrita ("" sem número)."""
    from urllib.parse import quote
    numero = whatsapp_loja() if numero is None else numero
    return f"https://wa.me/{numero}?text={quote(texto, safe='')}" if numero else ""


def pagina_curadoria(numero: str | None = None) -> str:
    """Gera SITE/curadoria/index.html (a nuvem copia para /curadoria/). Sem número da loja não gera ("" de volta)."""
    numero = whatsapp_loja() if numero is None else numero
    if not numero:
        return ""
    e = _html.escape
    cards = "".join(
        f'<section class="serv" id="{k}"><b>{nome}</b><p>{e(txt)}</p>'
        f'<a class="entrar" href="{e(link_curadoria(msg, numero))}" target="_blank" rel="noopener">'
        f'Pedir pelo WhatsApp</a></section>' for k, nome, txt, msg in CURADORIA_SERVICOS)
    pagina = f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'self'; img-src 'self' https: data:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; script-src 'self' 'unsafe-inline' https://gc.zgo.at; connect-src 'self' https://bellalucce.goatcounter.com; object-src 'none'; base-uri 'none'; form-action 'none'"><meta name="referrer" content="strict-origin-when-cross-origin">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Curadoria grátis · Rastreia, Confere, Acha · Bella Lucce</title>
<link href="https://fonts.googleapis.com/css2?family=Cormorant+Garamond:ital,wght@0,500;0,600;0,700;1,500;1,600&family=Josefin+Sans:wght@300;400;600;700&display=swap" rel="stylesheet">
<link rel="icon" href="../favicon.png"><meta property="og:image" content="https://bellalucce.github.io/logo.png">
<link rel="canonical" href="{SITE_URL}/curadoria/">
<meta property="og:title" content="Curadoria grátis da Bella Lucce"><meta property="og:type" content="website">
<meta name="description" content="Grátis, pelo WhatsApp da loja: a gente vigia o preço do produto que você quer, confere se um link é confiável e acha opções em lojas seguras.">
<style>
{SITE_CSS}
.voltar{{display:inline-block;margin:14px 16px 0;color:var(--car2);font-weight:600;text-decoration:none;font-size:11.5px;letter-spacing:.16em;text-transform:uppercase}}
.hero{{padding-top:16px}}
.servs{{display:grid;gap:16px;max-width:760px;margin:24px auto 0;padding:0 16px}}
.serv{{background:#fff;border:1px solid var(--ouro);border-radius:3px;padding:20px 18px 18px;text-align:center;box-shadow:0 8px 20px #3B21161a}}
.serv b{{display:block;font-family:'Cormorant Garamond',Georgia,serif;font-style:italic;font-weight:600;font-size:32px;color:var(--choc);line-height:1}}
.serv p{{margin:10px auto 16px;max-width:440px;font-size:14px;line-height:1.55;color:var(--cacau)}}
.serv .entrar{{margin:0 auto}}
.nota{{max-width:560px;margin:22px auto 26px;padding:0 16px;text-align:center;font-size:12.5px;line-height:1.6;color:var(--cacau)}}
@media (min-width:760px){{.servs{{grid-template-columns:repeat(3,1fr)}}.serv{{display:flex;flex-direction:column}}.serv p{{flex:1}}}}
</style></head><body>
<a class="voltar" href="../">← Todas as ofertas</a>
<header class="hero"><img class="logo" src="../logo.png" alt="Bella Lucce"><p class="sobre">Bella Lucce · curadoria de beleza</p><h1>Curadoria <em>grátis</em></h1><div class="orn">✦</div><p class="lead">Escolha o que você precisa, toque no botão e mande a mensagem pronta para o WhatsApp da loja. É só completar os campos.</p></header>
<div class="servs">{cards}</div>
<p class="nota">Não cobramos nada. Somos uma loja online e respondemos pelo WhatsApp assim que der. Seu número só é usado para responder o seu pedido.</p>
<footer>Preços mudam a qualquer momento; confira na loja antes de comprar.</footer>
{CONTADOR_LIMPO}{CONTADOR_SITE}
</body></html>"""
    pasta = SITE / "curadoria"
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / "index.html").write_text(pagina, encoding="utf-8")
    return str(pasta / "index.html")


# ---------------- posts do grupo (formato estudado nos grupos que o usuário segue) ----------------
# Ganchos por BENEFÍCIO do produto, na voz de amiga (estudo dos grupos que funcionam, 29/09 —
# cerebro/20-Divulgacao/2026-09-29-Estudo-grupos-de-achadinhos.md). O primeiro padrão que casar com o título vence.
# Gancho de benefício = o TIPO do produto (30/09, auditoria das 1.327 ofertas depois da balança que virou "LOOK DE
# TREINO"): vale o termo que aparece PRIMEIRO no título (em marketplace o tipo vem na frente), só antes de
# "com/para/+" (depois disso é característica), palavra inteira (+ plural) e sem "de/para/porta…" logo antes.
# Frase None = tipo conhecido sem gancho próprio (aparelho, ferramenta…) → usa frase neutra, nunca um termo de depois.
BENEFICIOS = [
    (r"protetor solar|protetor corporal|bronzeador|fps ?\d+", "PELE PROTEGIDA SEM PESAR NO BOLSO ☀️"),
    (r"m[áa]scara de c[íi]lios|r[íi]mel", "CÍLIOS DE BONECA POR ESSE PREÇO? 👀"),
    (r"s[ée]rum|retinal|retinol|vitamina c|niacinamida|[áa]cido hialur\w*|booster|ampoule|antirrugas|anti-?idade|"
     r"antissinais|hidratante facial|creme facial|clareador facial|sabonete facial|kit skincare|[áa]gua micelar|micelar|"
     # 30/09: coreanas (toner/máscara facial/cleansing balm); toner de impressora fora ("Toner HP 85A", "CF283A")
     r"t[ôo]nico facial|toner(?!\s*(?:hp|brother|samsung|lexmark|xerox|ricoh|kyocera|canon|epson|compat|p/|para imp|"
     r"de imp|tn-?\d|[a-z]{1,3}\d{2,}))|m[áa]scara facial(?!\s+transparente|[^|]{0,40}(?:poeira|pm ?2))|sheet mask|deep mask|cleansing balm|balm de limpeza|"
     r"[óo]leo de limpeza|"  # "Creamy Skincare" = marca
     # 07/10 (Beto): "Contorno dos Olhos Revitalift" (creme) saía "ROSTO MAIS DESENHADO NA MAKE" — é skincare
     r"contorno (?:d[oa]s? |de )?olhos|creme (?:para |de )?(?:a )?(?:[áa]rea d[oa]s )?olhos|eye cream|[áa]rea dos olhos",
     "PELE LISINHA E COM VIÇO, AMIGA ✨"),
    # 27/10 (dona: "Esmalte Base Setim Colorama" saiu "PELE DE FILTRO NA VIDA REAL 💄" — "isso aqui foi bem errado"):
    # unha não tinha frase e o "Base" do esmalte caía na base de rosto; o termo que vem primeiro no título vence
    (r"esmalte|top coat|base (?:para |de )?unhas?|fortalecedor de unhas?|unhas? posti[çc]as?|press ?on|manicure",
     "UNHAS DE SALÃO EM CASA 💅"),
    (r"base|corretivo|concealer|p[óo] compacto|primer|fixador de maquiagem|bb cream|cc cream|blush|iluminador|"
     r"contorno(?! (?:d[oa]s? |de )?olhos| labial| (?:d[oa]s? |de |para )?(?:l[áa]bios|boca))|bronzer|cushion",
     "PELE DE FILTRO NA VIDA REAL 💄"),  # 10/10 (Rita): "Lápis Contorno Labial" saiu ROSTO MAIS DESENHADO
    (r"paleta de sombras?|sombras?|delineador(?! labial| (?:de |para )?(?:l[áa]bios|boca))|l[áa]pis de olho|kajal",
     "OLHAR PODEROSO NO PRECINHO 👁️"),
    (r"gloss|batom|batons|lip ?tint|lip ?oil|lip ?balm|(?<!multi )(?<!cleansing )balm|hidratante labial|l[áa]bios|lips|tint|lip sleeping|"
     r"lip ?liner|contorno labial|delineador labial|l[áa]pis (?:de |para )?(?:boca|l[áa]bios)|l[áa]pis labial|"
     r"lip mask|m[áa]scara labial", "BOCA LINDA GASTANDO POUCO 💋"),
    (r"escova secadora|secador(?! de (?:lou[çc]a|pratos?))|secadora(?! de roupa)|escova rotativa|escova alisadora", "CABELO LINDO E SECO RAPIDINHO 💨"),
    (r"chapinha|prancha", "LISO PERFEITO EM MINUTOS ✨"),
    # 01/10 (Rita): "Modelador De Ondas" saiu "CACHOS DE SALÃO" — onda não é cacho
    (r"modelador(?:a)? de ondas|ondulador|modelador(?= ondas)|ondas perfeitas|babyliss de ondas",
     "CABELO COM ONDAS DE SALÃO 🌊"),
    (r"cachos|cacheador|cachead\w*|fitagem|babyliss|modelador de cachos|modelador(?= curves)",
     "CACHOS DE SALÃO EM CASA 🌀"),
    (r"m[áa]scara capilar|[óo]leo capilar|s[ée]rum capilar|t[ôo]nico capilar|capilar|antiqueda|couro cabeludo|scalp|hair|"
     # 01/10 (Mila): "ampola" sozinha pegava sérum de PELE (goodal retinol, IOPE) → só ampola capilar
     r"shampoo|condicionador|ampolas? capilar(?:es)?|leave-?in|elseve|"
     r"k[ée]rastase|wella|truss|lola cosmetics|salon line|pantene|tresemm[ée]|cadiveu|si[àa]ge|keune|braé|matrix",
     "CABELO MACIO DE SALÃO EM CASA 💆‍♀️"),
    (r"lat+af+a|armaf|al wataniah|maison alhambra|[áa]r[áa]be|asad|yara|fakhar|khamrah|club de nuit|french avenue|"
     r"al wesal|durrat al aroos|sabah al ward", "CHEIRO DE GRIFE, PREÇO DE ÁRABE 🔥"),
    (r"(?<!sem )perfume|eau de|parfum|body splash|splash|col[ôo]nia|deo col[ôo]nia|edp|edt", "CHEIROSA O DIA INTEIRO, AMIGA 🌸"),
    # 10/10 (dona: "a legenda não é de pijama"): "Macaquinho Baby Doll… com Renda" saiu como LOOK DE TREINO →
    # roupa de dormir vem antes, e "macaquinho" só é treino quando o título não fala de dormir/renda/cetim
    (r"\bpijamas?\b|\bcamisolas?\b|baby[- ]?doll|short[- ]?doll|roupa de dormir|"
     r"macaquinho(?=[^|]*(?:baby[- ]?doll|short[- ]?doll|renda|dormir|pijama|camisola|cetim|seda|lingerie))",
     "LOOK NOVO GASTANDO POUCO 👗"),
    (r"legging|^top|top fitness|conjunto fitness|short fitness|cal[çc]a fitness|"
     r"macaquinho(?![^|]*(?:baby[- ]?doll|short[- ]?doll|renda|dormir|pijama|camisola|cetim|seda|lingerie))|"
     r"roupa de academia",
     "LOOK DE TREINO QUE VALORIZA TUDO 🍑"),
    # 01/10 (dona): "Tônico Capilar Yenzah Whey Amino" virou "PRA QUEM LEVA O TREINO A SÉRIO" — whey/colágeno em
    # cosmético (capilar, creme, facial…) é ingrediente, não suplemento
    (r"(?:whey|creatina|pr[ée]-?treino|col[áa]geno)(?!.*(?:capilar|cabelo|shampoo|condicionador|creme|facial|lo[çc][ãa]o|"
     r"s[ée]rum|sabonete|m[áa]scara))",
     "SUPLEMENTO BOM COM PREÇO DE AMIGA 💪"),
    (r"bicicleta ergom\w*|esteira", "ACADEMIA EM CASA NO PRECINHO 🚴‍♀️"),
    (r"jogo de cama|len[çc]ol|len[çc][óo]is|edredom|travesseiro|colcha", "CAMA DE HOTEL NA SUA CASA 🛏️"),
    # 01/10: "Curren Portas Relógios Dos Homens" (tradução ruim de "relógios masculinos") virou "ORGANIZE SUA
    # BAGUNÇA" → "portas" (plural) não é porta-objetos
    (r"organizador|caixa organizadora|cesto|porta(?!s\b)(?! beb[êe])|expositor|sacos? (?:de )?armazenamento|"
     r"saco a v[áa]cuo",
     "ORGANIZE SUA BAGUNÇA 🧺"),
    (r"toalha|toalh[ãa]o", "TOALHA FOFINHA DE HOTEL 🛁"),
    (r"panela(?! (?:de )?cera)|frigideira|air ?fryer|fritadeira|mixer|processador de alimentos|liquidificador|cafeteira|"
     r"sanduicheira|batedeira|potes? herm[ée]ticos?|formas? de silicone|travessas?", "COZINHA LINDA GASTANDO POUCO 🍳"),
    # 11/10: "Kit Baby Glance Care Sabonete + Demaquilante" (skincare) saía com "BANHO GOSTOSO PRO BEBÊ" — "baby"
    # seguido de termo de maquiagem/cabelo/pele não é bebê
    (r"fralda|len[çc]os? umedecidos?|beb[êe]|baby(?![- ]?(?:doll|glance|skin|face|lips?|hair|pink|liss|look|glow|blush))|"
     r"porta beb[êe]", "MAMÃE, CORRE QUE TÁ BARATO 👶"),  # "canguru": moletom
    (r"bolsa(?:s)?(?! (?:de )?(?:t[ée]rmica|isot[ée]rmica|ferramentas?|maternidade|marmita|lancheira))",
     "A BOLSA QUE COMBINA COM TUDO 👜"),
    # 01/10: scarpin de salto alto saía "PÉ LINDO E CONFORTÁVEL 👟" (a variação do salto já tinha saído) → tipo próprio
    (r"scarpin|salto alto|salto fino|salto agulha|meia pata", "SALTO LINDO PRO LOOK 👠"),
    (r"t[êe]nis|sand[áa]lia|chinelo|tamanco|rasteir|pantufa|sapatilha|bota|mocassim", "PÉ LINDO E CONFORTÁVEL 👟"),
    (r"vivara|pandora|life by vivara", "JOIA DE MARCA COM DESCONTO 💎"),  # R$ 500 não é "sem gastar muito"
    (r"brinco|colar|colares|anel|an[ée]is|pulseira|rel[óo]gio|semijoia|conjunto de joias|alian[çc]a|pingente", "BRILHO NO LOOK SEM GASTAR MUITO ✨"),
    (r"cal[çc]a|vestido|blusa|saia|macac[ãa]o|cropped|pijama|suti[ãa]|calcinha|camiseta|camisa|blazer|moletom|jaqueta|"
     # 01/10 (Tati): "Body Gua Sha Bar" não é roupa; "Kit Meias… Sapatilha" é meia, não calçado
     r"casaco|regata|shorts?|bermuda|conjunto feminino|"
     r"body(?! splash| lotion| oil| bar| scrub| mist| butter| cream| wash| gua| spray| clarifying| pad|\s*-)|"
     r"cardig[ãa]|meia(?! pata)",
     "LOOK NOVO GASTANDO POUCO 👗"),
    (r"whiskas|pedigree|golden|premier|ra[çc][ãa]o|areia", "O PET AGRADECE E O BOLSO TAMBÉM 🐾"),
    (r"creme hidratante|hidratante corporal|lo[çc][ãa]o hidratante|lo[çc][ãa]o corporal|body lotion|[óo]leo corporal|"
     r"bio oil|manteiga corporal|hidratante desodorante", "PELE MACIA O DIA INTEIRO 🧴"),
    # 30/09 (dona: "além de correto, tem que ser humano"): tipos que ficavam com frase genérica agora têm a sua
    (r"mai[ôo]|biqu[íi]ni|sa[íi]da de praia|canga", "PRONTA PRO VERÃO 👙"),
    (r"brinquedo|boneca|pel[úu]cia|carrinho de controle|carrinhos|pista|caminh[ãa]o (?:de )?controle|patinete|lego|blocos de montar|"
     r"quebra-?cabe[çc]a|massinha|maquiagem (?:infantil|crian[çc]a)|reborn|hama beads", "PRESENTE PROS PEQUENOS 🧸"),
    (r"roupa infantil|conjunto infantil|menin[oa]|(?:camisa|camiseta|blusa|vestido|short|bermuda|cal[çc]a|pijama|"
     r"jaqueta|moletom|macac[ãa]o)s? infant(?:il|is)", "ROUPINHA FOFA PROS PEQUENOS 🧸"),  # 01/10: "Camisa Infantil"
    (r"garrafa t[ée]rmica|copo t[ée]rmico|caneca t[ée]rmica|squeeze|tumbler|stanley", "GELADINHO OU QUENTINHO O DIA TODO 🧊"),
    (r"massageador|gua sha(?![^|]{0,40}(?:cream|creme|s[ée]rum))", "ALÍVIO PRO CORPO CANSADO 💆‍♀️"),
    (r"depilador[a]?|cera quente|termocera|aquecedor de cera|depila[çc][ãa]o", "DEPILAÇÃO EM CASA, SEM SOFRER ✨"),
    (r"smart ?watch|rel[óo]gio inteligente|fones? de ouvido|fone bluetooth|caixa de som|caixinha de som|"
     r"carregador port[áa]til|power ?bank", "TECNOLOGIA NO PRECINHO 📱"),
    (r"[óo]culos de sol|[óo]culos", "PROTEÇÃO COM ESTILO 😎"),
    # tipo conhecido SEM frase própria → frase de reserva da categoria (nunca um termo de depois no título)
    (r"balan[çc]a|ferramentas?|trampolim|bolsa (?:de )?(?:t[ée]rmica|isot[ée]rmica|ferramentas?|maternidade)|mochila|"
     r"aspirador|ventilador|carrinho|marmita|lancheira|m[áa]scara (?:de )?led|led facial|garrafa|copo|umidificador|"
     r"projetor|controle|barraca|mesa", None),
]
_BENEF = [(re.compile(rf"(?<!\w)(?:{pad})(?:s|es)?(?!\w)", re.I), frase) for pad, frase in BENEFICIOS]
CONECTORES = {"com", "c/", "para", "p/", "pra", "+", "|"}  # "-" não: "Brinox - Jogo de Panelas"
COLETIVOS = {"jogo", "conjunto", "kit", "par", "pares", "pack", "combo", "trio", "duo", "set", "caixa", "box"}
MARCAS_SKINCARE = re.compile(r"(?<!\w)(?:principia|creamy|sallve|la roche|cetaphil|neutrogena|kokeshi|laneige|medicube|"
                             r"anua|cosrx|skin1004|beauty of joseon|av[èe]ne|isdin|eucerin|bior[ée]|dermachem|"
                             r"celimax|garnier|vichy|payot|bioderma|"
                             # 30/09: coreanas (K-beauty já é 7% do skincare no Brasil — Mercado&Consumo, jul/26)
                             r"skin ?1004|missha|klairs|some ?by ?mi|biodance|mediheal|dr\.? ?jart|torriden|round ?lab|"
                             r"numbuzin|isntree|purito|innisfree|sulwhasoo|abib|mixsoon|axis-?y|aestura|illiyoon|"
                             r"d'?alba|beplain|haruharu|benton|heimish|neogen|skinfood|banila|tocobo|vt cosmetics|"
                             r"goodal|cos de baha|dr\.? ?althea)(?!\w)", re.I)
TREINO, MAMAE = "LOOK DE TREINO QUE VALORIZA TUDO 🍑", "MAMÃE, CORRE QUE TÁ BARATO 👶"
REFINO = {  # o tipo certo, mas a frase certa é a mais específica que também aparece na cabeça do título
    "CHEIROSA O DIA INTEIRO, AMIGA 🌸": ["CHEIRO DE GRIFE, PREÇO DE ÁRABE 🔥"],
    "BRILHO NO LOOK SEM GASTAR MUITO ✨": ["JOIA DE MARCA COM DESCONTO 💎"],
    "LOOK NOVO GASTANDO POUCO 👗": [TREINO, MAMAE, "ROUPINHA FOFA PROS PEQUENOS 🧸"],  # legging / body bebê / infantil
    "CABELO MACIO DE SALÃO EM CASA 💆‍♀️": [MAMAE, "CHEIROSA O DIA INTEIRO, AMIGA 🌸"],  # Johnson's Baby / Braé Body Splash
}
TECNOLOGIA = re.compile(r"(?<!\w)(?:smart|smart ?watch|smartwatch|inteligente|bluetooth|fone)(?!\w)", re.I)
PRA_ELE = "PRESENTE CERTO PRA ELE 🎁"
FEMININAS = {"CHEIROSA O DIA INTEIRO, AMIGA 🌸", "BRILHO NO LOOK SEM GASTAR MUITO ✨", "LOOK NOVO GASTANDO POUCO 👗",
             TREINO, "PÉ LINDO E CONFORTÁVEL 👟", "SALTO LINDO PRO LOOK 👠", "A BOLSA QUE COMBINA COM TUDO 👜"}
BENEFICIOS_BELEZA = 13  # as 13 primeiras frases são de beleza/cabelo/perfume
# 30/09: frases variadas e por característica moram em vendas/ganchos.py (repertório próprio, sem repetir)
SEGREDO = "AMIGAS NÃO GUARDAM SEGREDO! 🤫"  # frase de DICA de cuidado (retinol, protetor, tratamento) — dona, 30/09
DICAS = ("PELE PROTEGIDA", "CÍLIOS", "PELE LISINHA", "CABELO MACIO")
# "peças" fora: "Jogo de Lençol 2 Peças"/"Conjunto de Panelas 10 Peças" são partes de UM jogo, não itens → "SÓ R$ X CADA" enganava
KIT = re.compile(r"\b(?:kit|combo|pack)\s*(?:com\s*|c/\s*)?(\d{1,3})\b|\b(\d{1,3})\s*(?:pares|unidades|un\b|rolos)", re.I)
MARCAS = re.compile(  # marcas que os grupos grandes mais postam (confiança = clique)
    r"la roche|vichy|cetaphil|neutrogena|principia|creamy|sallve|nivea|eudora|botic[áa]rio|natura|avon|dove|"
    r"k[ée]rastase|l.or[ée]al|wella|lola|salon line|elseve|pantene|tresemm|celimax|beauty of joseon|skin1004|"
    r"medicube|anua|cosrx|tirtir|torriden|round lab|laneige|some by mi|biodance|numbuzin|rom&nd|peripera|"
    r"vizzela|ruby rose|mari maria|boca rosa|bruna tavares|fran by|max love|dailus|"
    r"dark lab|growth|max titanium|integral ?m[ée]dica|dux|soldiers|probi[óo]tica|puma|adidas|nike|olympikus|"
    r"lupo|insider|alto giro|mizuno|fila|tramontina|electrolux|mondial|brit[âa]nia|philco|oster|wap\b|brinox|"
    r"oxford|lattafa|armaf|al wataniah|maison alhambra|carolina herrera|paco rabanne|jean paul|lanc[ôo]me|"
    r"vivara|pandora|"
    r"pampers|huggies|johnson|whiskas|pedigree|golden|premier|samsung|jbl|xiaomi|apple|stanley", re.I)


PARA_ALGO = {"de", "da", "do", "das", "dos", "para", "p/", "pra", "sem", "porta", "suporte", "expositor", "organizador", "estojo"}


def cabeca_do_titulo(titulo: str) -> str:
    """As até 8 primeiras palavras, parando no primeiro conector ("com", "para", "+"): é onde está o TIPO."""
    titulo = re.sub(r"^(?:kit|combo|pack)\s*(?:c/|com)\s*\d+\s*(?:un\w*)?\s*", "", titulo, flags=re.I)  # "Kit C/ 4 Toalha"
    out = []
    for p in titulo.split()[:8]:  # 8: "Braé By Ana Paula 3 Body Splash" (marca na frente)
        if p.lower() in CONECTORES:
            break
        out.append(p)
    return " ".join(out)


# 06/10 noite (Rita): perfume "Una Blush" saiu com "BOCHECHA CORADINHA" — o tipo vem da CATEGORIA da oferta (perfume) e
# do que o título diz que o produto É (Deo Parfum, EDP…), não de uma palavra do nome. Make nunca em perfume e vice-versa.
FRASES_MAKE = {"PELE DE FILTRO NA VIDA REAL 💄", "OLHAR PODEROSO NO PRECINHO 👁️", "BOCA LINDA GASTANDO POUCO 💋",
               "CÍLIOS DE BONECA POR ESSE PREÇO? 👀"}
GANCHO_MAKE = re.compile(r"BOCHECHA|CORADINH|BLUSH|\bBOCA\b|BATO[MN]|💋|💄|OLHAR|C[ÍI]LIOS|PELE DE FILTRO|\bMAKE\b|"
                         r"L[ÁA]BIO|GLOSS|DELINEAD|SOMBRA|ILUMINAD|BRILHO DE PELE|PELE UNIFORME|ACABAMENTO", re.I)
GANCHO_PERFUME = re.compile(r"CHEIR|PERFUM|[ÁA]RABE|FRAGR|FIXA DE VERDADE", re.I)
PERFUME_E = re.compile(r"(?i)(?<!sem )perfume\b|eau de (?:parfum|toilette|cologne)|\bparfum\b|deo ?col[ôo]nia|"
                       r"\bcol[ôo]nia\b|body splash|body mist|\bedp\b|\bedt\b|perfume [áa]rabe")


def eh_perfume(titulo: str, grupo: str | None) -> bool:
    return (grupo == "perfume" or bool(PERFUME_E.search(titulo or ""))) and not kit_capilar(titulo)


# 08/10 (Rita): "Primer Antifrizz Plástica dos Fios - Cadiveu" (cabelo) saiu "A MAKE DURA MUITO MAIS"; "Kit Máscara
# Lamelar e Perfume Capilar Forever Liss" saiu "CHEIROSA O DIA INTEIRO" → a palavra solta (primer, perfume) não decide o
# tipo quando o título é de CABELO; make nunca em cabelo, e kit de tratamento capilar não ganha frase de perfume
CABELO_CONTEXTO = re.compile(r"(?i)capilar|cabelos?\b|\bfios\b|anti-?frizz|\bfrizz|shampoo|condicionador|leave-?in|"
                             r"progressiva|selagem|cronograma|\bhair\b|couro cabeludo|cadiveu|k[ée]rastase|forever liss|"
                             r"\bwella\b|\btruss\b")
MAKE_DE_VERDADE = re.compile(r"(?i)batom|gloss|\bbase\b|corretivo|r[íi]mel|c[íi]lios|sombra|paleta|blush|iluminador|"
                             r"delineador|maquiagem|\bmake\b|\blip\b|labial|p[óo] (?:compacto|solto|facial)")
CUIDADO_CAPILAR = re.compile(r"(?i)m[áa]scara|shampoo|condicionador|leave-?in|\b[óo]leos?\b|ampola|creme de pentear|tratamento|"
                             r"hidrata[çc][ãa]o|nutri[çc][ãa]o|reconstru|lamelar|s[ée]rum")
SKINCARE_OLHOS = re.compile(r"(?i)contorno (?:d[oa]s? |de )?olhos|eye cream|[áa]rea dos olhos|creme (?:para |de )?olhos")
FRASES_PERFUME = {"CHEIROSA O DIA INTEIRO, AMIGA 🌸", "CHEIRO DE GRIFE, PREÇO DE ÁRABE 🔥"}


def eh_cabelo(titulo: str, grupo: str | None) -> bool:
    """Produto de cabelo (categoria ou o título fala de fios/capilar) sem ser maquiagem de verdade."""
    t = titulo or ""
    return (grupo == "cabelo" or bool(CABELO_CONTEXTO.search(t))) and not MAKE_DE_VERDADE.search(t)


def kit_capilar(titulo: str) -> bool:
    """Perfume capilar/hair mist JUNTO de tratamento (máscara, shampoo…): o produto é de cabelo, não perfume."""
    t = titulo or ""
    return bool(re.search(r"(?i)perfume capilar|perfume (?:para|pra) (?:o )?cabelo|hair mist|hair perfume", t)) and bool(
        CUIDADO_CAPILAR.search(re.sub(r"(?i)perfume capilar|perfume (?:para|pra) (?:o )?cabelo|hair mist|hair perfume",
                                      "", t)))


COSMETICO_ANTES = re.compile(r"(?i)m[áa]scara|[óo]leo|creme|shampoo|condicionador|capilar|cabelo|s[ée]rum|lo[çc][ãa]o")
SERUM_CAPILAR = re.compile(r"(?i)protetor t[ée]rmico|antiporosidade|anti-?frizz|\bfios\b|capilar|cabelo")
SERUM_CILIOS = re.compile(r"(?i)c[íi]lios|sobrancelhas?")


def beneficio(titulo: str, grupo: str | None) -> str | None:
    """Frase de benefício do TIPO do produto (ou None): o termo que aparece primeiro na cabeça do título vence."""
    cabeca = cabeca_do_titulo(titulo)
    melhor: tuple[int, int, str | None] | None = None  # (posição, ordem na lista, frase)
    perfume = eh_perfume(titulo, grupo)
    cabelo, kit_cab = eh_cabelo(titulo, grupo), kit_capilar(titulo)
    for i, (rx, frase) in enumerate(_BENEF):
        if i < BENEFICIOS_BELEZA and grupo not in (None, "beleza", "cabelo", "perfume"):
            continue  # frase de maquiagem/cabelo só em produto de beleza (cama de cachorro "com base" virava "PELE DE FILTRO")
        if perfume and frase in FRASES_MAKE:
            continue  # 06/10 (Rita): perfume "Una Blush" virava frase de blush pelo NOME
        if (cabelo and frase in FRASES_MAKE) or (kit_cab and frase in FRASES_PERFUME):
            continue  # 08/10 (Rita): "Primer Antifrizz" (cabelo) e kit máscara + perfume capilar
        for m in rx.finditer(cabeca):
            antes = [p.lower().strip(",") for p in cabeca[:m.start()].split()[-2:]]
            if antes and antes[-1] in PARA_ALGO and not (len(antes) == 2 and antes[0] in COLETIVOS):
                continue  # "Expositor De Perfumes", "Porta Batom": o produto é PARA aquilo, não aquilo
                # (mas "Jogo de Panelas", "Conjunto De Maiô", "Kit de Pincéis": o produto É aquilo)
            if melhor is None or (m.start(), i) < melhor[:2]:
                melhor = (m.start(), i, frase)
            break
    if not melhor:  # título sem o tipo ("Principia Kit Essencial…"): marca de skincare diz o que é
        if grupo in (None, "beleza") and MARCAS_SKINCARE.search(cabeca):
            return "PELE LISINHA E COM VIÇO, AMIGA ✨"
        return None
    if not melhor[2]:
        return None
    frase = melhor[2]
    for fino in REFINO.get(frase, []):  # "Perfume Árabe Lattafa": o tipo é perfume, mas a frase certa é a do árabe
        if kit_cab and fino in FRASES_PERFUME:
            continue
        if any(rx.search(cabeca) for rx, f in _BENEF if f == fino):
            frase = fino
            break
    # 17/10 (nuvem): "Kit Máscara Macadâmia & Colágeno + Óleo" (cabelo) saía "COLÁGENO NA ROTINA" — colágeno/whey antes de
    # máscara/óleo/creme é ingrediente do cosmético (a trava do regex só olha o que vem DEPOIS)
    if frase.startswith("SUPLEMENTO") and COSMETICO_ANTES.search(titulo):
        return None
    # 17/10 (nuvem): "Sérum Elixir… Protetor Térmico" (L'Oréal, cabelo) saía "PELE LISINHA"; "Mascara Serum Cílios e
    # Sobrancelhas" também — sérum de fio/cílio não é de pele
    if frase == "PELE LISINHA E COM VIÇO, AMIGA ✨":
        if SERUM_CAPILAR.search(titulo):
            return "CABELO MACIO DE SALÃO EM CASA 💆‍♀️"
        if SERUM_CILIOS.search(titulo):
            return None
    if frase == "BRILHO NO LOOK SEM GASTAR MUITO ✨" and TECNOLOGIA.search(cabeca):
        return "TECNOLOGIA NO PRECINHO 📱"  # smartwatch não é joia
    # 01/10 (Rita): kit "Casal Body Splash Bold Homme E My Sweet Delight" saiu "PERFUME PRA ELE" — kit de casal é dos dois
    if frase in FEMININAS and MASCULINO.search(titulo) and not re.search(
            r"feminin|unissex|mulher|calcinha|\bcasal\b|ele e ela|dele e dela|\bdupla\b", titulo, re.I):
        return PRA_ELE  # perfume/relógio/tênis masculino não é "amiga"
    return frase


# ---- conferência da legenda ANTES de enviar (01/10, dona: "se atentar na legenda sempre antes de mandar… só pq o
# nome diz whey não quer dizer que seja de treino") — a frase do gancho tem que ser do MESMO tipo do produto
CAT_GANCHO = [("fitness", r"TREINO|SUPLEMENT|ACADEMIA|MALHA|SHAPE|PROTE[ÍI]NA"),
              ("beleza", r"CABELO|(?<!\d )FIOS|CACHO|\bLISO\b|CAPILAR|CHEIR|PERFUM|\bPELE\b|ROSTO|\bMAKE\b|BOCA|"
                         r"C[ÍI]LIOS|L[ÁA]BIO|\bUNHA|SKINCARE|GLOW|VI[ÇC]O"),
              ("pet", r"\bPET\b|DOGUINHO|GATINHO|AU ?AU")]
# produto que é claramente de OUTRO tipo (conflito) — só o óbvio, para não trocar frase boa à toa
COSMETICO = re.compile(r"capilar|cabelo|shampoo|condicionador|creme|facial|lo[çc][ãa]o|s[ée]rum|sabonete|t[ôo]nico|"
                       r"m[áa]scara (?:capilar|facial)|hidratante|perfume|maquiag|batom|gloss|esmalte", re.I)
ROUPA_TREINO = re.compile(r"legging|\btop\b|short|cal[çc]a|conjunto|academia|fitness|bicicleta|esteira", re.I)
SUPLEMENTO = re.compile(r"\bwhey\b|creatina|pr[ée]-?treino|suplemento|col[áa]geno em p[óo]|albumina|termog[êe]nic|"
                        r"esteira|bicicleta ergom|halter|anilha", re.I)


# 01/10 (dona, relógio com "ORGANIZE SUA BAGUNÇA"): a família da FRASE tem que bater com a categoria do PRODUTO.
# Frase → família (regex na frase) → categorias aceitas. Frase neutra (achado do dia, % OFF, pra ele…) passa sempre.
FAMILIAS = [  # (frase, categorias aceitas, palavra que o TÍTULO precisa ter — ou None)
    (r"ORGANIZ|BAGUN[ÇC]A", {"casa", "infantil", "beleza", "moda"},
     r"organiz|porta[- ](?!rel[óo]gio)|expositor|cesto|caixa|armazenamento|v[áa]cuo|necessaire|gaveta|prateleira"),
    # \bLAR\b: "CELULAR NA BOLSA" caía em casa (verificador 01/10); QUENTINHO vale para jaqueta/pantufa/moletom (moda)
    (r"COZINHA|CAMA DE HOTEL|TOALHA|\bLAR\b|CASA (?:LINDA|ARRUMADA)", {"casa", "infantil"}, None),
    (r"GELADINHO|QUENTINHO", {"casa", "esporte", "infantil", "moda"}, None),
    (r"TECNOLOGIA|GADGET|NOTIFICA[ÇC]", {"eletronicos", "moda", "esporte"}, None),
    (r"\bPET\b|DOGUINHO|GATINHO|BOLSO TAMB[ÉE]M", {"pet"}, None),
    (r"PEQUENOS|MAM[ÃA]E|CRIAN[ÇC]A|BEB[ÊE]", {"infantil", "moda", "casa", "beleza", "cabelo", "perfume"}, None),
    (r"LOOK|P[ÉE] LINDO|SALTO|BOLSA|JOIA|BRILHO NO LOOK|PROTE[ÇC][ÃA]O COM ESTILO|VER[ÃA]O|SAND[ÁA]LIA|T[ÊE]NIS",
     {"moda", "esporte", "infantil"}, None),
    (r"TREINO|SUPLEMENT|ACADEMIA|SHAPE", {"esporte", "beleza", "moda", "eletronicos"}, None),  # smartwatch esportivo
    (r"CABELO|CACHO|\bLISO\b|CAPILAR|(?<!\d )FIOS|PELE|CHEIR|PERFUM|[ÁA]RABE|BOCA|OLHAR|MAKE|FILTRO|DEPILA[ÇC]|C[ÍI]LIOS|"
     r"UNHA|SKINCARE|GLOW|VI[ÇC]O|AUTOCUIDADO|MASSAGEM|CORPO CANSADO", {"beleza", "cabelo", "perfume", "infantil"}, None),
]


def familia_confere(frase: str, grupo: str | None, titulo: str = "") -> bool:
    """A frase é da família da categoria do produto (e, para "organize", o título fala de organizador mesmo)?"""
    for rx, aceitas, precisa in FAMILIAS:
        if re.search(rx, frase or "", re.I):
            if precisa and titulo and not re.search(precisa, titulo, re.I):
                return False
            # "esporte"/"outros" a fonte erra muito (lençol, mixer, patinete em esporte) → não serve de prova contra
            return not grupo or grupo in GRUPOS_RUIDOSOS or grupo in aceitas
    return True


GRUPOS_RUIDOSOS = {"esporte", "outros", "mercado"}
BRINQUEDO = re.compile(r"(?i)brinquedo|boneca|reborn|bonec[oa]s?\b|pel[úu]cia|triciclo|motoca|motoquinha|velotrol|"
                       r"quadriciclo|carrinho (?:de )?(?:controle|brinquedo|passeio)|patinete|bicicleta|jogo\b|"
                       r"quebra-?cabe[çc]a|lego\b|blocos de montar")
ROUPA_BEBE = re.compile(r"(?i)\bbody\b|macac[ãa]o|roupa|conjunto|pijama|vestido|camis|cal[çc]a|short|meia|sapat|t[êe]nis|"
                        r"fralda|len[çc]o")


# frase que NOMEIA o tipo de calçado só vale se o título for desse tipo (gancho, título)
NOME_NO_GANCHO = [
    (r"\bT[ÊE]NIS\b", r"t[êe]nis|sneaker"),
    (r"\bSAND[ÁA]LIA", r"sand[áa]lia|rasteir|papete|slide"),  # 12/10 (Tati): "rasteirinha" não casava com "rasteira"
    (r"\bSALTO\b", r"salto|scarpin|tamanco|anabela"),
    (r"\bCHINELO", r"chinelo|slide"),
    (r"\bSAPATO\b", r"sapato|mocassim|loafer|oxford|sapatilha|scarpin"),
    # 06/10 (dona, print 12h31: "BATOM COM CARA DE GRIFE" num tênis "Slip On") — produto citado no gancho tem de estar
    # no título (palavra inteira: "Slip" não é "lip")
    (r"\bBATO(M|NS)\b", r"batom|batons|\blip(?:stick)?\b|lip ?tint|labial"),
    (r"\bGLOSS\b", r"gloss|\blip\b|labial|brilho"),
    (r"\bBLUSH\b", r"blush|blush|rouge|bochecha"),
    (r"\bPERFUME\b", r"perfume|parfum|eau de|col[ôo]nia|body splash|fragr"),
    (r"\bBOLSA\b", r"bolsa|clutch|necessaire|mochila|carteira"),
    (r"[ÓO]CULOS", r"[óo]culos"),
]


def gancho_confere(gancho: str, titulo: str, grupo: str | None, novas: bool = True) -> bool:
    """False quando a frase do gancho é de um tipo e o produto é claramente de outro (whey de tônico capilar com
    frase de treino; suplemento com frase de pele; frase de pet em produto que não é pet). Frase neutra passa.
    `novas=False`: sem as checagens de 08/10 noite (o verificador relendo post publicado antes delas)."""
    if not familia_confere(gancho, grupo, titulo):
        return False
    # 06/10 noite (Rita): frase de make em perfume ("Una Blush" → "BOCHECHA CORADINHA") e de perfume em make, não
    perfume = eh_perfume(titulo, grupo)
    if perfume and GANCHO_MAKE.search(gancho or ""):
        return False
    if not perfume and GANCHO_PERFUME.search(gancho or "") and MAKE_RX.search(titulo or ""):
        return False
    # 08/10 (Rita/Beto): a categoria manda, não a palavra solta — make em cabelo ("Primer Antifrizz… Fios") ou em creme
    # de "Contorno dos Olhos", e perfume em kit de tratamento capilar ("Máscara + Perfume Capilar"), não
    if novas and GANCHO_MAKE.search(gancho or "") and "DESCANSAD" not in (gancho or "").upper() and (
            eh_cabelo(titulo, grupo) or (SKINCARE_OLHOS.search(titulo or "") and not MAKE_DE_VERDADE.search(titulo or ""))):
        return False
    if novas and GANCHO_PERFUME.search(gancho or "") and kit_capilar(titulo):
        return False
    # 08/10 noite (Beto): grife/dupe/"parece caro" em tiara, organizador, flor de plástico não (perfume é outra conversa:
    # "Body Splash Floral" pode ter "CHEIRO DE GRIFE")
    if novas and ganchos.GANCHO_GRIFE.search(gancho or "") and not perfume and not ganchos.dupe_cabe(titulo):
        return False
    # 08/10 noite (Rita: corretivo Mari Maria com "SEM BRILHO NA TESTA"): gancho de oleosidade/brilho só em pó, primer
    # e base — corretivo disfarça olheira
    if novas and ganchos.GANCHO_OLEOSIDADE.search(gancho or "") and ganchos.so_corretivo(titulo):
        return False
    # 03/10 (dona): "Óleo e Sérum Bifásico Dove" (cabelo) saiu "PELE LISINHA" → frase de pele só se o título não for de cabelo
    if re.search(r"PELE|SKINCARE|ROSTO", gancho or "", re.I) and CABELO.search(titulo or "") and not re.search(
            r"rosto|facial|\bpele\b|face\b", titulo or "", re.I):
        return False
    # 06/10 (Beto): "Spray Gloss" de pontas (cabelo) saiu com frase de boca 💋 — "gloss" em cabelo não é lábio
    if re.search(r"BOCA|BATOM|TINT|💋", gancho or "") and (CABELO.search(titulo or "") or re.search(
            r"pontas (?:duplas|secas)|\bfios\b", titulo or "", re.I)) and not re.search(
            r"l[áa]bi|\bboca\b|batom|\blip", titulo or "", re.I):
        return False
    # 06/10 (Rita): lava-roupas "Perfume" com frase de cheirinho — frase de perfume só em perfume de gente
    if re.search(r"CHEIROS|PERFUME|CHEIRO DE GRIFE|FRAGR", gancho or "", re.I) and fora_do_nicho_grupo(titulo or ""):
        return False
    # 04/10 (revisora da nuvem): triciclo/motoquinha com "LOOK FOFO PROS PEQUENOS"; boneca reborn com "ACHADINHO PRA
    # MAMÃE" → frase de roupa/bebê não vai em brinquedo
    if re.search(r"LOOK|ROUPINHA|MAM[ÃA]E|BEB[ÊE]", gancho or "", re.I) and BRINQUEDO.search(titulo or "") \
            and not ROUPA_BEBE.search(titulo or ""):
        return False
    # 10/10 (Rita): "Kit 20 Ecobag Bolsa Sacola" e "Bolsa de copo" com frase de bolsa; "CABE TUDO" em baguete pequena
    if re.search(r"BOLSA|TOTE", gancho or "", re.I) and re.search(r"(?i)ecobag|\bsacolas?\b|bolsa de copo|porta[- ]copo",
                                                                 titulo or ""):
        return False
    if re.search(r"CABE TUDO|CABE A VIDA", gancho or "", re.I) and re.search(r"(?i)pequen|\bmini\b|baguete|clutch|carteira",
                                                                          titulo or ""):
        return False
    for no_gancho, no_titulo in NOME_NO_GANCHO:  # 03/10 (dona): mocassim saiu como "TÊNIS DE MARCA"
        if re.search(no_gancho, gancho or "", re.I) and not re.search(no_titulo, titulo or "", re.I):
            return False
    cat = next((c for c, rx in CAT_GANCHO if re.search(rx, gancho or "", re.I)), None)
    t = re.split(r"\bsabor\b", titulo or "", flags=re.I)[0]  # "Whey… Sabor Creme de Avelã": sabor não é cosmético
    if cat == "fitness":
        if PIJAMA_RX.search(t) or re.search(r"(?i)macaquinho[^|]*(?:renda|cetim|seda|lingerie|dormir)", t):
            return False  # 10/10 (dona): baby doll de renda saiu com "LOOK DE TREINO"
        return not (COSMETICO.search(t) and not ROUPA_TREINO.search(t))
    if cat == "beleza":
        return not (SUPLEMENTO.search(t) and not COSMETICO.search(t)) and not PET.search(t)
    if cat == "pet":
        return bool(PET.search(t)) or grupo == "pet"
    return True


# 08/10 noite (verificador do servidor 96% → 71% às 17h30: 26 "sem preço 'De' no post"): regra nova de conferência só
# vale para post publicado DEPOIS que ela chegou ao robô do servidor — o verificador relê o dia inteiro, e os posts da
# manhã/tarde saíram (certos pela regra da hora) com o "De" escondido. 1ª rodada do servidor com o código novo: 17h30.
REGRA_DE_NO_POST_DESDE = "2026-10-08 17:30:00"   # "sem preço 'De' no post" (furos da fila, 08/10 tarde)
# ganchos novos de 08/10: make em cabelo/contorno dos olhos e perfume em kit capilar (tarde); grife/dupe em enfeite e
# oleosidade em corretivo (noite)
REGRAS_GANCHO_NOITE_DESDE = "2026-10-08 17:30:00"
REGRA_DE_INFLADO_NO_POST_DESDE = "2026-11-10 09:40:00"  # "De" inflado barrado também na conferência final do post


def conferir_legenda(o: dict, texto: str, quando: str = "") -> list[str]:
    """Checagem final de CADA post antes do envio (rodada do grupo): lista de problemas (vazia = pode mandar).
    `quando` = hora em que o post SAIU (só o verificador passa): regra criada depois disso não conta contra ele."""
    probs = []
    quando = (quando or "").replace("T", " ")
    o = com_tipo(o)  # 08/10 noite: confere a frase contra o título COM o tipo (o mesmo que sai no post)
    from vendas import black_friday  # 04/11: a linha de topo da Black não é o gancho
    linhas = black_friday.sem_topo((texto or "").replace("⁠", "")).split("\n")
    if NOTA_INTERNA.search(texto or ""):  # 15/10 (dona): nome de grupo concorrente / anotação de agente no post
        probs.append(f"anotação interna ou nome de outro grupo no post: {NOTA_INTERNA.search(texto).group(0)}")
    if not gancho_confere(linhas[0].strip("* "), o.get("titulo") or "", o.get("grupo"),
                          novas=not quando or quando >= REGRAS_GANCHO_NOITE_DESDE):
        probs.append(f"frase não combina com o produto: {linhas[0][:40]}")
    if not ganchos.economia_ok(linhas[0].strip("* "), o.get("preco")):  # 06/10 (Rita)
        probs.append(f"frase de economia em produto acima de R$ {ganchos.PRECO_ECONOMIA}")
    from vendas import destaques_reais  # 26/10: frase de destaque real só sai se o fato ainda se prova no anúncio
    if (p := destaques_reais.problema(o, linhas[0])):
        probs.append(p)
    if preco_proibido(o):  # 06/10 (Beto): programa da Vivara proíbe preço
        probs.append("Vivara não pode sair com preço")
    if o.get("preco") and _brl(o["preco"]) not in "\n".join(linhas):
        probs.append("preço do texto diferente do preço da oferta")
    if (o.get("preco_antigo") and o.get("preco") and o["preco_antigo"] <= o["preco"]
            and any(ln.startswith("De: ~") for ln in linhas)):  # 13/11: sem a linha "De" no post, nada a comparar
        probs.append("'de' menor ou igual ao 'por'")
    # 10/11 (Claude, aplicando a regra da dona de 26/10: "promoções honestas… não ter promoção inflada"): às 09h20 um
    # colar saiu com "De" R$ 98,33 por R$ 23,60 (4,2×) — a fila aprova na coleta e o preço muda depois. Última trava,
    # para oferta de qualquer origem; o que a dona pediu à mão (pedido_dona) continua saindo.
    if (de_inflado(o) and not sinais_de(o).get("pedido_dona") and not o.get("pedido_dona")
            and not (o.get("_copia") and not any(ln.startswith("De: ~") for ln in linhas))  # 15/12: cópia sai sem o "De"
            and (not quando or quando >= REGRA_DE_INFLADO_NO_POST_DESDE)):
        probs.append("'De' inflado (mais de 2× o 'Por')")
    # 08/10 (Rita, 5ª rodada seguida): post de oferta sem a linha "De:" riscada não vai (regra da dona) — última trava
    if ("*Por:*" in (texto or "") and not any(ln.startswith("De: ~") for ln in linhas)
            and (not quando or quando >= REGRA_DE_NO_POST_DESDE)):
        probs.append("sem preço 'De' no post")
    # 13/11 19h40: o "Só:" (sem "De") vale só para o achadinho barato e viral do nicho ou para o pedido da dona
    elif ("*Só:*" in (texto or "") and not any(ln.startswith("De: ~") for ln in linhas)
          and not (achadinho_sem_promo(o) or sinais_de(o).get("pedido_dona") or o.get("pedido_dona")
                   or o.get("_copia"))  # 15/12: cópia de referência sem "De" confiável sai como "Só:"
          and (not quando or quando >= REGRA_DE_NO_POST_DESDE)):
        probs.append("sem preço 'De' no post")
    # 08/10 (revisão): post com 2 links (💌 indique / 🎟️ cupons do dia) — o link do PRODUTO é o do "Compre aqui"; o do
    # site/cupom não pode esconder um "Compre aqui" sem link (texto sem "Compre aqui" = regra antiga, qualquer https)
    compre = re.search(r"Compre aqui:?\**[ \t]*(\S*)", texto or "")
    if not (compre.group(1).startswith("https://") if compre else "https://" in (texto or "")):
        probs.append("sem link")
    # 01/10 (dona): link da Shopee sempre curto — exceto na emergência de 02/10 (fila sem link curto: postar com o link
    # comum é melhor que o grupo parado; o vigia avisa)
    if "shope.ee/an_redir" in texto and not o.get("_emergencia"):
        probs.append("link da Shopee sem encurtar")
    if re.search(r"\bNone\b|\{[a-z]\}", texto):
        probs.append("texto com campo vazio")
    # 13/10 (dona: "agora você tem que conferir sempre" — shampoo Lola saiu 14h32 com preço Prime sem o aviso): preço
    # que só vale em uma condição (Prime, Pix) não sai sem a condição escrita; e Amazon não sai sem a hora do preço
    s = sinais_de(o)
    if s.get("so_prime") and "pra quem é Prime" not in (texto or ""):
        probs.append("preço exclusivo Prime sem o aviso 'pra quem é Prime'")
    if s.get("so_pix") and " no Pix" not in (texto or ""):
        probs.append("preço só no Pix sem o aviso 'no Pix'")
    # 02/01/2027: o leave-in Redken saiu a R$ 186,89 com a referência a R$ 119 (a varredura já barra isso, mas o preço é
    # relido logo antes de postar e a conta não era refeita). Pedido da dona passa.
    try:
        deles, nosso = float(s.get("por_deles") or 0), float(o.get("preco") or 0)
    except (TypeError, ValueError):
        deles = nosso = 0
    if deles and nosso > deles * 1.15 and not (o.get("pedido_dona") or s.get("pedido_dona")):
        probs.append(f"preço subiu: nosso R$ {nosso:.2f}, referência R$ {deles:.2f}")
    # (05/11 dona: sem horário na frente do preço → saiu a trava "Amazon sem a hora do preço")
    # 03/10 (dona apagou o post): "O pato protetor solar muda de cor quando exposto ao sol, mas não muda…" — título que é
    # FRASE traduzida (não nome de produto) nunca vai para o grupo
    t = (o.get("titulo") or "").strip()
    if (re.search(r"\b(quando|mas n[ãa]o|porque|enquanto|se voc[êe]|voc[êe] (pode|vai)|isso|esse produto)\b", t, re.I)
            or (re.match(r"^(O|A|Os|As|Um|Uma|Este|Esta|Esse|Essa)\s", t)
                and not re.match(r"(?i)^O Botic[áa]rio\b", t))  # 10/11: "O Boticário" é o nome da marca, não artigo de frase
            or (t.endswith(".") and len(t.split()) > 8)):
        probs.append("título parece frase traduzida, não nome de produto")
    # 20/12 20h24 (Gustavo: "os anúncios do grupo estão horríveis, perdeu o padrão"): nota de qualidade do post pronto
    # (gancho, nome, De/Por, link curto, foto); abaixo da mínima não sai. Import aqui dentro: o radar do site não leva
    # o módulo (achadinhos importa gosto_dona no topo e o site ficou 4 h parado em 16/12). Vale também para a cópia.
    try:
        from vendas import qualidade_post
        if (p := qualidade_post.problema(o, texto, quando)):
            probs.append(p)
    except ImportError:
        pass
    return probs


def gancho_post(o: dict, n: int = 0, recentes: list[str] | None = None) -> str:
    """Gancho conferido: se a frase escolhida não combina com o tipo do produto, vai uma frase neutra."""
    from vendas import ganchos, destaques_reais
    ot = com_tipo(o)  # 08/10 noite: "Eudora Diva Esplêndida Feminino 100ml" → frase de perfume, não "10 MIL VENDIDOS"
    preco = ot.get("preco") or 0
    # 26/10 (dona): a maioria com 1–2 características REAIS do anúncio (a 1ª opção que passa nas checagens de tipo)
    dr = destaques_reais.frase_para(o, n, recentes, aceita=lambda f: gancho_confere(
        f, ot.get("titulo") or "", ot.get("grupo")) and ganchos.economia_ok(f, preco))
    if dr:
        return dr
    o = ot
    g = _gancho_bruto(o, n, recentes)
    # 06/10 (Rita): frase de economia ("SEM GASTAR MUITO", "GASTANDO POUCO") só até R$ 120
    if gancho_confere(g, o.get("titulo") or "", o.get("grupo")) and ganchos.economia_ok(g, preco):
        return g
    # 05/10: frase neutra também sem "PRECINHO"/"CENTAVO" em produto caro
    uni = _girar([f for f in ganchos.UNIVERSAL if ganchos.economia_ok(f, preco)], n)
    return ganchos.escolher(uni, n, recentes)


def _gancho_bruto(o: dict, n: int = 0, recentes: list[str] | None = None) -> str:
    """Gancho do post: desconto absurdo → preço por unidade em kit → frase do TIPO/CARACTERÍSTICA do produto
    (vendas/ganchos.py) → sinal real de venda / frase universal. `recentes` = ganchos dos últimos posts (não repetir)."""
    from vendas import ganchos, destaques_reais
    d, titulo, preco = o.get("desconto") or 0, o.get("titulo") or "", o.get("preco") or 0
    s0 = sinais_de(o)  # 06/10: achado da Eva (parecido com a foto da divulgação) → gancho de DUPE ("QUEM VÊ JURA…")
    if (g := (s0.get("gancho_dona") or "").strip()) and not NOTA_INTERNA.search(g):  # 09/10: `pedido --texto`
        return g  # 15/10: anotação de agente ("RAFA: REFERÊNCIA PROMOS & CUPONS #2…") saiu como título → descartada
    # 10/10 (Rita, 3ª vez no dia): "QUEM VÊ JURA QUE É DE GRIFE" em relógio de R$ 11 → dupe só a partir de DUPE_PRECO_MIN
    if (s0.get("origem") == "vitrine_fiel" and (preco or 0) >= DUPE_PRECO_MIN
            and (frases := [f for f in ganchos.dupe(titulo) if ganchos.economia_ok(f, preco)])):
        return ganchos.escolher(frases, n, recentes)
    if not de_confiavel(o):
        d = 0  # 02/10: "De" inflado da loja → nada de gancho "XX% OFF"
    if d >= 70 and n % 3 == 0:  # nos grupos o "% OFF" é tempero, não regra — o que domina é o benefício
        return ganchos.escolher([f.format(d=d) for f in ganchos.OFF], n, recentes)
    m = KIT.search(titulo)
    qtd = int(next(g for g in m.groups() if g)) if m else 0
    # 10/10 (Rita): "Kit 12/24/36", "KIT 3 e 2", "Kit 28 ou 14" (variação) e "Kit 4 Peças Modelador + Touca + 2
    # Xuxinhas" (itens diferentes) saíam com "SÓ R$ X CADA" — conta que não existe
    if KIT_VARIADO.search(titulo):
        qtd = 0
    if 2 <= qtd <= 12 and preco and preco / qtd <= 30:  # "60 unidades" de lenço/cápsula: "R$ 0,53 CADA" engana
        return ganchos.escolher([f.format(p=_brl(preco / qtd).upper()) for f in ganchos.KIT], n, recentes)
    tipo = beneficio(titulo, o.get("grupo"))
    if tipo and "PEQUENOS" in tipo and re.search(r"\bhen[êe]\b|capilar|cabelo|alisa", titulo, re.I):
        tipo = None  # 05/10: "Henê Pelúcia Forte" (cabelo) saiu "DIA DAS CRIANÇAS TÁ CHEGANDO" por causa de "Pelúcia"
    if tipo and not familia_confere(tipo, o.get("grupo"), titulo):
        tipo = None  # 01/10 (dona): "ORGANIZE SUA BAGUNÇA" num RELÓGIO ("Curren Portas Relógios…") → frase neutra
    if tipo and (frases := ganchos.candidatos(tipo, titulo, preco=preco)):  # vazia = só frase de economia em produto caro
        return ganchos.escolher(frases, n, recentes)
    # 12/10 (Tati): demaquilante/micelar de marca fora da lista não tem tipo → frase do subtipo em vez da neutra
    if not tipo and (frases := [f for f in ganchos.subtipo(None, titulo, preco)[0] if ganchos.economia_ok(f, preco)]):
        return ganchos.escolher(frases, n, recentes)
    if MASCULINO.search(titulo) and not re.search(r"feminin|unissex|mulher|calcinha", titulo, re.I):
        return ganchos.escolher(ganchos.REPERTORIO[PRA_ELE], n, recentes)
    sinais = s0
    opcoes = []
    vend = sinais.get("vendidos_num", 0) or 0
    social_recente = any(destaques_reais.eh_social(r) for r in (recentes or [])[-(destaques_reais.SOCIAL_JANELA - 1):])
    if vend >= 10000 and not social_recente:  # número real do anúncio (27/10: no máx. 1 a cada 6 posts com nota/vendas)
        opcoes.append(f"MAIS DE {vend // 1000} MIL VENDIDOS 🔥")
    if sinais.get("top"):
        opcoes.append("A GALERA AMOU ESSA 🔥")
    if d >= 60:
        # 01/10 (dona): "PRECINHO DE BUG 🐞" — bug virou joaninha, sem sentido → frase clara
        opcoes.append("PREÇO QUE PARECE ERRO 😱")
    uni = _girar([f for f in ganchos.UNIVERSAL if ganchos.economia_ok(f, preco)], n)  # R$ 207 não é "precinho"
    return ganchos.escolher(opcoes + uni, n, recentes)


def _girar(lista: list, n: int) -> list:
    """08/10 (Tati: "ACHADO DO DIA" 12×, "VALE CADA CENTAVO" 11× em ~400 posts): o escolher pega a 1ª frase livre, e
    as universais saíam sempre na mesma ordem → começa a lista num ponto diferente a cada post."""
    if not lista:
        return lista
    k = (n * 7) % len(lista)
    return lista[k:] + lista[:k]


LUXO = re.compile(  # marcas "caras" que fazem a pessoa parar o dedo (vídeo de divulgação do grupo, 30/09)
    r"(?<!\w)(?:dior|chanel|carolina herrera|lanc[ôo]me|givenchy|ysl|yves saint|prada|michael kors|coach|guess|arezzo|"
    r"schutz|carmen steffens|lacoste|tommy hilfiger|calvin klein|ray-?ban|oakley|vivara|pandora|k[ée]rastase|clinique|"
    # "dolce" sozinho pegava Dolce Gusto (café) e Dolce Arome (cafeteira) como grife — 30/09
    r"victoria.?s secret|jean paul gaultier|paco rabanne|azzaro|montblanc|hugo boss|armani|versace|"
    r"dolce\s*(?:&|e|and)\s*gabbana|d&g|burberry|gucci|fendi|valentino|bvlgari|bulgari|tiffany|cartier|swarovski|"
    r"jimmy choo|marc jacobs|kate spade|longchamp|furla|victor hugo|mont blanc|"
    r"miu miu|rare beauty|rhode|"  # 07/10: marcas do Acervo da dona (vitrine/artes do anúncio)
    r"shiseido|too faced|laneige|fossil|mac cosmetics|kiko|la roche-?posay|sephora collection|lattafa|stanley)(?!\w)",
    re.I)


def ofertas_luxo(horas: int = 36, n: int = 8, preco_de_min: float = 200) -> list[dict]:
    """Ofertas de MARCA com desconto real e preço cheio alto (a vitrine do vídeo de divulgação): aprovadas, com foto e
    link, 'de' ≥ preco_de_min e ≥ 25% off; a melhor de cada tipo de produto, das mais impressionantes para as menos.
    07/10 (revisão): as MESMAS barreiras do grupo — vetada pelas revisoras (pelo produto), perfume de grife sem ml,
    "De" inflado e Vivara (sem preço). Antes o vídeo "destaque" diário (luxo_acervo --novas) podia anunciar "My Way COM
    46% OFF" que o Beto barrou no grupo."""
    from vendas import revisao_fila
    vet = revisao_fila.vetados()
    chaves_vet = revisao_fila.chaves_vetadas(vet)
    ofs = [o for o in sem_repetidos(melhores(horas, 20000)) if o["link_loja"] and o.get("foto")
           and LUXO.search(o["titulo"] or "") and (o.get("preco_antigo") or 0) >= preco_de_min
           and (o.get("desconto") or 0) >= 25 and not MASCULINO.search(o["titulo"] or "")
           and not barrada_na_hora(o) and not revisao_fila.vetada(o, vet, chaves_vet)]
    return sorted(ofs, key=lambda o: ((o["preco_antigo"] or 0) - o["preco"]), reverse=True)[:n]


def ganchos_recentes(limite: int = 60) -> list[str]:
    """Ganchos dos últimos posts do grupo (do mais antigo ao mais novo) — para não repetir frase."""
    linhas = db.consultar("SELECT saida FROM ia_exemplos WHERE fonte = 'grupo' ORDER BY id DESC LIMIT ?", (limite,)) \
        if db.consultar("SELECT 1 FROM sqlite_master WHERE name = 'ia_exemplos'") else []
    from vendas import black_friday  # 04/11: o gancho é a 1ª linha sem o topo da Black
    return [black_friday.sem_topo(r["saida"] or "").split("\n", 1)[0].strip("* ") for r in reversed(linhas)]


def ganchos_recentes_3d(limite: int = 60, dias: int = 3) -> list[str]:
    """27/11: a chamada (1ª linha da legenda) igual voltava até 10 vezes em 18 dias, porque `ganchos_recentes` olha só
    os últimos 60 posts (~1,5 dia). Aqui vêm antes (mais antigas) as chamadas do registro de postados dos últimos
    `dias` dias e depois as 60 de sempre: o `escolher` pula as usadas e, se todas foram, pega a mais antiga."""
    base = ganchos_recentes(limite)
    try:
        from vendas import black_friday
        antigas = []
        for x in _postados_do_registro(dias):
            g = black_friday.sem_topo(x["legenda"]).split("\n", 1)[0].strip("* ").strip()
            if g and "🛍️" not in g:
                antigas.append(g)
        return antigas + base
    except Exception as e:  # noqa: BLE001 — sem o registro, vale a lista de sempre
        print(f"chamadas dos últimos {dias} dias: {type(e).__name__}: {str(e)[:100]}")
        return base


def hora_do_preco(o: dict, agora: datetime | None = None) -> str:
    """Amazon (Associados): preço exibido fora da API precisa da data/hora em que foi conferido. "11h40" se foi hoje,
    "29/09 23h10" se não. Vazio para as outras lojas (a dona não quer rodapé nem carimbo à toa)."""
    if not re.search(r"amazon\.com\.br|amzn\.to|link\.amazon", o.get("link_loja") or "", re.I) or not o.get("atualizado_em"):
        return ""
    try:
        t = datetime.strptime(str(o["atualizado_em"])[:16], "%Y-%m-%d %H:%M")
    except ValueError:
        return ""
    hora = f"{t.hour}h{t.minute:02d}"
    return hora if t.date() == (agora or datetime.now()).date() else f"{t:%d/%m} {hora}"


# 02/10 (dona: "a gente não precisa mentir; não precisa barrar a marca, só quando o preço estiver ok"): lojas cujo
# preço "De" é inflado de propósito (koksara.kbeauty: "De" ~70% fixo, mini com o "De" do tamanho cheio) → a oferta
# pode sair, mas SEM "De" riscado e sem gancho de "% OFF"; a trava acima_do_mercado continua valendo.
LOJAS_DE_INFLADO = ("457864097",)


_DESC_LOJA: dict = {}


def _loja_desconto_fixo(link: str) -> bool:
    """02/10 (Beto): loja da Shopee em que quase TODAS as peças têm o mesmo desconto (Vizzela: 23–25% em 20 de 20;
    "De" = preço ÷ 0,75) → o "De" é inventado. ≥ 8 ofertas e ≥ 80% delas a ±2 pontos da mediana (≥ 15%)."""
    from statistics import median
    m = re.search(r"shopee\.com\.br/product/(\d+)/", link or "")
    if not m:
        return False
    if not _DESC_LOJA:
        por: dict[str, list[int]] = {}
        for r in db.consultar("SELECT link_loja, desconto FROM ofertas WHERE fonte = 'shopee_afiliados' AND desconto > 0 "
                              "AND visto_em >= datetime('now','localtime','-7 days')"):
            s = re.search(r"/product/(\d+)/", r["link_loja"] or "")
            if s:
                por.setdefault(s.group(1), []).append(r["desconto"])
        for s, ds in por.items():
            med = median(ds)
            _DESC_LOJA[s] = len(ds) >= 8 and med >= 15 and sum(abs(d - med) <= 2 for d in ds) >= 0.8 * len(ds)
        _DESC_LOJA.setdefault("_", False)
    return _DESC_LOJA.get(m.group(1), False)


def de_confiavel(o: dict) -> bool:
    """Loja normal → confia no "De". Loja da lista (ou com desconto igual em quase tudo) → o "De" só aparece quando é
    REAL (dona 02/10: "onde a oferta for real pode deixar o De"): até 20% acima da mediana do mesmo produto nas outras
    lojas (preço normal de mercado). 14/10: com DE_INFLADO_LIBERADO o "De" da loja sai sempre."""
    if DE_INFLADO_LIBERADO:
        return True
    link = o.get("link_loja") or ""
    if not any(f"/product/{s}/" in link for s in LOJAS_DE_INFLADO) and not _loja_desconto_fixo(link):
        # 08/10 (revisão + Rita/Beto: CeraVe 50 ml R$ 65,99 com "De" 119,98, mercado a R$ 54): em loja COMUM, quando o
        # "Por" já é o preço normal do mercado e o "De" passa de 1,5× a mediana, o desconto só existe pelo "De" inflado
        # → não risca o "De" (nem gancho de % OFF). Loja oficial fica de fora (o "De" dela é o de tabela da marca).
        if sinais_de(o).get("oficial") or not o.get("preco_antigo"):
            return True
        med = mediana_mercado(o)
        return not (med and o.get("preco", 0) >= med and o["preco_antigo"] > 1.5 * med)
    med = mediana_mercado(o)
    return bool(med and o.get("preco_antigo") and o["preco_antigo"] <= 1.2 * med and o.get("preco", 0) < med)


DUPE_PRECO_MIN = 35.0
PONTOS_FAIXA_COMISSAO = 15.0  # a pontuação das candidatas vai de ~35 a ~72


def faixa_comissao(o: dict) -> int:
    """Quanto a oferta nos paga, em 3 faixas (2 = paga bem, 1 = médio, 0 = pouco ou não sei). Shopee: a taxa vem da
    Open API em sinais.comissao (0,03 a 0,20+). Tabela do Amazon Associados Brasil conferida em 10/10: beleza 13%,
    roupas 11%, bolsas e calçados 7%. Mercado Livre ~8% em beleza; Océane 7% (programa #SQUAD)."""
    c = pct_comissao(o) / 100  # 04/11: o ML grava 24 (%), antes qualquer ML com 5% contava como "paga bem"
    loja = (o.get("loja") or "").lower()
    if "amazon" in loja or str(o.get("fonte") or "").startswith("amazon") or str(o.get("id") or "").startswith("amz"):
        return 2 if o.get("grupo") in ("beleza", "cabelo", "perfume", "moda") else 1
    if c >= 0.10:
        return 2
    if c >= 0.07 or "mercado livre" in loja or "oc" in loja and "ane" in loja:
        return 1
    return 0
KIT_VARIADO = re.compile(r"(?i)\b\d{1,3} ?/ ?\d{1,3}\b|\b\d{1,3} (?:ou|e) \d{1,3}\b|\bkit\b[^|]*\+|"
                         r"\bkit ?\d{1,3} ?pe[çc]as\b|"  # "Kit 4 peças Touca Faixa Modelador… com Xuxinhas" = peças diferentes
                         # 13/11 (Rita 18/10 e 22/10): pincéis/argolas/brincos/anéis de um kit são de modelos diferentes,
                         # e "Kit 5 10 15" (meias) é variação de quantidade → "SÓ R$ X CADA" seria conta que não existe
                         r"\bpinc[ée]is\b|\bargolas\b|\bbrincos\b|\ban[ée]is\b|\bkit \d{1,3}(?: \d{1,3}){1,}\b")
PRIME_TESTE = "https://www.amazon.com.br/prime?tag=bellalucce-20"  # 10/10: teste grátis do Prime com a NOSSA etiqueta

# 09/11 (estudo dos canais concorrentes, proposta do ritmo item 4 — ideia do Claude, NÃO ligada): o canal que mais rende
# por inscrito explica em 1 linha por que a oferta vale. Só sai com FATO do próprio dado da oferta; sem fato, sem linha.
# Desligada = legenda idêntica à aprovada. Liga com POR_QUE_VALE = True ou dados/achadinhos/por_que_vale.json
# {"ligado": true} — só com o sim da dona.
POR_QUE_VALE = False
PQV_MEDIANA_MIN = 10      # % abaixo da mediana do mesmo produto para valer a pena dizer
PQV_NOTA_MIN = 4.8
PQV_VENDIDOS_MIN = 1000   # "muitas vendas"


def por_que_vale_ligado() -> bool:
    if POR_QUE_VALE:
        return True
    try:
        arq = config.DADOS / "achadinhos" / "por_que_vale.json"
        return bool(arq.exists() and json.loads(arq.read_text(encoding="utf-8-sig")).get("ligado") is True)
    except Exception:  # noqa: BLE001 — arquivo quebrado = desligado
        return False


def por_que_vale(o: dict, gancho: str = "", tem_selo: bool = False) -> str:
    """1 linha curta com o fato que prova a oferta, na ordem: menor preço em 30 dias (histórico) → desconto + cupom
    que soma (preço com cupom calculado no anúncio) → X% abaixo da mediana do mesmo produto → nota ≥ 4,8 com muitas
    vendas. '' quando nenhum fato se prova (nunca inventa) ou quando o fato já está no post (selo, gancho)."""
    preco = o.get("preco") or 0
    if not preco:
        return ""
    # 1) menor preço em 30 dias: o selo_preco já diz isso no PC; aqui só quando o selo não saiu (nuvem: HIST_EXTERNO)
    if not tem_selo and o.get("id"):
        if HIST_EXTERNO is not None:
            d_m = HIST_EXTERNO.get(o["id"])
            h = {"dias": d_m[0], "minimo": d_m[1]} if d_m and len(d_m) >= 2 else None
        else:
            h = historico(o["id"], 30)
        if h and (h.get("dias") or 0) >= HIST_MIN_DIAS and h.get("minimo") and preco < h["minimo"]:
            return f"💡 Menor preço dos últimos {min(h['dias'], 30)} dias no nosso radar"
    sinais = sinais_de(o)
    # 2) cupom do anúncio que soma com o desconto: "De" confiável + preço com cupom calculado e menor que o "Por"
    cc = sinais.get("preco_com_cupom")
    de = o.get("preco_antigo") or 0
    if (sinais.get("cupom_pagina") and isinstance(cc, (int, float)) and 0 < cc < preco and de > preco
            and de_confiavel(o)):
        return f"💡 Desconto + cupom somam: {round((1 - cc / de) * 100)}% a menos que o preço cheio"
    # 3) X% abaixo da mediana do mesmo produto nas outras ofertas da semana
    med = mediana_mercado(o)
    if med and preco < med:
        pct = round((1 - preco / med) * 100)
        if pct >= PQV_MEDIANA_MIN:
            return f"💡 {pct}% abaixo do preço comum desse produto nesta semana"
    # 4) nota alta com muitas vendas (sem repetir o que o gancho já diz)
    nota = o.get("nota")
    vend = sinais.get("vendidos_num") or _vendidos_num(str(o.get("vendidos") or ""))
    if (isinstance(nota, (int, float)) and nota >= PQV_NOTA_MIN and vend >= PQV_VENDIDOS_MIN
            and not re.search(r"(?i)vendid|nota|estrela|avalia", gancho or "")):
        qtd = f"{vend // 1000} mil" if vend >= 1000 else str(vend)
        return f"💡 Nota {nota:.1f} com mais de {qtd} vendidos".replace(".", ",", 1)
    return ""


LINHA_CARRINHO_AMAZON = "_Não vai comprar agora? Põe no carrinho pelo link pra não perder._"


def legenda_post(o: dict, n: int = 0, recentes: list[str] | None = None, marcar: bool = False) -> str:
    """Legenda no formato dos grupos: GANCHO → loja → produto → De/Por → cupom → link → aviso.
    marcar=True (só a rodada de verdade): Shopee sai com o link marcado deste post (marcador_post, 04/11)."""
    gancho = gancho_post(o, n, recentes)
    if recentes is not None:
        recentes.append(gancho)  # a própria rodada também não repete
    # 01/10 (dona, print do "Ofertas Entre Mulheres"): 🛍️ produto / "De:" riscado / 🗣️ *Por:* / 🛒 *Compre aqui:*
    por = f"🗣️ *Por:* {_brl_zap(o['preco'])}"
    # 09/10 (Claude): ML com desconto só no Pix (Too Faced 197,10 no Pix × 219 no cartão) — dizer "no Pix", senão
    # quem paga no cartão acha que o preço é mentira
    # 13/10 (Claude): os sinais chegam do banco como TEXTO — com isinstance(dict) o "no Pix" e o "pra quem é Prime"
    # nunca saíam no post de verdade (Lola Meu Cacho 14h32 saiu sem o aviso de Prime) → sinais_de
    sinais = sinais_de(o)
    if sinais.get("so_pix"):
        por += " no Pix"
    # 10/10 (oferta que a dona mandou: escova Britânia "Mega Oferta Prime"): preço EXCLUSIVO Prime na Amazon — dizer,
    # senão quem não é Prime abre e vê outro preço; e oferecer o teste grátis pelo NOSSO link (dona, 09/10)
    so_prime = bool(sinais.get("so_prime"))
    if so_prime:
        por += " pra quem é Prime"
    # 05/11 18h07 dona: "pare de colocar horário na frente do preço… tem cliente que está se confundindo, achando que a
    # promoção só vai até aquele horário… só não põe nada" — substitui a regra de 30/09 (hora da Amazon junto do preço)
    # 13/11 19h40 (dona: "Só pq não está em promoção não quer dizer que NAO pode postar"): sem "De" na legenda o post
    # não promete desconto — preço como "Só:" e chamada de achadinho, nunca frase de promoção
    mostra_de = bool(o.get("preco_antigo") and de_confiavel(o) and float(o["preco_antigo"]) > float(o.get("preco") or 0))
    # 15/12: cópia de referência com "De" inflado sai sem o "De". 29/12: a referência e a bomba que o robô põe na frente
    # (pedido com origem) passavam sem `_copia` e saíam com ele (5 posts de 18 a 26/12, até 4,2×). O pedido DELA não muda.
    if mostra_de and (o.get("_copia") or o.get("pedido_origem")) and de_inflado(o):
        mostra_de = False
    if not mostra_de:
        por = por.replace("🗣️ *Por:*", "💰 *Só:*", 1)
        if GANCHO_DE_PROMO.search(gancho):
            gancho = GANCHOS_SEM_PROMO[(n + len(o.get("id") or "")) % len(GANCHOS_SEM_PROMO)]
    nome_post = titulo_do_post(o)
    if pra_que_serve.precisa(o):  # 16/12 19h08: o nome também ganha as palavras-chave em português (pra pessoa pesquisar)
        nome_post = pra_que_serve.nome_com_traducao(nome_post)
    linhas = [f"*{gancho}*", "", f"🛍️ {nome_post}"]
    if oque := pra_que_serve.linha_do_post(o):  # 16/12: coreano/inglês diz em português o que é e pra que serve
        linhas.append(oque)
    linhas.append("")
    try:  # 04/11 (dona: "sempre vai pôr referência a Black, sempre"): esquenta e Black — topo no alto da legenda
        from vendas import black_friday
        if topo := black_friday.topo_da_legenda(None, n):
            linhas = [topo, ""] + linhas
    except Exception:  # noqa: BLE001 — a Black nunca derruba a legenda
        pass
    if mostra_de:
        linhas.append(f"De: ~{_brl_zap(o['preco_antigo'])}~")
    linhas.append(por)
    if selo := selo_preco(o):
        linhas.append(selo)
    if ja := linha_vendido(sinais):  # 18/11: o contador que a dona apontou (só a porcentagem, nunca horário: 05/11)
        linhas.append(ja)
    if por_que_vale_ligado():  # 09/11: chave DESLIGADA; ligada, só sai com fato do dado da oferta
        try:
            if pqv := por_que_vale(o, gancho, tem_selo=bool(selo)):
                linhas.append(pqv)
        except Exception:  # noqa: BLE001 — a linha extra nunca derruba a legenda
            pass
    # 08/10 (Vitória, 20 líderes): "Loja oficial" escrito no post dá confiança para clicar — 08/10 noite (Rita): só se
    # a loja for oficial DA MARCA do produto (revendedora Shopee Mall, como a koksara, não)
    if loja_oficial_da_marca(o):
        linhas.append("✔️ Loja oficial")
    if o.get("cupom"):
        linhas.append(f"🎟️ Cupom: *{o['cupom']}*")
        # 09/10 (dona: "pode pôr"): no site da Océane, quem chega pelo NOSSO link vê a bolinha da Bella Lucce com o
        # cupom para copiar (recurso do programa #SQUAD) — avisar ajuda a pessoa a usar o cupom
        if o.get("fonte") == "oceane_afiliados":
            linhas.append("_Ao abrir o link, aparece a bolinha da Bella Lucce com o cupom pra copiar 💗_")
    elif sinais.get("cupom_pagina"):
        # 14/10 (dona: "às vezes o preço tá diferente mas é só a pessoa pôr o cupom q desce"): o "Por" é o da página e
        # o cupom do próprio anúncio baixa mais — dizer quanto fica, para ninguém achar que o preço é mentira
        cc = sinais.get("preco_com_cupom")
        linhas.append(f"🎟️ Ative o cupom de {sinais['cupom_pagina']} na página"
                      + (f" → fica *{_brl_zap(cc)}*" if isinstance(cc, (int, float)) and cc < (o.get("preco") or 0) else ""))
    # 30/09 (dona): SEM rodapé nas mensagens ("Preço de… pode mudar. #publi · Associado Amazon…") — o aviso de
    # afiliado fica no site e na descrição do grupo, não em cada post
    link = None
    if marcar:  # 04/11 (plano vender e crescer, item 1): marcador por canal e por post (só Shopee)
        try:
            from vendas import marcador_post
            link = marcador_post.link_do_post(o, "whatsapp")
        except Exception:  # noqa: BLE001 — sem marcador, o link de sempre
            link = None
    try:  # 04/11: e uma frase com "Black" no corpo (hashtag ou "preço de Black"), variando
        from vendas import black_friday
        if fr := black_friday.frase(None, n):
            linhas += ["", fr]
    except Exception:  # noqa: BLE001
        pass
    base = link_afiliado(o['link_loja'], canal='whatsapp')
    try:  # 21/11 13h10 (dona: "Pode, link nosso"): página nossa que conta o clique, só se já está no ar com este destino
        from vendas.integracoes import link_contador
        contado = link_contador.para_o_post(base)
    except Exception:  # noqa: BLE001 — sem a página, o link de sempre
        contado = None
    linhas += ["", f"🛒 *Compre aqui:* {contado or link or base}"]  # post do grupo = WhatsApp
    # 25/11 18h20 (dona "sim p tudo" ao item 15b de 18/11): na Amazon, o carrinho feito pelo nosso link e comprado em até
    # 89 dias também paga comissão. Linha curta logo abaixo do link, só na Amazon, sem horário (regra dela de 05/11).
    if "amazon." in (o.get("link_loja") or "").lower():
        linhas.append(LINHA_CARRINHO_AMAZON)
    if so_prime:
        return "\n".join(linhas + ["", f"_Não é Prime? Dá pra testar grátis por 30 dias:_ {PRIME_TESTE}"])
    # 29/12 0h11 (dona): nada de indicação dentro do grupo ("Eu não quero nada disso"); saiu a linha "Indique pra uma amiga"
    if n % 5 == 2 and not o.get("cupom") and (c := _cupom_shopee_manha(o)):
        linhas += ["", f"🎟️ Resgate os cupons do dia: {c}"]
    return "\n".join(linhas)


def com_tipo(o: dict) -> dict:
    """A oferta com o título completado pelo tipo (tipo_completado) — para escolher e conferir o gancho."""
    t = tipo_completado(o)
    return {**o, "titulo": t} if t and t != (o.get("titulo") or "") else o


def _com_o_tipo(curto: str, inteiro: str, n: int) -> str:
    """20/11 20h55 (Claude): o corte tirou a palavra que diz o que é → ela volta, antes do tamanho se ele fecha o nome
    ("L'Oréal Professionnel Absolut Repair Shampoo 750ml"). Sem ela, a regra da dona de 23/10 barrava a oferta."""
    if curto == inteiro:
        return curto
    from vendas import titulo_regras
    tipo = titulo_regras.tipo_que_falta(curto, inteiro)
    if not tipo or len(curto) + 1 + len(tipo) > n:
        return curto
    if (m := re.search(r"\s(" + TAMANHO_TITULO.pattern.removeprefix("(?i)") + r")$", curto, re.I)):
        return f"{curto[:m.start()]} {tipo} {m.group(1)}"
    return f"{curto} {tipo}"


def titulo_do_post(o: dict) -> str:
    """Nome do produto no post: limpo, cortado e — 08/10 noite — com o tipo quando o título só diz marca + linha.
    12/10: o que é só palavra de busca/enfeite/tipo empilhado SAI do nome (titulo_regras.consertar) em vez de a oferta
    ser barrada — a fila tinha ficado sem moda. Desliga em config/achadinhos.json → "titulo_conserta": false."""
    t = limpar_titulo(o.get("titulo") or "")
    inteiro = tipo_completado({**o, "titulo": t}) or t
    t = cortar(inteiro, 100)
    t = _com_o_tipo(t, inteiro, 100)
    try:
        if canais().get("titulo_conserta") is False:
            return t
    except Exception:  # noqa: BLE001 — sem config (teste): conserta
        pass
    from vendas import titulo_regras
    if (o.get("grupo") or "") == "moda":   # 12/10 (Rita): "Sandalia", "Tenis", "Ziper" saem com acento
        t = titulo_regras.acentuar(t)
    if o.get("_copia"):  # 30/12: na cópia o nome é consertado, não barrado
        t = titulo_regras.nome_da_copia(t)
    return sem_palavra_repetida(titulo_regras.consertar(t, o.get("grupo") or ""))


_PALAVRA_DUPLA = re.compile(r"(?i)\b(\w{3,})(\s+\1\b)+")


def sem_palavra_repetida(t: str) -> str:
    """28/11 21h34 (Claude; caixa HERMES 20h10: saiu no grupo «Manta Casal… Cereja Cereja 1.1 G Branca»): palavra
    repetida em seguida (3+ letras) fica uma vez só, menos nome que se repete de propósito (pisca pisca, tic tac…)."""
    from vendas import titulo_regras

    def troca(m):
        return m.group(0) if titulo_regras._NOME_REPETIDO_OK.match(f"{m.group(1)} {m.group(1)}") else m.group(1)
    return _PALAVRA_DUPLA.sub(troca, str(t or ""))


def _cupom_shopee_manha(o: dict, agora: datetime | None = None) -> str | None:
    """08/10 (Vitória, 20 líderes: modelo Promos da Ca): de manhã, 1 a cada 5 posts da Shopee lembra de resgatar os
    cupons do dia — com o NOSSO link curto que a Cora conferiu em cupons_dia.json (sem cupom do dia, não sai)."""
    agora = agora or datetime.now()
    if agora.hour >= 12 or "shopee" not in (o.get("link_loja") or "").lower():
        return None
    from vendas import datas
    # 08/10 (revisão): "shopee" minúsculo da Cora também vale; o arquivo fora do formato já volta [] em cupons_do_dia
    return next((str(c["link"]) for c in datas.cupons_do_dia(agora.date())
                 if str(c.get("loja") or "").strip().lower() == "shopee" and "s.shopee.com.br/" in str(c["link"])), None)


SITE_URL = "https://bellalucce.github.io"
# 4 posts/dia de produto NOSSO no grupo (exposição grátis; 30/09: 1 visita/semana no ML). Eram (10, 13, 16, 19).
# 10/11 16h40 (dona: "estuda aí por que que não tá vendendo. E resolve"; estudo 30-Planos/2026-11-10-por-que-nao-vende):
# 11 dos 15 itens comprados pelo grupo saíram entre 18h e 21h, e a meta conta venda da NOSSA loja. Decisão do Claude:
# continuam 4 por dia, 1 no almoço e 3 de noite.
# 13/11 18h12 (dona: "No grupo tá MT repetitivo só coisas da nossa loja precisamos de variedade tá bem ruim"): 3 por
# dia (almoço, começo e fim da noite, quando o grupo compra), nunca de hora em hora.
HORAS_LOJA = (12, 18, 20)


CAMPEOES_ML = ("batom_magico", "po_max_love")   # 19/11: os que já venderam no ML (estoque.vendas)


def noite_ml_arq() -> Path:
    return config.DADOS / "loja" / "noite_ml.json"


def noite_ml(agora: datetime | None = None) -> dict | None:
    """19/11 16h13 (dona: "pode fazer o negocio da 19 hrs"): noite de divulgação das UNIDADES baratas do ML no grupo
    (um produto da loja por hora, com o link do anúncio dela no ML). Vale só no `dia` do arquivo
    dados/loja/noite_ml.json → {"dia": "AAAA-MM-DD", "horas": [19, 20, 21], "ordem": [sku, ...]}."""
    agora = agora or datetime.now()
    try:
        d = json.loads(noite_ml_arq().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict):
        return None
    if d.get("dia") != agora.date().isoformat():
        # 19/11 21h57 (Claude; meta de 1 venda não bateu, e meta que não bate acumula para o dia seguinte): outros dias
        # na lista "outros_dias" ([{"dia", "horas", "ordem"}]), sem mexer no dia que está valendo
        d = next((x for x in d.get("outros_dias") or [] if isinstance(x, dict)
                  and x.get("dia") == agora.date().isoformat()), None)
        if d is None:
            return None
    horas = [int(h) for h in d.get("horas") or [] if str(h).isdigit() and 8 <= int(h) <= 22]
    return {**d, "horas": horas} if horas else None


def horas_da_loja() -> tuple[int, ...]:
    """As horas do post da nossa loja no grupo. 10/11 (lido no registro): com o ritmo por hora (05/11) as "horas do
    grupo" viraram TODAS as 14 horas do dia e o post da loja saiu de hora em hora (8 vezes até as 16h, com 4 combinados).
    Com o ritmo ligado valem as HORAS_LOJA que são hora do grupo; se nenhuma for (ritmo de poucos horários), as horas do
    grupo, como desde 04/11."""
    base = HORAS_BOOM if boom_shopee() else HORAS_LOJA
    if nm := noite_ml():   # 19/11 16h13 (dona: "pode fazer o negocio da 19 hrs"): + as horas da noite do ML, só no dia
        base = tuple(sorted(set(base) | set(nm["horas"])))
    do_ritmo = _horas_do_ritmo()
    if not do_ritmo:
        return base
    return tuple(h for h in base if h in do_ritmo) or do_ritmo


# 13/11 15h56 (dona: "quando for [aprovado o CNPJ], você vai ter que dar um boom na Shopee"): por 7 dias depois da
# aprovação (dados/loja/boom_shopee.json, escrito por vendas.shopee_cnpj) o post da nossa loja no grupo sai o dobro.
HORAS_BOOM = (10, 13, 16, 18, 20, 21)  # 13/11 18h12: era 8 por dia; com o pedido de variedade, 6 (decisão do Claude)
BOOM_DIAS = 7


def boom_shopee(agora: datetime | None = None) -> bool:
    try:
        d = json.loads((config.DADOS / "loja" / "boom_shopee.json").read_text(encoding="utf-8"))
        desde = datetime.fromisoformat(str(d["desde"]))
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return desde <= (agora or datetime.now()) < desde + timedelta(days=BOOM_DIAS)


def _horas_do_ritmo() -> tuple[int, ...] | None:
    """04/11 22h (revisão): com o ritmo do grupo ligado, as horas cheias dele (fora delas a rodada não posta); senão None."""
    try:
        from vendas import ritmo
        return ritmo.horas_do_grupo()
    except Exception:  # noqa: BLE001
        return None


def foco_loja(agora: datetime | None = None, cfg: dict | None = None) -> dict | None:
    """14/10 (dona disse SIM à Vitória): config/midia.json → foco_loja valendo AGORA (desde ≤ agora ≤ ate) ou None.
    Dentro da janela o grupo/Telegram e a vitrine do site mostram SÓ os itens do foco (1 post/dia, alternando)."""
    if cfg is None:
        try:
            cfg = json.loads((config.CONFIG / "midia.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    f = cfg.get("foco_loja") or {}
    agora_txt = (agora or datetime.now()).strftime("%Y-%m-%d %H:%M")
    if f.get("itens") and f.get("desde", "") <= agora_txt <= f.get("ate", ""):
        return _cartao_da_vez(_foco_do_dia(f, agora_txt))
    return None


def _cartao_da_vez(foco: dict) -> dict:
    """24/12: item com `reservas` = [{"foto", "estoque"}]: se uma peça do cartão principal zerou, sai a 1ª reserva com
    todas as peças em casa. Nenhuma serve: fica o principal, que não sai por falta de peça. No servidor (sem estoque) vale
    o que o PC escolheu e mandou (nuvem._midia_para_servidor). Não mexe no arquivo."""
    if not any(it.get("reservas") for it in foco["itens"]):
        return foco
    tem = [i["sku"] for i in _estoque_itens() if i["qtd"] > 0]
    if not tem:
        return foco

    def _cabe(c: dict) -> bool:
        return bool(c.get("estoque")) and all(any(s.startswith(p) for s in tem) for p in c["estoque"])

    def _item(it: dict) -> dict:
        if not it.get("reservas") or _cabe(it):
            return it
        r = next((r for r in it["reservas"] if _cabe(r) and (config.RAIZ / r["foto"]).is_file()), None)
        return {**it, "foto": r["foto"], "estoque": r["estoque"]} if r else it
    return {**foco, "itens": [_item(it) for it in foco["itens"]]}


def _foco_do_dia(foco: dict, agora_txt: str) -> dict:
    """22/12 (Opus 5.6, vendas; a janela do foco vai até 31/12 e os 2 kits diziam "Kit Presente de Natal 🎄" e "amigo
    secreto" até o fim): item com `a_partir` = {"quando": "AAAA-MM-DD HH:MM", "nome"/"legenda"/"foto"/"chamada": …} passa
    a sair com esse texto sozinho no dia. Vale no grupo e na vitrine do site, no PC e no servidor. Não mexe no arquivo."""
    def _item(it: dict) -> dict:
        novo = it.get("a_partir") or {}
        if not novo.get("quando") or agora_txt < str(novo["quando"]):
            return it
        return {**it, **{k: novo[k] for k in ("nome", "legenda", "foto", "chamada") if novo.get(k)}}
    return {**foco, "itens": [_item(it) for it in foco["itens"]]}


def _estoque_ml() -> dict:
    """{MLB: disponível} dos anúncios ativos do ML no Hermes ({} = sem dado, ex.: no servidor)."""
    try:
        from vendas import estoque
        return {a["id_externo"]: a["disponivel"] for a in estoque.anuncios() if a["canal"] == "ml" and a["ativo"]}
    except Exception:  # noqa: BLE001 — sem tabela/banco: sem dado
        return {}


def _estoque_itens() -> list:
    try:
        from vendas import estoque
        return estoque.itens()
    except Exception:  # noqa: BLE001
        return []


def itens_do_foco(cfg: dict, foco: dict, so_shopee: bool = True) -> list[tuple[str, dict, bool]]:
    """[(chave, produto no formato de config/midia.json → produtos, disponível)] na ordem do foco. Produto da loja = só o
    link da Shopee (a promo é da Shopee); kit do ML = link do NOSSO anúncio. Disponível = foto existe e tem estoque — o
    servidor não tem o estoque do Hermes: lá vale o que o PC mediu (foco_loja._estoque_pc, gravado em exportar_estado)."""
    from vendas import midia
    prods, kits = cfg.get("produtos") or {}, {k.get("mlb"): k for k in cfg.get("kits_ml") or []}
    tem_itens, disp_ml, medido_pc = bool(_estoque_itens()), _estoque_ml(), foco.get("_estoque_pc") or {}
    out = []
    for it in foco.get("itens") or []:
        if it.get("sku") in prods:
            chave, p = it["sku"], dict(prods[it["sku"]])
            if so_shopee:
                p["links"] = {c: u for c, u in (p.get("links") or {}).items() if "shopee" in u}
                p["foto"] = p.get("foto_grupo") or p.get("foto")
                p["preco"] = " · ".join(x for x in str(p.get("preco") or "").split(" · ") if "Shopee" in x)
            if sid := _id_shopee(p):   # 14/12: guarda o id ANTES de trocar pelo link curto (que não tem id)
                p["_shopee_id"] = sid
            if it.get("link"):  # link próprio do item (ex.: curto oficial da Shopee) no lugar do comprido
                p["links"] = {"Shopee": it["link"]}
            ok = midia.tem_estoque(chave) if tem_itens else medido_pc.get(chave, True)
        elif it.get("kit_ml") in kits:
            k, chave = kits[it["kit_ml"]], f"kit_ml:{it['kit_ml']}"
            mlb = k["mlb"]
            p = {**k, "links": {"Mercado Livre": it.get("link") or f"https://produto.mercadolivre.com.br/{mlb[:3]}-{mlb[3:]}"}}
            if it.get("frete_gratis"):
                p["preco"] = f"{k.get('preco', '')} · frete grátis".strip(" ·")
            ok = disp_ml.get(mlb, 0) > 0 if disp_ml else medido_pc.get(chave, True)
        elif it.get("id") and it.get("link") and it.get("foto"):
            # 22/10 (dona: "já posta no grupo os que tão no ar"): kit novo da Revenda descrito no próprio item (nome,
            # link do NOSSO anúncio, foto, preço); estoque = todos os prefixos de 'estoque' com qtd > 0
            chave = f"item:{it['id']}"
            p = {k: it[k] for k in ("nome", "foto", "preco") if it.get(k)}
            p["links"] = {"Mercado Livre" if "mercadoli" in it["link"] else "Shopee": it["link"]}
            if it.get("anuncio") and "Shopee" in p["links"]:   # 14/12: id do anúncio na Shopee (preço de hoje e estoque do anúncio)
                p["_shopee_id"] = str(it["anuncio"])
            if it.get("anuncio_ml"):   # 22/12: link curto do ML não traz o número do anúncio (foco_ml lê o preço por ele)
                p["_ml_id"] = str(it["anuncio_ml"])
            itens_est = _estoque_itens()
            ok = (all(any(i["sku"].startswith(pre) and i["qtd"] > 0 for i in itens_est) for pre in it.get("estoque") or [])
                  and len({i["sku"] for i in itens_est if i["qtd"] > 0 and i["sku"].startswith(tuple(it.get("estoque") or []))})
                  >= int(it.get("cores_minimas") or 0)
                  if tem_itens else medido_pc.get(chave, True))
        else:
            continue
        if it.get("legenda"):
            p["legendas"] = [it["legenda"]]
        if it.get("chamada"):
            p["chamada"] = it["chamada"]
        ok = bool(ok and p.get("links") and p.get("foto") and (config.RAIZ / p["foto"]).is_file())
        try:  # 30/11 22h35: "N cores"/"N tons" da legenda = o que está à venda na Shopee agora (contagem_cores.py)
            from vendas import contagem_cores
            p = contagem_cores.corrigir_produto(p)
        except Exception:  # noqa: BLE001
            pass
        out.append((chave, p, ok))
    return out


def _pecas_do_foco(itens: list, foco: dict) -> list[int] | None:
    """Peças em casa de cada item do foco (0 = fora ou sem dado). No PC lê o estoque do Hermes; no SERVIDOR (sem banco)
    lê o que o PC mediu e mandou em foco["_pecas_pc"] (nuvem._loja_para_servidor). None = sem dado nenhum."""
    from vendas import rodizio_estoque as re_
    base = _estoque_itens()
    if not base:
        medido = foco.get("_pecas_pc")
        return [int(medido.get(c, 0) or 0) if ok else 0 for c, _, ok in itens] if medido else None
    disp_ml, por_id = _estoque_ml(), {f"item:{i.get('id')}": i for i in foco.get("itens") or [] if i.get("id")}
    pecas = []
    for chave, _p, ok in itens:
        if not ok:
            pecas.append(0)
        elif chave in por_id:
            pecas.append(re_.pecas_do_kit(por_id[chave].get("estoque") or [], base))
        elif chave.startswith("kit_ml:"):
            pecas.append(int(disp_ml.get(chave[7:], 0) or 0))
        else:
            pecas.append(re_.pecas_do_produto(chave, base))
    return pecas


def _foco_com_mais_vez_ao_parado(itens: list, foco: dict) -> list:
    """14/12 (dona 09/12 "faça esses aí se tornarem campeão de vendas"; 14/12 "o hermes q deve fazer tudo"): o rodízio do
    foco dava a mesma vez a quem tem 1 peça e a quem tem 7. Só entre os itens que já passam nos crivos (ok: estoque, foto,
    link), o de muita peça em casa repete meia volta depois (vendas/rodizio_estoque.py). Vale no PC e no servidor (que
    recebe as peças em foco["_pecas_pc"]). Sem dado de estoque, igual a antes."""
    try:
        from vendas import rodizio_estoque as re_
        pecas = _pecas_do_foco(itens, foco)
        return re_.reforcar(itens, pecas) if pecas else itens
    except Exception:  # noqa: BLE001 — rodízio é secundário: qualquer falha deixa a ordem de antes
        return itens


def _na_ordem(itens: list, foco: dict) -> list:
    """22/12 (escala dos últimos dias do ano): foco["ordem"] = lista de ids dizendo a volta inteira, com repetição (o Batom
    Mágico 4x em 14 posts, as peças de pouca visita 1x). Sem "ordem", vale o rodízio de sempre. Item fora da lista entra no
    fim, para ninguém sumir por esquecimento; id que não existe é ignorado."""
    ordem = foco.get("ordem") or []
    por_id = {c.split(":", 1)[-1]: (c, p, ok) for c, p, ok in itens}
    volta = [por_id[i] for i in ordem if i in por_id]
    if not volta:
        return _foco_com_mais_vez_ao_parado(itens, foco)   # 14/12: quem tem mais peça em casa entra 2x na volta
    return volta + [x for c, x in por_id.items() if c not in ordem]


def _post_do_foco(cfg: dict, foco: dict, agora: datetime) -> tuple[str, str] | None:
    """1 post/dia (1ª rodada da hora do foco), alternando os itens dia a dia; item sem estoque/foto → o próximo."""
    horas = [int(h) for h in foco.get("horas") or [19]]
    # 22/10 (dona: "já posta… mescla coisa que tá parada"): 'por_hora' = 1 post em CADA hora da lista, girando os itens
    por_hora = bool(foco.get("por_hora"))
    if rh := _horas_do_ritmo():  # 04/11 22h (revisão): ritmo ligado → o foco sai nos horários do grupo
        # 13/11 18h12 (dona: "só coisas da nossa loja"): com o ritmo de hora em hora, 'por_hora' virava 14 posts da loja
        # por dia (o conserto de 10/11 só valia fora do foco). Agora o foco também sai só nas horas da loja.
        horas = list(horas_da_loja()) if por_hora else [horas[0] if horas[0] in rh else min((h for h in rh if h >= horas[0]),
                                                                                default=rh[-1])]
    if agora.minute >= 15 or agora.hour not in (horas if por_hora else horas[:1]):  # sem 'por_hora': 1×/dia
        return None
    itens = itens_do_foco(cfg, foco)
    if not any(ok for _, _, ok in itens):
        return None
    itens = _na_ordem(itens, foco)
    ini = datetime.strptime(foco["desde"][:16], "%Y-%m-%d %H:%M")
    if por_hora:  # nº do post = quantas horas da lista já passaram desde o início da janela (o 1º = item 1)
        hora_agora, dia, d = agora.replace(minute=0, second=0, microsecond=0), 0, ini.date()
        while d <= agora.date():
            for h in sorted(horas):
                t = datetime.combine(d, datetime.min.time()).replace(hour=h)
                dia += t + timedelta(minutes=15) > ini and t < hora_agora
            d += timedelta(days=1)
    else:
        if (ini.hour, ini.minute) >= (horas[0], 15):  # o 1º post é no 1º dia em que a hora cabe na janela → item 1
            ini += timedelta(days=1)
        dia = (agora.date() - ini.date()).days
    from vendas import foco_ml   # 22/12: item com link do ML só sai com preço, estoque e situação lidos na hora
    p = foco_ml.da_vez(itens, dia, foco, agora)
    if p is None:
        return None
    legenda = p["legendas"][dia % len(p["legendas"])] if p.get("legendas") else p["nome"]
    pr = promo_valendo(p, agora) or {}
    if pr:
        url = p["links"].get(pr.get("canal", "Shopee")) or next(iter(p["links"].values()))
        linhas = ["*DA NOSSA LOJINHA, EM PROMOÇÃO 💖*", "", f"🛍️ {legenda}", "", f"De: ~{pr['de']}~",
                  f"🗣️ *Por:* {pr['por']} _(na {pr.get('canal', 'Shopee')}, {ate_da_promo(pr)})_"]
    else:
        url = next(iter(p["links"].values()))
        linhas = [f"*{chamada_loja(p.get('chamada'), agora)}*", "", f"🛍️ {legenda}"]
        if p.get("preco"):   # 22/12: o preço de hoje da API no lugar do escrito à mão (no servidor, sem leitura, fica o escrito)
            linhas += ["", f"💰 {preco_loja_site({**p, 'promo': None}, agora)}"]
    from vendas.anvisa_frase import rodape   # 29/12: a frase da Anvisa só na peça com número lido no rótulo
    linhas += ["", f"🛒 *Compre aqui:* {url}", "", rodape(p.get("nome"), legenda)]
    return "\n".join(linhas), str(config.RAIZ / p["foto"])


# 13/11 18h58 (dona: "Na nossa lojinha diz q os produtos são novidades. Mas já n são mais então mude a legenda de
# todos"): chamada da loja nunca diz que é novidade/que acabou de chegar/que baixou o preço (isso fica velho e vira
# mentira). Sem chamada própria (ou com uma dessas), gira entre estas, uma diferente a cada post.
CHAMADAS_LOJA = ["DA NOSSA LOJINHA 💖", "DIRETO DA NOSSA LOJINHA PRA VOCÊ 💕", "TEM NA NOSSA LOJINHA ✨",
                 "MIMO DA NOSSA LOJINHA 🎀", "PRA FICAR LINDA GASTANDO POUCO 💄", "ACHADINHO DA NOSSA LOJINHA 🌸",
                 "OLHA ESSE DA NOSSA LOJINHA 👀"]  # 7 (número primo): as horas 12, 18 e 20 nunca caem na mesma
CHAMADA_VELHA = re.compile(r"(?i)novidade|acabou de chegar|chegou|lan[çc]amento|rec[ée]m|\bnov[oa]s?\b|baixou")


def chamada_loja(propria: str | None, agora: datetime) -> str:
    if propria and not CHAMADA_VELHA.search(propria):
        return propria
    return CHAMADAS_LOJA[(agora.toordinal() * 24 + agora.hour) % len(CHAMADAS_LOJA)]


def kits_ml_do_grupo(cfg: dict, agora: datetime, disponivel: dict | None = None) -> list[tuple[str, dict]]:
    """24/11 01h15 (Claude; dona 00h48 "crie os kits bonitinhos de amigo secreto no ml"): com a Shopee em férias o post
    da loja no grupo só girava os produtos avulsos do ML, e os kits de amigo secreto ficavam de fora bem na época. Entra
    o kit de config/midia.json "kits_ml" marcado com "grupo": true, até a data "grupo_ate" (AAAA-MM-DD), com foto e
    com estoque no Hermes (o disponível do anúncio; sem dado de estoque, não entra: nunca anuncia o que acabou)."""
    disp = _estoque_ml() if disponivel is None else disponivel
    if disponivel is None and not disp:  # no SERVIDOR: vale o que o PC mediu (nuvem._loja_para_servidor)
        disp = cfg.get("_estoque_pc_kits_ml") or {}
    out = []
    for k in cfg.get("kits_ml") or []:
        mlb = str(k.get("mlb") or "")
        if not (k.get("grupo") and mlb and k.get("ativo") is not False) or (disp.get(mlb) or 0) <= 0:
            continue
        if k.get("grupo_ate") and agora.strftime("%Y-%m-%d") > str(k["grupo_ate"]):
            continue
        if not (config.RAIZ / str(k.get("foto") or "")).is_file():
            continue
        preco = re.sub(r"\s*\((?:no )?Mercado Livre\)", "", str(k.get("preco") or "")).strip()
        out.append((f"kit_ml:{mlb}", {
            "nome": k.get("nome") or mlb, "foto": k["foto"], "promo": None,
            "preco": f"{preco} · frete grátis no Mercado Livre" if preco else "",
            "links": {"Mercado Livre": f"https://produto.mercadolivre.com.br/{mlb[:3]}-{mlb[3:]}"},
            "legendas": [x for x in [k.get("legenda_grupo"), k.get("nome")] if x]}))
    return out


def post_da_loja(agora: datetime | None = None) -> tuple[str, str] | None:
    """(legenda, foto local) de um produto da PRÓPRIA loja com estoque, em rodízio, nas HORAS_LOJA (1ª rodada da hora).
    Produtos/links/legendas vêm de config/midia.json (os mesmos dos vídeos). None fora do horário ou sem estoque."""
    from vendas import loja_ferias, midia
    agora = agora or datetime.now()
    # 18/11 (Claude): com a loja da Shopee em férias (17/11 13h26, dona) o link da Shopee leva a uma loja fechada. O
    # filtro "só Shopee" é de 06/10; em 07/10 a dona liberou o ML no grupo ("Pode por, já deveria por em tudo… Aceito o
    # risco"). Então, em férias, o post da loja leva o link do ANÚNCIO DELA no ML (e o preço do ML); sem link do ML, não sai.
    ferias = bool(loja_ferias.em_ferias())
    cfg = json.loads((config.CONFIG / "midia.json").read_text(encoding="utf-8"))
    if not ferias and (foco := foco_loja(agora, cfg)):  # 14/10: janela de foco (só as 3 ofertas, 1×/dia) — fora dela, tudo como antes
        return _post_do_foco(cfg, foco, agora)
    horas_loja = horas_da_loja()  # 04/11 22h: ritmo ligado → nos horários do grupo; 10/11: 4 por dia de novo
    if agora.hour not in horas_loja or agora.minute >= 15:
        return None
    prods = cfg["produtos"]

    def _so_shopee(p: dict) -> dict:
        # 06/10 (Kátia): link do ML NUNCA no WhatsApp/Telegram → o grupo só leva o link da Shopee; 'foto_grupo' = foto
        # de UMA unidade (a 'foto' dos vídeos mostra todas as cores); preço só da Shopee
        links = {c: u for c, u in (p.get("links") or {}).items() if not NAO_PERMITE_WHATSAPP.search(u)}
        preco = " · ".join(x for x in str(p.get("preco") or "").split(" · ") if "ML" not in x and "Mercado" not in x)
        return {**p, "links": links, "foto": p.get("foto_grupo") or p.get("foto"), "preco": preco}

    def _so_ml(p: dict) -> dict:
        links = {c: u for c, u in (p.get("links") or {}).items() if NAO_PERMITE_WHATSAPP.search(u)}
        preco = " · ".join(x for x in str(p.get("preco") or "").split(" · ") if "ML" in x or "Mercado" in x)
        # 18/11: legenda feita para a Shopee ("Menos de R$ 13 na nossa lojinha") mentia com o preço do ML → fica fora
        legendas = [x for x in p.get("legendas") or [] if not re.search(r"R\$\s*\d|shopee", x, re.I)]
        # 18/11 18h12: "brilho suave e 6 cores" saiu com o link do ML, onde o gloss só tem a Rose → a conta de cores
        # é da Shopee; sai da frase (e a frase que ainda falar em "N cores" fica fora)
        legendas = [re.sub(r"(?:,\s*|\s+e\s+)\d+\s+cores(?=[.!,;]|\s*$)", "", x, flags=re.I) for x in legendas]
        legendas = [x for x in legendas if not re.search(r"\b\d+\s+cores\b", x, re.I)]
        return {**p, "links": links, "foto": p.get("foto_grupo") or p.get("foto"), "preco": preco, "promo": None,
                "legendas": legendas}

    filtro = _so_ml if ferias else _so_shopee

    def _tem(prefixos: list[str]) -> bool:
        from vendas import estoque
        itens = estoque.itens()
        if not itens and cfg.get("_estoque_pc_kits_grupo") is not None:
            # 24/11 11h35 (Claude): no SERVIDOR o estoque do Hermes é vazio; vale o que o PC mediu (nuvem._loja_para_servidor)
            return "|".join(prefixos) in (cfg.get("_estoque_pc_kits_grupo") or [])
        return all(any(i["sku"].startswith(pre) and i["qtd"] > 0 for i in itens) for pre in prefixos)

    esg = {} if ferias else esgotados_na_shopee(agora)  # 10/11: anúncio esgotado na Shopee não entra no rodízio
    ok = [(k, q) for k, p in prods.items() if (q := filtro(p))["links"] and midia.tem_estoque(k)
          and not esgotado_na_shopee(q["links"], esg) and (config.RAIZ / q["foto"]).exists()]
    # 06/10 (Kátia, dona: "impulsiona os KITS"): kit montado na Shopee pelo Leve Mais por Menos entra no rodízio
    # (config/midia.json → kits_grupo; só com estoque de TODOS os componentes e a foto com as mesmas unidades do kit)
    ok += [(f"kit:{k.get('id', i)}", q) for i, k in enumerate(cfg.get("kits_grupo") or [])
           if not ferias and k.get("ativo") and (q := _so_shopee(k))["links"] and _tem(k.get("estoque") or [])
           and not esgotado_na_shopee(q["links"], esg) and (config.RAIZ / q["foto"]).exists()]
    if ferias:
        ok += kits_ml_do_grupo(cfg, agora)
    if not ok:
        return None
    if ferias:
        # 19/11 13h40 (Claude; dona 12h37 "a gente tem que vender pelo menos mais um hoje"): no ML as vendas vieram do
        # Batom Mágico (4 vendas, o mais visitado) e do Pó Max Love (2 vendas em 17 e 18/11); o rodízio igual dava a
        # mesma vez ao Gloss Gold sem visita. Os campeões entram 2× na volta, a cópia do outro lado do círculo (meia volta
        # de distância): com 3 posts seguidos por dia, nunca sai o mesmo produto 2× no dia.
        for par in [x for x in ok if x[0] in CAMPEOES_ML]:
            i = next(n for n, x in enumerate(ok) if x[0] == par[0])
            ok.insert((i + (len(ok) + 2) // 2) % (len(ok) + 1), par)
    vez = agora.timetuple().tm_yday * len(horas_loja) + horas_loja.index(agora.hour)
    sku, p = ok[vez % len(ok)]
    nm = noite_ml(agora) if ferias else None
    if nm and agora.hour in nm["horas"]:   # noite do ML: o produto daquela hora pela ordem combinada (com estoque e link)
        k = nm["horas"].index(agora.hour)
        fila_nm = [s for s in nm.get("ordem") or [] if s in dict(ok)]
        if fila_nm:
            sku = fila_nm[k % len(fila_nm)]
            p = dict(ok)[sku]
    legenda = p["legendas"][vez % len(p["legendas"])] if p.get("legendas") else p["nome"]
    cabeca = "*DA NOSSA LOJINHA, EM PROMOÇÃO 💖*"
    # 01/10 (dona: "o batom de ursinho é bom pro Dia das Crianças também"): data grande chegando com produto NOSSO
    # (agenda → chegando[].loja_sku) → nas 2 primeiras horas da loja do dia ele entra no lugar do rodízio
    from vendas import datas
    for c in datas.chegando(agora.date()):
        alvo = dict(ok).get(c.get("loja_sku"))
        if alvo and horas_loja.index(agora.hour) < 1:  # 06/10 (Kátia): 1×/dia — 2× repetia o MESMO texto às 10h e 13h
            p = alvo
            legenda = c.get("loja_legenda") or legenda
            cabeca = f"*{c.get('loja_chamada', 'PRESENTE DA NOSSA LOJINHA 🎁')}*"
            break
    pr = promo_valendo(p, agora) or {}
    if pr:
        # 01/10 (dona): "lança meus produtos com promoção, sem promoção fica nada a ver" → mesmo modelo das ofertas
        # (De riscado / Por), com a Promoção de Desconto REAL criada na Shopee (config/midia.json → promo)
        linhas = [cabeca, "", f"🛍️ {legenda}", "", f"De: ~{pr['de']}~",
                  f"🗣️ *Por:* {pr['por']} _(na {pr.get('canal', 'Shopee')}, {ate_da_promo(pr)})_"]
        url = p["links"].get(pr.get("canal", "Shopee")) or next(iter(p["links"].values()))
        linhas += ["", f"🛒 *Compre aqui:* {url}"]
    else:
        linhas = [f"*{chamada_loja(p.get('chamada'), agora)}*", "", f"🛍️ {legenda}"]
        if p.get("preco"):
            linhas += ["", f"💰 {p['preco']}"]
        linhas += ["", f"🛒 *Compre aqui:* {next(iter(p['links'].values()))}"]
    from vendas.anvisa_frase import rodape   # 29/12: a frase da Anvisa só na peça com número lido no rótulo
    linhas += ["", rodape(p.get("nome"), legenda)]
    return "\n".join(linhas), str(config.RAIZ / p["foto"])


# 03/11 (dona): "para de ficar mandando toda hora que ele chegou agora… Pra mandar promoção só" — desligado
# (era (12, 18) desde 30/09; a mensagem do site ela fixa à mão)
LEMBRETE_HORAS: tuple[int, ...] = ()
REFIXAR_LEMBRETE = False  # 03/11: idem — o servidor refixava (e reenviava) o lembrete de 29 em 29 dias
# 02/01/2027: servidor novo, sem o registro antigo, mandou de novo o "AVISO DE PREÇO" e tentou fixá-lo. A fixada é a de
# boas-vindas, que a dona aprovou em 01/01 ("A mensagem fixada eu acho excelente"). Só volta com o sim dela.
FIXAR_AVISO_PRECO = False
TEXTO_LEMBRETE = ("📌 *CHEGOU AGORA?*\n\nTodas as ofertas de hoje ficam no nosso site, separadinhas por categoria 👇\n{site}"
                  "\n\n_Aqui no grupo chegam ofertas novas o dia todo, das 8h às 21h._")  # 23/12: 25 por dia, das 8h às 21h (era 22h, 01/10)


def lembrete_site(agora: datetime | None = None) -> tuple[str, str] | None:
    """(texto, foto) do lembrete "chegou agora? as ofertas de hoje estão no site" — 1ª rodada das LEMBRETE_HORAS."""
    agora = agora or datetime.now()
    if agora.hour not in LEMBRETE_HORAS or agora.minute >= 15:
        return None
    from vendas import convite
    site = canais().get("site", SITE_URL)
    return TEXTO_LEMBRETE.format(site=site), str(convite.banner_site(site))


def canais() -> dict:
    """Links públicos dos canais (config/achadinhos.json): grupo_whatsapp, telegram, site."""
    arq = config.CONFIG / "achadinhos.json"
    return {"site": SITE_URL, **(json.loads(arq.read_text(encoding="utf-8")) if arq.exists() else {})}


_LONGO_ML_AMAZON = re.compile(r"^https://www\.(?:mercadolivre|amazon)\.com\.br/")


def sem_curto_oficial(o: dict) -> bool:
    """ML ou Amazon cujo link no grupo ainda sairia comprido (o meli.la e o link.amazon nascem no Chrome do Hermes)."""
    lk = o.get("link_loja") or ""
    if not re.search(r"(?:mercadolivre|amazon)\.com\.br/", lk):
        return False
    return bool(_LONGO_ML_AMAZON.match(link_afiliado(lk, canal="whatsapp") or ""))


def curtos_primeiro_na_loja(cand: list[dict]) -> list[dict]:
    """20/11 02h (Caixa de revisão 19/11, regra da dona de 13/10 "todos precisam ir encurtados"): depois dos consertos
    de 19/11 ainda saíram ~10 links compridos do ML e da Amazon contra 14 curtos. Dentro de cada uma dessas lojas, o que
    já tem curto toma as primeiras posições DA LOJA (ordem estável); as posições de cada loja na fila não mudam, então
    a mistura e a cota por loja ficam iguais. Sem curto nenhum, a loja segue com o comprido (não some do grupo)."""
    cand = list(cand)
    for loja in ("mercadolivre", "amazon"):
        pos = [i for i, o in enumerate(cand) if loja_de(o) == loja]
        if len(pos) < 2:
            continue
        for i, o in zip(pos, sorted((cand[i] for i in pos), key=sem_curto_oficial)):
            cand[i] = o
    return cand


def shopee_sem_curto(o: dict) -> bool:
    """Produto da Shopee cujo link para o grupo ainda seria o comprido (shope.ee/an_redir?...)."""
    if not re.search(r"shopee\.com\.br/product/", o.get("link_loja") or ""):
        return False
    return not re.match(r"https://s\.shopee\.com\.br/", link_afiliado(o["link_loja"], canal="whatsapp") or "")


# 13/11 18h12 (dona: "No grupo tá MT repetitivo… precisamos de variedade"): 3 → 2 do mesmo tipo por dia, no máx. 3
# com a fila curta (TETO_FILA_CURTA), e o mesmo tipo não volta antes de TIPO_ESPACO_H horas (em 13/11 saíram 2
# protetores solares com 1 h entre eles e 2 primers, só porque eram de marcas diferentes).
MAX_TIPO_DIA = 2
TETO_FILA_CURTA = 3
TIPO_ESPACO_H = 4
TIPO_DIA = [(r"rel[óo]gio", "relógio"), (r"creatina", "creatina"), (r"\bwhey\b", "whey"), (r"mochila", "mochila"),
            (r"t[êe]nis\b", "tênis"), (r"smart ?watch|smart ?band|mi ?band", "smartwatch"), (r"\bfones?\b|headset|earbuds?", "fone"),
            (r"camiseta|camisa\b", "camiseta"), (r"\bcal[çc]a\b", "calça"), (r"panela", "panela"),
            (r"garrafa|copo t[ée]rmico", "garrafa"), (r"[óo]culos", "óculos"), (r"sand[áa]lia|rasteir", "sandália"),
            (r"carregador|cabo usb", "carregador"), (r"\bbolsa\b(?! t[ée]rmica)", "bolsa"),
            # 09/10 (mix 6/3/1 com pijama e acessório): não deixar a vaga de moda virar só pijama ou só brinco
            (r"pijama|camisola|short[- ]?doll|baby[- ]?doll", "pijama"), (r"brincos?\b", "brinco"),
            (r"\bcolar(?:es)?\b|gargantilha|choker|\bcorrentes?\b", "colar"), (r"\bmules?\b|tamanco", "mule"),
            (r"presilha|piranha|scrunchie|xuxinha|tiara", "presilha"), (r"\bcintos?\b", "cinto"),
            # 13/11 (Rita 18/10 e 24/10: ~25 calçados num dia): chinelo/sapatilha/bota não tinham tipo → sem teto
            (r"chinelo|papete|sapat|scarpin|\bbotas?\b|\bslides?\b|crocs|tamanco", "calçado"),
            (r"\btoucas?\b|bonnet", "touca"),  # 13/11 (Beto 10/10: 5º kit de touca de cetim no dia)
            (r"organizador", "organizador"),  # 13/11 (Beto 06/10: 6 organizadores acrílicos na mesma fila)
            # 13/11 18h45 (roupa estilosa no grupo): cada peça é um tipo, no máx. MAX_TIPO_DIA por dia
            (r"vestidos?\b", "vestido"), (r"\bblusas?\b|cropped|regata|\bbody\b", "blusa"), (r"\bsaias?\b", "saia"),
            (r"macac[ãa]o|macaquinho", "macacão"), (r"blazer|colete|cardig", "blazer"), (r"\bconjunto", "conjunto")]


# 19/12 (caixa do HERMES 17/12 19h50: "protetor 18:04 e 19:34"): o da Shopee se chamava "...Dark Spot Sunscreen" no banco e
# a legenda dizia "Protetor solar"; sem "sunscreen" na lista o candidato ficava sem tipo e a trava de 2 h não via o protetor das 18h04.
def tipo_repetivel(o: dict) -> str | None:
    """Tipo de produto que não pode se repetir muito no dia (04/10: a linha de beleza também — "cílios 900 vezes")."""
    t = o.get("titulo") or ""
    # 14/12 (caixa do HERMES 12/12 13h50, conferidor: "shampoo 12:18 e 13:19"): o das 13h19 era "Shampoo 1000ml +
    # Tratamento 1000ml + Brinde Mini Kit Perfect Serum"; o BRINDE dava o tipo "sérum" (vem antes na lista) e a trava
    # do espaço entre tipos não via o shampoo. O brinde não é o produto: o tipo sai só do que vem antes dele.
    antes_do_brinde = _BRINDE.split(t, 1)[0].strip()
    if antes_do_brinde:
        t = antes_do_brinde
    lista = TIPO_BELEZA if o.get("grupo") in LINHA_PRINCIPAL else TIPO_DIA
    return next((nome for rx, nome in lista if re.search(rx, t, re.I)), None)


_BRINDE = re.compile(r"(?i)[\s+\-–|,(]*\b(?:brindes?|ganhe)\b")


def tipos_do_post(o: dict) -> set[str]:
    """14/12: tipos da oferta pelo título inteiro E pelo nome que sai no post (o conferidor e tipos_postados_hoje leem
    o nome do post). Se um dos dois saiu há pouco, a trava pega."""
    out = {tipo_repetivel(o)}
    try:
        tit = titulo_do_post(o)
        if tit:
            out.add(tipo_repetivel({**o, "titulo": tit}))
    except Exception:  # noqa: BLE001 — sem o nome do post, fica o tipo do título inteiro
        pass
    return {t for t in out if t}


# 04/10 (dona: "cílios postiços 900 vezes, tá muito repetitivo") — subtipos da beleza, no máx. TETO_TIPO por dia
TIPO_BELEZA = [(r"m[áa]scara (?:de |para )?c[íi]lios|r[íi]mel", "rímel"), (r"c[íi]lios", "cílios"),
               (r"unhas? posti[çc]|tips? de unha|press ?on", "unha postiça"), (r"esmalte", "esmalte"),
               (r"pinc[ée]is|pincel", "pincel"), (r"esponja", "esponja"), (r"delineador", "delineador"),
               (r"l[áa]pis", "lápis"), (r"batom", "batom"), (r"gloss|lip ?oil|lip ?tint|tinta labial", "boca"),
               (r"corretivo", "corretivo"), (r"\bbase\b", "base"), (r"\bp[óo]\b", "pó"), (r"blush", "blush"),
               (r"paleta", "paleta"), (r"s[ée]rum", "sérum"), (r"protetor solar|sunscreen|sunblock|bloqueador solar|[fs]ps ?\d", "protetor"),
               (r"primer", "primer"),  # 13/11 18h12: primer e limpeza facial não tinham tipo (2 primers no dia)
               (r"(?:gel|espuma|[óo]leo|loç[ãa]o) de limpeza|limpeza facial|cleanser|demaquilante|[áa]gua micelar",
                "limpeza facial"),
               # 18/11 13h50 (conferidor: "hidratante 13:03 e 13:08"): o das 13h03 era "Shampoo Hidratante" — o
               # adjetivo "hidratante" vinha antes do tipo de verdade; shampoo, máscara, sabonete e body splash primeiro
               (r"sabonete", "sabonete"), (r"m[áa]scara (?:facial|de argila)|sheet mask", "máscara facial"),
               (r"shampoo|condicionador", "shampoo"), (r"m[áa]scara (?:capilar|de hidrata)", "máscara capilar"),
               (r"body splash", "body splash"), (r"hidratante", "hidratante"),
               (r"[óo]leo|finalizador|leave", "finalizador"),
               # 14/12: cacheador/ondulador não tinham tipo (12/12: chapinha 12:20 e cacheador 12:33 seguidos)
               (r"secador|chapinha|prancha|escova (?:secadora|rotativa)|modelador|babyliss|cacheador|ondulador",
                "aparelho de cabelo"),
               (r"body splash", "body splash"), (r"\btoucas?\b|bonnet", "touca"),  # 13/11: touca de cetim (Beto 10/10)
               (r"organizador", "organizador")]  # 13/11: organizador acrílico (Beto 06/10)
TETO_TIPO = {"bolsa": 10, "sandália": 6, "pijama": 6}  # 09/10: +sandália/pijama
# 13/11 18h12: a linha de beleza tinha teto 4 por tipo (8 com a fila curta) → vale MAX_TIPO_DIA (2; 3 com a fila curta)
# 14/10 (dona: "3 vezes a mesma oferta… da mesma base"): saíram ~10 bases no dia porque o teto dobra quando a fila
# está curta — base tem teto FIXO, que não dobra
TETO_DURO = {"base": 3,
             # 13/11 (Rita 18/10: 9 sandálias com teto 6): o teto de sandália dobrava com a fila curta → fixo em 6;
             # os outros calçados juntos, no máx. 4 por dia
             "sandália": 6, "calçado": 4}

def teto_do_tipo(tipo: str | None, fator: int = 1) -> int:
    """Quantos do mesmo tipo podem sair hoje. `fator` 2 = fila curta (o teto sobe, mas o comum não passa de
    TETO_FILA_CURTA; base, sandália e calçado têm teto fixo em TETO_DURO)."""
    if not tipo:
        return 10 ** 6
    if tipo in TETO_DURO:
        return min(TETO_DURO[tipo], fator * TETO_TIPO.get(tipo, TETO_DURO[tipo]))
    if tipo in TETO_TIPO:
        return fator * TETO_TIPO[tipo]
    return MAX_TIPO_DIA if fator <= 1 else TETO_FILA_CURTA


# 04/10 (dona: "hoje só o melhor: beleza, cabelo, perfume, bolsa, bem feminino" — saíam barbear, coisa de criança,
# suplemento, máquina de cortar cabelo, camiseta/regata, relógio masculino, caneta depiladora) → modo FEMININO
# (só até config/achadinhos.json "so_feminino_ate"; depois volta tudo: moda, calçado, temas, Dia das Crianças)
MODA_FEMININA = re.compile(r"(?i)\bbolsas?\b|\bclutch\b|\btote\b|transversal|tiracolo|baguete|brincos?\b|\bcolar(?:es)?\b|"
                           # 04/10 (dona tirou um "anel" ridículo): anel só se for JOIA (material/estilo no título)
                           r"\ban(?:el|[ée]is)\b.*\b(?:prata|ouro|banhad|zirc[ôo]nia|cristal|p[ée]rola|solit[áa]rio|semijoia|"
                           r"feminino|a[çc]o inox)|bijuteria|semijoia|\bjoias?\b|gargantilha|choker|tornozeleira|"
                           # 05/10 (dona): acessório de luxo e pijama bonito de seda/cetim (estilo Victoria's Secret)
                           r"[óo]culos de sol|pulseira|bracelete|piranha de cabelo|presilha|\btiara\b|len[çc]o de seda|"
                           r"pijama.*\b(?:seda|cetim|satin|renda|luxo)|\b(?:seda|cetim|satin)\b.*pijama|"
                           r"(?:robe|camisola) de (?:seda|cetim)|"
                           # 06/10 (Eva, dona: "mostramos sapato lindo e o grupo não tem"): calçado feminino fofo
                           r"\bsapatilhas?\b|\bsand[áa]lias?\b|\bmules?\b|\btamancos?\b|scarpin|mary ?jane|rasteirinhas?|"
                           # 09/10 (dona: "vamos dar uma variada, colocando bolsa, sapato, acessório, essas coisas,
                           # pijama e tal") → 3 vagas de moda em 10: pijama/roupa de dormir de qualquer tecido, tênis/
                           # slide/bota/papete/anabela FEMININOS, relógio/cinto/óculos/corrente femininos, scrunchie
                           r"\bpijamas?\b|\bcamisolas?\b|short[- ]?doll|baby[- ]?doll|\brobes?\b|roupa de dormir|"
                           r"conjunto (?:de )?dormir|\brasteiras?\b|\bpapetes?\b|\banabela\b|"
                           r"\b(?:t[êe]nis|slides?|botas?|chinelos?|sapatos?|rel[óo]gios?|cintos?|[óo]culos|correntes?|"
                           r"carteiras?)\b[^|]{0,60}\bfeminin|feminin\w*\b[^|]{0,60}\b(?:t[êe]nis|slides?|botas?|sapatos?|"
                           r"rel[óo]gios?|cintos?|[óo]culos|correntes?|carteiras?)\b|scrunchies?|xuxinhas?|"
                           r"la[çc]os? de cabelo")
# 09/10: moda que NÃO é do grupo, mesmo feminina — lingerie sensual explícita, fantasia, roupa/tênis de academia e
# corrida (genérico de esporte), fantasia/cosplay, scrub hospitalar, chuteira/skate/ciclismo, guarda-chuva
# (pijama de amamentação fica: a dona mandou um em 09/10)
MODA_FORA = re.compile(r"(?i)sensual|\bsexy\b|er[óo]tic|lingerie|transparente|cinta[- ]liga|fantasia|fio dental|"
                       r"calcinha|suti[ãa]|academia|fitness|\blegging|treino|corrida|running|caminhada|crossfit|"
                       r"cosplay|peruca|cir[úu]rgic|hospitalar|\bscrub|futsal|chuteira|"
                       r"\bskate|ciclismo|meia ponta|guarda[- ]chuva|sombrinha")
# 09/10: a moda do grupo é bolsa, sapato, acessório e pijama — ROUPA comum (calça, saia, short "com cinto", vestido,
# macacão, conjunto) não entra pela palavra "cinto"/"colar" do título (o pijama "Conjunto Short e Blusa" entra)
ROUPA_RX = re.compile(r"(?i)\bcal[çc]as?\b|\bsaias?\b|\bshorts?\b(?![- ]?doll)|macac[ãa]o|macaquinho|vestidos?\b|"
                      r"\bblusas?\b|\bbody\b|cropped|regata|camiseta|jaqueta|blazer|biqu[íi]nis?|mai[ôo]\b|"
                      r"\bconjunto (?!de j[óo]ias|de (?:brincos?|colar))(?:feminino )?(?:linh|body|alfaiat|social)")
PIJAMA_RX = re.compile(r"(?i)\bpijamas?\b|\bcamisolas?\b|short[- ]?doll|baby[- ]?doll|\brobes?\b|roupa de dormir|"
                       r"conjunto (?:de )?dormir")
TIPOS_MODA = ("bolsa", "sapato", "acessorio", "pijama", "roupa")
# 13/11 18h45 (dona: "Põem um pouco de roupas, mas não coloca aqueles vestidos estranhos de tia estampas super
# coloridas e bregas, põem coisas mais estilosas"): roupa feminina entra no grupo só se for estilosa — lisa, de corte
# moderno (alfaiataria, wide leg, linho, cetim, tricô, canelado, couro, jeans, básica…) — e nunca estampada/colorida
# nem de "tia" (babado, manguinha, soltinho, poá, floral, tie-dye, oncinha…). Esporte e roupa de treino ficam fora.
ROUPA_BREGA = re.compile(
    r"(?i)estampad|\bestampa|floral|florid|\bflores\b|\bflor\b|colorid|multicolor|\bcolor(?:ful)?\b|tie[- ]?dye|"
    r"animal print|on[çc]inha|\bon[çc]a\b|zebra|\btigre|psicod|mandala|indian[ao]|hippie|\bboho\b|ciganinh|\bbata\b|"
    r"kaftan|caftan|batik|tropical|folhagem|folhas|paet[êe]|lantejoul|evang[ée]lic|crist[ãa]|\bpo[áa]\b|bolinhas?|"
    r"babad|manguinh|multiuso|senhora|terceira idade|soltinh|vichy|xadrez|listrad|\blistras?\b|neon|tiffany|"
    r"\bpink\b|\bverde lim|\blaranja\b|\bamarel|estrelas?\b|cora[çc][õo]es|\bpatchwork|frutas|"
    r"esportiv|\bdry ?fit|\buv ?50|t[ée]rmica|academia|treino|treinamento|ciclismo|\bfato\b|"
    r"infantil|menin[ao]|\bkids?\b|beb[êe]|plus size soltinho|fantasia|\bkit \d+|\bkit com \d+|\d+ pe[çc]as")
ROUPA_ESTILO = re.compile(
    r"(?i)alfaiataria|wide ?leg|pantalona|\blinho\b|cetim|\bseda\b|tric[ôo]|tricot|canelad|couro|jeans|denim|\bslip\b|"
    r"minimalist|b[áa]sic[ao]s?\b|oversized?|cropped|blazer|chemise|tubinho|\bsocial\b|cardig[ãa]|colete|sarja|"
    r"off[- ]?white|all black|\bpret[ao]\b|\bnude\b|\bbege\b|\bcaramelo\b|\bmarrom\b|\bbranc[ao]\b|\bcinza\b|"
    r"\bmarinho\b|\bvinho\b|\bliso\b|\blisa\b|costas nuas|frente [úu]nica|ombro a ombro|um ombro|tomara que caia|"
    r"cintura alta|midi|longo justo|justo|fenda|modal|viscose|malha (?:fria|canelada)")


def roupa_estilosa(o: dict) -> bool:
    """13/11 18h45: roupa feminina estilosa (ver ROUPA_BREGA/ROUPA_ESTILO). Pijama tem regra própria (PIJAMA_RX)."""
    t = o.get("titulo") or ""
    return bool(o.get("grupo") == "moda" and ROUPA_RX.search(t) and not PIJAMA_RX.search(t)
                and ROUPA_ESTILO.search(t) and not ROUPA_BREGA.search(t) and not MODA_FORA.search(t)
                and not eh_masculino(o))


def tipo_moda(titulo: str) -> str:
    """09/10: a vaga de moda varia entre bolsa, sapato, acessório (joia, óculos, relógio, presilha, cinto) e pijama."""
    t = titulo or ""
    if PIJAMA_RX.search(t):
        return "pijama"
    if BOLSA.search(t) and not re.search(r"(?i)t[ée]rmica|marmita|lancheira|mochila|escolar|maternidade", t):
        return "bolsa"  # bolsa "de viagem/trabalho" é bolsa (NAO_BOLSA só tira a preferência da vaga "Mb")
    sap = SAPATO_FEM.search(t) or re.search(r"(?i)rasteirinhas?|babuches?|sapat[êe]nis|slingback|\bmules?\b", t)
    joia = JOIA_RX.search(t)  # "Corrente De Tênis" é joia; "Sandália com Pingente", sapato
    if sap and not (joia and joia.start() < sap.start()):
        return "sapato"
    if ROUPA_RX.search(t) and not joia:  # 13/11 18h45: roupa (vestido, blusa, calça…) é tipo próprio
        return "roupa"
    return "acessorio"
# 07/10 (dona: "pode incluir coisas de casa bonito"): casa só o que ENFEITA — aroma, penteadeira, decoração, cama e banho,
# mesa posta (nada de ferramenta, limpeza, eletro ou cozinha de trabalho)
CASA_BONITA = re.compile(
    r"(?i)\bvelas? (?:arom[áa]ticas?|perfumadas?|decorativas?)|difusor(?:es)? (?:de (?:ambiente|aromas?|varetas)|arom)|"
    r"aromatizador|home spray|sach[êe]s? perfumados?|porta[- ]?j[óo]ias|"
    r"organizador(?:es)? (?:de )?(?:maquiagem|acr[íi]lico|penteadeira|cosm[ée]ticos|j[óo]ias|bijuterias?)|"
    r"espelho (?:de (?:mesa|maquiagem|parede|camarim)|decorativo|com (?:led|luz))|lumin[áa]ria|abajur|cord[ãa]o de luz|"
    r"fios? de fada|\bvasos? (?:decorativos?|de cer[âa]mica|de vidro)|flores? (?:artificia|permanente)|\balmofadas?\b|"
    r"\bmanta\b|jogo (?:de )?(?:cama|len[çc]ol|banho|toalhas?|ta[çc]as|x[íi]caras)|len[çc]ol (?:de )?(?:cetim|seda|percal)|"
    r"toalhas? (?:de banho|felpudas?|de rosto)|roup[ãa]o|\bcanecas?\b|\bx[íi]caras?\b|\bta[çc]as?\b|"
    r"bandeja (?:espelhada|decorativa)|quadros? decorativ|porta[- ]?retratos?|tapete (?:felpudo|shaggy|decorativo)|"
    r"cabides? de veludo|kit lavabo|"
    # 20/11 05h55 (Claude): colcha e cobre-leito são cama e banho como o "jogo de cama" (caíam fora do nicho)
    r"\bcolchas?\b|cobre[- ]?leitos?|\bedredons?\b|\bfronhas?\b|\blen[çc][óo]is\b|"
    # 10/12 12h50 (dona, links de outra afiliada: mini ganso, saleiro, bomboniere, porta-alho, jogo americano, aparelho
    # de jantar…): cozinha e mesa bonitas também são "casa bonita" (antes só quarto, banho e perfumaria de ambiente)
    r"saleiros?|pimenteiros?|galheteiros?|a[çc]ucareiros?|manteigueiras?|bomboni?eres?|porta[- ]?(?:alho|temperos?|"
    r"condimentos?|papel[- ]toalha|guardanapos?|copos?|talheres)|suportes? (?:de |para )?(?:papel[- ]toalha|guardanapos?|"
    r"temperos?)|jogos? americanos?|aparelhos? de (?:jantar|ch[áa]|caf[ée])|conjuntos? de (?:jantar|ch[áa]|caf[ée])|"
    r"pratos? (?:de (?:sobremesa|porcelana|cer[âa]mica)|decorativos?)|\bpetisqueiras?|\bsaladeiras?|\bboleiras?|"
    r"cesta decorativa|centros? de mesa|(?:mini )?(?:ganso|gato|coelho|passarinho|cachorro) decorativ[oa]|"
    r"est[áa]tuas?|estatuetas?|figuras? decorativ|enfeites? (?:decorativos? )?de (?:mesa|resina|cer[âa]mica)")
FORA_FEMININO = re.compile(r"(?i)barbear|barbeir|\bwahl\b|m[áa]quinas (?:de )?(?:cortar|corte|acabamento)|barbeador|\bbarbas?\b|p[óo]s[- ]barba|aparador|cortador de (?:cabelo|pelos)|"
                           r"m[áa]quina de (?:cortar|corte|acabamento)|navalha|depilador|caneta depil|infantil|crian[çc]a|"
                           # 09/10 noite (funil: beleza e moda boas caíam aqui por engano): "baby doll" é pijama (liberado
                           # em 09/10 — a busca "baby doll feminino" da Shopee era toda barrada), "baby hair"/"baby
                           # liss" são de cabelo; "proteção térmica" é protetor térmico capilar, não bolsa térmica
                           r"\bkids?\b|\bbeb[êe]s?\b|\bbaby\b(?![- ]?(?:doll|hair|liss|got|lips?))|\bmenin[oa]s?\b|suplement|"
                           r"c[áa]psulas|rel[óo]gio|smart ?watch|"
                           r"(?<!prote[çc][ãa]o )t[ée]rmica|marmita|mochila|escolar|maternidade|peniano|vibrat|er[óo]tic|"
                           r"cervical|elizabetano|"
                           r"an(?:el|[ée]is) (?:de|para) (?:veda|silicone|borracha|cortina|guardanapo|pist|celular|chaveiro)|"
                           # 05/10 (dona: "as promoções estão péssimas"): piercing de mamilo, pescoceira de lavatório,
                           # cílios de atacado/fio a fio de salão, vitamina e aparador de nariz saíram no grupo
                           r"piercing|mamilo|pescoceira|lavat[óo]rio|atacado|premade|\bf[ãa]s\b|"
                           r"extens(?:[ãa]o|[õo]es) d[ae] (?:pestana|c[íi]lios)|vitamina|polivitam|nariz|brinquedo|boneca|pel[úu]cia|"
                           r"lego|massinha|slime")
# 06/10 (Beto, Rita e revisora da nuvem, 05–06/10): passavam no grupo com categoria "beleza"/"perfume" — suplemento e
# alimento (L-Arginina, pré-treino, ômega 3, fibras P&P FIT, bebida de amêndoa), higiene bucal (creme dental, escovas
# Colgate, enxaguante), lava-roupas/sabão "Perfume", desodorante masculino e PROMESSA de tratamento ("remove melasma").
FORA_NICHO_GRUPO = re.compile(
    # 09/10 (dona: "o que foi aquela cola de prótese capilar? não tem nada a ver com a nossa coisa"): prótese (capilar,
    # dentária) e cola/fita de fixação de peruca/mega hair/lace = produto técnico, fora do público "quem ama comprar"
    r"(?i)esmalte sint[ée]tico|enferrujad|\bferrugem\b|"  # 17/10 (nuvem): tinta de portão caía em "beleza make" por "esmalte"
    # 26/11 04h39 (Claude; a Mila local acusou e SAIU no grupo em 19/11): aparelho de exercício é fitness, e a dona
    # disse em 05/11 22h01 "não vai pegar coisa fitness". Potes, placa de número, garrafa térmica e bomba de ar que ela
    # também acusou FICAM: "algumas coisas de casa" foram liberadas na mesma fala (referencia.CASA_COPIA).
    r"aparelho abdominal|abdominal com ventosa|(?:aparelho|equipamento) (?:de |para )?(?:exerc[íi]cio|gin[áa]stica)|"
    # 13/11 (Rita 10/10): miçanga de ARTESANATO ("Blend Mix… artesanato Diy bijuterias") passava como moda; a pulseira
    # de miçanga pronta segue no nicho
    r"mi[çc]angas?\b[^|]{0,60}(?:artesanato|\bdiy\b|para fazer|para montar)|(?:artesanato|\bdiy\b)[^|]{0,60}mi[çc]anga|"
    # 13/11 (Eva 11/10: óculos de LEITURA com grau e expositor de loja tirados da vitrine voltavam aprovados)
    r"[óo]culos (?:de )?leitura|\bcom grau\b|\bexpositor(?:es)?\b|"
    r"pr[óo]tese|\bcola\b[^|]{0,40}(?:mega ?hair|peruca|lace|wig)|fita adesiva[^|]{0,30}(?:peruca|pr[óo]tese|lace)|"
    # 09/10 noite (1ª rodada da busca por TIPO na Shopee trouxe, aprovados pelas regras de então): shampoo de piolho,
    # óleo de massagem "sensual tântrica", shampoo de pet shop na categoria perfume, broca/mandril de manicure (técnico,
    # como a cabine UV que a revisora vetou), lixador de calos/"creme de pedreiro" e clareador de axila/virilha
    r"piolhos?|l[êe]ndeas?|t[âa]ntric|massagem (?:sensual|er[óo]tica)|pet ?shop|para (?:c[ãa]es|cachorros?|gatos?|pets?)\b|"
    r"\bbrocas?\b|mandril|\bcalos?\b|calosidade|rachadur|\bpedreiro\b|"
    r"clareador\w* (?:de |para |das? |d[eo]s? )?(?:axilas?|virilha)|(?:axilas?|virilha)\b[^|]{0,45}\bclare|"
    r"escovas? (?:de )?dent|escova dental|creme dental|pasta de dente|fio dental|enxaguante|antiss[ée]ptico bucal|"
    r"clareamento dental|irrigador|lava[- ]?roupas?|sab[ãa]o (?:l[íi]quido|em p[óo]|em barra|de coco)|amaciante|"
    r"detergente|desinfetante|alvejante|tira[- ]?manchas|"
    # 07/10 (Rita): suplemento esportivo entrava como "beleza" (gel energético, beta alanina)
    r"gel energ[ée]tico|beta[- ]?alanina|creatina|\bwhey\b|pr[ée][- ]?treino|\bbcaa\b|termog[êe]nico|"
    # 06/10 (auditoria do crescimento): utilitário não é "achadinho de beleza" — cola de sapato, item de enfermagem,
    # firmador de seios
    # 07/10 (revisão): "Coca-Cola" (batom/hidratante labial da Carmed/Bruna Tavares) não é cola; cola de cílios/unha/
    # peruca escrita de outro jeito ("+ 1 Cola", "Cola Alongamento de Cílios") passa em fora_do_nicho_grupo()
    r"(?<!coca-)(?<!coca )\bcola\b(?! (?:de|para) (?:c[íi]lios|unhas?|peruca|lace))|adesivo (?:de|para) (?:reparo|sapat)|"
    r"reparo de sapat|enfermagem|firmador de seios|"
    # 06/10 tarde (Rita/Beto): passaram como beleza/cabelo — aspirador "antiqueda", estetoscópio, Gillette, fralda/Tena,
    # íntimo, foot spa, kit/cadeira de banho, cadeira de camping, massageador de corpo, paçoca, absorvente, magnésio
    r"aspirador|estetosc[óo]p|otosc[óo]p|gillette|\btena\b|fraldas?\b|sabonete [íi]ntimo|foot ?spa|kit (?:de )?banheiro|"
    # 09/10 noite: "Escova Massageadora Capilar"/"Massageadora Facial" caíam aqui (a exceção só valia para "massageador ")
    r"cadeira (?:de )?(?:banho|camping|praia)|"
    r"massageador(?!(?:a|as|es)? (?:facial|de rosto|gua ?sha|de couro cabeludo|capilar))|pa[çc]o(?:c|qu)|"
    r"absorvente|anabolic|magn[ée]sio|suportes? (?:de|para) shampoo|"
    r"[ôo]mega ?3|arginina|pr[ée][- ]?treino|creatina|\bwhey\b|termog[êe]nic|\bfibras? (?:sol[úu]vel|alimentar|em p[óo])|"
    r"p&p fit|\bbebida\b|leite (?:de am[êe]ndoa|em p[óo])|\d+ ?mg\b|\bcaps\b|softgel|comprimidos?\b|"
    r"col[áa]geno (?:hidrolisado|em p[óo]|verisol)|old spice|\baxe\b|for men\b|\bmen\b|"
    # 06/10 noite (Rita/Beto): ainda passavam — lancheira, gel/creme dental e escova interdental, pomada de assadura,
    # lâmina de barbear/de reposição, íntimo (sabonete, protetor diário Intimus) e kit de REVENDA ("+ tag Mimo para cliente")
    r"lancheira|bolsa t[ée]rmica|dental|dentek|assaduras?|"
    # 08/11 07h (prova do juiz LoRA): "Kit Viagem Higiene Bucal Colgate Escova Fio Plax" e "Sensodyne Multipack Triplo"
    # saíam como beleza — higiene bucal sem a palavra "dental"
    r"higiene bucal|sa[úu]de bucal|sensodyne|\bplax\b|colgate|oral[- ]?b\b|"
    r"l[âa]minas? (?:de )?(?:barbear|reposi[çc][ãa]o|corte|acabamento|depila\w*)|l[âa]minas? (?:philips|wahl|kemei|\d+ ?mm)|"
    r"oneblade|(?<!moda )\b[íi]ntim[oa]s?\b|intimus|protetor di[áa]rio|"
    r"mimos? (?:para|pra|p/) (?:clientes?|revenda)|\brevenda\b|\btags? (?:mimo|para (?:clientes?|bijuteria|brincos?))|"
    r"\bkit \d+\s*,\s*\d+|"
    r"\b(?:remove|remover|removedor de|remo[çc][ãa]o d[eao]s?|elimina|eliminar|acaba com|some com|cura|curar)\b\s+"
    r"(?:\w+\s+){0,3}?"
    r"(?:melasma|manchas?|cicatriz(?:es)?|estrias?|acne|espinhas?|celulite|olheiras?|verrugas?|pintas?|rugas?|poros?)|"
    r"clareamento (?:intenso|de manchas|[íi]ntimo|de axila|de virilha)|"
    # 08/10 noite (Beto/Rita 07/10, 4 dias seguidos): ainda entravam como "beleza" — suplemento (glutamina, colágeno
    # em pó/pote/sachê, "Colágenos Verisol"), bandagem/atadura, corretor postural e móvel/carrinho de salão
    r"glutamina|maltodextrina|\btaurina\b|col[áa]genos? (?:hidrolisado|em p[óo]|verisol|tipo|tri plus|pura vida|profit)|"
    r"bandage[mn]s?|ataduras?|kinesio|thumb tape|esparadrapo|corretor(?:es)? (?:de )?postur|colete (?:postural|corretor)|"
    r"\bcarrinhos? (?:auxiliar|de sal[ãa]o|para sal[ãa]o|de cabel|de manicure|de est[ée]tica|organizador)|"
    r"m[óo]veis (?:bonatto|para sal[ãa]o)|\bmacas?\b (?:de |para )?(?:est[ée]tica|massagem)|"
    r"cadeiras? (?:de |para )?(?:cabel|barb|est[ée]t|manicure|sal[ãa]o)|lavat[óo]rio|autoclave|"
    r"suporte (?:de parede|para (?:secador|chapinha|prancha))|organizador de sal[ãa]o")
# colágeno de BEBER sem dizer o tipo ("Colágeno Pura Vida em pó sabor Chocolate 450g", "1 Pote Colágeno…") — o de
# creme/sérum/máscara ("Gota de Colágeno Kokeshi", "Creme… com Colágeno 350g", "Elseve Collagen") é cosmético e fica
# 08/11 07h (prova do juiz LoRA): "Collagen Peptides Renova Be… 30 Doses Tangerina" passava (inglês + "doses")
COLAGENO_SUPLEMENTO = re.compile(r"(?i)(?:col[áa]genos?|collagen)\b.*?(?:\bsabor\b|\bem p[óo]\b|\bpotes?\b|sach[êe]s?\b|"
                                 r"c[áa]psulas?|comprimidos?|\bcaps\b|\d+ doses\b|peptides?)|\bpotes?\b.*?col[áa]geno")
COLAGENO_COSMETICO = re.compile(r"(?i)creme|s[ée]rum|loção|lo[çc][ãa]o|gel\b|m[áa]scara|shampoo|condicionador|leave|"
                                r"hidratante|facial|gota|ampola|t[ôo]nico")
# vitamina C/E em sérum, creme ou ampola é skincare (dermo = nicho); "vitamina" em cápsula/goma é suplemento (fica fora)
VITAMINA_SKINCARE = re.compile(r"(?i)s[ée]rum|facial|creme|ampola|booster|\bpele\b|rosto|t[ôo]nico|\bgel\b|"
                               r"hidratante|antioxidante|skin ?care")
COLA_DE_BELEZA = re.compile(r"(?i)c[íi]lios|\bunhas?\b|peruca|\blace\b|\bwig\b|\btips?\b|posti[çc]")


# 04/11 22h (chat AUXILIAR): às 20h03 o grupo postou "Pinhas Natal Enfeite Natural Decoração Pendente Artesanato
# Guirlanda" como último post do dia; quem entrou às 21h38 viu isso e saiu em 1 minuto (5 entradas e 3 saídas em 0–5 min
# no dia). Decoração, enfeite, Natal de casa, artesanato e utilidade doméstica não são o nicho (beleza, cabelo,
# perfume, moda e o masculino de academia). "Kit de Natal" de perfume/maquiagem NÃO é barrado: só a palavra "Natal"
# não conta, e qualquer palavra de beleza no título libera.
DECORACAO_FORTE = re.compile(
    r"(?i)\bpinhas?\b|guirlandas?|\benfeites?\b|pres[ée]pio|[áa]rvores? (?:de )?natal|pisca[- ]?piscas?|"
    r"\bbolas? (?:de |p/ |para )?natal|papai noel|natalin[oa]s?|decora[çc][ãa]o (?:de |para |p/ )?natal|"
    r"artesanato|\bartesanais\b|\bcenogr[áa]fic")
DECORACAO_SUAVE = re.compile(  # essas só barram se o título não for da "casa bonita" que a dona aprovou (CASA_BONITA)
    r"(?i)decora[çc][ãa]o|decorativ[oa]s?|\bdecor\b|"
    # utilidade doméstica
    r"\bpanelas?\b|frigideira|escorredor|lixeira|vassoura|\brodos?\b|esponjas? (?:de )?(?:lavar|cozinha|a[çc]o)|"
    r"organizador(?:es)? (?:de )?(?:cozinha|geladeira|gaveta|arm[áa]rio|sapatos?|roupas?|banheiro|mantimentos)|"
    r"potes? herm[ée]ticos?|cortinas?\b|capa (?:de|para) (?:sof[áa]|colch[ãa]o)|tapete (?:de )?banheiro|varal|"
    r"cabideiro|prateleiras?|utens[íi]lios?|talheres|facas? (?:de )?cozinha|t[áa]buas? (?:de )?(?:corte|carne)|"
    r"\bralador|abridor de|saca[- ]?rolhas?|toalha de mesa|jogo americano|porta[- ]?temperos?|marmitas?|"
    r"mop\b|pano de (?:ch[ãa]o|prato)|\bmesa posta\b")
BELEZA_VALE = re.compile(  # palavra de beleza no título = é do nicho, mesmo com "Natal"/"enfeite" junto
    r"(?i)perfum|col[ôo]nia|maquiag|batom|\bgloss\b|\bsombras?\b|paleta|skin ?care|s[ée]rum|hidratante|shampoo|"
    r"condicionador|cabelos?|capilar|esmalte|body (?:splash|spray)|\bcreme\b|m[áa]scara (?:facial|capilar|de trat)|"
    r"sabonete|desodorante|fragr[âa]ncia|cosm[ée]tic|c[íi]lios|\bunhas?\b|presilha|tiara|scrunchie|xuxinha|"
    r"\bbase\b|corretivo|blush|r[íi]mel|delineador|protetor solar|\bkit (?:de )?beleza|"
    # moda e acessório são do nicho ("Sandália Feminina Salto Bloco Enfeite ABS" não é decoração)
    r"sand[áa]lia|sapat|\bbolsas?\b|brincos?|colar\b|pulseira|bijuteri|[óo]culos|vestido|blusa|\bcal[çc]a|\bshorts?\b|"
    r"camiseta|t[êe]nis|\bsaia\b|\bcropped\b")


def decoracao_fora_do_nicho(titulo: str) -> bool:
    """Decoração/enfeite/Natal de casa/artesanato/utilidade doméstica (DECORACAO_FORTE/SUAVE) sem nenhuma palavra de
    beleza. config/achadinhos.json → "natal_decoracao_liberada": true (LIGADO 04/11 23h, dona: "mantém o especial de
    Natal… é a única coisa que eu tenho certeza que dá bom") devolve TODA a decoração de Natal (pinha, guirlanda, enfeite,
    árvore, pisca-pisca…); só a utilidade doméstica (panela, organizador…) continua fora."""
    t = titulo or ""
    if BELEZA_VALE.search(t):
        return False
    forte, suave = DECORACAO_FORTE.search(t), DECORACAO_SUAVE.search(t)
    if not (forte or suave):
        return False
    if suave and not forte and CASA_BONITA.search(t):
        return False
    if forte:
        try:
            if canais().get("natal_decoracao_liberada"):
                return False
        except Exception:  # noqa: BLE001 — config ilegível = barra
            pass
    return True


def fora_do_nicho_grupo(titulo: str) -> bool:
    """FORA_NICHO_GRUPO, menos a cola de cílios/unha/peruca (07/10: "New Show Cílios… + 1 Cola", "Cola Alongamento de
    Cílios", "Cola Ultra Hold Lace Wig" eram barradas como cola de sapato)."""
    if COLAGENO_SUPLEMENTO.search(titulo or "") and not COLAGENO_COSMETICO.search(titulo or ""):
        return True
    if decoracao_fora_do_nicho(titulo):  # 04/11 22h: pinhas/guirlanda/enfeite/utilidade doméstica
        return True
    return any(not (m.group(0).lower() == "cola" and COLA_DE_BELEZA.search(titulo))
               for m in FORA_NICHO_GRUPO.finditer(titulo or ""))


# 30/12 (dona 21/12 13h26: "Nosso grupo ele não é só de beleza, né? Eu já abri o leque para mais coisas"): no grupo, estes
# assuntos de FORA_NICHO_GRUPO/FORA_PERFIL não barram mais. São barreiras dos revisores (05 a 09/10), não ordem dela. As
# listas antigas continuam iguais para o site, os cupons e o treino. A ordem da fila segue o gosto dela (gosto_dona.json).
LEQUE_GRUPO = re.compile(
    r"(?i)aparelho abdominal|abdominal com ventosa|(?:aparelho|equipamento) .*|"                         # fitness
    r"escovas? (?:de )?dent|escova dental|creme dental|pasta de dente|fio dental|enxaguante|antiss[ée]ptico bucal|"
    r"irrigador|dental|dentek|higiene bucal|sa[úu]de bucal|sensodyne|plax|colgate|oral[- ]?b|"           # higiene bucal
    r"gel energ[ée]tico|beta[- ]?alanina|creatina|whey|pr[ée][- ]?treino|bcaa|glutamina|maltodextrina|taurina|"
    r"albumina|hipercal[óo]ric|barra (?:de )?prote[íi]na|protein bar|bebida|leite (?:de am[êe]ndoa|em p[óo])|"
    r"fibras? (?:sol[úu]vel|alimentar|em p[óo])|col[áa]genos? (?:hidrolisado|em p[óo]|verisol|tipo|tri plus|pura vida|profit)|"
    r"sabonete [íi]ntimo|[íi]ntim[oa]s?|intimus|absorvente|protetor di[áa]rio|"                          # íntimo do dia a dia
    r"aspirador|lancheira|bolsa t[ée]rmica|cadeira (?:de )?(?:camping|praia)|faqueiro")                  # casa e passeio
INTIMO_DIA_A_DIA = re.compile(r"(?i)sabonete|absorvente|protetor|len[çc]os?\b|higiene|calcinha|suti[ãa]|moda [íi]ntima")
# segue fora mesmo com o leque aberto: o que saiu no grupo antes de ela dizer "as promoções estão péssimas" (05/10) e só o
# modo feminino segurava
VETO_0510 = re.compile(r"(?i)piercing|mamilo|pescoceira|lavat[óo]rio|atacado|premade|aparador de (?:pelos d[oe] )?nariz|"
                       r"extens(?:[ãa]o|[õo]es) d[ae] (?:pestana|c[íi]lios)|peniano|vibrat|elizabetano")


def _aberto_no_leque(trecho: str, titulo: str) -> bool:
    if not LEQUE_GRUPO.fullmatch(trecho.strip()):
        return False
    return not re.search(r"(?i)[íi]ntim", trecho) or bool(INTIMO_DIA_A_DIA.search(titulo))


def proibido_no_grupo(titulo: str) -> bool:
    """O que ainda não entra no grupo pelo funil próprio: adulto, remédio, réplica escrita, promessa de tratamento, prótese e
    cola, pet, item técnico de salão, limpeza, enfeite de Natal (config natal_decoracao_liberada) e o que ela vetou."""
    from vendas import copia_fiel as cf
    t = titulo or ""
    if cf.ADULTO.search(t) or cf.REPLICA.search(t) or SENSIVEL.search(t) or VETO_0510.search(t):
        return True
    if DECORACAO_FORTE.search(t) and decoracao_fora_do_nicho(t):
        return True
    return any(not (m.group(0).lower() == "cola" and COLA_DE_BELEZA.search(t)) and not _aberto_no_leque(m.group(0), t)
               for m in FORA_NICHO_GRUPO.finditer(t))


def fora_do_perfil_grupo(titulo: str) -> bool:
    """fora_do_perfil sem o suplemento e o faqueiro; ficam "aleatório/sortido/pentes" (dona 04/10: "isso não quero"),
    termogênico (emagrecimento), bioimpedância e desafio da corda."""
    t = titulo or ""
    return not COSMETICO.search(t) and any(not LEQUE_GRUPO.fullmatch(m.group(0)) for m in FORA_PERFIL.finditer(t))


# 30/12: o modo só feminino acabou em 21/12 13h26 (dona: "Nosso grupo ele não é só de beleza, né? Eu já abri o leque para
# mais coisas"). Para voltar: data futura aqui ou em config/achadinhos.json → "so_feminino_ate".
SO_FEMININO_ATE = "2026-12-20"  # era 2099-12-31: dona 03/10 e 05/10 ("promoções péssimas"): só o público dela; sem infantil/eletrônico/casa


def so_feminino_ligado() -> bool:
    return date.today().isoformat() <= str(canais().get("so_feminino_ate") or SO_FEMININO_ATE)


CALCADO_ROUPA_RX = re.compile(r"(?i)\bt[êe]nis\b|\blegging|\bchuteira|\bcal[çc]ados?\b|\bsand[áa]lias?\b|\bsapat|"
                              r"\bbotas?\b|camiseta|regata|\bshorts?\b|\bcal[çc]as?\b|\bjaqueta")


def no_perfil_feminino(o: dict) -> bool:
    """Beleza, cabelo e perfume femininos + bolsa e bijuteria. Roupa, casa, eletrônico, infantil e masculino ficam fora."""
    t = o.get("titulo") or ""
    fora = [m.group(0).lower() for m in FORA_FEMININO.finditer(t)]
    # 06/10 (coordenação): "vitamina" barrava sérum/creme de vitamina C (dermo, nosso nicho) — o site já liberava
    # 09/10 noite: título com a palavra 2 vezes ("Principia Vitamina C - Sérum com 10% de Vitamina C") continuava
    # barrado — a 2ª "vitamina" contava como outro motivo. Agora só barra se sobrar motivo que NÃO seja a exceção.
    if VITAMINA_SKINCARE.search(t):
        fora = [x for x in fora if x != "vitamina"]
    # 09/10 (dona: acessório no mix): relógio FEMININO de pulso é acessório (smartwatch continua fora)
    if o.get("grupo") == "moda" and re.search(r"(?i)feminin", t):
        fora = [x for x in fora if not re.fullmatch(r"rel[óo]gio", x)]
    # 09/10 noite: piranha/presilha/tiara "de pelúcia" é acessório de cabelo, não brinquedo
    # 20/11 05h55: "Henê Gel Pelúcia" (Embelleze) é a linha do alisante, não brinquedo
    if re.search(r"(?i)piranha|presilha|\btiara\b|scrunchie|xuxinha|prendedor de cabelo|\bhen[êe]\b|alisante", t):
        fora = [x for x in fora if not re.fullmatch(r"pel[úu]cia", x)]
    if fora or fora_do_nicho_grupo(t) or eh_masculino(o):
        return False
    # 28/11 02h21 (Caixa HERMES 01h47, inspetor barrou «Tênis de Treino Under Armour Tribase Reps» ESCOLHE): tênis/roupa
    # de treino caído na categoria "beleza" passava pela linha principal sem a regra de moda (MODA_FORA, 09/10).
    if o.get("grupo") in LINHA_PRINCIPAL and CALCADO_ROUPA_RX.search(t) and MODA_FORA.search(t):
        return False
    return (o.get("grupo") in LINHA_PRINCIPAL
            or (o.get("grupo") == "moda" and bool(MODA_FEMININA.search(t)) and not MODA_FORA.search(t)
                and (tipo_moda(t) not in ("acessorio", "roupa") or not ROUPA_RX.search(t)))
            or roupa_estilosa(o)  # 13/11 18h45 (dona: "Põem um pouco de roupas… coisas mais estilosas")
            or (o.get("grupo") == "casa" and bool(CASA_BONITA.search(t))))


# 30/12 11h05: com o modo feminino desligado, uma carretilha de pesca das relâmpago do ML foi ao grupo. O leque é casa,
# mulher, homem, bebê e tênis; isto é nicho. Decisão do Claude, não regra dela; a cópia das referências não passa por aqui.
NICHO_LONGE = re.compile(r"(?i)\b(?:carretilhas?|molinetes?|anz[oó](?:l|is)|varas? de pesca|linha (?:de )?pesca|isca artificial|"
                         r"furadeiras?|parafusadeiras?|marteletes?|esmerilhadeiras?|m[aá]quina de solda|"
                         r"[oó]leo de motor|pneus? \d|kit \d+ pneus?|teste (?:de )?ouro)\b")


def nicho_longe(o: dict) -> bool:
    return not (o.get("_copia") or o.get("_fiel")) and bool(NICHO_LONGE.search(o.get("titulo") or ""))


def barrada_na_hora(o: dict) -> bool:
    """04/10: regras novas valem também para o que JÁ estava aprovado no banco (o servidor posta da fila antiga)."""
    t = o.get("titulo") or ""
    return (nicho_longe(o) or de_inflado(o) or fora_do_perfil_grupo(t) or titulo_ruim(t)
            or perfume_grife_sem_ml(o) or preco_proibido(o) or farmacia_shopee_comum(o)
            # 08/10 noite: linha masculina e fora do nicho saem SEMPRE (antes só no modo feminino e só pela palavra
            # "masculino" — Ralph's Club/Malbec/Eudora H passavam), validade só na foto (Océane), título sem o tipo
            # do produto e kit de salão da Shopee comum com "De" de vitrine
            # 04/11 (dona: "comece a incluir roupas masculinas e acessórios"): o masculino DO PERFIL passa
            or (not no_perfil_masculino(o) and (eh_masculino(o) or proibido_no_grupo(t)))
            or validade_na_foto(o) or titulo_sem_tipo(o)
            or kit_salao_shopee(o) or titulo_com_defeito(o) or roupa_brega(o)
            # 16/12 19h08 (dona, Lilyeve Growturn: "vc precisa pesquisar e ver oq é, eu não entendi pra que serve"):
            # coreano/tipo só em inglês sem a linha "o que é" em português não sai (fim da fila)
            or pra_que_serve.falta(o))


def roupa_brega(o: dict) -> bool:
    """20/11 12h48 (Claude): às 12h21 saiu no grupo, como "achado encaminhável do dia", a «Blusa Listrada Feminina Manga
    Dobrada…» (Shopee, aprovada no banco antes da regra). A regra da dona de 13/11 18h45 (ROUPA_BREGA: listrada,
    estampada, colorida, esportiva…) só valia na entrada; agora vale também na hora de postar. Pijama tem regra própria."""
    t = o.get("titulo") or ""
    return bool(o.get("grupo") == "moda" and tipo_moda(t) == "roupa" and ROUPA_BREGA.search(t))


def titulo_com_defeito(o: dict) -> bool:
    """11/10 (Rita vetou os mesmos títulos 6 vezes em 10/10): defeito MECÂNICO no título como sai no post — palavras de
    busca ("Confortável Clássico Elegante Social"), código ("REF.2025"), variação ("Kit 12/24/36", "Diversos Modelos"),
    enfeite ("Luxo", "Pronto Envio", "Blogueirinha"), caixa alta, tradução. As regras e os testes ficam em
    vendas/titulo_regras.py (desliga em config/achadinhos.json → "titulo_regras_barra": false)."""
    from vendas import titulo_regras
    return bool(titulo_regras.barra_na_fila(o))


# 08/10 (Beto: Océane oce:61508 e oce:81863 com "VALIDADE PRÓXIMA JAN/2027" só na foto): a foto da loja vem com o mês
# de validade no nome do arquivo ("…/ids/218495/JAN27_0001s_…Objeto Inteligente…jpg") — vale para o que JÁ está no
# banco (coletado antes da regra do oceane.avaliar) e para qualquer fonte
VALIDADE_FOTO = re.compile(r"(?i)/(?:JAN|FEV|FEB|MAR|ABR|APR|MAI|MAY|JUN|JUL|AGO|AUG|SET|SEP|OUT|OCT|NOV|DEZ|DEC)\d{2}_|"
                           r"objeto(?:%20|[-_ ])+inteligente|validade(?:%20|[-_ ])*pr[óo]xima")


def validade_na_foto(o: dict) -> bool:
    return bool(VALIDADE_FOTO.search(str(o.get("foto") or "")))


# 08/10 (Rita: "Eudora Rouge Kit (2 Produtos)", "Kit La Violette O.U.i Feminino (2 Produtos)"): título que só diz
# marca + linha não diz O QUE é. Perfume sai com "Perfume" na frente (a categoria diz); beleza/cabelo sem o tipo, não sai.
TIPO_PRODUTO = re.compile(
    r"(?i)perfum|parfum|eau de|toilette|cologne|col[ôo]nia|\bedp\b|\bedt\b|splash|\bmist\b|bruma|fragr|"
    r"batom|gloss|\blips?\b|labial|l[áa]bios|balm|baume|b[áa]lsamo|lipstick|\btint|\bbase\b|foundation|corretivo|"
    r"concealer|\bp[óo]\b|powder|primer|blush|bronzer|iluminador|highlighter|contorno|sombras?|paleta|palette|"
    r"delineador|eyeliner|l[áa]pis|pencil|r[íi]mel|mascara|m[áa]scara|c[íi]lios|pestanas|sobrancelha|brow|esmalte|"
    r"unhas?\b|nail|pinc[ée]is|pincel|brush|esponja|cushion|fixador|setting|s[ée]rum|serum|essence|ess[êe]ncia|ampola|"
    r"ampoule|booster|creme|cream|lo[çc][ãa]o|lotion|hidratante|moisturi|emuls|\bgel\b|gelatina|espuma|foam|sabonete|"
    r"soap|cleans|limpeza|t[ôo]nico|toner|[áa]gua|micelar|\bh2o\b|demaquil|[óo]leo|\boils?\b|protetor|fps|spf|"
    r"sun ?(?:cream|screen|stick)|suncream|esfolia|peeling|exfoli|scrub|argila|clay|patch|pads?\b|strips?|mask|sheet|"
    # 10/11 (corte de −470 do funil): "Fluído" com acento (Cadiveu) e "Condicionante" são português e diziam o tipo
    r"desodorante|antitranspirante|shampoo|xampu|condicionador|condicionante|conditioner|leave|finalizador|fl[uú][ií]do|mousse|spray|"
    r"pomada|\bwax\b|\bcera\b|tintura|colora[çc]|descolor|tonaliz|matizad|oxidante|reparador|ativador|definidor|"
    r"alisa|relaxa|tratamento|treatment|reconstru|cronograma|capilar|cabelos?\b|\bfios\b|\bpele\b|facial|rosto|"
    r"acidificante|antiqueda|elseve|"
    # 20/11 22h50 (Claude; funil: 57 barradas por "sem o tipo", várias com o tipo em português no título)
    r"progressiva|nanoplastia|redutor|\bpastas?\b|gel[ée]ias?|l[âa]minas?|labiais|antifrizz|selagem|seladora|"
    r"corporal|\bmilk\b|secador|chapinha|prancha|escova|modelador|babyliss|difusor|pente|presilha|piranha|tiara|"
    r"maquiagem|makeup|\bmake\b|skin ?care|rotina|stick|bast[ãa]o|vela|sais de banho|sach[êe]|[áa]cido|retinol|retinal|"
    r"niacinamida|vitamina|bb ?cream|cc ?cream|aplicador|curvex|pin[çc]a|lixa|depila|\brolo\b|gua ?sha|massageador|"
    # 09/10 noite: "Kit 5 Manicure Alicate Slim Palito…" e "Kit 2 Touca De Cetim…" dizem o que são e eram barrados
    r"manicure|pedicure|alicate|cut[íi]cula|\btoucas?\b|"
    r"espelho|necessaire|organizador|\bporta\b|bolsa|clutch|brincos?|colar|pulseira|\banel\b|joia|rel[óo]gio|"
    r"sapat|sand[áa]lia|t[êe]nis|[óo]culos|aparador|m[áa]quina|barbeador|kit (?:de )?(?:maquiagem|make|skincare|"
    r"cuidados?|capilar|facial|corporal|banho|presente|viagem|travel)")
PERFUMARIA = re.compile(r"(?i)eudora|botic[áa]rio|\bnatura\b|\bavon\b|jequiti|o\.?u\.?i\b|la violette|lattafa|"
                        r"al wataniah|maison alhambra|armaf|afnan|\bmahogany\b")


def titulo_sem_tipo(o: dict) -> bool:
    t = o.get("titulo") or ""
    if o.get("grupo") not in LINHA_PRINCIPAL or TIPO_PRODUTO.search(t) or MARCAS_SKINCARE.search(t):
        return False
    return tipo_completado(o) is None


def tipo_completado(o: dict) -> str | None:
    """Título sem o tipo → "Perfume …" quando a categoria (ou marca de perfumaria com ml, sem ser kit) diz que é
    perfume; senão None. Título que já diz o tipo volta igual."""
    t = o.get("titulo") or ""
    # 20/11 21h25 (Claude; funil): "Rabanne Lady Million Fabulous Edp 80ml" tinha tipo para o robô (EDP), mas a regra da
    # dona de 23/10 quer o tipo em português → só a sigla de perfume ganha "Perfume" na frente
    if re.search(r"(?i)\bed[ptc]\b", t) and not re.search(r"(?i)perfume|col[ôo]nia|eau de|parfum|splash|body", t):
        return f"Perfume {t}"
    if TIPO_PRODUTO.search(t) or MARCAS_SKINCARE.search(t):
        return t
    if o.get("grupo") == "perfume" or (PERFUMARIA.search(t) and re.search(r"(?i)\d+\s?ml\b", t)
                                        and not re.search(r"(?i)\bkit\b|produtos?\b|\bcombo\b", t)):
        return f"Perfume {t}"
    return None


# 08/10 (Beto: kit Marco Boni De 326,65/Por 184 na Shopee × Raia 159,85 o mesmo kit): kit/acessório de SALÃO (escova,
# pente, tesoura, alicate, bobes) em loja comum da Shopee com mais de 40% OFF = "De" de vitrine. Não temos o preço da
# farmácia/Raia no código para comparar → sem loja oficial da marca, não sai.
KIT_SALAO = re.compile(r"(?i)marco boni|santa clara|\bdompel\b|\bbelliz\b|"
                       r"(?:\bkit\b|\bjogo\b|\bconjunto\b|\d+\s*(?:un|unid\w*|p[çc]s|pe[çc]as))\b.{0,40}?"
                       r"\b(?:escovas?|pentes?|tesouras?|alicates?|bobes|presilhas? de sal[ãa]o)\b|"
                       r"\b(?:escovas?|pentes?|tesouras?|alicates?)\b.{0,40}?\bprofissiona(?:l|is)\b")


def kit_salao_shopee(o: dict) -> bool:
    if not re.search(r"shopee|shope\.ee", f"{o.get('link_loja') or ''} {o.get('fonte') or ''}", re.I):
        return False
    p, de = o.get("preco") or 0, o.get("preco_antigo") or 0
    d = o.get("desconto") or (round(100 * (1 - p / de)) if de > p > 0 else 0)
    t = o.get("titulo") or ""
    if re.search(r"(?i)secador|secadora|prancha|chapinha|rotativa|alisadora|modeladora|el[ée]tric|bivolt|\d+ ?w\b", t):
        return False  # aparelho elétrico (escova secadora "profissional") não é kit de salão
    return d > 40 and bool(KIT_SALAO.search(t)) and not loja_oficial_da_marca(o)


# 08/10 noite (Rita: "✔️ Loja oficial" em Medicube/Missha da koksara.kbeauty — Shopee Mall, mas REVENDEDORA): o selo só
# sai quando a loja é oficial da MARCA do produto — loja da própria marca (Océane) ou Shopee Mall/feed oficial com o
# nome da loja batendo com o título. Na dúvida (sem nome de loja, loja multimarca), sem selo.
GENERICO_LOJA = {"oficial", "official", "oficiais", "loja", "store", "shop", "flagship", "brasil", "brazil", "br", "the",
                 "de", "da", "do", "e", "ltda", "online", "ofc", "mall", "skincare", "cosmeticos", "cosmetics", "beauty",
                 "beleza", "makeup", "make", "joias", "joalheria", "moda", "s925", "comercio", "distribuidora", "oficia",
                 # nome de loja multimarca/revendedora ("Amor de Make", "Mix Beleza", "Grupo Elian", "Lojas REDE",
                 # "Beleza na Web", "Beleza Renovada", "Poderosa Beleza") não é marca de produto
                 "amor", "mix", "lojas", "grupo", "rede", "web", "renovada", "poderosa", "mundo", "casa", "center",
                 "mega", "super", "top", "kbeauty", "kbeleza", "importados", "import", "atacado", "variedades", "com"}


def loja_oficial_da_marca(o: dict) -> bool:
    s = sinais_de(o)
    if not s.get("oficial"):
        return False
    titulo = _sem_acento(o.get("titulo") or "")
    marca = _sem_acento(str(s.get("marca") or ""))
    if marca and marca == _sem_acento(o.get("loja") or ""):
        return True  # loja da própria marca (Océane: o site é da marca)
    # "Centersportoficial", "Eudora_Oficial": o "oficial" grudado sai
    palavras = [w for w in (re.sub(r"(?:oficial|official|ofc)$", "", x)
                            for x in re.findall(r"[a-z0-9]+", _sem_acento(str(s.get("loja_nome") or ""))))
                if w not in GENERICO_LOJA and len(w) >= 3]
    if not palavras:
        return False
    junto, tit_junto = "".join(palavras), re.sub(r"[^a-z0-9]", "", titulo)
    toks = set(re.findall(r"[a-z0-9]+", titulo))
    # "PhálleBeauty Oficial" × "Primer PhálleBeauty"; "New Show Oficial" × "New Show Cílios"; "Loja oficial Kemei" ×
    # "Kemei …"; "Vnox Official Flagship Store" × "Vnox Pulseira…"
    return (len(junto) >= 4 and junto in tit_junto) or (len(palavras[0]) >= 4 and palavras[0] in toks)


# 08/10 (Beto, 2ª vez: Avène "produto importado" R$ 50 e Cicalfate 20 ml na Raitz Beauty com De 2× exato; Sunless De
# 99,90 × Drogasil 63; Hidraderm De 34,69 × 21,99): dermo importado e marca de FARMÁCIA em loja comum da Shopee vêm com
# o "De" inflado (e às vezes sem garantia de origem) → na Shopee só da loja OFICIAL
DERMO_IMPORTADO = re.compile(
    r"(?i)(?<!\w)(?:av[èe]ne|la roche|bioderma|vichy|cerave|eucerin|isdin|uriage|ducray|sesderma|cetaphil|skinceuticals|"
    r"caudalie|nuxe|filorga|svr|a-derma|neostrata|noreva|cicalfate|effaclar|anthelios|cicaplast|sensibio|atoderm|"
    r"hyalu b5|mineral 89|lipikar|toleriane)(?!\w)")
MARCA_FARMACIA = re.compile(
    r"(?i)(?<!\w)(?:sunless|hidraderm|episol|asepxia|catharine hill|mavala|neutrogena|nivea|darrow|adcos|dermage|"
    r"mantecorp|bepantol|bepantriz|hipoglos|minancora|epidrat|cetrilan|fisiogel|actine|tracta|ricca|depimiel|tabu)(?!\w)")


def farmacia_shopee_comum(o: dict) -> bool:
    link = f"{o.get('link_loja') or ''} {o.get('fonte') or ''}"
    if not re.search(r"shopee|shope\.ee", link, re.I) or sinais_de(o).get("oficial"):
        return False
    t = o.get("titulo") or ""
    return bool(DERMO_IMPORTADO.search(t) or MARCA_FARMACIA.search(t))


# 07–08/10 (Rita, 5ª rodada seguida): o filtro "sem preço 'De'" só olhava o número — mas a legenda ESCONDE o "De" que
# não é confiável (loja de "De" fixo/inflado, koksara, Por já no preço de mercado) → o post saía só com "Por" (Medicube,
# Vnox, Missha, Kokeshi…). Regra da dona: sem "De" maior que o "Por" NA LEGENDA, não vai ao grupo (nem pedido)
def tem_de_no_post(o: dict) -> bool:
    p, de = o.get("preco") or 0, o.get("preco_antigo") or 0
    return p > 0 and de > p and de_confiavel(o)


# 13/11 19h40 (dona: "a gente n vai por só promoção tem q ter coisinhas q são baratas e bonitas tmb… Só pq não está em
# promoção não quer dizer que NAO pode postar… Nosso foco é promoção mas pode ter uma coisa ou outra q não está em
# promoção e seja do nosso nicho pq está viral e vendendo bem e MT desejado"). Régua (do Claude): marketplace, preço até
# SEM_PROMO_PRECO_MAX, nota ≥ 4,7 e muitas vendas (viral), do nicho do grupo (perfil feminino/masculino do grupo ou o
# tema da época, como o Natal). Promoção continua sendo o foco: no máx. 1 por rodada e SEM_PROMO_DIA_MAX por dia.
SEM_PROMO_PRECO_MAX, SEM_PROMO_NOTA_MIN, SEM_PROMO_VENDAS_MIN = 80.0, 4.7, 2000
SEM_PROMO_POR_RODADA, SEM_PROMO_DIA_MAX = 1, 4
GANCHO_DE_PROMO = re.compile(r"(?i)descont|promo|\boff\b|baixou|caiu|econom|metade|pre[çc]o bom|abaixo|barateou|liquida")
GANCHOS_SEM_PROMO = ("ACHADINHO QUE TÁ BOMBANDO 🔥", "BARATINHO E LINDO 💖", "TODO MUNDO QUERENDO ESSE ✨")


def _tema_da_epoca(o: dict) -> bool:
    """O produto casa com um tema da agenda que ainda vale hoje (Natal: decoração, mimo, mesa posta)."""
    try:
        from vendas import datas as _dt
        hoje = date.today().isoformat()
        return any(hoje <= str(t.get("ate", "")) and _dt.casa(o, t) for t in (_dt.agenda().get("noites") or []))
    except Exception:  # noqa: BLE001 — sem a agenda, só o perfil do grupo
        return False


# 10/12 12h50 (dona, vendo os achados de outra afiliada: mini ganso, saleiro, bomboniere, porta-alho, jogo americano…):
# "você pode pôr de vez em quando algo bonito que não está em promoção, mas que é num valor ok de Shopee". Régua (do
# Claude): Shopee (nosso link s.shopee e foto do anúncio), CASA bonita (CASA_BONITA: decoração, cozinha, mesa posta),
# preço normal razoável (BONITO_PRECO_MIN a BONITO_PRECO_MAX), nota ≥ 4,7 e ≥ 1.000 vendidos. Frequência: no máx.
# BONITO_DIA_MAX por dia e 1 a cada BONITO_ESPACO_POSTS posts do grupo (limitar_sem_promo), 1 por rodada.
BONITO_PRECO_MIN, BONITO_PRECO_MAX, BONITO_NOTA_MIN, BONITO_VENDAS_MIN = 12.0, 150.0, 4.7, 1000
BONITO_DIA_MAX, BONITO_ESPACO_POSTS = 2, 6


def bonito_sem_promo(o: dict) -> bool:
    """Coisa bonita de casa/cozinha/decoração da Shopee, a preço normal ok, sem desconto (dona, 10/12 12h50)."""
    if o.get("fonte") != "shopee_afiliados" or o.get("grupo") != "casa" or tem_de_no_post(o):
        return False
    s, t = sinais_de(o), o.get("titulo") or ""
    if not CASA_BONITA.search(t) or fora_do_perfil(t) or vencendo(t) or SPAM.search(t) or VOLUMOSOS.search(t):
        return False
    if (FALSIFICAVEL.search(t) or LUXO.search(t)) and not s.get("oficial"):
        return False
    try:
        preco, nota = float(o.get("preco") or 0), float(o.get("nota") or 0)
        vend = int(float(s.get("vendidos_num") or 0))
    except (TypeError, ValueError):
        return False
    return (BONITO_PRECO_MIN <= preco <= BONITO_PRECO_MAX and nota >= BONITO_NOTA_MIN and vend >= BONITO_VENDAS_MIN
            and bool(o.get("foto")) and bool(s.get("offer_link")) and no_perfil_feminino(o))


def _bonitos_postados(limite: int = 40) -> list[tuple[bool, str]]:
    """[(era_bonito, publicado_em)] dos últimos posts do grupo, do mais novo ao mais velho (só lê o banco)."""
    r = db.consultar("SELECT sinais, preco, preco_antigo, publicado_em FROM ofertas WHERE publicado_em IS NOT NULL "
                     "ORDER BY publicado_em DESC LIMIT ?", (limite,))
    out = []
    for x in r:
        try:
            origem = (json.loads(x["sinais"] or "{}") or {}).get("origem")
        except (ValueError, TypeError):
            origem = None
        out.append((origem == "casa_bonita" and not (x["preco_antigo"] and x["preco_antigo"] > x["preco"]),
                    str(x["publicado_em"])))
    return out


def bonito_permitido(postados: list | None = None) -> bool:
    """Cabe um bonito sem promoção agora? No máx. BONITO_DIA_MAX hoje e 1 a cada BONITO_ESPACO_POSTS posts do grupo."""
    try:
        postados = _bonitos_postados() if postados is None else postados
    except Exception:  # noqa: BLE001 — sem o banco, não solta (promoção segue sendo o foco)
        return False
    hoje = date.today().isoformat()
    if sum(1 for b, q in postados if b and q[:10] == hoje) >= BONITO_DIA_MAX:
        return False
    desde = next((i for i, (b, _q) in enumerate(postados) if b), None)
    return desde is None or desde >= BONITO_ESPACO_POSTS


def achadinho_sem_promo(o: dict) -> bool:
    """Coisinha barata, bonita e viral do nicho que pode sair sem desconto (dona, 13/11 19h40)."""
    if bonito_sem_promo(o):  # 10/12: casa/cozinha/decoração bonita da Shopee a preço normal ok
        return True
    if tem_de_no_post(o) or o.get("fonte") not in ("shopee_afiliados", "ml_afiliados", "amazon_ref"):
        return False
    if o.get("grupo") == "eletronicos" or vencendo(o.get("titulo") or ""):
        return False
    s, t = sinais_de(o), o.get("titulo") or ""
    try:
        preco, nota = float(o.get("preco") or 0), float(o.get("nota") or 0)
        vend = int(float(s.get("vendidos_num") or 0))
    except (TypeError, ValueError):
        return False
    if not (0 < preco <= SEM_PROMO_PRECO_MAX and nota >= SEM_PROMO_NOTA_MIN and vend >= SEM_PROMO_VENDAS_MIN):
        return False
    if o.get("fonte") == "shopee_afiliados" and (FALSIFICAVEL.search(t) or LUXO.search(t)) and not s.get("oficial"):
        return False  # cópia de marca no marketplace continua fora
    return no_perfil_grupo(o) or _tema_da_epoca(o)


def sem_promo_hoje() -> int:
    """Quantas ofertas sem "De" maior que o "Por" já saíram hoje no grupo."""
    try:  # 13/11 21h30: pedido da dona sem "De" não gasta a cota dos achadinhos sem promoção
        ped = set(pedidos_dona(48) or {})
        r = db.consultar("SELECT id FROM ofertas WHERE publicado_em >= date('now','localtime') "
                         "AND (preco_antigo IS NULL OR preco_antigo <= preco)")
        return sum(1 for x in r if x["id"] not in ped)
    except Exception:  # noqa: BLE001
        return 0


SEM_PROMO_POSICAO, SEM_PROMO_ESPACO_H = 1, 3


def horas_desde_sem_promo() -> float | None:
    """Horas desde a última oferta sem "De" maior que o "Por" que saiu no grupo (None = nenhuma hoje)."""
    # 13/11 21h30 (medido no servidor: os pedidos da dona sem "De", trenzinho 20h08, tiravam a vaga) — pedido dela não conta
    try:
        ped = set(pedidos_dona(48) or {})
        r = db.consultar("SELECT id, publicado_em FROM ofertas WHERE publicado_em >= date('now','localtime') "
                         "AND (preco_antigo IS NULL OR preco_antigo <= preco)")
        q = max((str(x["publicado_em"]) for x in r if x["id"] not in ped), default=None)
        return None if not q else (datetime.now() - datetime.fromisoformat(str(q).replace("T", " ")[:19])).total_seconds() / 3600
    except Exception:  # noqa: BLE001
        return None


def lugar_sem_promo(cand: list, horas: float | None = None) -> list:
    """13/11 21h20 (Claude, medido no funil do servidor: 1 achadinho sem promoção chegava ao fim da fila e nunca saía,
    porque a fila vem ordenada pelo desconto e ele não tem). Pedido da dona (19h40): "pode ter uma coisa ou outra q não
    está em promoção". Ele ganha o 2º lugar da rodada, no máx. 1 a cada SEM_PROMO_ESPACO_H; fora disso sai da rodada."""
    sem = [o for o in cand if achadinho_sem_promo(o)]
    if not sem:
        return cand
    resto = [o for o in cand if not achadinho_sem_promo(o)]
    if horas is not None and horas < SEM_PROMO_ESPACO_H:
        return resto
    return resto[:SEM_PROMO_POSICAO] + sem[:1] + resto[SEM_PROMO_POSICAO:]


def limitar_sem_promo(cand: list, ja_hoje: int | None = None, devendo: set | None = None,
                      bonito_ok: bool | None = None) -> list:
    """Promoção é o foco: das sem promoção fica só a mais vendida (1 por rodada) e nenhuma depois do teto do dia.
    19/11 15h20 (Claude; funil no servidor: 7 da Amazon chegavam aqui, 5 sem "De", e a vaga ia para a Shopee mais
    vendida): a loja que deve a meta do dia (`devendo`, dona 18/11 "+10 da magalu e 10 da Amazon") vem primeiro na vaga;
    o teto (1 por rodada, SEM_PROMO_DIA_MAX por dia) não muda."""
    sem = [o for o in cand if achadinho_sem_promo(o)]
    if not sem:
        return cand
    ja_hoje = sem_promo_hoje() if ja_hoje is None else ja_hoje
    vagas = max(0, min(SEM_PROMO_POR_RODADA, SEM_PROMO_DIA_MAX - ja_hoje))
    devendo = set(devendo or ())
    # 10/12: o "bonito" de casa só concorre se couber (2 por dia, 1 a cada 6 posts); quando cabe, leva a vaga da rodada
    if bonito_ok is None:
        bonito_ok = bonito_permitido() if any(bonito_sem_promo(o) for o in sem) else False
    sem = [o for o in sem if bonito_ok or not bonito_sem_promo(o)]
    fica = {o["id"] for o in sorted(sem, key=lambda o: (not bonito_sem_promo(o), loja_de(o) not in devendo,
                                                        -int(float(sinais_de(o).get("vendidos_num") or 0))))[:vagas]}
    return [o for o in cand if o["id"] in fica or not achadinho_sem_promo(o)]


def de_passa_na_conferencia(o: dict) -> bool:
    """10/11 (Claude): as travas do "De" da conferência final (conferir_legenda), sem montar a legenda: a linha "De:"
    sai no post, é maior que o "Por" e não é inflada. Quem monta a fila usa isto para não entregar, em toda rodada, a
    mesma oferta que a conferência vai barrar (09h44 e 09h46: 3 cópias sem "De" voltavam em toda rodada)."""
    return bool(tem_de_no_post(o)) and not de_inflado(o)


# 07/10 (Beto, 7× em 06–08/10: Taiff ML de 29/09, Mondial 04/10, fwee 02/10): preço com mais de 24 h não entra na fila
# nem volta. "Visto" = a última vez que a fonte mostrou ESSE preço: atualizado_em (Shopee/ML/Amazon/Época/Océane regravam
# o preço a cada coleta); na Promobit o preço é o do POST da comunidade → visto_em. Amazon (6 h), Magalu/Época (12 h) e
# Océane (OCEANE_VALIDADE_H) têm validade própria, mais curta.
PRECO_VALE_H = 24


def preco_visto_em(o: dict) -> str:
    if o.get("fonte") == "promobit":
        return str(o.get("visto_em") or o.get("atualizado_em") or "")
    return str(o.get("atualizado_em") or o.get("visto_em") or "")


def preco_fresco(o: dict, agora: datetime | None = None) -> bool:
    visto = preco_visto_em(o)
    if not visto:
        return True  # sem data nenhuma (teste/linha manual): quem decide é a validade da fonte
    agora = agora or datetime.now()
    h = PRECO_VALE_H
    link = o.get("link_loja") or ""
    if re.search(r"amazon\.com\.br|amzn\.to|link\.amazon", link, re.I):
        h = min(h, 6)
    if o.get("fonte") == "magalu_epoca":
        h = min(h, 12)
    if o.get("fonte") == "oceane_afiliados":
        h = min(h, OCEANE_VALIDADE_H)
    if not relivel_na_hora(o):  # 28/11 12h: loja sem releitura na hora (a Shopee é relida 1 min antes do post) → 1 h no máximo (era 6 h até 28/11 13h50)
        h = min(h, PRECO_SEM_RELEITURA_H)
    return visto.replace("T", " ") >= (agora - timedelta(hours=h)).isoformat(sep=" ", timespec="seconds")


# 28/11 12h00 (dona, print do Love Kit Franciny Ehlke: postado às 09h02 por R$ 39,90 com o preço lido às 21h45 da
# véspera, na Black Friday; a cliente foi comprar e estava R$ 164,35): "Essa oferta q vc postou tá errada Claude vc não
# tá conferindo?" e "Vc tem q conferir um minuto antes de postar não horas antes". A Shopee é relida pela API logo antes
# de CADA post (whatsapp.postar → antes_de_enviar); preço diferente, item fora do ar ou API sem resposta = não posta e
# o banco fica com o preço novo. Loja sem leitura pela API do servidor (ML deu 403, Amazon/Magalu barram o robô) só
# sai com o preço visto há PRECO_SEM_RELEITURA_H horas ou menos.
# 28/11 13h50 (Claude, revisão: "1 minuto antes" — ML /products volta sem preço e /items dá 403; Amazon e Magalu barram
# o robô e não se contorna): 6 h → 1 h. Na fila e no post, loja sem releitura só com preço visto na última hora.
PRECO_SEM_RELEITURA_H = 1
PRECO_TOLERANCIA = 0.01      # 1% (arredondamento da API); acima disso o post estaria com o preço errado
RELIDO_SEM_API_MIN = 60      # API da Shopee sem resposta: só posta se a leitura anterior tem até 60 min
_RX_SHOPEE_ITEM = re.compile(r"shopee\.com\.br/(?:product/(\d+)/(\d+)|[^?#]*-i\.(\d+)\.(\d+))", re.I)


def _da_shopee(o: dict) -> bool:
    return str(o.get("id") or "").startswith("shpaf:") or bool(_RX_SHOPEE_ITEM.search(o.get("link_loja") or ""))


def _da_oceane(o: dict) -> bool:
    return o.get("fonte") == "oceane_afiliados" and bool(re.fullmatch(r"oce:\d+", str(o.get("id") or "")))


def relivel_na_hora(o: dict) -> bool:
    """29/11 09h04 (Claude, revisão: desde 28/11 13h50 Magalu e Océane quase não saíam — "sem preço fresco no radar" em
    todas as rodadas, o grupo só com Shopee; dona 27/11: "a prioridade… é vendas em tudo"): a Océane tem API pública por
    produto (1 chamada, o servidor alcança) → é relida 1 min antes do post como a Shopee e volta à validade própria
    (OCEANE_VALIDADE_H) na fila. Magalu, Amazon e ML seguem barrando o robô → 1 h."""
    return _da_shopee(o) or _da_oceane(o)


def _reler_oceane(o: dict, ler=None) -> dict | None:
    pid = str(o["id"]).split(":", 1)[1]
    if ler is not None:
        return ler(pid)
    from vendas.integracoes import oceane
    with httpx.Client(timeout=20) as cli:
        return oceane.por_produto(pid, cli)


def _ids_shopee(o: dict) -> tuple[str, str | None] | None:
    m = _RX_SHOPEE_ITEM.search(o.get("link_loja") or "")
    if m:
        loja, item = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        return item, loja
    oid = str(o.get("id") or "")
    return (oid.split(":", 1)[1], None) if oid.startswith("shpaf:") and oid.split(":", 1)[1].isdigit() else None


# 14/12 (dona 01h35: "tô vendo uns furos aí… tá dando problema em postagem"; servidor 12/12 e 13/12): quando o preço
# relido 1 min antes do post MUDA, a oferta não sai e a vaga se perde; e o servidor não guarda o preço novo (o banco dele
# volta ao da coleta a cada rodada): a Escrivaninha Star "mudou de R$ 293,00 para R$ 319,20" 3 vezes no dia (16h, 17h15 e
# 19h) e a Lola Oil Argan, o Perfume Scandal e o Brave La Rive repetiam igual, cada uma gastando uma vaga da rodada. A
# Tangle Teezer foi barrada na conferência ("título parece frase traduzida") 5 vezes em 13/12. Agora a leitura fica num
# arquivo da máquina: preço que SUBIU = a oferta sai da fila por RELIDO_VALE_H h (o negócio mudou); preço que CAIU = a
# fila usa o preço relido; oferta barrada na conferência fica de fora por BARRADA_VALE_H h.
RELIDOS_ARQ: Path | None = None   # None = o arquivo de verdade (o teste troca)
RELIDO_VALE_H = 6
BARRADA_VALE_H = 6


def _relidos_arq() -> Path:
    return RELIDOS_ARQ if RELIDOS_ARQ is not None else config.DADOS / "achadinhos" / "relidos_preco.json"


def _relidos_ler(agora: datetime | None = None) -> dict:
    """{"preco": {id: {...}}, "barradas": {id: {...}}} só com o que ainda vale. Erro de leitura = vazio."""
    agora = agora or datetime.now()
    try:
        bruto = json.loads(_relidos_arq().read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 — sem o arquivo, ninguém está de quarentena
        return {"preco": {}, "barradas": {}}
    out: dict = {"preco": {}, "barradas": {}}
    for chave in out:
        for i, r in ((bruto or {}).get(chave) or {}).items():
            try:
                if datetime.fromisoformat(r["ate"]) > agora:
                    out[chave][i] = r
            except Exception:  # noqa: BLE001
                continue
    return out


def _relidos_gravar(chave: str, id_oferta, dados: dict, horas: float, agora: datetime | None = None) -> None:
    """Grava `dados` (+ "ate") em `chave` para a oferta. Em teste só grava se o arquivo foi trocado."""
    if not id_oferta or (RELIDOS_ARQ is None and "pytest" in sys.modules):
        return
    agora = agora or datetime.now()
    try:
        atual = _relidos_ler(agora)
        atual[chave][str(id_oferta)] = {**dados, "ate": (agora + timedelta(hours=horas)).isoformat(timespec="seconds")}
        p = _relidos_arq()
        p.parent.mkdir(parents=True, exist_ok=True)
        config.gravar_json(p, atual)
    except Exception:  # noqa: BLE001 — a lembrança é secundária; a rodada segue
        pass


def barrar_por_um_tempo(o: dict, motivo: str = "", horas: float = BARRADA_VALE_H, agora: datetime | None = None) -> None:
    """A oferta barrada na conferência da legenda por um problema DELA (título de frase traduzida, "De" que não bate,
    Vivara, aviso de Prime/Pix) não volta à fila por `horas` h (antes voltava toda rodada). Problema que muda a cada
    rodada (a frase do gancho, o preço do texto, o link) não conta: a próxima legenda pode passar."""
    if not re.search(r"título|'[Dd]e'|Vivara|Prime|Pix", str(motivo)):
        return
    _relidos_gravar("barradas", o.get("id"), {"motivo": str(motivo)[:120]}, horas, agora)


def sem_quarentena(fila: list[dict], agora: datetime | None = None) -> list[dict]:
    """Tira da fila a oferta barrada há pouco e a de preço que subiu na releitura; a de preço que caiu volta com o
    preço relido (cópia, a original não muda). Sem nada guardado devolve a própria lista."""
    r = _relidos_ler(agora)
    if not r["preco"] and not r["barradas"]:
        return fila
    out = []
    for o in fila:
        i = str(o.get("id"))
        if i in r["barradas"]:
            continue
        p = r["preco"].get(i)
        if p:
            if p.get("subiu"):
                continue
            o = {**o, "preco": p["preco"], "preco_antigo": p.get("preco_antigo")}
        out.append(o)
    return out


def relido_agora(o: dict, ler=None, agora: datetime | None = None) -> tuple[bool, str]:
    """(pode_postar, motivo). Chamado 1 minuto antes do envio de cada oferta (rodada do grupo, pedido da dona e canal
    do Telegram). `ler(item, loja)` = leitura da Shopee (padrão: API de afiliados, por_item)."""
    agora = agora or datetime.now()
    oce = _da_oceane(o)
    if not oce and not _da_shopee(o):
        return (True, "preço visto há pouco") if preco_fresco(o, agora) else \
            (False, f"preço visto há mais de {PRECO_SEM_RELEITURA_H} h e esta loja não dá para reler na hora")
    loja = "Océane" if oce else "Shopee"
    ids = None if oce else _ids_shopee(o)
    try:
        if oce:
            novo = _reler_oceane(o, ler)
            if novo and novo.get("varia"):
                return False, "na Océane o preço agora muda por cor"
        elif ids is None:
            raise ValueError("sem o número do item da Shopee")
        elif ler is None:
            from vendas.integracoes import shopee_afiliados
            with httpx.Client(timeout=20) as cli:
                novo = shopee_afiliados.por_item(ids[0], ids[1], cli)
        else:
            novo = ler(*ids)
    except Exception as e:  # noqa: BLE001 — sem leitura: só passa se a anterior é de até 60 min
        visto = preco_visto_em(o).replace("T", " ")
        if visto and visto >= (agora - timedelta(minutes=RELIDO_SEM_API_MIN)).isoformat(sep=" ", timespec="seconds"):
            return True, f"API sem resposta ({type(e).__name__}), preço lido há menos de {RELIDO_SEM_API_MIN} min"
        return False, f"não consegui reler o preço na {loja} ({type(e).__name__})"
    if not novo or not float(novo.get("preco") or 0):
        return False, f"o produto saiu da {loja} (a API não acha mais)"
    antes, depois = float(o.get("preco") or 0), float(novo["preco"])
    agora_txt = agora.isoformat(sep=" ", timespec="seconds")
    try:
        with db.conectar() as con:
            con.execute("UPDATE ofertas SET preco = ?, preco_antigo = ?, atualizado_em = ? "
                        "WHERE id = ?", (depois, novo.get("preco_antigo"), agora_txt, o["id"]))
    except Exception:  # noqa: BLE001 — gravar é secundário; a decisão abaixo vale igual
        pass
    if antes <= 0 or abs(depois - antes) > max(antes * PRECO_TOLERANCIA, 0.05):
        _relidos_gravar("preco", o.get("id"), {"preco": depois, "preco_antigo": novo.get("preco_antigo"),
                                               "subiu": depois > antes}, RELIDO_VALE_H, agora)
        return False, f"preço mudou de R$ {antes:.2f} para R$ {depois:.2f}".replace(".", ",")
    return True, f"preço confere (R$ {depois:.2f})".replace(".", ",")


# 08/10 (Beto: Laneige Lip Glowy Balm saiu 06/10 e voltou 08/10 pela vaga da grife, que deixava voltar em 2 dias): o
# MESMO produto (mesmo id, mesmo item da loja — ASIN/MLB/item Shopee — ou o mesmo título) não sai de novo em REPETIR_DIAS
REPETIR_DIAS = 7


def _norm_titulo(t: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", limpar_titulo(t or "").lower()).encode("ascii", "ignore").decode()
    return " ".join(re.findall(r"[a-z0-9]+", t))


# 14/10 (dona: "você já mandou 3 vezes a mesma oferta, cara, da mesma base"): BT Skin saiu 11h45 (Magalu), 18h03 e
# 18h15 (2 anúncios da Shopee), Hidra Glow 9h16/10h46, Payot Cherrie 13/10 e 14/10 — id, item e título EXATO eram
# outros, então nada barrava. O mesmo produto com o título reescrito (palavras que identificam o produto,
# _mesmo_produto) não sai de novo em MESMO_PRODUTO_DIAS, em qualquer loja ou anúncio
MESMO_PRODUTO_DIAS = 3


# 27/11 22h (dona: "não admito erro nenhum"; Kit Salon Line 4x, Prohair 4x, máscara 3x, Novex 24/11 e 25/11 com o mesmo
# link curto — só o Mercado Livre repetia): a trava lia SÓ a coluna publicado_em do banco, e o pedido com "origem"
# (relâmpago/bomba/referência, _pedidos_da_dona) zera o publicado_em e nem passava pela trava. Agora a trava também
# lê o REGISTRO de postados (legendas_postadas.jsonl daqui + a cópia do servidor): id, título normalizado e link final
# do que saiu no grupo, por REPETIR_DIAS — vale mesmo com o banco recomeçando.
ARQS_REGISTRO_POSTADOS: tuple | None = None   # None = os arquivos de verdade (o teste troca)
_REGISTRO_CACHE: dict = {}


def _norm_link(u: str | None) -> str:
    u = re.sub(r"[?#].*$", "", (u or "").strip().lower())
    return u.rstrip("/")


def _arqs_registro() -> tuple:
    return ARQS_REGISTRO_POSTADOS if ARQS_REGISTRO_POSTADOS is not None else (
        config.DADOS / "achadinhos" / "legendas_postadas.jsonl",
        config.DADOS / "nuvem" / "legendas_postadas_servidor.jsonl")


def _postados_do_registro(dias: int = REPETIR_DIAS, agora: datetime | None = None) -> list[dict]:
    """[{"hora", "id", "titulo", "link", "chamada"}] do que o registro de legendas postadas mostra no grupo nos
    últimos `dias` (hora em ISO com "T"; mais antigos primeiro)."""
    agora = agora or datetime.now()
    corte = (agora - timedelta(days=dias)).isoformat(timespec="seconds")
    out = []
    for arq in _arqs_registro():
        try:
            p = Path(arq)
            if not p.is_file():
                continue
            st = p.stat()
            chave = str(p)
            ass = (st.st_mtime_ns, st.st_size)
            achou = _REGISTRO_CACHE.get(chave)
            if achou is None or achou[0] != ass:
                linhas = []
                for ln in p.read_text(encoding="utf-8").splitlines():
                    try:
                        d = json.loads(ln)
                    except ValueError:
                        continue
                    if d.get("canal") not in ("grupo", "pedido") or not d.get("legenda"):
                        continue
                    leg = d["legenda"]
                    mt = re.search(r"🛍️\s*(.+)", leg)
                    ml = re.search(r"https?://\S+", leg.split("Compre aqui:", 1)[1]) if "Compre aqui:" in leg else None
                    linhas.append({"hora": str(d.get("hora") or "").replace(" ", "T"), "id": d.get("id"),
                                   "titulo": mt.group(1).strip() if mt else "", "link": ml.group(0) if ml else "",
                                   "legenda": leg})
                achou = _REGISTRO_CACHE[chave] = (ass, linhas)
            out.extend(x for x in achou[1] if x["hora"] >= corte)
        except OSError:
            continue
    return sorted(out, key=lambda x: x["hora"])


def publicados_recentes(dias: int = REPETIR_DIAS) -> dict:
    """{"ids", "chaves", "titulos", "tokens", "links"} do que saiu no grupo nos últimos `dias` (tokens: só MESMO_PRODUTO_DIAS).
    Lê o banco E o registro de legendas postadas (27/11): se o banco recomeçou, o registro ainda segura a repetição."""
    from vendas import revisao_fila
    ids, chaves, titulos, tokens, links = set(), set(), set(), [], set()
    try:
        for x in _postados_do_registro(dias):
            if x["id"]:
                ids.add(x["id"])
            if c := revisao_fila.chave_item(x["id"] or "", x["link"]):
                chaves.add(c)
            if x["titulo"]:
                titulos.add(_norm_titulo(x["titulo"]))
            if x["link"]:
                links.add(_norm_link(x["link"]))
    except Exception as e:  # noqa: BLE001 — o registro é reforço: sem ele, vale o banco como antes
        print(f"registro de postados (trava de repetição): {type(e).__name__}: {str(e)[:100]}")
    desde_tk = (datetime.now() - timedelta(days=MESMO_PRODUTO_DIAS)).isoformat(sep=" ", timespec="seconds")
    for r in db.consultar("SELECT id, titulo, link_loja, publicado_em FROM ofertas WHERE publicado_em >= "
                          f"datetime('now','localtime','-{int(dias)} days')") or []:
        ids.add(r["id"])
        if c := revisao_fila.chave_item(r["id"] or "", r["link_loja"]):
            chaves.add(c)
        if r["titulo"]:
            titulos.add(_norm_titulo(r["titulo"]))
            if (dict(r).get("publicado_em") or "").replace("T", " ") >= desde_tk and (tk := _tokens_de_produto(r["titulo"])):
                tokens.append(tk)
    return {"ids": ids, "chaves": chaves, "titulos": titulos, "tokens": tokens, "links": links}


def ja_saiu(o: dict, pub: dict) -> bool:
    from vendas import revisao_fila
    if (o.get("id") in pub["ids"] or revisao_fila.chave_item(o.get("id") or "", o.get("link_loja")) in pub["chaves"]
            or _norm_titulo(o.get("titulo") or "") in pub["titulos"]
            or (o.get("link_loja") and _norm_link(o.get("link_loja")) in pub.get("links", ()))):
        return True
    tk = _tokens_de_produto(o.get("titulo") or "")
    return bool(tk) and any(_mesmo_produto(tk, t2) for t2 in pub.get("tokens", ()))


# 06/10 (Beto): perfume de GRIFE sem o tamanho no título (My Way 305/De 569, Idôle, La Vie Est Belle, Chloé, Light Blue
# da Amazon/Promobit/Magalu/Época) com mais de 40% OFF — sem o ml não dá para comparar o "De" com o mercado (o "De" pode
# ser do frasco grande e o "Por" do pequeno) → não sai
PERFUME_GRIFE = re.compile(
    r"(?i)(?<!\w)(?:lanc[ôo]me|armani|dior|chanel|carolina herrera|givenchy|ysl|yves saint|prada|paco rabanne|rabanne|"
    r"jean paul gaultier|azzaro|hugo boss|versace|dolce\s*(?:&|e|and)\s*gabbana|d&g|burberry|gucci|valentino|bvlgari|"
    r"bulgari|tiffany|cartier|montblanc|mont blanc|chlo[ée]|marc jacobs|calvin klein|tommy hilfiger|lacoste|kenzo|"
    r"narciso rodriguez|issey miyake|mugler|tom ford|jo malone|guerlain|herm[èe]s|cacharel|nina ricci|ralph lauren|"
    r"michael kors|victoria.?s secret|id[ôo]le|my way|la vie est belle|la nuit tr[ée]sor|light blue|good girl|212|"
    r"olymp[ée]a|black opium|libre|j'?adore|miss dior|coco mademoiselle|flowerbomb|scandal|invictus|1 million|"
    r"lady million|acqua di gi[oò]i?a?|si passione|alien|daisy|euphoria|sauvage|amor amor)(?!\w)")
TEM_TAMANHO = re.compile(r"(?i)\d+(?:[.,]\d+)?\s*(?:ml|l)\b|\d+(?:[.,]\d+)?\s*fl\.?\s*oz")


def perfume_grife_sem_ml(o: dict) -> bool:
    t = o.get("titulo") or ""
    if not (o.get("grupo") == "perfume" or PERFUME_RX.search(t)) or not PERFUME_GRIFE.search(t) or TEM_TAMANHO.search(t):
        return False
    p, de = o.get("preco") or 0, o.get("preco_antigo") or 0
    d = o.get("desconto") or (round(100 * (1 - p / de)) if de > p > 0 else 0)
    return d > 40


# 06/10 (Beto): o programa da Vivara (Awin) PROÍBE divulgar preço/parcela, "promoção" e % OFF — e todo post do grupo e
# card do site tem "Por R$" → oferta Vivara (a Promobit traz o link da vivara.com.br) não sai em lugar nenhum
SEM_PRECO = re.compile(r"(?i)vivara")
# 27/10 (dona: "era da vivara… pq não pode"): a regra é do programa da Vivara NA AWIN, que só vale para o link de lá
# (vivara.com.br). A loja oficial da Vivara no Mercado Livre vai com o NOSSO link do ML e segue as regras do ML.
MARKETPLACE = re.compile(r"(?i)mercadoliv|mercadolibre|meli\.la|amazon\.|amzn\.|magazinevoce|magazineluiza|shopee")


LIMITE_CANDIDATOS = 8000  # quantas aprovadas (por score) entram no funil do grupo


def preco_proibido(o: dict) -> bool:
    if MARKETPLACE.search(" ".join(str(o.get(k) or "") for k in ("loja", "link_loja"))):
        return False
    return bool(SEM_PRECO.search(" ".join(str(o.get(k) or "") for k in ("loja", "link_loja", "titulo"))))


# 23/10 (dona: "tá super parado" — 30 postáveis = 1 post a cada 30 min, e a coleta nova levou a conta de 29 para 30 e
# tirou as que voltam: 49 → 30): era 30. Com 80, a oferta que saiu há > 7 dias e o radar viu em promoção nas últimas
# 2 h volta sempre que a fila nova não dá para o dia (~130 posts); a regra dos 7 dias sem repetir continua igual
POUCO_ESTOQUE = 80
# 07/10 (dona: "quero essas ofertas no nosso… pode por o fone… o pote não foi errado" e "acha oferta boa que foi sem
# minha etiqueta e põe de novo"): oferta que a DONA pediu passa por cima das regras de GOSTO (aprovação/desconto,
# perfil feminino, teto por tipo, tema do dia) e vai na frente; as de SEGURANÇA continuam (link e foto ≥ 600 px, veto,
# vencendo, preço proibido, Amazon com preço ≤ 6 h). Vale 24 h; a que já tinha saído ANTES do pedido volta uma vez.
# Arquivo {id: {"quando": iso, "grupo"?: "moda", "motivo"?: "..."}} — viaja ao servidor com o estado (nuvem.ARQS_ESTADO).
PEDIDOS_DONA = config.DADOS / "achadinhos" / "pedidos_dona.json"


def pedidos_dona(horas: int = 24) -> dict:
    try:
        d = json.loads(PEDIDOS_DONA.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    corte = (datetime.now() - timedelta(hours=horas)).isoformat(timespec="seconds")
    return {k: v for k, v in d.items() if isinstance(v, dict) and str(v.get("quando", "")) >= corte}


# 17/11: pedido sem "origem" (o que a dona cola) = 0, vai primeiro. 18/11 16h10: relâmpago com contador antes da bomba
# (dona 14h04: "essas promoções com contador… geralmente são as melhores… vocês não pegam nenhuma"). Só a ordem.
ORIGEM_ORDEM = {"relampago": 1, "bomba": 2, "referencia": 3}


def ordem_do_pedido(o: dict, p: dict) -> tuple:
    """Chave de ordem entre os pedidos (estável: dentro do mesmo grupo vale a ordem do arquivo)."""
    origem = str(p.get("origem") or "")
    # 19/11 05h44 (Claude, [criterio]): a frente era para a relâmpago COM contador (dona 18/11 14h04). As 23 da fila
    # de hoje não têm contador (574 cartões lidos, nenhum com a barra) e seguravam a única vaga de pedido da rodada:
    # em 18/11 saíram só 8 dos 60 pedidos da referência ("1º todas as boas das referências", dona 14/11 22h28).
    # Sem contador, a relâmpago disputa com a referência pelo maior desconto. O total de posts não muda.
    if origem == "relampago" and not _vendido_pct(sinais_de(o)):
        origem = "referencia"
    if origem != "referencia":
        return (ORIGEM_ORDEM.get(origem, 0), 0)
    try:
        pr, de = float(o.get("preco") or 0), float(o.get("preco_antigo") or 0)
    except (TypeError, ValueError):
        pr, de = 0.0, 0.0
    return (ORIGEM_ORDEM["referencia"], -((1 - pr / de) if 0 < pr < de else 0.0))


def mudar_pedidos_dona(mudar) -> bool:
    """02/01: o ÚNICO jeito de gravar o pedidos_dona.json. Cinco programas gravavam cada um do seu jeito, três com o mesmo
    nome provisório (PermissionError no bombas.log) e sem trava: dois juntos perdiam pedido. Aqui: trava, lê de novo, muda
    e troca de uma vez. `mudar(d)` devolve o dicionário novo, ou None para deixar como está. Arquivo que existe e não abre
    nunca é trocado: PedidoErro."""
    from vendas import envios
    with envios.trava_arquivo(PEDIDOS_DONA):
        try:
            d = json.loads(PEDIDOS_DONA.read_text(encoding="utf-8"))
        except FileNotFoundError:
            d = {}
        except (OSError, ValueError):
            raise PedidoErro(f"{PEDIDOS_DONA.name} ilegível — não sobrescrevo os pedidos que já estão lá") from None
        if not isinstance(d, dict):
            raise PedidoErro(f"{PEDIDOS_DONA.name} fora do formato")
        novo = mudar(d)
        if novo is None:
            return False
        config.gravar_json(PEDIDOS_DONA, novo, indent=1)
    return True


def marcar_origem(oid: str, origem: str) -> bool:
    """17/11: diz no pedidos_dona.json de onde veio o pedido ("bomba" ou "referencia", do bombas.py). Não mexe em mais nada."""
    def muda(d: dict):
        if not isinstance(d.get(oid), dict):
            return None
        d[oid]["origem"] = origem
        return d
    try:
        return mudar_pedidos_dona(muda)
    except (PedidoErro, OSError):   # só um rótulo de ordem: não derruba a rodada das bombas
        return False


def _pedidos_da_dona(amazon_ok: str) -> list[dict]:
    ped = pedidos_dona()
    if not ped:
        return []
    from vendas import revisao_fila
    vet = revisao_fila.vetados()
    chaves_vet = revisao_fila.chaves_vetadas(vet)
    oceane_ok = (datetime.now() - timedelta(hours=OCEANE_VALIDADE_H)).isoformat(sep=" ", timespec="seconds")
    out = []
    pub = publicados_recentes()  # 27/11: relâmpago/bomba/referência (com "origem") também respeitam os REPETIR_DIAS
    for r in db.consultar(f"SELECT * FROM ofertas WHERE id IN ({','.join('?' * len(ped))})", tuple(ped)):
        o, p = dict(r), ped[r["id"]]
        if p.get("origem") and not p.get("forcar") and ja_saiu(o, pub):
            continue  # Novex 24/11 21h40 e 25/11 18h36: o relâmpago voltava com "quando" novo; o link que a DONA colou (sem origem) segue passando
        if p.get("engano"):  # 18/11 21h (Bolo Fake): marcado como engano — nunca sai, nem com "forcar"
            continue
        if o.get("publicado_em") and o["publicado_em"] >= str(p["quando"]).replace("T", " "):
            continue  # já saiu depois do pedido
        # 28/10 (dona: Ofertas Relâmpago do ML "que vai durar pouco"): pedido com "ate" não sai depois que a oferta acaba
        if p.get("ate") and datetime.now().isoformat(timespec="seconds") >= str(p["ate"]):
            continue
        # 31/10 (dona, toalha natalina: "quero esse produto na parte de natal"): pedido com "desde" só sai a partir dessa hora
        if p.get("desde") and datetime.now().isoformat(timespec="seconds") < str(p["desde"]):
            continue
        # 23/10 (dona, sobre macacão/medicube sem "De" e MAC/Kérastase de loja não oficial: "posta mesmo assim",
        # "coloque então"): pedido com "forcar" no pedidos_dona.json pula a exigência do "De" e os vetos
        forcar = bool(p.get("forcar"))
        # 08/10 (Rita/Beto): pedido também precisa do "De" na legenda e de preço visto há ≤ 24 h (regra da dona)
        if (not forcar and not tem_de_no_post(o)) or not preco_fresco(o):
            continue
        if (not (o.get("link_loja") and o.get("foto")) or vencendo(o.get("titulo") or "") or preco_proibido(o)
                or validade_na_foto(o)  # 08/10 noite: validade próxima só na foto (Océane) também não vai a pedido
                or (not forcar and revisao_fila.vetada({**o, "pedido_dona": True}, vet, chaves_vet))  # 08/10: veto de frase não barra
                or (re.search(r"amazon\.com\.br|amzn\.to|link\.amazon", o["link_loja"], re.I) and (o.get("atualizado_em") or "") < amazon_ok)
                # 08/10: Océane com preço velho ou que saiu da promoção (sinais "fora") não vai nem a pedido
                or (o.get("fonte") == "oceane_afiliados" and ((o.get("atualizado_em") or "") < oceane_ok
                                                              or sinais_de(o).get("fora")))):
            continue
        o.update(publicado_em=None, pedido_dona=True, **({"grupo": p["grupo"]} if p.get("grupo") else {}),
                 **({"pedido_origem": p["origem"]} if p.get("origem") else {}))  # 17/11: "bomba"/"referencia" (bombas.py)
        out.append(o)
    # 09/10: na ordem do ARQUIVO (o `pedido` da dona entra no começo dele = vai primeiro); antes era a ordem do banco
    pos = {k: i for i, k in enumerate(ped)}
    out.sort(key=lambda o: pos.get(o["id"], len(pos)))
    # 17/11 (Claude): o `bombas.py` grava até 60 da referência por dia no mesmo arquivo, e o mais novo ia na frente: os
    # pedidos que a dona cola ficavam atrás deles (só ~1 pedido sai por rodada). Ordem: o dela (sem "origem") primeiro,
    # depois as bombas, depois a referência do maior desconto para o menor (bombas.py, 14/11). Não muda quantos saem.
    out.sort(key=lambda o: ordem_do_pedido(o, ped[o["id"]]))
    # 09/10 (dona: Océane abaixo de R$ 90 sempre primeiro): entre os pedidos da Océane vale a "ordem" da Odete
    # (integracoes/oceane.escolher_pedidos); os das outras lojas ficam onde estavam
    pos_oce = [i for i, o in enumerate(out) if o.get("fonte") == "oceane_afiliados"]
    for i, o in zip(pos_oce, sorted((out[i] for i in pos_oce),
                                    key=lambda o: (int(ped[o["id"]].get("ordem") or 10 ** 6), o["id"]))):
        out[i] = o
    return out


# ---------------- pedido da dona pelo WhatsApp da loja (09/10) ----------------
# A dona manda promoções na conversa dela com o WhatsApp da loja, quase sempre com o meli.la de OUTRA pessoa. A Central
# de Afiliados do ML só acha parte delas (4 de 6 ficaram de fora em 09/10), mas o NOSSO link (link_afiliado: anúncio +
# matt_word/matt_tool) vale para QUALQUER anúncio. `vendas achadinhos pedido URL|MLB [--texto "gancho"]`:
#   meli.la → só os cabeçalhos Location (encurtador) → anúncio direto, ou /social/<pessoa> (o caminho: os MLB em ordem,
#   o 1º é o produto) → página PÚBLICA do anúncio (1 requisição) → radar (aprovada, NOSSO link) → pedidos_dona.json
#   no COMEÇO. 1 página de produto por pedido, sem varrer; ML pediu verificação → pausa ML_PAUSA_H (nada de contornar)
#   e o pedido fica em pedidos_pendentes.json (só o MLB — o link DELES nunca é guardado nem postado).
# Shopee (s.shopee/shopee.com.br) → shopee_referencia.pela_api (Open API, gera o nosso s.shopee).
ML_PAUSA = config.DADOS / "achadinhos" / "ml_pausa.json"
ML_PAUSA_H = 6
PEDIDOS_PENDENTES = config.DADOS / "achadinhos" / "pedidos_pendentes.json"
MOTIVO_PEDIDO_WHATSAPP = "dona: pedido no WhatsApp da loja (achadinhos pedido)"
# anúncio = MLB + 6 a 11 dígitos; "-MLB110736447154_092026" (12 dígitos, depois de "-" e antes de "_") é FOTO do mlstatic
MLB_ANUNCIO = re.compile(r"(?<![\w-])MLB-?(\d{6,11})(?![\d_])")
PAREDE_ML = re.compile(r"account-verification|/gz/|captcha|/lgz/login|/jms/mlb/lgz|challenge", re.I)
CABECALHO_NAVEGADOR = {**UA, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}


class PedidoErro(RuntimeError):
    """Pedido que não deu para montar (motivo em português, para a saída do comando)."""


class MLBloqueado(PedidoErro):
    """O ML respondeu com verificação/captcha: parar o ML (é a dona quem resolve), não tentar de novo."""


def ml_pausado(agora: datetime | None = None) -> str | None:
    """Hora em que o ML pediu verificação, se ainda estiver dentro da pausa (senão None)."""
    try:
        d = json.loads(ML_PAUSA.read_text(encoding="utf-8"))
        desde = datetime.fromisoformat(d["desde"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if d.get("liberado"):  # 07/11: o teste do vigia_bloqueios passou (bloqueio.voltou) — pausa encerrada antes das 6 h
        return None
    return d["desde"] if (agora or datetime.now()) - desde < timedelta(hours=ML_PAUSA_H) else None


def _pausar_ml(onde: str) -> None:
    ML_PAUSA.parent.mkdir(parents=True, exist_ok=True)
    ML_PAUSA.write_text(json.dumps({"desde": datetime.now().isoformat(timespec="seconds"), "onde": onde},
                                   ensure_ascii=False), encoding="utf-8")


def _get_ml(url: str, cli: httpx.Client) -> str:
    """A ÚNICA página do ML que o pedido lê. Verificação/captcha → pausa e MLBloqueado (sem repetir)."""
    if desde := ml_pausado():
        raise MLBloqueado(f"ML em pausa desde {desde[11:16]} (pediu verificação; volto a tentar depois de "
                          f"{ML_PAUSA_H} h — quem resolve a verificação é a dona)")
    r = cli.get(url, headers=CABECALHO_NAVEGADOR, follow_redirects=True)
    if PAREDE_ML.search(str(r.url)) or r.status_code in (403, 429):
        _pausar_ml(str(r.url)[:80])
        try:  # 07/11: antes a pausa daqui era muda; agora entra no vigia_bloqueios (testa e, se não passar, chama a dona)
            from vendas import bloqueio
            bloqueio.registrar("pedido", f"o ML pediu verificação no pedido ({r.status_code})", str(r.url)[:80])
        except Exception:  # noqa: BLE001
            pass
        raise MLBloqueado(f"ML pediu verificação ao abrir {url.split('?')[0]} — parei o ML por {ML_PAUSA_H} h")
    if r.status_code >= 400:
        raise PedidoErro(f"ML respondeu {r.status_code} em {url.split('?')[0]}")
    return r.text


def mlbs_no_html(html: str) -> list[str]:
    """MLB de ANÚNCIO na ordem em que aparecem (id de foto do mlstatic fica de fora), sem repetir."""
    return list(dict.fromkeys(f"MLB{m}" for m in MLB_ANUNCIO.findall(html or "")))


def _seguir_encurtador(url: str, cli: httpx.Client) -> str:
    """meli.la → destino lendo SÓ o cabeçalho Location (não abre a página do ML)."""
    from urllib.parse import urlparse
    for _ in range(5):
        if not any(e in urlparse(url).netloc for e in ENCURTADORES):
            break
        r = cli.get(url, headers=UA, follow_redirects=False)
        loc = r.headers.get("location")
        if not (300 <= r.status_code < 400 and loc):
            raise PedidoErro("o link curto não levou a lugar nenhum (expirado?)")
        url = loc if loc.startswith("http") else str(r.url.join(loc))
    return url


def resolver_pedido(alvo: str, cli: httpx.Client) -> dict:
    """{"loja": "ml", "mlb", "url", "html"?, "outros"?} ou {"loja": "shopee", "url"}. Link de terceiro é só caminho."""
    alvo = (alvo or "").strip()
    if re.fullmatch(r"(?i)MLB-?\d+", alvo):
        num = re.sub(r"\D", "", alvo)
        if len(num) > 11:
            raise PedidoErro(f"{alvo}: {len(num)} dígitos é id de FOTO do ML (mlstatic), não de anúncio — "
                             "pegue o MLB do link do produto")
        return {"loja": "ml", "mlb": f"MLB{num}"}
    if not re.match(r"https?://", alvo):
        raise PedidoErro(f"não entendi o pedido: {alvo[:60]} (mande o link ou o MLB)")
    if re.search(r"s\.shopee\.com\.br|shope\.ee|shopee\.com\.br", alvo):
        return {"loja": "shopee", "url": alvo}
    url = _seguir_encurtador(alvo, cli) if "meli.la" in alvo else alvo
    if not re.search(r"mercadoli(?:vre|bre)\.com", url):
        raise PedidoErro(f"o link não é do Mercado Livre nem da Shopee: {url.split('?')[0][:60]}")
    if "/social/" in url:  # vitrine da OUTRA pessoa: o HTML lista os MLB em ordem — o 1º é o do link
        html = _get_ml(url, cli)
        ids = mlbs_no_html(html)
        if not ids:
            raise PedidoErro("a vitrine /social não mostrou nenhum anúncio")
        return {"loja": "ml", "mlb": ids[0], "html": html, "outros": ids[1:6], "vitrine": True}
    m = re.search(r"/p/(MLB\d+)", url)  # anúncio de catálogo: a URL da página é a própria /p/
    if m and not MLB_ANUNCIO.search(url.split("/p/")[0]):
        # 18/11 21h (BOLO FAKE no grupo): o número do /p/ é do CATÁLOGO e pode ser igual ao de OUTRO anúncio
        # (/p/MLB2112370849 = kit Floratta; produto…/MLB-2112370849 = Bolo Fake). Se a URL traz o anúncio
        # (item_id:MLB… / wid=MLB…), vale ele; senão o pedido fica marcado como catálogo e nunca vira produto…/MLB-.
        if it := re.search(r"(?:item_id(?:%3A|:)|[?&]wid=)(MLB\d{6,11})(?!\d)", url, re.I):
            return {"loja": "ml", "mlb": it.group(1).upper()}
        return {"loja": "ml", "mlb": m.group(1), "url": url.split("?")[0].split("#")[0], "catalogo": True}
    if not (m := MLB_ANUNCIO.search(url)):
        raise PedidoErro(f"não achei o MLB no link: {url.split('?')[0][:70]}")
    return {"loja": "ml", "mlb": f"MLB{m.group(1)}"}


def _num(v) -> float | None:
    """'1.234,56' / '1234.56' / 179.55 → float."""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"[^\d,.]", "", str(v))
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _reais_aria(rotulo: str, html: str) -> float | None:
    """aria-label="Antes: 286 reais com 66 centavos" (o "De" riscado da página do ML). 09/10: o Chrome da loja devolve
    o rótulo em espanhol ("Antes: 219 reales con 10 centavos") — vale também."""
    m = re.search(rf'aria-label="{rotulo}:?\s*([\d.]+)\s*rea(?:is|les)(?:\s*co[mn]\s*(\d+)\s*centavos?)?', html, re.I)
    return float(m.group(1).replace(".", "")) + int(m.group(2) or 0) / 100 if m else None


def _bloco_preco(html: str) -> str | None:
    """O bloco de preço PRINCIPAL do anúncio (id="price"). A página tem dezenas de "Antes:" de carrossel embaixo — o
    "De" só vale se estiver AQUI. None = HTML sem esse bloco (mínimo/antigo)."""
    i = html.find('id="price"')
    if i < 0:
        i = html.find("ui-pdp-price__main-container")
    return html[i:i + 5000] if i >= 0 else None


# 14/10 (dona: "presta atenção q às vezes o preço tá diferente mas é só a pessoa pôr o cupom q desce"): o cupom que o
# próprio anúncio do ML oferece a qualquer pessoa ("Cupom 10% OFF · Aplicar", "R$ 15 OFF com cupom"). Só o do topo do
# anúncio (bloco de preço / bloco de cupons), nunca o de carrossel lá embaixo.
_CUPOM_PCT = re.compile(r"(?:cupo[mn][^%<]{0,40}?(\d{1,2})\s*%\s*OFF|(\d{1,2})\s*%\s*OFF[^<]{0,25}?cupo[mn])", re.I)
_CUPOM_RS = re.compile(r"(?:cupo[mn][^<]{0,40}?R\$\s*([\d.]+(?:,\d{1,2})?)\s*OFF|R\$\s*([\d.]+(?:,\d{1,2})?)\s*OFF[^<]{0,25}?cupo[mn])",
                       re.I)


def cupom_da_pagina(html: str, preco: float | None = None) -> dict:
    """{"cupom_pagina": "10% OFF", "preco_com_cupom": 89.91} do cupom público do anúncio; {} se não tiver."""
    html = html or ""
    trechos = []
    for marca in ('id="price"', "ui-pdp-price__main-container", "ui-pdp-coupon", "ui-vpp-coupon", "coupon"):
        if (i := html.find(marca)) >= 0:
            trechos.append(html[i:i + 5000 if "price" in marca else 2500])
    texto = " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", " ".join(trechos))).split())
    if m := _CUPOM_PCT.search(texto):
        pct = int(m.group(1) or m.group(2))
        if 1 <= pct <= 80:
            return {"cupom_pagina": f"{pct}% OFF",
                    "preco_com_cupom": round(preco * (1 - pct / 100), 2) if preco else None}
    if m := _CUPOM_RS.search(texto):
        valor = _num(m.group(1) or m.group(2))
        if valor and (not preco or valor < preco):
            return {"cupom_pagina": f"{_brl(valor)} OFF",
                    "preco_com_cupom": round(preco - valor, 2) if preco else None}
    return {}


# og:title do ML = "Título - R$ 219" (09/10, blush Too Faced: o preço vinha grudado no título)
_OG_TITULO_PRECO = re.compile(r"^(.*?\S)\s+-\s+R\$\s*([\d.]+(?:,\d{1,2})?)\s*$")


def ler_anuncio_ml(html: str, mlb: str) -> dict:
    """Título, preço, "De", foto, loja oficial, nota e vendidos da página PÚBLICA do anúncio (ld+json + meta + rótulos).
    Serve também para o HTML da página aberta no Chrome da loja (`achadinhos pedido MLB --html`)."""
    d: dict = {}
    html = html or ""
    bloco = _bloco_preco(html)
    for ld in re.findall(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', html, re.S | re.I):
        try:
            j = json.loads(ld, strict=False)  # quebra de linha dentro do texto não derruba
        except ValueError:
            continue
        for x in j if isinstance(j, list) else j.get("@graph", [j]) if isinstance(j, dict) else []:
            if not (isinstance(x, dict) and x.get("@type") == "Product"):
                continue
            img = x.get("image")
            of = x.get("offers") or {}
            of = of[0] if isinstance(of, list) and of else of
            nota = (x.get("aggregateRating") or {}).get("ratingValue") if isinstance(x.get("aggregateRating"), dict) else None
            d.update({k: v for k, v in {
                "titulo": " ".join(_html.unescape(x.get("name") or "").split()),
                "foto": img[0] if isinstance(img, list) and img else img if isinstance(img, str) else None,
                "preco": _num(of.get("price")) if isinstance(of, dict) else None, "nota": _num(nota)}.items() if v})

    def meta(prop, onde=html):
        m = (re.search(rf'<meta[^>]+(?:property|name|itemprop)="{prop}"[^>]*content="([^"]*)"', onde, re.I)
             or re.search(rf'<meta[^>]+content="([^"]*)"[^>]*(?:property|name|itemprop)="{prop}"', onde, re.I))
        return _html.unescape(m.group(1)).strip() if m else None
    # título: ld+json Product → <h1 class="ui-pdp-title"> → og:title SEM o " - R$ 219" do fim (09/10, Too Faced)
    og = " ".join(_html.unescape(meta("og:title") or "").split(" | ")[0].split())
    og_preco = None
    if m := _OG_TITULO_PRECO.match(og):
        og, og_preco = m.group(1), _num(m.group(2))
    if not d.get("titulo"):
        m = re.search(r'<h1[^>]*ui-pdp-title[^>]*>([^<]{3,300})</h1>', html)
        d["titulo"] = " ".join(_html.unescape(m.group(1)).split()) if m else (og or None)
    d.setdefault("foto", meta("og:image"))
    if not d.get("preco"):
        d["preco"] = (_num(meta("price", bloco)) if bloco else None) or _num(meta("price")) \
            or _reais_aria("Agora", bloco or html)
    # "De" = o riscado do bloco de preço PRINCIPAL; sem esse bloco (HTML mínimo) → original_price ou o R$ do og:title.
    # Com o bloco e sem riscado = não tem "De" (nada de pegar o "Antes" de um carrossel nem inventar pelo og:title).
    if bloco is not None:
        de = _reais_aria("Antes", bloco)
    else:
        de = (_reais_aria("Antes", html) or _num((re.search(r'"original_price"\s*:\s*([\d.]+)', html) or [None, None])[1])
              or og_preco)
    d["preco_antigo"] = de if de and d.get("preco") and de > d["preco"] else None
    # 09/10: "10% OFF no Pix" = o "Por" da página é o preço no Pix (no cartão é outro) → aviso para o Beto
    texto_bloco = " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", bloco or "")).split())
    d["so_pix"] = bool(re.search(r"OFF\s+no\s+Pix", texto_bloco, re.I))
    m = re.search(r"no\s+Pix\s+ou\s+R\$\s*([\d.]+)(?:\s*,\s*(\d{1,2}))?", texto_bloco, re.I) if d["so_pix"] else None
    d["preco_cartao"] = _num(f"{m.group(1)},{m.group(2) or '0'}") if m else None
    d.update(cupom_da_pagina(html, d.get("preco")))  # 14/10: cupom público do anúncio → aviso no post
    if not d.get("nota"):
        m = re.search(r'ui-pdp-review__rating[^>]*>\s*([\d.,]+)', html)
        d["nota"] = _num(m.group(1)) if m else None
    m = re.search(r'\+\s*(\d+(?:[.,]\d+)?)\s*(mil)?\s*vendid', html, re.I)
    d["vendidos_num"] = int(float(m.group(1).replace(",", ".")) * (1000 if m.group(2) else 1)) if m else 0
    # 18/11 13h45 (dona: "tem até um contador de quanto já foi… quanto falta pra esgotar… Geralmente são as melhores"):
    # barra de escassez da oferta relâmpago/do dia ("87% VENDIDOS", progress_bar_scarcity no JSON da página)
    m = (re.search(r'"progress_bar_scarcity"\s*:\s*\{[^{}]*?"value"\s*:\s*(\d{1,3})\b', html)
         or re.search(r'>\s*(\d{1,3})\s*%\s*VENDIDOS\s*<', html, re.I))
    d["vendido_pct"] = int(m.group(1)) if m and 0 < int(m.group(1)) <= 100 else 0
    # loja oficial: nome no JSON → o "Loja oficial <loja>" do resumo do vendedor → qualquer "Loja oficial X" que não seja
    # o selo genérico "Loja oficial do Mercado Livre" (09/10: vinha "do Mercado Livre" como nome da loja)
    m = (re.search(r'"official_store_name"\s*:\s*"([^"]{2,60})"', html)
         or re.search(r'seller-summary__label-sold"[^>]*>\s*(?:<[^>]+>\s*)*Loja oficial\s*(?:<[^>]+>\s*)+([^<"]{2,60})<',
                      html, re.I)
         or re.search(r'Loja oficial\s*(?:<[^>]+>\s*)*(?!d[oae]s?\s+Mercado\s+Livre)([^<"{\s][^<"{]{1,59})', html,
                      re.I))
    d["oficial"], d["loja_nome"] = bool(m), (_html.unescape(m.group(1)).strip() if m else "")
    if d.get("foto"):  # miniatura do mlstatic → a original (~1200 px)
        # 28/10: o ML passou a pôr o nome do produto depois do tamanho ("…_102026-R-base-mascara….webp") e a foto ficava
        # na miniatura (250 px, 4 pedidos da dona barrados) → o nome sai junto
        d["foto"] = re.sub(r"(mlstatic\.com/)D_Q_NP_(?:2X_)?(\d+-MLB\d+_\d+)-[A-Z]{1,2}(?:-[\w-]+)?\.(webp|jpg)$",
                           r"\1D_NQ_NP_2X_\2-F.\3", d["foto"])
        # 09/10: og:image do ML vem "-O" (500 px) → "-F" (tamanho cheio) ANTES de medir (FOTO_MIN_PX)
        d["foto"] = re.sub(r"(mlstatic\.com/.+_\d+)-O(?:-[\w-]+)?\.(webp|jpe?g|png)$", r"\1-F.\2", d["foto"])
        # 10/11 12h (pedido da dona, blush Too Faced, barrado com "foto com 250 px"): a vitrine /social traz a miniatura
        # "D_NQ_NP_…-P.webp", que nenhuma das duas trocas acima pegava → a original ("-F", medida: 1046 px)
        d["foto"] = re.sub(r"(mlstatic\.com/)D_NQ_NP_(?:2X_)?(\d+-MLB\d+_\d+)-(?!F\b|O\b)[A-Z]{1,2}(?:-[\w-]+)?\.(webp|jpe?g)$",
                           r"\1D_NQ_NP_2X_\2-F.\3", d["foto"])
    d["do_anuncio"] = re.sub(r"\D", "", mlb) in html
    return d


def _gravar_pedido_dona(oid: str, grupo: str | None = None, alvo: str | None = None) -> None:
    """Põe o id no COMEÇO de pedidos_dona.json (mesmo formato da Rafa/Océane: {id: {"quando", "motivo", "grupo"?}})."""
    novo = {"quando": datetime.now().isoformat(timespec="seconds"), "motivo": MOTIVO_PEDIDO_WHATSAPP,
            **({"grupo": grupo} if grupo else {}),
            **({"alvo": alvo} if alvo else {})}  # 18/11 21h: o MLB pedido (nunca o link de terceiro)
    mudar_pedidos_dona(lambda d: {oid: novo, **{k: v for k, v in d.items() if k != oid}})


def _pendente(mlb: str | None, texto: str | None, motivo: str, tirar: bool = False, link: str | None = None) -> None:
    """pedidos_pendentes.json: [{mlb, texto, quando, motivo}] — só o MLB (nunca o link de terceiro). 18/11: ou
    {link} com o meli.la DELA (nosso matt_tool), quando a pausa do ML impede até de saber qual é o produto."""
    try:
        lista = json.loads(PEDIDOS_PENDENTES.read_text(encoding="utf-8"))
        lista = lista if isinstance(lista, list) else []
    except (OSError, ValueError):
        lista = []
    if link:
        lista = [p for p in lista if p.get("link") != link]
    else:
        lista = [p for p in lista if p.get("mlb") != mlb or not mlb]
    if not tirar:
        item = {"link": link} if link else {"mlb": mlb}
        lista.append({**item, "texto": texto or "", "quando": datetime.now().isoformat(timespec="seconds"),
                      "motivo": motivo})
    PEDIDOS_PENDENTES.parent.mkdir(parents=True, exist_ok=True)
    PEDIDOS_PENDENTES.write_text(json.dumps(lista, ensure_ascii=False, indent=1), encoding="utf-8")


def pendentes() -> list[dict]:
    try:
        lista = json.loads(PEDIDOS_PENDENTES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [p for p in lista if isinstance(p, dict) and (p.get("mlb") or p.get("link")) and not p.get("vencido")] \
        if isinstance(lista, list) else []


PENDENTE_VALIDADE_D = 2


def _marcar_vencidos(velhos: list[dict]) -> None:
    """Marca "vencido" nos pendentes velhos (ficam no arquivo para consulta; a fila não os retoma)."""
    try:
        lista = json.loads(PEDIDOS_PENDENTES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    chaves = {(p.get("mlb"), p.get("link"), p.get("quando")) for p in velhos}
    for p in lista if isinstance(lista, list) else []:
        if isinstance(p, dict) and (p.get("mlb"), p.get("link"), p.get("quando")) in chaves:
            p["vencido"] = datetime.now().isoformat(timespec="seconds")
    PEDIDOS_PENDENTES.write_text(json.dumps(lista, ensure_ascii=False, indent=1), encoding="utf-8")


def _meli_nosso(alvo: str, cli: httpx.Client) -> bool:
    """18/11: meli.la que leva o NOSSO matt_tool (link da dona). Lê só o Location, sem abrir página do ML."""
    if not re.match(r"https?://(www\.)?meli\.la/", (alvo or "").strip()):
        return False
    tool = (config.segredos().get("afiliados") or {}).get("ml_tool")
    if not tool:
        return False
    try:
        destino = _seguir_encurtador(alvo.strip(), cli)
    except Exception:  # noqa: BLE001
        return False
    return bool(re.search(rf"[?&]matt_tool={re.escape(str(tool))}(&|$)", destino))


def retomar_pedidos(cli: httpx.Client | None = None) -> list[dict]:
    """18/11 (dona: 'quero esse produto no grupo'): pedido guardado na pausa do ML entra sozinho quando a pausa acaba.
    Com o ML ainda em pausa, não toca em nada."""
    lista = pendentes()
    if not lista or ml_pausado():
        return []
    # 18/11 21h (BOLO FAKE): um pendente de 31/10 (número de catálogo solto) ficou 18 dias na fila e voltou hoje como
    # "pedido da dona". Pendente velho não volta sozinho: fica marcado "vencido" no arquivo (nada apagado).
    corte = (datetime.now() - timedelta(days=PENDENTE_VALIDADE_D)).isoformat(timespec="seconds")
    velhos = [p for p in lista if p.get("quando") and str(p["quando"]) < corte]
    if velhos:
        _marcar_vencidos(velhos)
        lista = [p for p in lista if p not in velhos]
    saida = []
    for p in lista:
        r = pedido(p.get("mlb") or p["link"], p.get("texto") or None, cli=cli)
        saida.append(r)
        if not r.get("ok") and ml_pausado():
            break
        if not r.get("ok") and not r.get("pendente"):  # erro que não é pausa: não reabrir o ML a cada 15 min
            _pendente(p.get("mlb"), None, "", tirar=True, link=p.get("link"))
    return saida


def _html_ml_pelo_chrome(url: str, nh=None) -> str | None:
    """18/11: abre o anúncio numa aba do Chrome do Hermes (onde a dona resolve a verificação) e devolve o HTML que a
    extensão manda na leitura (navegador_hermes.js, 15/11). None = navegador fora, ocupado ou em pausa (o pedido usa
    a leitura direta); "" = abriu mas caiu em verificação ou sem o anúncio."""
    if nh is None:
        if "pytest" in sys.modules:
            return None
        from vendas import navegador_hermes as nh
    # 07/12 (Claude): abrir → esperar → ler → fechar eram passos soltos; o atendente (de 2 em 2 min) entrava no meio e a
    # leitura vinha de outra página ou "ocupado" (vira "o Chrome não mostrou o anúncio" e o pedido da dona se perdia).
    # Agora segura o navegador até o fim. Sem a vez = None (fora/ocupado: o pedido usa a leitura direta, como antes).
    trava = getattr(nh, "trava", None)
    if trava is None or (os.environ.get("PYTEST_CURRENT_TEST") and getattr(nh, "__name__", "") == "vendas.navegador_hermes"):
        return _html_ml_chrome_na_vez(url, nh)
    with trava("pedido_ml", base=getattr(getattr(nh, "PEDIDO", None), "parent", None), espera_s=90, validade_s=300) as pegou:
        if not pegou:
            return None
        return _html_ml_chrome_na_vez(url, nh)


def _html_ml_chrome_na_vez(url: str, nh) -> str | None:
    aba = "pedido_ml"
    try:
        if not nh.passo({"acao": "abrir", "url": url}, aba=aba).get("ok"):
            return None
        nh.passo({"acao": "esperar", "ms": 5000}, aba=aba, espera_s=30)
        lt = nh.passo({"acao": "ler"}, aba=aba)
        if lt.get("ocupado"):   # 07/12: leitura perdida não é "verificação do ML": volta None (leitura direta)
            return None
        return str(lt.get("html") or "") if lt.get("ok") and not PAREDE_ML.search(str(lt.get("url") or "")) else ""
    except Exception:  # noqa: BLE001 — sem o Chrome do Hermes: segue pela leitura direta
        return None
    finally:
        try:
            nh.passo({"acao": "fechar"}, aba=aba, espera_s=20)
        except Exception:  # noqa: BLE001
            pass


def _pedido_ml(r: dict, texto: str | None, cli: httpx.Client) -> dict:
    mlb = r["mlb"]
    url = r.get("url") or f"https://produto.mercadolivre.com.br/MLB-{mlb[3:]}"
    # 13/11 (BUG 19/10: MLB7845271010 gravado a 48,93 com o ML mostrando 119,90): a vitrine /social de outra pessoa traz
    # cartões com preço (de outra variação/dia) e o número do MLB — preço, título e foto só da página do anúncio
    html = None if r.get("vitrine") else r.get("html")
    d = ler_anuncio_ml(html, mlb) if html else {}
    if not (d.get("titulo") and d.get("preco") and d.get("do_anuncio") and d.get("foto")):
        if r.get("so_html"):  # --html: a página do Chrome é a ÚNICA fonte — nunca abre o ML daqui
            raise PedidoErro(f"{mlb}: o HTML salvo não tem título/preço/foto deste anúncio — abra o produto de novo no "
                             "Chrome da loja e rode o ml_pedido.js")
        # 18/11 13h45 (dona: "já abri a aba dele e fiz o captcha"): a leitura direta do PC (httpx) cai na verificação
        # mesmo com o Chrome do Hermes liberado. Primeiro a página pelo Chrome do Hermes; a direta só se ele falhar.
        # Chrome leu mas não é a página do anúncio (ex.: número de catálogo): erro do pedido, sem cair na leitura
        # direta, que pausava o ML inteiro de novo (13h44, MLB19513855).
        h = _html_ml_pelo_chrome(url)
        if h is None:  # navegador do Hermes fora/ocupado: leitura direta (pode cair na verificação)
            d = ler_anuncio_ml(_get_ml(url, cli), mlb)
        elif not h:  # o Chrome do Hermes abriu e caiu em verificação ou página vazia: não re-pausar o ML inteiro
            raise PedidoErro(f"{mlb}: o Chrome do Hermes não mostrou o anúncio (verificação ou página de catálogo)")
        else:
            d = ler_anuncio_ml(h, mlb)
    if not d.get("do_anuncio"):
        raise PedidoErro(f"{mlb}: a página aberta não é a deste anúncio")
    if not (d.get("titulo") and d.get("preco")):
        raise PedidoErro(f"{mlb}: a página não mostrou título e preço (anúncio pausado/encerrado?)")
    if not (d.get("foto") and re.match(r"https://http2\.mlstatic\.com/", d["foto"])):
        raise PedidoErro(f"{mlb}: sem foto do anúncio")
    if (px := foto_px(d["foto"])) < FOTO_MIN_PEDIDO:
        raise PedidoErro(f"{mlb}: foto com {px} px (mínimo {FOTO_MIN_PEDIDO})")
    titulo = d["titulo"]
    grupo = _grupo_final(_grupo(titulo), titulo)
    de, preco = d.get("preco_antigo"), d["preco"]
    sinais = {"tipo": "NORMAL", "comissao": 0, "vendidos_num": d.get("vendidos_num") or 0, "oficial": d["oficial"],
              "loja_nome": d.get("loja_nome") or "", "pedido_dona": True, "origem": "pedido_dona"}
    if d.get("so_pix"):
        sinais.update(so_pix=True, **({"preco_cartao": d["preco_cartao"]} if d.get("preco_cartao") else {}))
    if d.get("cupom_pagina"):
        sinais.update(cupom_pagina=d["cupom_pagina"], preco_com_cupom=d.get("preco_com_cupom"))
    if d.get("vendido_pct"):  # 18/11: contador da oferta relâmpago ("87% vendido") → linha no post e prioridade
        sinais["vendido_pct"] = d["vendido_pct"]
    if texto:
        sinais["gancho_dona"] = texto.strip().upper()
    vend = sinais["vendidos_num"]
    o = {"id": f"mlaf:{mlb}", "fonte": "ml_afiliados", "loja": "Mercado Livre", "titulo": titulo, "grupo": grupo,
         "preco": preco, "preco_antigo": de, "desconto": round((1 - preco / de) * 100) if de else 0, "cupom": None,
         "foto": d["foto"], "link_fonte": None, "link_loja": url if "/p/" in url else f"https://produto.mercadolivre.com.br/MLB-{mlb[3:]}",
         "nota": d.get("nota"), "vendidos": f"{vend} vendidos" if vend else None, "sinais": sinais}
    return o


# 09/10: o ML bloqueia o robô (verificação), mas o Chrome DA LOJA abre o produto normal. Caminho oficial do pedido com
# link do ML: abrir o produto no Chrome (1 aba) → js/ml_pedido.js (POST /estudo → dados/estudos/mlpedido_<MLB>.json)
# → `vendas achadinhos pedido MLB --html [ARQ]`. Nenhuma requisição ao ML sai daqui (só a foto do mlstatic é medida).
def html_pedido_salvo(mlb: str) -> Path:
    """Onde o receptor grava o HTML que o ml_pedido.js mandou."""
    return config.DADOS / "estudos" / f"mlpedido_{mlb}.json"


def ler_html_salvo(arq: str | Path) -> str:
    """.html/.htm = o HTML cru; .json do receptor = string JSON (o outerHTML) ou {"html"/"dados": ...}."""
    arq = Path(arq)
    try:
        bruto = arq.read_text(encoding="utf-8")
    except OSError as e:
        raise PedidoErro(f"não consegui ler {arq}: {type(e).__name__}") from None
    if arq.suffix.lower() == ".json":
        try:
            j = json.loads(bruto)
        except ValueError:
            raise PedidoErro(f"{arq.name}: JSON ilegível") from None
        j = j.get("html") or j.get("dados") if isinstance(j, dict) else j
        if not isinstance(j, str):
            raise PedidoErro(f"{arq.name}: não tem o HTML da página (esperava o outerHTML do ml_pedido.js)")
        bruto = j
    if "<" not in bruto[:2000]:
        raise PedidoErro(f"{arq.name}: não parece HTML")
    return bruto


def mlb_do_arquivo(arq: str | Path) -> str | None:
    """mlpedido_MLB6074272600.json → MLB6074272600."""
    m = re.search(r"(MLB\d{6,11})(?!\d)", Path(arq).name)
    return m.group(1) if m else None


def _resolver_sem_rede(alvo: str) -> dict:
    """Com --html: o MLB vem do MLB, do item_id da URL (pdp_filters=item_id:MLB…) ou do link do produto. meli.la e
    vitrine /social precisariam abrir o ML → pede o MLB (o ml_pedido.js mostra qual é)."""
    alvo = (alvo or "").strip()
    if m := re.search(r"item_id(?:%3A|:)(MLB\d{6,11})(?!\d)", alvo, re.I):
        return {"loja": "ml", "mlb": m.group(1).upper()}
    if re.search(r"meli\.la|/social/|shopee|shope\.ee", alvo, re.I):
        raise PedidoErro("com --html mande o MLB do anúncio (o ml_pedido.js mostra qual é) — daqui não abro link nenhum")
    r = resolver_pedido(alvo, None)  # MLB solto, produto.mercadolivre…/MLB-…, /p/MLB…: nada disso usa a rede
    if r.get("loja") != "ml":
        raise PedidoErro("--html é só para anúncio do Mercado Livre")
    return r


def pedido(alvo: str, texto: str | None = None, cli: httpx.Client | None = None, html: str | None = None) -> dict:
    """Pedido da dona → radar (aprovada, NOSSO link) + frente da fila. Devolve {"ok", "id", "titulo", "preco", "de",
    "link", "avisos"} ou {"ok": False, "erro"}. Nunca guarda o link de terceiro.
    `html` = a página do anúncio aberta no Chrome da loja (ml_pedido.js): lê só ela, sem requisição ao ML (vale mesmo
    com o ML em pausa)."""
    _tabela()
    fechar = cli is None
    cli = cli or httpx.Client(timeout=25)
    mlb, r = None, {}
    try:
        if html is not None:
            r = {**_resolver_sem_rede(alvo), "html": html, "so_html": True}
        else:
            r = resolver_pedido(alvo, cli)
        if r["loja"] == "shopee":
            return _pedido_shopee(r["url"], texto)
        mlb = r["mlb"]
        o = _pedido_ml(r, texto, cli)
    except MLBloqueado as e:
        if mlb and (r or {}).get("catalogo"):  # 18/11 21h: catálogo guarda a página /p/, nunca o número solto
            _pendente(None, texto, str(e), link=r["url"])
        elif mlb:
            _pendente(mlb, texto, str(e))
        elif _meli_nosso(alvo, cli):  # 18/11: meli.la DELA (nosso matt_tool) na pausa: guarda o link e tenta depois
            _pendente(None, texto, str(e), link=alvo)
            return {"ok": False, "erro": str(e), "mlb": None, "pendente": True}
        return {"ok": False, "erro": str(e), "mlb": mlb, "pendente": bool(mlb)}
    except (PedidoErro, httpx.HTTPError) as e:
        return {"ok": False, "erro": str(e) if isinstance(e, PedidoErro) else f"rede: {type(e).__name__}", "mlb": mlb}
    finally:
        if fechar:
            cli.close()
    avisos = []
    if tem_afiliado_terceiro(o["link_loja"]) or not pagina_de_produto(o["link_loja"]):
        return {"ok": False, "erro": f"link fora do padrão: {o['link_loja']}", "mlb": mlb}
    if not o.get("preco_antigo"):
        avisos.append("a página não mostra preço 'De' → a fila não posta sem 'De' (regra da dona)")
    if o["sinais"].get("so_pix"):
        cartao = o["sinais"].get("preco_cartao")
        avisos.append("o 'Por' é o preço NO PIX" + (f" (no cartão {_brl(cartao)})" if cartao else "")
                      + " — o Beto confere se o 'De' é promoção de verdade")
    if o["sinais"].get("cupom_pagina"):
        avisos.append(f"o anúncio tem cupom de {o['sinais']['cupom_pagina']} na página — o post avisa para ativar")
    if FALSIFICAVEL.search(o["titulo"]) and not o["sinais"]["oficial"]:
        avisos.append("marca muito falsificada e a loja NÃO é oficial — o Beto confere antes de sair")
    o["score"] = pontuar(o)
    agora = datetime.now().isoformat(sep=" ", timespec="seconds")
    with db.conectar() as con:
        con.execute("""INSERT INTO ofertas (id, fonte, loja, titulo, grupo, preco, preco_antigo, desconto, cupom, foto,
                         link_fonte, link_loja, nota, vendidos, sinais, score, aprovada, visto_em, atualizado_em)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)
                       ON CONFLICT(id) DO UPDATE SET titulo=excluded.titulo, grupo=excluded.grupo, preco=excluded.preco,
                         preco_antigo=excluded.preco_antigo, desconto=excluded.desconto, foto=excluded.foto,
                         link_loja=excluded.link_loja, nota=excluded.nota, vendidos=excluded.vendidos,
                         sinais=excluded.sinais, score=excluded.score, aprovada=1, visto_em=excluded.visto_em,
                         atualizado_em=excluded.atualizado_em""",
                    (o["id"], o["fonte"], o["loja"], o["titulo"], o["grupo"], o["preco"], o["preco_antigo"],
                     o["desconto"], None, o["foto"], None, o["link_loja"], o["nota"], o["vendidos"],
                     json.dumps(o["sinais"], ensure_ascii=False), o["score"], agora, agora))
        _guardar_precos(con, [(o["id"], o["preco"])])
    # 09/10 (Claude): reprocessar um pedido JÁ POSTADO o punha de novo na frente da fila → repetiu no grupo no mesmo
    # dia (Kérastase/Too Faced 13h16/13h30). Já saiu nos últimos REPETIR_DIAS → só atualiza o preço, não volta à fila
    ja = db.consultar("SELECT publicado_em FROM ofertas WHERE id=? AND publicado_em >= datetime('now','localtime',?)",
                      (o["id"], f"-{REPETIR_DIAS} days"))
    if ja and ja[0]["publicado_em"]:
        avisos.append(f"já saiu no grupo em {ja[0]['publicado_em'][:16]} → preço atualizado, NÃO voltou para a fila")
    else:
        _gravar_pedido_dona(o["id"], alvo=mlb + (" (catálogo)" if r.get("catalogo") else ""))
    _pendente(mlb, None, "", tirar=True)
    if "meli.la" in alvo:
        _pendente(None, None, "", tirar=True, link=alvo)
    return {"ok": True, "id": o["id"], "titulo": o["titulo"], "preco": o["preco"], "de": o["preco_antigo"],
            "link": link_afiliado(o["link_loja"], canal="whatsapp"), "grupo": o["grupo"], "avisos": avisos,
            "outros": r.get("outros") or []}


def _pedido_shopee(url: str, texto: str | None) -> dict:
    """Shopee: o caminho que já existe (Open API pelo itemId → nosso s.shopee) e depois a frente da fila."""
    from vendas.integracoes import shopee_referencia as sr
    limpa = sr.limpar_url(url)
    if not limpa:
        return {"ok": False, "erro": "não achei o produto da Shopee nesse link"}
    res = sr.pela_api([limpa], log=lambda *a: None)
    oid = f"shpaf:{limpa.rsplit('/', 1)[1]}"
    linha = db.consultar("SELECT * FROM ofertas WHERE id = ?", (oid,))
    if not linha:
        return {"ok": False, "erro": "; ".join(res.get("recusados") or []) or "a Open API não devolveu o produto"}
    o = dict(linha[0])
    s = sinais_de(o)
    if not re.match(r"https://s\.shopee\.com\.br/\w+$", s.get("offer_link") or ""):
        return {"ok": False, "erro": f"{oid}: sem o NOSSO link curto da Shopee (a fila não posta sem ele)"}
    s.update(pedido_dona=True, **({"gancho_dona": texto.strip().upper()} if texto else {}))
    agora = datetime.now().isoformat(sep=" ", timespec="seconds")
    with db.conectar() as con:
        con.execute("UPDATE ofertas SET sinais = ?, aprovada = 1, atualizado_em = ? WHERE id = ?",
                    (json.dumps(s, ensure_ascii=False), agora, oid))
    _gravar_pedido_dona(oid)
    return {"ok": True, "id": oid, "titulo": o["titulo"], "preco": o["preco"], "de": o.get("preco_antigo"),
            "link": s["offer_link"], "grupo": o["grupo"],
            "avisos": [] if o.get("preco_antigo") else ["sem preço 'De' → a fila não posta sem 'De' (regra da dona)"]}


def relatorio_pedido(r: dict) -> str:
    if not r.get("ok"):
        extra = " (ficou em pedidos_pendentes.json — `vendas achadinhos pedido` sem link tenta de novo)" \
            if r.get("pendente") else ""
        return f"x {r.get('mlb') or ''} {r['erro']}{extra}".replace("x  ", "x ")
    de = f"de {_brl(r['de'])} " if r.get("de") else ""
    linhas = [f"OK {r['id']} · {r['titulo'][:70]} · {de}por {_brl(r['preco'])} · {r['grupo']}", f"   {r['link']}"]
    linhas += [f"   ! {a}" for a in r.get("avisos") or []]
    if r.get("outros"):
        linhas.append(f"   (outros MLB na vitrine /social, em ordem: {', '.join(r['outros'])})")
    return "\n".join(linhas)


# 09/10 noite (dona: "uma janela de uma hora sem post" — às 21h o servidor tinha 3 ofertas na fila, com 1.241 aprovadas
# de preço fresco no radar). CAUSA: o "1 por tipo" (2 primeiras palavras do título) vinha ANTES das regras da oferta. A de
# maior score de cada tipo quase sempre já tinha saído, estava vetada, era masculina ou não tinha "De" → o tipo INTEIRO
# sumia (para sempre, enquanto ela seguisse no topo) e a 2ª, 3ª… boa do mesmo tipo nunca chegava à fila (288 postáveis
# viravam 3). Agora cada oferta passa primeiro por TODAS as regras dela e só então entra a variedade:
#   · tipo que saiu nas últimas JANELAS_TIPO_H[0] horas não repete (Mila 02/10) e fica 1 por tipo na fila;
#   · só se isso não deixa na fila nem 1 post por rodada até o fim do horário (rodadas que faltam + 4 de folga, no máx.
#     VARIEDADE_MIN) a janela encolhe (48 → 24 → 12 h) — o grupo não pode parar. O mesmo PRODUTO continua sem repetir
#     em REPETIR_DIAS e o teto por tipo/dia (TETO_TIPO, "cílios 900 vezes") continua valendo.
# 13/10 (dona: "dá uma variada… beleza engloba muita coisa… perfume morreu" — a janela de 48 h de 02/10 foi decisão
# minha/da Mila, não dela, e secava a fila: 211 postáveis viravam 55, com 0 perfume): 24 h (encolhe para 12 e 6).
# Quem segura a repetição é o teto por tipo/dia (TETO_TIPO), o mesmo produto em REPETIR_DIAS e, para a Océane, a
# família em OCEANE_FAMILIA_H.
JANELAS_TIPO_H = (24, 12, 6)
VARIEDADE_MIN = 60
# 13/10 (dona: "parece que tá repetindo todo dia… da Océane"): Bronzer em Bastão saiu 4 dias seguidos em tons
# diferentes → a mesma família (chave_produto) de loja própria de marca não volta antes de 3 dias
OCEANE_FAMILIA_H = 72


def familias_recentes_da_marca() -> set:
    """Famílias (chave_produto) das FONTES_SO_BELEZA que saíram nas últimas OCEANE_FAMILIA_H horas."""
    marcas = ",".join("?" * len(FONTES_SO_BELEZA))
    try:
        linhas = db.consultar(f"SELECT titulo FROM ofertas WHERE fonte IN ({marcas}) AND publicado_em >= "
                              f"datetime('now','localtime','-{OCEANE_FAMILIA_H} hours')", tuple(FONTES_SO_BELEZA)) or []
    except Exception:  # noqa: BLE001 — sem a leitura, a regra não barra nada
        return set()
    return {chave_produto(dict(r).get("titulo") or "") for r in linhas if dict(r).get("titulo")}


# 26/10 noite (dona: "quero mais variação… Boticário, Natura, Maybelline… não tô vendo nada… só mesmo de 5": em 6 h o
# Al Wataniah saiu 5×, CeraVe 4×, Medicube 3×): a mesma marca no máx. MARCA_DIA_MAX vezes no dia e com MARCA_INTERVALO_H
# entre uma e outra; marca que ainda não saiu hoje vai na frente. Se o teto secar a fila, vale o dobro (grupo não para).
MARCA_DIA_MAX, MARCA_INTERVALO_H = 2, 4


# 22/12: "GA.MA Italy" e "GAMA ITALY" são a mesma marca: mesma chave, para o teto de 2 por dia valer para as duas grafias
MARCA_APELIDO = {"gama": "gamaitaly"}


# 22/12: "vichy" também é o xadrez miúdo de tecido ("Soludos Vichy" não é a marca de dermocosmético)
_VICHY_ESTAMPA = re.compile(r"(?i)\b(soludos|al[pr]argatas?|sand[áa]lias?|sapat\w*|vestidos?|xadrez|estampa\w*)\b")


def vichy_de_estampa(marca: str, titulo: str) -> bool:
    """O "vichy" achado neste título é a estampa, não a marca?"""
    return _sem_acento(marca).strip() == "vichy" and bool(_VICHY_ESTAMPA.search(titulo or ""))


def marca_do_post(titulo: str) -> str | None:
    """A marca reconhecida do título, normalizada ("o boticário" e "boticario" = "boticario"), ou None. Junta as listas
    do código e as do config/marcas_conhecidas.json; marca da lista "nunca" não conta."""
    t = titulo or ""
    ls = listas_marcas()
    nunca = ls["nunca"]

    def chave(txt: str) -> str:
        k = re.sub(r"[^a-z0-9]", "", re.sub(r"^o\s+", "", _sem_acento(txt).strip()))
        return MARCA_APELIDO.get(k, k)
    for rx in (CONTRATIPO_PERFUME, MARCAS_POPULARES, DERMO, MARCAS_SKINCARE, LUXO, MARCAS, MARCA_EXTRA):
        for m in rx.finditer(t):
            antes = t[m.start() - 1] if m.start() else " "
            depois = t[m.end()] if m.end() < len(t) else " "
            if (not antes.isalnum() and not depois.isalnum() and _sem_acento(m.group(0)).strip() not in nunca
                    and not vichy_de_estampa(m.group(0), t)):
                return chave(m.group(0))
    s = _sem_acento(t)
    for rx in (ls["contratipo_perfume"], ls["populares"], ls["crescendo"]):
        for m in (rx.finditer(s) if rx else ()):
            if m.group(0).strip() not in nunca and not vichy_de_estampa(m.group(0), t):
                return chave(m.group(0))
    return None


def marcas_postadas_hoje() -> dict:
    """{marca: (vezes hoje, último horário)} do que saiu no grupo hoje."""
    out: dict = {}
    try:
        linhas = db.consultar("SELECT titulo, publicado_em FROM ofertas WHERE publicado_em >= date('now','localtime')")
    except Exception:  # noqa: BLE001 — sem a leitura, a regra não barra nada
        return out
    for r in linhas or []:
        r = dict(r)
        if m := marca_do_post(r.get("titulo") or ""):
            n, ult = out.get(m, (0, ""))
            out[m] = (n + 1, max(ult, r.get("publicado_em") or ""))
    return out


def variar_marcas(cand: list[dict], agora: datetime | None = None, fator: int = 1) -> list[dict]:
    """Tira a marca que já bateu o teto do dia ou saiu há menos de MARCA_INTERVALO_H; deixa 1 por marca na fila e põe
    na frente quem ainda não saiu hoje. Sem marca (≥ 10 mil vendidos) e as FONTES_SO_BELEZA (regra própria) passam."""
    agora = agora or datetime.now()
    hoje = marcas_postadas_hoje()
    corte = (agora - timedelta(hours=MARCA_INTERVALO_H / fator)).isoformat(sep=" ", timespec="seconds")
    out, vistas = [], {}
    for o in cand:
        m = None if o.get("fonte") in FONTES_SO_BELEZA else marca_do_post(o.get("titulo") or "")
        if m:
            n, ult = hoje.get(m, (0, ""))
            if n >= MARCA_DIA_MAX * fator or ult >= corte:
                continue
        vistas[m] = vistas.get(m, 0) + 1
        # ordem: 1ª da marca que ainda não saiu hoje → 1ª das outras → repetidas da mesma marca no fim da fila
        out.append(((bool(m) and vistas[m] > 1), bool(m) and hoje.get(m, (0,))[0] > 0, o))
    return [o for *_, o in sorted(out, key=lambda x: x[:2])]


def rodadas_que_faltam(agora: datetime | None = None) -> int:
    """Rodadas do grupo que ainda faltam hoje (config/achadinhos.json: horário e intervalo). Fora do horário = o dia
    inteiro (a fila que conta é a de amanhã cedo)."""
    agora = agora or datetime.now()
    try:
        cfg = canais()
        h_ini, h_fim = cfg.get("horario", [8, 22])
        passo = max(1, int(cfg.get("intervalo_rodada_min", 15)))
    except Exception:  # noqa: BLE001 — config ilegível: o padrão do grupo
        h_ini, h_fim, passo = 8, 22, 15
    minuto = agora.hour * 60 + agora.minute
    if not h_ini * 60 <= minuto < h_fim * 60:
        minuto = h_ini * 60
    return max(1, (h_fim * 60 - minuto) // passo)


def _candidatos(horas: int = 30, so_com_link_curto: bool = True, funil: list | None = None,
                permitidos_teste: list | None = None, funil_lojas: dict | None = None,
                fundo: int = 0) -> tuple[list[dict], set, str]:
    """Ofertas que PODEM ir ao grupo agora (filtros baratos, sem baixar foto): (candidatas, tipos que não podem repetir
    agora, corte da Amazon). Base de fila_posts e de estoque(). `funil` (lista) recebe (etapa, quantas sobraram, por
    grupo) a cada filtro — `vendas achadinhos funil` (05/10: achar qual regra seca a fila)."""
    def marca(etapa: str, lista: list) -> None:
        if funil_lojas is not None:  # 04/11: quantas de CADA LOJA sobraram em cada etapa (motivo medido da cota por loja)
            por_l: dict = {}
            for o in lista:
                por_l[loja_de(o)] = por_l.get(loja_de(o), 0) + 1
            funil_lojas[etapa] = por_l
        if funil is not None:
            por: dict = {}
            for o in lista:
                por[o.get("grupo") or "?"] = por.get(o.get("grupo") or "?", 0) + 1
            funil.append((etapa, len(lista), por))
    agora = datetime.now()
    # 02/10 (Mila): 24 h deixava 18% de repetidos de ontem → o TIPO não repete em 48 h (hora do último post de cada tipo;
    # 09/10 noite: a janela encolhe quando a fila fica curta — ver JANELAS_TIPO_H)
    saiu_tipo: dict = {}
    for r in db.consultar("SELECT titulo, fonte, publicado_em FROM ofertas WHERE publicado_em >= "
                          f"datetime('now','localtime','-{JANELAS_TIPO_H[0]} hours')") or []:
        r = dict(r)
        k = chave_variedade(r)
        saiu_tipo[k] = max(saiu_tipo.get(k, ""), str(r.get("publicado_em") or "9").replace("T", " "))  # sem hora = agora
    # 30/09: Amazon vai com a hora do preço no post → só preço visto nas últimas 6 h (antes saiu perfume com preço de
    # ontem 12h51 — com o carimbo apareceria "29/09" e o preço podia já ter mudado)
    amazon_ok = (agora - timedelta(hours=6)).isoformat(sep=" ", timespec="seconds")
    # 06/10 (Ana): contrato do Influenciador Magalu veda informação desatualizada (11.4) e a coleta da Época no Magalu só
    # roda no Chrome → só preço coletado nas últimas 12 h
    magalu_ok = (agora - timedelta(hours=12)).isoformat(sep=" ", timespec="seconds")
    oceane_ok = (agora - timedelta(hours=OCEANE_VALIDADE_H)).isoformat(sep=" ", timespec="seconds")
    # 07/10 (Bia, Quarta do Perfume): com o feed novo da Shopee (+2 mil) o corte das 3.000 de maior score deixava de
    # fora 19 perfumes aprovados (Época/Amazon) → 8.000
    # 08/10 (Beto): preço visto há mais de 24 h não vai nem volta
    todas = melhores(horas, LIMITE_CANDIDATOS)
    frescas = [o for o in todas if preco_fresco(o)]
    marca(f"aprovadas com preço visto há ≤ {PRECO_VALE_H} h (de {len(todas)})", frescas)
    base = [o for o in frescas if o["link_loja"] and o.get("foto")
            and (not re.search(r"amazon\.com\.br|amzn\.to|link\.amazon", o["link_loja"], re.I) or (o.get("atualizado_em") or "") >= amazon_ok)
            and (o.get("fonte") != "magalu_epoca" or (o.get("atualizado_em") or "") >= magalu_ok)
            and (o.get("fonte") != "oceane_afiliados" or (o.get("atualizado_em") or "") >= oceane_ok)]
    marca("com link e foto, preço na validade da loja", base)
    pub = publicados_recentes()  # 08/10 (Beto: Laneige voltou 2 dias depois): o mesmo produto não sai de novo em 7 dias
    base = [o for o in base if not ja_saiu(o, pub)]
    marca(f"não saiu (mesmo item/título) em {REPETIR_DIAS} dias", base)
    cand = [o for o in base if not o["publicado_em"]]
    marca("ainda não postadas", cand)
    # 04/10 (grupo parado com o PC desligado): oferta que o radar AINDA vê em promoção (preço conferido nas últimas 2 h)
    # e saiu há mais de REPETIR_DIAS (era 3) pode voltar quando a fila fica curta — quem entrou depois não viu
    volta = (agora - timedelta(days=REPETIR_DIAS)).isoformat(sep=" ", timespec="seconds")
    fresco = (agora - timedelta(hours=2)).isoformat(sep=" ", timespec="seconds")
    voltam = [o for o in base if o["publicado_em"] and o["publicado_em"] < volta and (o.get("atualizado_em") or "") >= fresco]
    # 01/10 (Mila): a vaga do variado testava 6 fotos de 400–500 px JÁ medidas e se perdia → pula de cara quem tem foto
    # pequena conhecida (Promobit→ML ainda pode trocar pela foto do ML em foto_boa); e nada de produto vencendo
    try:
        px = json.loads(_FOTO_PX_ARQ.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        px = {}
    from vendas import revisao_fila  # 01/10 (dona): revisoras vetam ANTES de postar → o robô pula o vetado
    vet = revisao_fila.vetados()
    chaves_vet = revisao_fila.chaves_vetadas(vet)  # 06/10 (Beto): veto vale pelo produto (ASIN/item/MLB), não só pelo id

    def foto_pequena(o: dict) -> bool:
        # 07/10: Promobit com foto pequena só segue se der para TROCAR pela foto real do mesmo produto (coleta do
        # ML/Amazon ou página da loja) — senão já sai aqui (antes passava toda e, sem troca no servidor, ia com 400 px)
        return (str(o.get("foto")).startswith("http") and px.get(o["foto"]) is not None and px[o["foto"]] < FOTO_MIN_PX
                and not ("promobit.com.br" in o["foto"] and (LOJAS_FOTO.search(o.get("link_loja") or "")
                                                             or foto_do_mesmo_produto(o))))
    # regras DA OFERTA, na ordem do funil (os pedidos da dona entram depois, por cima)
    regras: list = []
    if so_com_link_curto:
        regras.append(("Shopee só com link curto", lambda o: not shopee_sem_curto(o)))
    regras.append(("foto pequena, vencendo, vetada, barrada",
                   lambda o: not (foto_pequena(o) or vencendo(o.get("titulo") or "")
                                  or revisao_fila.vetada(o, vet, chaves_vet) or barrada_na_hora(o))))
    # 13/10: a linha 4YOU/infantil da Océane já era barrada no site e nos pedidos (Beto 11/10) — na fila comum passava
    regras.append(("linha fora do programa da marca", lambda o: not (
        o.get("fonte") in FONTES_SO_BELEZA
        and OCEANE_FORA_SITE.search(f"{o.get('titulo') or ''} {o.get('link_loja') or ''}"))))
    regras.append(("acima do mercado", lambda o: not acima_do_mercado(o)))
    # 26/10 (dona, batom Max Love 30h de outra loja no grupo: "vendemos na nossa loja… aí fica difícil competir com
    # preço"): produto que a NOSSA loja vende não sai com link de outro vendedor
    regras.append(("produto da nossa loja", lambda o: not produto_da_loja(o)))
    # 07/10 (Rita: COSRX/Medicube só com "Por"): o post do grupo é "De riscado → Por" (modelo Entre Mulheres) → sem
    # "De" maior que o "Por" não vai. 08/10: e o "De" tem de APARECER na legenda (tem_de_no_post) — antes só o número
    # era olhado e a legenda escondia o "De" não confiável, então o post saía só com "Por"
    # 13/11 19h40 (dona): coisinha barata, bonita e viral do nicho também passa (limitar_sem_promo: 1 por rodada)
    regras.append(("sem preço 'De'", lambda o: tem_de_no_post(o) or achadinho_sem_promo(o)))
    # 03/10 (dona, depois do post do "pato" e de uma pessoa sair): "modo só o melhor" — só as categorias do público
    # (config/achadinhos.json → "grupos_permitidos"; sem a chave = todas)
    permitidos = permitidos_teste or canais().get("grupos_permitidos")
    if permitidos:
        regras.append((f"só {', '.join(permitidos)}", lambda o: o.get("grupo") in permitidos))
    from vendas import datas as _dt
    if so_feminino_ligado():  # 30/10: na noite de Natal a decoração/mimo do tema passa (datas.libera_noite)
        regras.append(("modo feminino", lambda o: no_perfil_grupo(o) or _dt.libera_noite(o)))  # 04/11: + masculino
    # 26/10 (dona: "quero só coisa conhecida… marca que eu nunca ouvi falar nem dá vontade"): só marca reconhecida
    # (config/marcas_conhecidas.json + listas do código), contratipo de perfume de marca própria ou muitas vendas.
    # Os pedidos da dona entram depois, por cima.
    if SO_MARCA_CONHECIDA:
        regras.append(("só marca conhecida", lambda o: marca_reconhecida(o) or _dt.libera_noite(o)))
    for nome, passa in regras:
        cand = [o for o in cand if passa(o)]
        marca(nome, cand)
    # 20/11 02h46 (Claude; alarme de mix: Océane fora de 5 rodadas): a Black escolhia a MELHOR da Océane (1 por loja) e
    # logo depois esta regra tirava justamente ela (família saiu há < 72 h): 26 → 1 → 0 no funil do servidor. A regra
    # da família vem antes da Black, que então escolhe a melhor que pode sair. Nenhuma regra mudou, só a ordem.
    fam_marca = familias_recentes_da_marca()  # 13/10: família da Océane não volta em OCEANE_FAMILIA_H

    def familia_repetida(o: dict) -> bool:
        return o.get("fonte") in FONTES_SO_BELEZA and chave_produto(o.get("titulo") or "") in fam_marca
    cand = [o for o in cand if not familia_repetida(o)]
    marca(f"família da marca própria sem repetir em {OCEANE_FAMILIA_H} h", cand)
    try:  # 04/11 (dona: "só vai postar as melhores promoções"): esquenta e Black — filtro duro que solta se o grupo secar
        from vendas import black_friday
        if black_friday.ativo(agora):
            # 13/11 19h40 (dona): a coisinha sem promoção não disputa com as promoções da Black — volta depois do filtro
            sem = [o for o in cand if achadinho_sem_promo(o)]
            cand = black_friday.filtrar([o for o in cand if not achadinho_sem_promo(o)], agora, lojas=LOJAS_COTA,
                                        loja_de=loja_de) + sem
            marca(f"Black: só as melhores (nível {black_friday.ULTIMO_NIVEL['nivel']})", cand)
    except Exception as e:  # noqa: BLE001 — o filtro nunca para o grupo: com erro, segue sem ele
        print(f"black_friday (filtro): {type(e).__name__}: {str(e)[:120]}")
    # 13/11 21h35: a escolha da sem promoção (1 por rodada) desceu para DEPOIS das regras de variedade: escolhida aqui,
    # ela perdia o "1 por tipo" para uma promoção do mesmo tipo e a rodada ficava sem nenhuma (medido no servidor).
    # 12/10 (Rita, 1ª leitura dos títulos consertados): o conserto encurta, e anúncios diferentes viram o MESMO título
    # no post ("Tênis Feminino Plataforma" 4×) → o mesmo título não sai 2× no dia; na fila fica o primeiro
    try:
        ja = {titulo_do_post(dict(r)).lower() for r in db.consultar(
            "SELECT titulo, grupo, loja FROM ofertas WHERE publicado_em >= date('now','localtime')") or []}
    except Exception:  # noqa: BLE001
        ja = set()
    unicas = []
    for o in cand:
        k = titulo_do_post(o).lower()
        if k not in ja:
            ja.add(k)
            unicas.append(o)
    cand = unicas
    marca("título de post não repetido no dia", cand)
    antes_variedade = list(cand)  # 04/11: o que a cota por loja pode resgatar (só as regras de VARIEDADE caem)
    variada = variar_marcas(cand, agora)
    cand = variada if len(variada) >= min(POUCO_ESTOQUE, len(cand)) // 4 else variar_marcas(cand, agora, fator=2)
    marca(f"marca no máx. {MARCA_DIA_MAX}×/dia e {MARCA_INTERVALO_H} h entre uma e outra", cand)

    # 01/10 (Nina): 6 relógios masculinos e 3 creatinas no mesmo dia → no máx. MAX_TIPO_DIA do mesmo tipo por dia
    # (04/10: a linha de beleza também — TETO_TIPO, "cílios 900 vezes")
    tipos_hoje: dict = {}
    tipo_ultimo: dict = {}  # 13/11 18h12: hora do último post de cada tipo (TIPO_ESPACO_H)
    for r in db.consultar("SELECT titulo, grupo, publicado_em FROM ofertas WHERE publicado_em >= date('now','localtime')"):
        t = tipo_repetivel(dict(r))
        if t:
            tipos_hoje[t] = tipos_hoje.get(t, 0) + 1
            tipo_ultimo[t] = max(tipo_ultimo.get(t, ""), str(r["publicado_em"] or "").replace("T", " "))
    # 14/11 14h15 (conferidor do grupo: "batom 13:02 e 13:05"): o batom do ML estava no banco e o da Shopee não (cada
    # um entrou por um caminho), então o espaço entre tipos não viu o 1º. Conta também o que SAIU de fato no grupo.
    for t, h in tipos_postados_hoje(agora):
        tipo_ultimo[t] = max(tipo_ultimo.get(t, ""), h)
    # 13/11 19h15 (medido no servidor: sandália 18h16 e sandália 19h03): com a fila curta (fator 2, quase o dia todo)
    # o espaço entre o mesmo tipo caía para zero; agora encolhe para a metade (2 h), nunca some
    espacos = {f: (agora - timedelta(hours=TIPO_ESPACO_H / f)).isoformat(sep=" ", timespec="seconds") for f in (1, 2)}
    from vendas import datas as _datas
    tema = _datas.tema_do_dia()  # 07/10 (dona: "hoje é dia do perfume… precisa ter muitos perfumes"): o tema não tem teto

    def com_teto(lista: list) -> list:
        def _teto(fator: int) -> list:
            return [o for o in lista
                    if (tema and _datas.casa(o, tema))
                    or (tipos_hoje.get(tipo_repetivel(o) or "", 0) < teto_do_tipo(tipo_repetivel(o), fator)
                        and tipo_ultimo.get(tipo_repetivel(o) or "", "") < espacos[min(fator, 2)])]
        out = _teto(1)
        # 06/10 (dona: "por que esse espaço gigante entre os posts?" — à noite sobravam 5–7 ofertas e saía 1 por
        # rodada): se o teto deixa a fila do perfil com menos de 20, dobra o teto (ainda varia o tipo; cílios no máx.
        # 8/dia). 07/10 (dona: "por que parou de postar?" — de manhã eram 38 no perfil e saía 0–1 por rodada): 20 → 60
        # 30/12: sem o modo feminino conta a fila toda (senão o teto nunca dobrava e o grupo secava à noite)
        if sum(1 for o in out if not so_feminino_ligado() or no_perfil_grupo(o)) < 60:
            out = _teto(2)
        return out
    alvo = min(VARIEDADE_MIN, rodadas_que_faltam(agora) + 4)  # 1 post por rodada até o fim do horário, com folga
    try:
        from vendas import referencia as _ref
        ref_frente = _ref.na_frente()
    except Exception:  # noqa: BLE001 — sem a leitura das referências, segue só pela marca
        ref_frente = set()

    # 31/10 (dona: "só tem Shopee… Mercado Livre, Amazon, Magalu, não vejo" — Amazon com 1 post em 24 h já contava como
    # "teve post" e perdia o desempate para a Shopee com 78): conta QUANTOS posts cada loja teve, não só sim/não
    posts_loja_24h: dict = {}
    for r in db.consultar(
            "SELECT loja, link_loja, fonte FROM ofertas WHERE publicado_em >= datetime('now', 'localtime', '-24 hours')") or []:
        lj = loja_de(dict(r))
        posts_loja_24h[lj] = posts_loja_24h.get(lj, 0) + 1

    def variar(lista: list) -> tuple[list, list, set, int]:
        """Tipo que saiu há pouco não repete e fica 1 por tipo; depois o teto do tipo por dia. A janela só encolhe se o
        que sobra no fim é menos que o `alvo`. Devolve (1 por tipo, depois do teto, tipos bloqueados, janela em h)."""
        melhor: tuple = ([], [], set(), JANELAS_TIPO_H[0])
        # 13/10 (dona: "cadê a pessoa pegando as coisas de ref… não vi marca conhecida"): entre 2 do mesmo tipo fica o
        # que a referência postou, depois o de marca conhecida (antes ficava o de maior score e o da referência sumia)
        # 26/10 noite: a loja sem post há 24 h ganha o desempate (a Magalu perdia aqui toda vez para Shopee/ML do mesmo
        # tipo e sumia antes de chegar ao rodízio de fila_posts)
        pref = sorted(lista, key=lambda o: (posts_loja_24h.get(loja_de(o), 0) >= LOJA_FARTA_24H, o["id"] not in ref_frente,
                                            not marca_conhecida(o), posts_loja_24h.get(loja_de(o), 0)))
        for i, h in enumerate(JANELAS_TIPO_H):
            corte = (agora - timedelta(hours=h)).isoformat(sep=" ", timespec="seconds")
            bloq = {k for k, quando in saiu_tipo.items() if quando >= corte}
            fica = {o["id"] for o in sem_repetidos([o for o in pref if chave_variedade(o) not in bloq],
                                                   chave=chave_variedade)}
            unicos = [o for o in lista if o["id"] in fica]
            final = com_teto(unicos)
            if i == 0 or len(final) > len(melhor[1]):  # janela menor só vale se trouxer MAIS ofertas
                melhor = (unicos, final, bloq, h)
            if len(final) >= alvo:
                break
        return melhor
    unicos, final, recentes, janela = variar(cand)

    def que_voltam(lista: list) -> list:
        """Saiu há mais de REPETIR_DIAS e continua em promoção: passa pelas mesmas regras da oferta nova. 22/12: entrava
        depois de variar_marcas e furava o teto por marca (Wella pela 3ª vez no dia, 1 h depois das duas das 14h)."""
        de_volta = [o for o in lista if all(passa(o) for _, passa in regras) and not familia_repetida(o)
                    and not achadinho_sem_promo(o)]  # 13/11: sem promoção só a vaga de limitar_sem_promo
        try:  # 04/11 (Black): quem volta depois de dias também tem de ser "das melhores"
            from vendas import black_friday
            de_volta = [o for o in de_volta if black_friday.passa_no_nivel_atual(o, agora)]
        except Exception:  # noqa: BLE001
            pass
        return variar_marcas(de_volta, agora, fator=2)   # o mesmo teto dobrado do resgate
    if len(final) < POUCO_ESTOQUE and voltam:
        de_volta = que_voltam(voltam)
        if de_volta:
            unicos, final, recentes, janela = variar(cand + de_volta)
    marca(f"tipo sem repetir em {janela} h, 1 por tipo", unicos)
    cand = final
    marca("teto do mesmo tipo por dia", cand)
    # 04/11 (dona: "um milhão de vezes… não vejo Amazon nem Magalu"): Amazon/Magalu chegavam a 2–3 ofertas boas até aqui e as
    # regras de VARIEDADE (marca no dia, tipo em 24 h, teto) levavam as últimas → 0. A loja com estoque bom não zera.
    try:  # 18/11 21h50 (dona 19h41: "quero + 10 da magalu e 10 da Amazon"): loja que deve a meta resgata mais
        from vendas import cota_lojas
        devendo = cota_lojas.devendo_meta("grupo", agora)
    except Exception:  # noqa: BLE001
        devendo = set()
    # 22/12: antes_variedade era copiada antes de as que voltam entrarem, e a loja que deve a meta não as via no resgate.
    # Vão atrás das que nunca saíram, sem título já postado hoje.
    for o in que_voltam([o for o in voltam if loja_de(o) in devendo]) if devendo else []:
        if (k := titulo_do_post(o).lower()) not in ja:
            ja.add(k)
            antes_variedade.append(o)
    try:  # 21/11 13h15 (dona 12h32 "sim": "dar menos espaço à loja ou ao tipo de oferta que quase ninguém clica")
        from vendas.integracoes import link_contador
        frio = link_contador.frios_agora()
    except Exception:  # noqa: BLE001 — sem clique medido nada muda
        frio = {"lojas": [], "tipos": []}
    cand = resgatar_lojas(cand, antes_variedade, agora,
                          {k for k, quando in saiu_tipo.items()
                           if quando >= (agora - timedelta(hours=JANELAS_TIPO_H[-1])).isoformat(sep=" ", timespec="seconds")},
                          devendo=devendo,
                          tipos_meta={k for k, quando in saiu_tipo.items()
                                      if quando >= (agora - timedelta(hours=TIPO_META_H)).isoformat(sep=" ",
                                                                                                  timespec="seconds")},
                          fundo=fundo)
    if frio.get("lojas") or frio.get("tipos"):  # loja/tipo frio: fora do resgate e para o fim da fila (ordem estável)
        fl, ft = set(frio.get("lojas") or []), set(frio.get("tipos") or [])
        ids_final = {o["id"] for o in final}
        cand = [o for o in cand if o["id"] in ids_final or loja_de(o) not in fl]
        cand.sort(key=lambda o: loja_de(o) in fl or chave_variedade(o) in ft)
    marca("+ cota por loja (resgate das regras de variedade)", cand)
    cand = curtos_primeiro_na_loja(cand)  # 20/11: regra de 13/10 (todos encurtados); a ordem entre lojas fica
    try:  # 04/10 (dona): produto que os grupos de referência postaram (e temos, com o NOSSO link) vem primeiro
        from vendas import referencia
        dest = referencia.na_frente()
        cand.sort(key=lambda o: o["id"] not in dest)
    except Exception:  # noqa: BLE001 — sem a leitura, segue a ordem normal
        pass
    cand = limitar_sem_promo(cand, devendo=devendo)
    marca(f"sem promoção: no máx. {SEM_PROMO_POR_RODADA} por rodada e {SEM_PROMO_DIA_MAX} por dia", cand)
    cand = lugar_sem_promo(cand, horas_desde_sem_promo())
    marca(f"sem promoção: 2º lugar, 1 a cada {SEM_PROMO_ESPACO_H} h", cand)
    ped = _pedidos_da_dona(amazon_ok)  # 07/10: pedido da dona na frente de tudo (ver PEDIDOS_DONA)
    # 08/10 (revisão): o pedido também espera o link curto da Shopee (ia com o shope.ee/an_redir comprido)
    ped = [o for o in ped if not (so_com_link_curto and shopee_sem_curto(o)) and not familia_repetida(o)]
    if ped:
        ids = {o["id"] for o in ped}
        cand = ped + [o for o in cand if o["id"] not in ids]
        marca("+ pedidos da dona (na frente)", cand)
    return cand, recentes, amazon_ok


LOJAS_COTA = ("amazon", "magalu", "mercadolivre", "shopee", "océane")  # lojas com cota (loja_de)
RESGATE_POR_LOJA = 3  # cada loja chega à fila com pelo menos isto (se tiver estoque bom antes da variedade)
RESGATE_META = 6  # loja que deve a meta do dia (cota_lojas.META_DIA) chega à fila com pelo menos isto
# 27/11 19h13 (Claude): na rodada a Amazon (meta 15, em 11 às 18h50) "não entrou: 7 na fila, 5 barradas (perfume
# demais 5)" com 431 aprovadas variadas. Cada perfume é um tipo diferente (Calvin, Azzaro, Lancôme…), então o resgate
# enchia a fila da loja de perfume e a regra de perfume da rodada (PERFUME_MAX_JANELA) barrava todos. No resgate, no
# máximo isto de perfume por loja; o resto das vagas vai para cabelo, casa, beleza…
RESGATE_PERFUME_MAX = 2
TIPO_META_H = 3  # e o tipo dela só fica de fora se saiu no grupo há menos disto


def resgatar_lojas(final: list[dict], antes: list[dict], agora: datetime, tipos_recentes: set,
                   devendo: set | None = None, tipos_meta: set | None = None, fundo: int = 0) -> list[dict]:
    """04/11: cota por loja na FILA. `antes` = ofertas que já passaram em TODAS as regras de qualidade (foto, preço, De,
    marca conhecida, perfil…) e só ainda não passaram nas de VARIEDADE; `final` = o que sobrou delas. A loja com menos de
    RESGATE_POR_LOJA em `final` recebe de volta as melhores de `antes`: 1 por tipo, marca com o teto dobrado, e sem o
    tipo que saiu há poucas horas (`tipos_recentes`). Nunca traz oferta que a qualidade barrou.
    22/12: `fundo` = quantas a mais ler da loja que deve a meta, quando nenhuma das primeiras coube na rodada."""
    ids = {o["id"] for o in final}
    tem = {}
    for o in final:
        tem[loja_de(o)] = tem.get(loja_de(o), 0) + 1
    tipos = {chave_variedade(o) for o in final}
    extra: list[dict] = []
    devendo = devendo or set()
    for lj in LOJAS_COTA:
        # 18/11 21h50: no funil do servidor a Magalu tinha 16 boas antes da variedade e 3 depois (Amazon 11 → 2); com a
        # meta de 10/dia, a loja que DEVE a meta resgata até RESGATE_META e o tipo só barra se saiu há TIPO_META_H
        meta = lj in devendo
        # 22/12 14h: 18 da Amazon na fila, todas Wella, contavam como loja abastecida e nenhuma outra marca era
        # resgatada. Na loja da meta conta 1 por marca (a sem marca conta sozinha).
        tem_lj = (len({marca_do_post(o.get("titulo") or "") or o["id"] for o in final if loja_de(o) == lj}) if meta
                  else tem.get(lj, 0))
        falta = (RESGATE_META + fundo if meta else RESGATE_POR_LOJA) - tem_lj
        perf_max = RESGATE_PERFUME_MAX + (fundo if meta else 0)   # o teto de perfume da rodada continua em _motivo_trava
        if falta <= 0:
            continue
        recentes = (tipos_meta or set()) if meta else tipos_recentes
        pool = variar_marcas([o for o in antes if loja_de(o) == lj and o["id"] not in ids], agora, fator=2)
        # 21/11 12h18: o resgate pegava "sem promoção" (Bepantol, Eucerin, Clear a 0%) e limitar_sem_promo cortava 2 logo
        # depois, enquanto Armani -39%, Kérastase -27% e Nivea -25% ficavam de fora → com promoção primeiro (ordem estável)
        pool = sorted(pool, key=achadinho_sem_promo)
        perf = sum(1 for o in final if loja_de(o) == lj and eh_perfume_post(o))
        for o in pool:
            k = chave_variedade(o)
            if falta <= 0:
                break
            if k in tipos or k in recentes:
                continue
            if eh_perfume_post(o):
                if perf >= perf_max:
                    continue
                perf += 1
            tipos.add(k)
            extra.append(o)
            falta -= 1
    return final + extra


def estoque(horas: int = 30) -> int:
    """04/10 (grupo parou às 8h06 com "0 postadas de 0": o servidor postava 18/h e a fila secou com o PC desligado)
    → quantas ofertas ainda podem sair (com link curto ou de emergência)."""
    return len(_candidatos(horas, so_com_link_curto=False)[0])


def estoque_postavel(horas: int = 30, medir: int = 40) -> int:
    """09/10 noite: estoque REAL para o ritmo — o que estoque() conta MENOS o que a rodada não consegue postar: fonte
    com o teto do dia cheio (Shein) e foto que não passa em foto_boa. Em 09/10, das 20h45 às 21h15, o robô contava
    "5, 3, 3 ofertas → 2 nesta rodada" e a fila vinha VAZIA (pedido da dona com foto de 500 px, fotos nunca medidas).
    Mede no máx. `medir` fotos ainda sem medida por chamada (as primeiras da fila; as outras contam como boas) — com a
    fila curta, que é quando o número importa, mede todas. medir=0 não usa a internet."""
    cand = dentro_do_teto_dia(_candidatos(horas, so_com_link_curto=False)[0])
    try:
        px = json.loads(_FOTO_PX_ARQ.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        px = {}
    n = 0
    for o in cand:
        f = str(o.get("foto") or "")
        if f.startswith("http") and (f not in px or "promobit.com.br" in f):  # medir/trocar a foto usa a internet
            if medir <= 0:
                n += px.get(f) is None or px[f] >= FOTO_MIN_PX  # sem medida = conta; pequena já medida = não conta
                continue
            medir -= 1
        n += bool(foto_boa(dict(o)))
    return n


def minutos_sem_post(agora: datetime | None = None) -> float | None:
    """Minutos desde a última OFERTA postada no grupo (None = nunca postou) — o ritmo usa para não deixar 2 rodadas
    vazias seguidas."""
    r = db.consultar("SELECT MAX(publicado_em) m FROM ofertas") or [{}]
    m = dict(r[0]).get("m")
    try:
        return ((agora or datetime.now()) - datetime.fromisoformat(str(m)[:19].replace("T", " "))).total_seconds() / 60
    except (TypeError, ValueError):
        return None


# 09/10 noite: estoque postável abaixo do mínimo → alerta para o Guarda e o Claude (Caixa de revisão + `rotina saude`)
ESTOQUE_MINIMO = 15
ALERTA_CAIXA_H = 3  # na Caixa de revisão, no máx. 1 linha a cada 3 h (o arquivo é regravado a cada rodada)


def estoque_baixo_arq() -> Path:
    return config.DADOS / "achadinhos" / "estoque_baixo.json"  # na hora (os testes trocam config.DADOS)


def alerta_estoque(est: int, onde: str = "", agora: datetime | None = None) -> str | None:
    """Estoque postável < ESTOQUE_MINIMO → grava dados/achadinhos/estoque_baixo.json (o `vendas rotina saude` mostra
    com "!!") e, no máx. 1× a cada ALERTA_CAIXA_H horas, 1 linha na Caixa de revisão. Estoque de volta ao normal →
    apaga o arquivo. Devolve o texto do alerta (None = sem alerta). Com o arquivo no lugar, a coleta da Shopee (Open
    API) roda de hora em hora em vez de a cada 2 h (shopee_afiliados.coletar_se_devido)."""
    agora = agora or datetime.now()
    try:
        ant = json.loads(estoque_baixo_arq().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        ant = {}
    if est >= ESTOQUE_MINIMO:
        estoque_baixo_arq().unlink(missing_ok=True)
        return None
    txt = (f"!! estoque postável do grupo em {est} (mínimo {ESTOQUE_MINIMO}){' — ' + onde if onde else ''} · repor: "
           "`vendas achadinhos repor` (Shopee pela Open API) e a coleta do ML na Central de Afiliados (rotina "
           "loja-shopee-rotina, passo 0c); `vendas achadinhos funil` mostra o que cada regra corta")
    na_caixa = str(ant.get("caixa") or "")
    try:
        venceu = not na_caixa or (agora - datetime.fromisoformat(na_caixa)).total_seconds() >= ALERTA_CAIXA_H * 3600
    except ValueError:
        venceu = True
    if venceu and os.environ.get("HERMES_MAQUINA") != "nuvem":  # a Caixa é do PC (o PC lê o estoque do servidor e avisa)
        try:
            from vendas import caixa
            # seção "Comigo" (Claude/Guarda resolvem): repor oferta não é tarefa da dona ("Precisa de você" é só dela)
            if caixa.anotar(f"- [ ] {agora:%Y-%m-%d} · Robô do grupo · {agora:%Hh%M} · {txt}", "Comigo"):
                na_caixa = agora.isoformat(timespec="seconds")
        except Exception:  # noqa: BLE001 — sem a Caixa, fica só o arquivo
            pass
    estoque_baixo_arq().parent.mkdir(parents=True, exist_ok=True)
    estoque_baixo_arq().write_text(json.dumps({"quando": agora.isoformat(timespec="seconds"), "estoque": est, "onde": onde,
                                             "desde": ant.get("desde") or agora.isoformat(timespec="seconds"),
                                             "caixa": na_caixa}, ensure_ascii=False), encoding="utf-8")
    return txt


def estoque_baixo(horas: float = 2) -> dict | None:
    """O alerta de estoque baixo ainda vale? (gravado nas últimas `horas` — a rodada regrava a cada 15 min)."""
    try:
        d = json.loads(estoque_baixo_arq().read_text(encoding="utf-8"))
        return d if datetime.fromisoformat(d["quando"]) >= datetime.now() - timedelta(hours=horas) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def funil_fila(horas: int = 30, grupos: list | None = None) -> str:
    """05/10: quantas ofertas sobram depois de CADA regra da fila (e de que grupo) — responde "qual regra seca o grupo"
    sem gastar token. `grupos` simula "grupos_permitidos" sem ligar (ex.: só beleza/moda, pedido da dona em 03/10)."""
    etapas: list = []
    _candidatos(horas, so_com_link_curto=True, funil=etapas, permitidos_teste=grupos)
    linhas, antes = [], None
    for etapa, n, por in etapas:
        corte = f"  (−{antes - n})" if antes is not None and antes > n else ""
        grupos_txt = ", ".join(f"{g} {q}" for g, q in sorted(por.items(), key=lambda x: -x[1])[:6])
        linhas.append(f"{n:6d}{corte:10s} {etapa} · {grupos_txt}")
        antes = n
    for f, teto in TETO_FONTE_DIA.items():  # 09/10: fonte com teto por dia (Shein) — reserva e quanto já saiu hoje
        res = [o for o in melhores(horas, LIMITE_CANDIDATOS) if o.get("fonte") == f and not o.get("publicado_em")]
        frescas = [o for o in res if preco_fresco(o)]
        if not res and not postadas_hoje_fonte(f):
            continue
        linhas.append(f"  {f}: {len(frescas)} na reserva com preço ≤ {PRECO_VALE_H} h (de {len(res)} aprovadas) · "
                      f"teto {teto}/dia, saiu hoje {postadas_hoje_fonte(f)}")
    return "\n".join(linhas) or "sem ofertas"


def detalhe_barradas(horas: int = 30) -> str:
    """09/10 noite: abre a etapa "foto pequena, vencendo, vetada, barrada" do funil por MOTIVO (e por grupo) — para ver
    de cara se alguma regra nova está barrando demais (`vendas achadinhos funil --detalhe`). Uma oferta pode ter mais
    de um motivo; "só ela" = ofertas que caem só por aquele."""
    from vendas import revisao_fila
    agora = datetime.now()
    amazon_ok = (agora - timedelta(hours=6)).isoformat(sep=" ", timespec="seconds")
    magalu_ok = (agora - timedelta(hours=12)).isoformat(sep=" ", timespec="seconds")
    oceane_ok = (agora - timedelta(hours=OCEANE_VALIDADE_H)).isoformat(sep=" ", timespec="seconds")
    pub = publicados_recentes()
    cand = [o for o in melhores(horas, LIMITE_CANDIDATOS)
            if preco_fresco(o) and o["link_loja"] and o.get("foto") and not o["publicado_em"] and not ja_saiu(o, pub)
            and (not re.search(r"amazon\.com\.br|amzn\.to|link\.amazon", o["link_loja"], re.I) or (o.get("atualizado_em") or "") >= amazon_ok)
            and (o.get("fonte") != "magalu_epoca" or (o.get("atualizado_em") or "") >= magalu_ok)
            and (o.get("fonte") != "oceane_afiliados" or (o.get("atualizado_em") or "") >= oceane_ok)
            and not shopee_sem_curto(o)]
    try:
        px = json.loads(_FOTO_PX_ARQ.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        px = {}
    vet = revisao_fila.vetados()
    chaves_vet = revisao_fila.chaves_vetadas(vet)
    regras = [("foto pequena (< 600 px)", lambda o, t: str(o.get("foto")).startswith("http") and px.get(o["foto"]) is not None
               and px[o["foto"]] < FOTO_MIN_PX and not ("promobit.com.br" in o["foto"] and (
                   LOJAS_FOTO.search(o.get("link_loja") or "") or foto_do_mesmo_produto(o)))),
              ("vencendo", lambda o, t: vencendo(t)),
              ("vetada pelas revisoras", lambda o, t: revisao_fila.vetada(o, vet, chaves_vet)),
              ("linha masculina", lambda o, t: eh_masculino(o) and not no_perfil_masculino(o)),  # 04/11
              ("fora do nicho", lambda o, t: proibido_no_grupo(t) and not no_perfil_masculino(o)),
              ("título sem o tipo do produto", lambda o, t: titulo_sem_tipo(o)),
              ("farmácia/dermo na Shopee sem loja oficial", lambda o, t: farmacia_shopee_comum(o)),
              ("kit de salão na Shopee comum", lambda o, t: kit_salao_shopee(o)),
              ("'De' inflado (> 2×)", lambda o, t: de_inflado(o)),
              ("perfume de grife sem ml", lambda o, t: perfume_grife_sem_ml(o)),
              ("validade só na foto", lambda o, t: validade_na_foto(o)),
              ("fora do perfil / título ruim / preço proibido",
               lambda o, t: fora_do_perfil_grupo(t) or titulo_ruim(t) or preco_proibido(o)),
              ("título com defeito mecânico (palavras de busca, código, variação, enfeite…)",
               lambda o, t: titulo_com_defeito(o))]
    total: dict = {}
    so: dict = {}
    grupos: dict = {}
    cortadas = 0
    for o in cand:
        t = o.get("titulo") or ""
        motivos = [nome for nome, pega in regras if pega(o, t)]
        cortadas += bool(motivos)
        for m in motivos:
            total[m] = total.get(m, 0) + 1
            g = grupos.setdefault(m, {})
            g[o.get("grupo") or "?"] = g.get(o.get("grupo") or "?", 0) + 1
        if len(motivos) == 1:
            so[motivos[0]] = so.get(motivos[0], 0) + 1
    linhas = [f"{cortadas} cortadas de {len(cand)} (com link curto, ainda não postadas)"]
    for m, n in sorted(total.items(), key=lambda x: -x[1]):
        gs = ", ".join(f"{g} {q}" for g, q in sorted(grupos[m].items(), key=lambda x: -x[1])[:5])
        linhas.append(f"{n:6d}  (só ela {so.get(m, 0):3d})  {m} · {gs}")
    return "\n".join(linhas)


# 09/10 noite (dona: "uma janela de uma hora sem post" — das 8h às 9h45 saíram 3 posts com 8–20 ofertas na fila; à tarde,
# 4–5 por rodada com 90 e a fila secou às 20h45): o ritmo antigo arredondava para CIMA, somava +1 enquanto sobrasse "1
# post a cada 3 rodadas" (= 45 min sem post) e, com pouca oferta, postava 1 a cada k rodadas (k chegou a 7 = 1h45).
MAX_SEM_POST_MIN = 45   # dona: o grupo NUNCA fica 45 min ou mais sem post entre 8h e 21h
RESERVA_POR_RODADA = 2  # estoque abaixo de 2 × rodadas que faltam = "baixo": sem +1; o +1 nunca deixa abaixo disso


def por_rodada(quantos: int, estoque_atual: int, agora: datetime, h_fim: int, intervalo_min: int = 10,
               min_sem_post: float | None = None) -> int:
    """Ritmo pelo estoque REAL postável (estoque_postavel), para durar até o fim do horário sem buraco:
    · estoque ≥ 2 × rodadas que faltam → o que dá por rodada (arredondado para BAIXO), +1 só se o que sobra continua
      ≥ 2 por rodada até o fim (dona 09/10: "põe uma a mais" — o +1 só vale quando sobra);
    · entre 1× e 2× → 1 por rodada (toda rodada tem post, sem gastar rápido);
    · menos que as rodadas → 1 post a cada 2 rodadas (30 min), NUNCA mais espaçado que MAX_SEM_POST_MIN: com
      `min_sem_post` (minutos desde o último post) posta sempre que a rodada anterior ficou vazia.
    Nunca passa de `quantos` nem do estoque."""
    faltam = max(1, (h_fim * 60 - (agora.hour * 60 + agora.minute)) // intervalo_min)
    if estoque_atual <= 0 or quantos <= 0:
        return 0
    if estoque_atual < faltam:
        k = min(-(-faltam // estoque_atual), max(1, (MAX_SEM_POST_MIN - 1) // intervalo_min))  # rodadas por post
        if min_sem_post is not None:
            return 1 if min_sem_post >= k * intervalo_min - 5 else 0  # −5: o post sai alguns minutos depois da hora
        return 1 if ((agora.hour * 60 + agora.minute) // intervalo_min) % k == 0 else 0
    base = estoque_atual // faltam
    if (estoque_atual >= RESERVA_POR_RODADA * faltam
            and estoque_atual - base - 1 >= RESERVA_POR_RODADA * (faltam - 1)):
        base += 1
    return min(quantos, base, estoque_atual)


def tipos_recentes(agora: datetime | None = None, horas: float | None = None) -> set[str]:
    """15/11 09h55 (Claude): tipos que saíram no grupo há menos de `horas` (padrão TIPO_ESPACO_H/2), pelo banco e pelas
    legendas enviadas (deste PC e do servidor). Nunca derruba a rodada."""
    agora = agora or datetime.now()
    corte = (agora - timedelta(hours=TIPO_ESPACO_H / 2 if horas is None else horas)).isoformat(sep=" ", timespec="seconds")
    out: set[str] = set()
    try:
        for r in db.consultar("SELECT titulo, grupo FROM ofertas WHERE publicado_em >= ?", (corte,)) or []:
            if t := tipo_repetivel(dict(r)):
                out.add(t)
        out |= {t for t, h in tipos_postados_hoje(agora) if h >= corte}
    except Exception:  # noqa: BLE001
        pass
    return out


def tipo_cedo_demais(o: dict, ja: list[dict], recentes: set[str]) -> bool:
    """16/11 20h (Claude; caixa do HERMES 10h50, conferidor: "shampoo 09:03 e 10:03" no servidor, com o banco e as
    legendas certos): trava FINAL da rodada, logo antes da legenda, para qualquer caminho que monte a fila. Tipo que
    saiu há menos de TIPO_ESPACO_H/2 h (`recentes`) ou já está na rodada (`ja`) não vai. Pedido da dona e o tema do
    dia passam, como no teto por tipo.
    21/12 19h55 (dona: "copia tudo"): a cópia da referência não tem limite por tipo; repetir o mesmo produto segue
    barrado em copias_prontas/ja_saiu."""
    if o.get("_copia"):
        return False
    # 22/12: a mesma marca 2× na rodada também não, por nenhum caminho (completar, link comum, encaminhável); vale até
    # para o título sem tipo reconhecido
    if marca_na_rodada(o, ja):
        return True
    tipos = tipos_do_post(o)  # 14/12: título inteiro e nome do post (antes só o título inteiro)
    # 17/11 (caixa do HERMES 12h50: "hidratante 11:05 e 12:21", os dois gravados pelo bombas.py): só o pedido que a
    # dona colou passa por cima do espaço entre tipos; bomba e referência (pedido_origem) seguem a regra
    if not tipos or (o.get("pedido_dona") and not o.get("pedido_origem")):
        return False
    try:
        from vendas import datas as _datas
        tema = _datas.tema_do_dia()
        if tema and _datas.casa(o, tema):
            return False
    except Exception:  # noqa: BLE001
        pass
    return bool(tipos & set(recentes)) or any(tipos & tipos_do_post(x) for x in ja)


def pedido_dela(o: dict) -> bool:
    """18/11 19h23: o link que a DONA mandou (pedido sem "origem"; bomba, referência e relâmpago gravam origem)."""
    return bool(o.get("pedido_dona")) and not o.get("pedido_origem")


def vagas_de_pedido(o: dict, n: int) -> int:
    """Até quantas vagas da rodada de `n` os pedidos podem ocupar: o dela, a rodada inteira (dona 18/11 19h23: "devem
    passar na frente de todos"); os outros, metade (08/10, Vitória: 33 do ML seguidos)."""
    return max(1, n) if pedido_dela(o) else max(1, n // 2)


def tipo_na_rodada(o: dict, out: list[dict]) -> bool:
    """04/10 (dona: "cílios 900 vezes"): 2 do mesmo tipo (cílios, batom, sérum…) na mesma rodada, não."""
    t = tipo_repetivel(o)
    return (bool(t) and any(tipo_repetivel(x) == t for x in out)) or marca_na_rodada(o, out)


def copia_espera(o: dict, out: list[dict], recentes: set[str]) -> bool:
    """22/12 21h50 (conferidor: "shampoo 20:04 e 21:32"; o das 21h32 era cópia da referência, que passa por cima da
    trava de tipo desde o "copia tudo" da dona, 21/12). A cópia continua sem ser barrada: a de tipo que saiu há menos
    de TIPO_ESPACO_H/2 h, ou de tipo ou marca que já está na rodada, só dá a VEZ para as outras ofertas da fila. Sem
    outra para a vaga, ela vai assim mesmo; se não coube, continua na fila. A cópia FIEL (ordem e hora delas) não entra.
    24/12 (dona, 23/12: "menos repetição de marca (Wella)"): a cópia de marca que já saiu MARCA_DIA_MAX vezes hoje também."""
    if not o.get("_copia") or o.get("_fiel"):
        return False
    tipos = tipos_do_post(o)
    return (bool(tipos & set(recentes)) or any(tipos & tipos_do_post(x) for x in out)
            or marca_na_rodada({**o, "_copia": False}, out)
            or (o.get("fonte") not in FONTES_SO_BELEZA
                and marcas_postadas_hoje().get(marca_do_post(o.get("titulo") or ""), (0,))[0] >= MARCA_DIA_MAX))


def marca_na_rodada(o: dict, out: list[dict]) -> bool:
    """22/12 (rodada das 14h: 2 Wella da Amazon às 14h04 e 14h05): variar_marcas segura a marca que JÁ saiu (2 por dia, 4 h
    entre uma e outra), mas duas da mesma marca na mesma rodada passavam. A linha própria (FONTES_SO_BELEZA), o link
    que a DONA mandou (`pedido_dela`; bomba, referência e relâmpago gravam origem e seguem a regra) e a cópia da
    referência ("copia tudo", 21/12) seguem as regras delas."""
    if o.get("fonte") in FONTES_SO_BELEZA or o.get("_copia") or pedido_dela(o):
        return False
    m = marca_do_post(o.get("titulo") or "") if out else None
    return bool(m) and any(x.get("fonte") not in FONTES_SO_BELEZA and marca_do_post(x.get("titulo") or "") == m for x in out)


def mix_da_noite(fila: list[dict], agora: datetime | None = None, de: int = 18, ate: int = 21, teto: float = 60.0,
                 fracao: float = 0.6, na_frente: set | None = None) -> list[dict]:
    """10/11 (dona, 16h14: "Eu preciso de vendas, cara, estuda aí por que que não tá vendendo. E resolve."). DECISÃO DO
    CLAUDE, não da dona. Número do estudo cerebro/30-Planos/2026-11-10-por-que-nao-vende.md ("O que vendeu"): as 7
    compras do grupo foram todas abaixo de R$ 70 (5 abaixo de R$ 25), 11 de 15 itens comprados saíram entre 18h e 21h e
    46 de cada 100 posts passavam de R$ 60.
    Das `de`h às `ate`h59, pelo menos `fracao` das ofertas da rodada (arredonda para cima) têm preço até `teto`: se a
    fila tem baratas de menos, todas as baratas vão para a frente; se já tem baratas o bastante, não mexe em nada.
    Só reordena: nunca tira nem duplica oferta, mantém a ordem relativa de cada grupo, e os pedidos da dona
    (`pedido_dona` ou id em `na_frente`) ficam na frente e fora da conta. Fora do horário devolve a fila igual."""
    agora = agora or datetime.now()
    if not (de <= agora.hour <= ate) or len(fila) < 2:
        return list(fila)
    na_frente = na_frente or set()
    ped = [o for o in fila if o.get("pedido_dona") or o.get("id") in na_frente]
    resto = [o for o in fila if not (o.get("pedido_dona") or o.get("id") in na_frente)]
    barata = lambda o: 0 < float(o.get("preco") or 0) <= teto  # noqa: E731 — sem preço não conta como barata
    baratas = [o for o in resto if barata(o)]
    precisa = -(-int(round(fracao * len(resto) * 1000)) // 1000)  # teto de fracao*N sem erro de ponto flutuante
    if len(baratas) >= precisa or not baratas:
        return ped + resto
    return ped + baratas + [o for o in resto if not barata(o)]


def fila_posts(n: int = 5, horas: int = 30, so_com_link_curto: bool = True, conferir_foto: bool = True,
               canal: str = "grupo") -> list[dict]:
    """10/11: a ordem final passa por mix_da_noite (18h–21h59, config "mix_noite"; sem a chave = ligado)."""
    fila = _base_sem_quarentena(n, horas, so_com_link_curto, conferir_foto, canal)
    try:  # 27/11: Doce Beleza fechada na Awin: nem cópia de referência nem oferta velha do estado dela sai (link morto)
        from vendas import doce_beleza_status
        if doce_beleza_status.fechada():
            fila = [o for o in fila if o.get("fonte") != "awin_docebeleza" and not str(o.get("id", "")).startswith("dbz:")]
    except Exception:  # noqa: BLE001
        pass
    try:
        cfg = (canais().get("mix_noite") or {})
        if cfg.get("ligado", True):
            agora = datetime.now()
            de, ate = int(cfg.get("de", 18)), int(cfg.get("ate", 21))
            teto, fracao = float(cfg.get("teto", 60)), float(cfg.get("fracao", 0.6))
            ped = set(pedidos_dona())
            # 10/11 17h10 (conferência do Claude): só mudar a ORDEM da rodada não aumenta as baratas (a rodada sai
            # inteira); o que muda a conta é QUAL oferta entra. Só em rodada de verdade (até MIX_NOITE_MAX_RODADA);
            # as leituras grandes (estoque da vigia, links curtos) ficam como eram.
            if de <= agora.hour <= ate and fila and n <= MIX_NOITE_MAX_RODADA:
                falta = baratas_que_faltam(fila, _precos_postados_desde(agora.replace(hour=de, minute=0, second=0,
                                                                                      microsecond=0)), teto, fracao, ped)
                if falta > 0:
                    ids = {o.get("id") for o in fila}
                    maior = _base_sem_quarentena(n + MIX_NOITE_RESERVA, horas, so_com_link_curto, conferir_foto, canal)
                    fila = troca_por_baratas(fila, [o for o in maior if o.get("id") not in ids], falta, teto,
                                             lambda o: _protegida_no_mix(o, ped), _cabe_na_troca(_lojas_antes()))
                    trocadas = len({o.get("id") for o in fila} - ids)
                    print(f"mix da noite: faltava(m) {falta} barata(s) até R$ {teto:.0f}; troquei {trocadas}")
            fila = mix_da_noite(fila, agora, de, ate, teto, fracao, ped)
    except Exception as e:  # noqa: BLE001 — o mix nunca derruba a rodada
        print(f"mix da noite: {type(e).__name__}: {str(e)[:120]}")
    return fila


MIX_NOITE_MAX_RODADA, MIX_NOITE_RESERVA = 10, 6


def _base_sem_quarentena(n: int, horas: int, so_com_link_curto: bool, conferir_foto: bool, canal: str) -> list[dict]:
    """14/12: `_fila_posts_base` sem a oferta de quarentena (preço que subiu na releitura, barrada na conferência),
    lendo mais fundo para a rodada não sair curta."""
    fila = _fila_posts_base(n, horas, so_com_link_curto, conferir_foto, canal)
    r = sem_quarentena(fila)
    if r is fila:
        return fila
    if len(r) < n:
        try:
            r = sem_quarentena(_fila_posts_base(n + (len(fila) - len(r)) + 4, horas, so_com_link_curto, conferir_foto,
                                                canal))
        except Exception:  # noqa: BLE001 — sem a leitura maior, vale a rodada mais curta
            pass
    return r[:n]


def _barata(o: dict, teto: float) -> bool:
    return 0 < float(o.get("preco") or 0) <= teto


def baratas_que_faltam(fila: list[dict], precos_da_noite: list[float], teto: float = 60.0, fracao: float = 0.6,
                       na_frente: set | None = None) -> int:
    """Quantas ofertas desta rodada precisam virar baratas para a NOITE inteira (o que já saiu desde as 18h + esta
    rodada) ter `fracao` de ofertas até `teto`. A conta é da noite, não da rodada: de noite a rodada tem 1 ou 2
    ofertas, e "6 de cada 10" por rodada viraria "todas". Pedido da dona não entra na conta."""
    na_frente = na_frente or set()
    conta = [o for o in fila if not (o.get("pedido_dona") or o.get("id") in na_frente)]
    baratas = sum(1 for o in conta if _barata(o, teto))
    ja_baratas = sum(1 for p in precos_da_noite if 0 < float(p or 0) <= teto)
    alvo = -(-int(round(fracao * (len(precos_da_noite) + len(conta)) * 1000)) // 1000)
    return max(0, min(alvo - ja_baratas - baratas, len(conta) - baratas))


def troca_por_baratas(fila: list[dict], reserva: list[dict], faltam: int, teto: float = 60.0, protegida=None,
                      cabe=None) -> list[dict]:
    """Troca, de trás para a frente, até `faltam` ofertas caras da rodada por baratas da `reserva` (as próximas da
    fila). A vaga continua do mesmo lado: cópia por cópia (dona 05/11: "copiar a maioria das ofertas") e linha de
    beleza por linha de beleza (o mix de categorias que ela aprovou não muda). Oferta `protegida` (pedido da dona,
    Océane, a grife que abre a rodada) não sai. A cara que saiu não se perde: fica na fila para a próxima rodada."""
    out = list(fila)
    lado = lambda o: (bool(o.get("_copia")), o.get("grupo") in LINHA_PRINCIPAL)  # noqa: E731
    usados = {o.get("id") for o in out}
    for i in range(len(out) - 1, -1, -1):
        if faltam <= 0:
            break
        o = out[i]
        if _barata(o, teto) or (protegida and protegida(o)):
            continue
        for c in reserva:
            if (not _barata(c, teto) or c.get("id") in usados or lado(c) != lado(o)
                    or (cabe and not cabe(c, out, i))):
                continue
            out[i] = c
            usados.add(c.get("id"))
            faltam -= 1
            break
    return out


def _protegida_no_mix(o: dict, ped: set, devendo: set | None = None) -> bool:
    """18/11 20h15 (rodada das 20h: o Magalu entrou pela meta "+ 10 da magalu e 10 da Amazon" e o mix da noite trocou
    por uma barata): oferta de loja que está devendo a meta do dia (cota_lojas.devendo_meta) também fica."""
    if devendo is None:
        try:
            from vendas import cota_lojas
            devendo = cota_lojas.devendo_meta("grupo")
        except Exception:  # noqa: BLE001
            devendo = set()
    return bool(o.get("pedido_dona") or o.get("id") in ped or o.get("fonte") in FONTES_SO_BELEZA
                or (LUXO.search(o.get("titulo") or "") and (o.get("preco_antigo") or 0) >= 150)
                or (devendo and loja_de(o) in devendo))


def _precos_postados_desde(inicio: datetime) -> list[float]:
    ini = inicio.isoformat(sep=" ", timespec="seconds")
    return [float(r["preco"] or 0) for r in db.consultar(
        f"SELECT preco FROM ofertas WHERE publicado_em >= '{ini}'") or []]


def _lojas_antes() -> list[str]:
    return [loja_de(dict(r)) for r in db.consultar(
        "SELECT loja, link_loja, fonte FROM ofertas WHERE publicado_em IS NOT NULL ORDER BY publicado_em DESC "
        f"LIMIT {max(MAX_LOJA_SEGUIDA, LOJA_JANELA - 1)}") or []][::-1]


def _cabe_na_troca(antes: list[str]):
    """A barata que entra respeita o que a rodada já respeitava: tipo sem repetir, teto de perfume, loja sem rajada e
    teto do dia da fonte (Shein)."""
    recentes = tipos_recentes()

    def cabe(c: dict, out: list[dict], i: int) -> bool:
        outros = out[:i] + out[i + 1:]
        if tipo_na_rodada(c, outros) or copia_espera(c, outros, recentes) or (eh_perfume_post(c) and not eh_perfume_post(out[i])):
            return False
        if loja_de(c) != loja_de(out[i]) and not loja_cabe(loja_de(c), antes + [loja_de(x) for x in out[:i]]):
            return False
        return bool(dentro_do_teto_dia([c]))
    return cabe


META_FUNDO = 15   # quantas ofertas a mais ler da fila normal quando a loja da meta ficou sem nenhuma que caiba


def _mais_da_meta(out: list[dict], restos: list[dict], lojas: set, pode, ler,
                  masc_livres: int | None = None) -> list[dict]:
    """22/12 (rodada das 12h: Amazon com 7 e Magalu com 6 na fila, as duas devendo a meta, e saíram ML + Shopee): no modo
    cópia a trava de lojas só enxergava as `n` ofertas da fila normal, que não olha o tipo postado há pouco. A vaga da
    meta ia para uma oferta que a trava barrava em seguida (sérum de boca, com gloss às 11h) e a loja ficava de fora,
    com outras boas mais abaixo. Loja da meta sem nenhuma que caiba na rodada → devolve as próximas dela, lidas mais
    fundo na mesma fila (`ler`), com as mesmas regras. Quantos posts, quem sai e a conferência não mudam."""
    from vendas import cota_lojas
    # 22/12 13h: "cabe" = a trava conseguiria mesmo pôr a oferta no lugar de uma da rodada (mesmo gênero e as regras
    # contra as que ficam). Antes só olhava as regras com a rodada vazia, e "perfume demais" ou "vendedor repetido"
    # contra o resto da rodada passavam por caber: a loja não era lida mais fundo e a vaga se perdia.
    saem = [i for i, x in enumerate(out) if not cota_lojas.link_da_dona(x)]
    cabe = lambda o: (pode(o, []) if not out else  # noqa: E731
                      any((cota_lojas._masc(o) == cota_lojas._masc(out[i]) or ((masc_livres or 0) > 0 and cota_lojas._masc(o)))
                          and pode(o, out[:i] + out[i + 1:]) for i in saem))
    falta = {lj for lj in lojas if all(cota_lojas._loja(x) != lj for x in out)
             and not any(cota_lojas._loja(o) == lj and cabe(o) for o in restos)}
    if not falta:
        return []
    ja = {o["id"] for o in out} | {o["id"] for o in restos}
    return [o for o in ler() if o["id"] not in ja and cota_lojas._loja(o) in falta]


def _fundo_da_meta(horas: int, so_com_link_curto: bool) -> list[dict]:
    """22/12: as ofertas da fila com META_FUNDO a mais por loja que deve a meta. Mesmas regras de _candidatos; fora da
    quarentena, dentro do teto do dia e com promoção (a sem promoção tem vaga própria). Pedido da dona segue o caminho dele."""
    cand = _candidatos(horas, so_com_link_curto, fundo=META_FUNDO)[0]
    return [o for o in sem_quarentena(dentro_do_teto_dia(cand)) if not o.get("pedido_dona") and not achadinho_sem_promo(o)]


def _fila_posts_base(n: int = 5, horas: int = 30, so_com_link_curto: bool = True, conferir_foto: bool = True,
                     canal: str = "grupo") -> list[dict]:
    """05/11 21h55 (dona: "até eu gostar realmente das postagens vc vai copiar a maioria das ofertas e somente trocar
    colocando nosso link"): com o modo cópia ligado, a rodada é pedido da dona → cópias das referências (a ordem delas)
    → o resto da fila normal só completa o que faltar.
    06/11 (alarme de mix: Amazon, Magalu e Océane fora de 6 rodadas do grupo e 7 do Telegram): as cópias das
    referências são quase só Shopee e ML e passavam POR CIMA da trava de lojas → a trava roda também no fim daqui."""
    normal = _fila_normal(n, horas, so_com_link_curto, conferir_foto, canal)
    try:
        from vendas import referencia
        copias = referencia.copias_prontas(max(n * 3, 10), so_com_link_curto) if referencia.copiar_ligado() else []
        copias = sem_quarentena(copias)   # 22/12 13h: antes de montar a rodada (ver _fila_normal)
    except Exception as e:  # noqa: BLE001 — o modo cópia nunca derruba a rodada
        print(f"modo cópia: {type(e).__name__}: {str(e)[:120]}")
        copias = []
    if not copias:
        return normal
    ped = set(pedidos_dona())
    out = [o for o in normal if o["id"] in ped]
    ids = {o["id"] for o in out}
    foto_ok = foto_boa if conferir_foto else (lambda o: True)
    # 15/11 09h55 (Claude; conferidor do grupo: "shampoo 09:04 e 09:06", dois kits Wella na mesma rodada do servidor):
    # no modo cópia nem a cópia nem o resto da fila normal olhavam o tipo; agora não repetem tipo na rodada nem um
    # tipo que saiu há menos de TIPO_ESPACO_H/2 h (o espaço da fila curta). Pedido da dona passa sempre.
    recentes = tipos_recentes()

    def tipo_cabe(o: dict) -> bool:
        # 21/12 (dona: "copia tudo"): a cópia da referência nunca é barrada por tipo
        return bool(o.get("_copia")) or (not tipo_na_rodada(o, out) and (tipo_repetivel(o) or "") not in recentes)
    # 22/12 21h50: a cópia de tipo ou marca repetida dá a vez (copia_espera) e volta no fim, se sobrar vaga
    for lista, repetida in ((copias, False), (normal, False), (copias, True)):
        for o in lista:
            if len(out) >= n:
                break
            if o["id"] in ids or not tipo_cabe(o) or (not repetida and copia_espera(o, out, recentes)):
                continue
            if lista is copias and not (dentro_do_teto_dia([o]) and foto_ok(o)):
                continue
            out.append(o)
            ids.add(o["id"])
    try:  # a cópia é a MAIORIA, não tudo: loja com oferta boa na fila normal ainda entra (cota_lojas)
        from vendas import cota_lojas
        ids = {o["id"] for o in out}
        # 20/11 02h40 (Claude; conferência de 19/11: 11 da referência de 43 posts, e as vagas da meta da Amazon e da
        # Magalu, dona 18/11 19h29, saíram da fila normal): a cópia da referência que não coube vai NA FRENTE do estoque
        # de cada loja, para a vaga da meta preferir o que as referências postaram ("1º todas as boas das referências",
        # dona 14/11 22h28). Quantos posts e quantos de cada loja não mudam.
        restos = ([o for o in copias if o["id"] not in ids]
                  + [o for o in normal if o["id"] not in ids and all(o["id"] != c["id"] for c in copias)])

        def _pode_copia(o: dict, atual: list) -> bool:
            # 22/12 21h50: a troca de loja é opcional (a rodada já está cheia): não põe cópia de tipo que saiu há pouco
            return (bool(dentro_do_teto_dia([o])) and bool(foto_ok(o))
                    and not copia_espera(o, [x for x in atual if x is not o], recentes)
                    and (bool(o.get("_copia")) or (not tipo_na_rodada(o, [x for x in atual if x is not o])
                                                   and (tipo_repetivel(o) or "") not in recentes)))
        atras = cota_lojas.atrasadas(canal)
        masc_livres = cota_lojas.vagas_masculinas(out) if canal == "grupo" else None   # 02/01: 3 em 10, não por rodada
        if canal == "grupo" and n <= MIX_NOITE_MAX_RODADA:
            restos += _mais_da_meta(out, restos, (atras | cota_lojas.muito_atrasadas()) & set(cota_lojas.META_DIA), _pode_copia,
                                    lambda: _fila_normal(n + META_FUNDO, horas, so_com_link_curto, conferir_foto, canal,
                                                         META_FUNDO), masc_livres)
        out = cota_lojas.trava_na_fila(out, restos, n, cota_lojas.posts_24h(), _pode_copia,
                                       atrasadas=atras, masc_livres=masc_livres,
                                       # 19/11 15h08: no modo cópia esta trava é a que fica, e não tinha a 2ª vaga
                                       dobrar=cota_lojas.muito_atrasadas() if canal == "grupo" else None,
                                       # 27/11: loja sumida há 6 h+ (o ML na Black) fura também a meta
                                       sumidas_longas=cota_lojas.sumidas(canal) if canal == "grupo" else None,
                                       # 17/12: a maioria da rodada (n ≥ 2) fica com as cópias das referências
                                       copias_minimas=(n + 1) // 2 if n >= 2 else 0)
    except Exception as e:  # noqa: BLE001 — a trava nunca derruba a rodada
        print(f"trava de lojas (modo cópia): {type(e).__name__}: {str(e)[:120]}")
    return out


# 06/12 15h56 (Claude; dona 15h30 "só vai fazendo"; proposta 30-Planos/2026-12-06-grupo-cliques.md, mudança 1): desde
# 04/12 só 47 de 97 posts levaram a página /c/ que conta o clique. A página é criada ~10 min antes da rodada e o site
# só a põe no ar ~20 min depois (meli.la/1R62YVR: criada 14h53, post 15h05, no ar 15h12), então o post saía com o link
# direto e o clique ficava no escuro. Agora as ofertas cuja página JÁ está no ar vão para a frente da fila (ordem
# estável: ninguém sai da fila, e as regras de loja, tipo e pedido da dona seguem por cima). Desligar: False.
PREFERIR_C_NO_AR = True


def preferir_c_no_ar(cand: list[dict], tem_c=None) -> list[dict]:
    """Ordem estável: primeiro as ofertas com /c/ no ar para o link que o post levaria; depois as outras.
    Só leitura: olha no registro do link_contador a página feita para o id da oferta (gerar_paginas grava "oferta").
    Não chama link_afiliado aqui: ele encurta o link da Shopee (rede + grava shopee_links.json) para cada candidata."""
    if tem_c is None:
        try:
            from vendas.integracoes import link_contador
            if not link_contador.ligado():
                return cand
            no_ar = {str(v.get("oferta")) for v in link_contador.registro().values() if v.get("no_ar") and v.get("oferta")}
        except Exception:  # noqa: BLE001
            return cand

        def tem_c(o: dict) -> bool:
            return str(o.get("id")) in no_ar
    com, sem = [], []
    for o in cand:
        try:
            ok = bool(o.get("link_loja")) and tem_c(o)
        except Exception:  # noqa: BLE001
            ok = False
        (com if ok else sem).append(o)
    return com + sem


def _fila_normal(n: int = 5, horas: int = 30, so_com_link_curto: bool = True, conferir_foto: bool = True,
                 canal: str = "grupo", fundo: int = 0) -> list[dict]:
    """Próximas ofertas para o grupo: aprovadas, com link e foto, ainda não postadas; o melhor de cada tipo de produto
    (sem repetir tipo postado nas últimas 24 h) e variando categoria (sem 3 iguais seguidas).
    01/10 (dona): Shopee SEMPRE com link curto oficial → sem ele a oferta espera (so_com_link_curto)."""
    cand, recentes, amazon_ok = _candidatos(horas, so_com_link_curto, fundo=fundo)
    cand = dentro_do_teto_dia(cand)  # 09/10 (dona): Shein no máx. 1 POR DIA (TETO_FONTE_DIA)
    # 22/12 (rodada das 13h): a quarentena só era tirada no fim (_base_sem_quarentena). Uma cópia em quarentena entrou na
    # rodada de 3, a fila foi refeita com 8, a Amazon da vaga da meta ficou em 8º e o corte em 3 a jogou fora. Tirando
    # antes, a rodada já nasce do tamanho certo e a vaga da meta fica nela.
    cand = sem_quarentena(cand)
    if PREFERIR_C_NO_AR:
        cand = preferir_c_no_ar(cand)
    # 26/10: o filtro "só marca conhecida" fica em _candidatos (regras), para o estoque/ritmo também enxergarem
    # 05/10: a lista da revisora (nuvem._linhas_da_fila) só precisa do TEXTO — sem baixar e medir 40 fotos (prendia a
    # rodada do servidor). Quem posta continua conferindo a foto de cada uma.
    foto_ok = foto_boa if conferir_foto else (lambda o: True)
    # linha do grupo (usuário): beleza/cabelo/perfume primeiro → em cada 5 posts, 3 da linha principal e 2 das outras
    # (fitness, casa, bebê, moda, pet), sempre o de maior score de cada lado; sem 3 da mesma categoria seguidas
    out, ultimo = [], []
    # 08/10 (revisão: 105 posts SEGUIDOS da Shopee em 07/10): no máx. MAX_LOJA_SEGUIDA seguidos da mesma loja, contando
    # o fim da rodada anterior (últimos posts no banco); só passa disso se a fila só tiver essa loja
    antes = [loja_de(dict(r)) for r in db.consultar(
        "SELECT loja, link_loja, fonte FROM ofertas WHERE publicado_em IS NOT NULL ORDER BY publicado_em DESC "
        f"LIMIT {max(MAX_LOJA_SEGUIDA, LOJA_JANELA - 1)}") or []][::-1]
    lojas_cand = {loja_de(x) for x in cand}
    posts_dia: dict = {}  # 26/10: lojas com post nas últimas 24 h (rodízio, abaixo); 31/10: quantos posts cada uma
    for r in db.consultar(
            "SELECT loja, link_loja, fonte FROM ofertas WHERE publicado_em >= datetime('now', 'localtime', '-24 hours')") or []:
        posts_dia[loja_de(dict(r))] = posts_dia.get(loja_de(dict(r)), 0) + 1
    lojas_dia = set(posts_dia)
    # 08/10 noite (Beto 07/10: 22 perfumes seguidos na fila e 8 numa rodada): no máx. PERFUME_MAX_JANELA perfumes em
    # cada PERFUME_JANELA posts, contando o fim da rodada anterior. As vagas do TEMA do dia (ex.: "Quarta do Perfume",
    # pedido da dona em 07/10) e os pedidos da dona não têm esse teto — mas contam na janela
    perf_antes = [eh_perfume_post(dict(r)) for r in db.consultar(
        "SELECT titulo, grupo FROM ofertas WHERE publicado_em IS NOT NULL ORDER BY publicado_em DESC "
        f"LIMIT {PERFUME_JANELA - 1}") or []][::-1]

    def perfume_cabe(o: dict) -> bool:
        if not eh_perfume_post(o):
            return True
        seq = perf_antes + [eh_perfume_post(x) for x in out]
        return sum(seq[-(PERFUME_JANELA - 1):]) < PERFUME_MAX_JANELA

    def sem_rajada(lista: list, lojas_resto) -> list:
        seq = antes + [loja_de(x) for x in out]
        bons = [x for x in lista if loja_cabe(loja_de(x), seq)]
        if len(bons) == len(lista):
            return lista
        # só passa da regra se NENHUMA outra loja da fila cabe agora (o grupo não para)
        return bons if any(loja_cabe(lj, seq) for lj in set(lojas_resto)) else lista
    # 07/10: o que a dona pediu sai primeiro (1 tipo por rodada). 08/10 (Vitória: 33 do ML seguidos das 13h30 às 15h31,
    # todos pedidos) → no máx. metade da rodada é pedido e no máx. 1 por loja por rodada (o resto mistura)
    lojas_ped: dict = {}
    # 09/10 (dona: Océane ≤ R$ 90 "sempre dar um jeito de pôr", sem quebrar o mix 7/2/1): o pedido da Océane só entra
    # quando a próxima vaga do PADRAO_LINHA é de beleza ("B") — ocupa a vaga B, e o padrão segue igual
    pos_hoje = (db.consultar("SELECT COUNT(*) n FROM ofertas WHERE date(publicado_em) = date('now','localtime')")
                or [{"n": 0}])[0]["n"]
    for o in [x for x in cand if x.get("pedido_dona")]:
        # 18/11 19h23 (dona: "Os links q eu mando são prioridade p sair no grupo e devem passar na frente de todos"): o
        # link que ELA mandou ocupa a rodada inteira, sem o 1 por loja nem o 1 por tipo (os 7 links do ML de 11h10 saíam
        # 1 por hora). Bomba, referência e relâmpago (com "origem") seguem com metade da rodada e 1 por loja.
        dela = pedido_dela(o)
        if not dela and roupa_brega(o):
            # 20/11 12h48: cópia da referência não passa por cima da regra de roupa dela (blusa listrada às 12h21)
            cand.remove(o)
            continue
        if len(out) >= vagas_de_pedido(o, n):
            continue
        loja = (o.get("loja") or o.get("fonte") or "")[:20]
        if not dela and (lojas_ped.get(loja) or not sem_rajada([o], lojas_cand)):
            continue
        # 13/10: as vagas de beleza têm subtipo ("Bk" skincare, "Bp" perfume…) → a Océane (make) só ocupa "B" e "Bm"
        # 04/11: a vaga 2 virou "Mh" (masculino) — a reserva dela é "B" (RESERVA_H), e a Océane continua com as 2 vagas
        k_oce = (pos_hoje + len(out)) % len(PADRAO_LINHA)
        if o.get("fonte") in FONTES_SO_BELEZA and PADRAO_LINHA[k_oce] not in ("B", "Bm") and RESERVA_H.get(k_oce) != "B":
            continue
        if (dela or not tipo_na_rodada(o, out)) and foto_ok(o):
            lojas_ped[loja] = 1
            out.append(o)
            ultimo.append(o["grupo"])
        cand.remove(o)
    # o pedido que ficou de fora pelo limite espera a PRÓXIMA rodada (não entra por outra vaga nesta)
    cand = [x for x in cand if not x.get("pedido_dona")]
    # 30/09: 1 oferta de GRIFE abre cada rodada (o vídeo de divulgação promete "itens de marca por preço de verdade" no
    # grupo — tem que ser verdade quando a pessoa entra): a de maior desconto em reais, 'de' ≥ R$ 200, ≥ 25% off
    fresco = (datetime.now() - timedelta(hours=12)).isoformat(sep=" ", timespec="seconds")
    # 01/10: a vaga abre ~56 rodadas/dia e a grife inédita ACABAVA (sobrava 1) → grife ainda em promoção pode voltar
    # depois de 2 dias (quem entrou no grupo nesse meio tempo não viu; chegam só ~13 grifes boas por dia) e "de" a
    # partir de R$ 150
    # 08/10 (Beto: Laneige de 06/10 voltou em 08/10 por aqui) → só depois de REPETIR_DIAS, com preço fresco e "De" no post
    volta = (datetime.now() - timedelta(days=REPETIR_DIAS)).isoformat(sep=" ", timespec="seconds")
    from vendas import revisao_fila
    vet = revisao_fila.vetados()  # 06/10: a grife que VOLTA também respeita o veto (pelo produto)
    chaves_vet = revisao_fila.chaves_vetadas(vet)
    pub = publicados_recentes()
    pool = cand + [o for o in sem_repetidos(melhores(horas, LIMITE_CANDIDATOS)) if o["publicado_em"] and o["publicado_em"] < volta
                   and o["link_loja"] and o.get("foto") and chave_variedade(o) not in recentes
                   and not (so_com_link_curto and shopee_sem_curto(o)) and not barrada_na_hora(o)
                   and preco_fresco(o) and tem_de_no_post(o) and not ja_saiu(o, pub)
                   and not revisao_fila.vetada(o, vet, chaves_vet)]
    grife = [o for o in pool if LUXO.search(o["titulo"] or "") and (o.get("preco_antigo") or 0) >= 150
             and (o.get("desconto") or 0) >= 25 and not MASCULINO.search(o["titulo"] or "")
             and (o.get("atualizado_em") or "") >= fresco  # preço visto há pouco (grife muda rápido)
             and (not so_feminino_ligado() or no_perfil_feminino(o))
             and (not re.search(r"amazon\.com\.br|amzn\.to|link\.amazon", o["link_loja"], re.I) or (o.get("atualizado_em") or "") >= amazon_ok)]
    # 01/10 (dona: "segue o ritmo do grupo das mulheres", ~108/dia → 2 por rodada): o padrão de 10 vagas CONTINUA de uma
    # rodada para a outra (pelo nº de posts de hoje) — senão toda rodada começaria em "B, M" e nunca sairia variado,
    # masculino nem grife. A grife abre a rodada que começa um novo ciclo de 10 (com 10 por rodada: toda rodada).
    pos = (db.consultar("SELECT COUNT(*) n FROM ofertas WHERE date(publicado_em) = date('now','localtime')")
           or [{"n": 0}])[0]["n"]
    from vendas import datas
    tema = datas.tema_do_dia()  # 01/10 (dona): 2 dias temáticos por semana ("Quarta do Perfume") → 9 em 10 do tema
    vez_grife = (n >= len(PADRAO_LINHA) or pos % len(PADRAO_LINHA) < n) and not tema
    for top in sorted(sem_rajada([o for o in grife if perfume_cabe(o)], lojas_cand),
                      key=lambda o: (o["preco_antigo"] or 0) - o["preco"], reverse=True)[:8] if vez_grife else []:
        if top in cand:
            cand.remove(top)
        if foto_ok(top):  # 30/09 (dona): SEMPRE verificar a imagem antes de enviar
            out.append(top)
            ultimo.append(top["grupo"])
            break
    casa_bonita = lambda o: o["grupo"] == "casa" and bool(CASA_BONITA.search(o.get("titulo") or ""))  # noqa: E731
    filas = {"B": [o for o in cand if o["grupo"] in LINHA_PRINCIPAL], "M": [o for o in cand if o["grupo"] == "moda"],
             "C": [o for o in cand if casa_bonita(o)],  # 07/10: vaga de casa bonita
             "O": [o for o in cand if o["grupo"] not in LINHA_PRINCIPAL and o["grupo"] != "moda" and not casa_bonita(o)]}
    # 10/10 (dona: "preciso que você se pague"; agente de marketing local, fatos P7/P8/C5): entre ofertas que JÁ passaram
    # em todas as regras, sai primeiro a que paga mais comissão (faixa_comissao) — 91 das 206 da fila pagavam ≥ 10% e
    # saíam misturadas com as de 3%. O que os grupos de referência postaram continua na frente (dona, 04/10).
    try:
        from vendas import referencia
        frente = referencia.na_frente()
    except Exception:  # noqa: BLE001
        frente = set()
    if datas.chegando():  # data grande chegando (Dia das Crianças, Natal…): o que é ligado a ela sobe na fila
        for f in filas.values():
            f.sort(key=lambda o: (o.get("score") or 0) + datas.bonus(o) + PONTOS_FAIXA_COMISSAO * faixa_comissao(o),
                   reverse=True)
            f.sort(key=lambda o: (-gosto_dona.nivel(o), not marca_conhecida(o)))  # 15/12: gosto dela antes da marca
    else:
        # 13/10 (dona: "não vi CeraVe… nada de marca conhecida, só Océane e às vezes uma marca ou outra" — 827 das
        # 1.057 aprovadas não tinham marca conhecida e saíam misturadas): marca conhecida sai ANTES da sem marca;
        # dentro de cada lado, a comissão maior
        for f in filas.values():  # ordenação estável: dentro da mesma faixa vale a ordem de antes (pontuação)
            # 04/11: dentro da mesma faixa, quem rende mais R$ por venda (preço x %) sai antes (3 degraus: 30, 15)
            f.sort(key=lambda o: chave_ordem_fila(o, frente))  # 15/12: o gosto da dona entra depois das referências
    # 01/10 (Marcos): 1 lojista da Shopee fez 27% dos posts (todos com ~70% "de" fixo) → no máx. 1 por rodada
    por_vendedor = {vendedor(o): 1 for o in out if vendedor(o)}
    # 01/10 (Mila): com 3 por rodada, "1 por rodada" ainda deu 33% de um lojista → 1 por lojista a cada 10 posts
    for r in db.consultar("SELECT link_loja FROM ofertas WHERE publicado_em >= datetime('now','localtime','-4 hours') "
                          "ORDER BY publicado_em DESC LIMIT 9") or []:
        if vendedor(dict(r)):
            por_vendedor[vendedor(dict(r))] = 1
    tentativas = 0
    if tema:
        k = datas.vagas_do_tema(pos, len(out), n, int(tema.get("em_10", datas.FOCO)))
        for o in sorted((o for o in cand if datas.casa(o, tema)),
                        key=lambda o: (o.get("score") or 0) + datas.bonus(o), reverse=True):
            if k <= 0 or tentativas > n * 10:
                break
            if por_vendedor.get(vendedor(o)) or tipo_na_rodada(o, out) or not sem_rajada([o], lojas_cand):
                continue
            tentativas += 1
            for f in filas.values():
                if o in f:
                    f.remove(o)
            if foto_ok(o):
                out.append(o)
                ultimo.append(o["grupo"])
                k -= 1
                if vendedor(o):
                    por_vendedor[vendedor(o)] = 1
    moda_hoje: dict = {}  # 09/10: tipos de moda que já saíram hoje (a vaga "Mv" prefere o que menos saiu)
    for r in db.consultar("SELECT titulo, grupo FROM ofertas WHERE date(publicado_em) = date('now','localtime')") or []:
        if dict(r).get("grupo") == "moda":
            tp = tipo_moda(dict(r).get("titulo") or "")
            moda_hoje[tp] = moda_hoje.get(tp, 0) + 1
    # 26/10 noite: loja sem post há 24 h com oferta válida na fila ganha 1 vaga na rodada ANTES do padrão de vagas — o
    # subtipo da vaga ("Bk", "Mb"…) vinha antes do rodízio e a Magalu (protetor/hidratante) nunca acertava a vaga
    # 31/10 (dona: "Mercado Livre, Amazon, Magalu, não vejo… nunca mais"): a vaga vale também para a loja com POUCOS
    # posts em 24 h (< LOJA_FARTA_24H), não só para a de zero — 1 post da Amazon no dia já tirava a vaga dela. A de
    # menos posts vai primeiro.
    paradas = [x for k in ("B", "M", "C", "O") for x in filas[k]
               if posts_dia.get(loja_de(x), 0) < LOJA_FARTA_24H and all(loja_de(y) != loja_de(x) for y in out)
               and not eh_masculino(x)
               and not por_vendedor.get(vendedor(x)) and not tipo_na_rodada(x, out) and perfume_cabe(x)]
    for o in sorted(paradas, key=lambda x: (posts_dia.get(loja_de(x), 0) > 0, x["id"] not in frente,
                                            not marca_conhecida(x), posts_dia.get(loja_de(x), 0)))[:6] if len(out) < n else []:
        for f in filas.values():
            if o in f:
                f.remove(o)
        tentativas += 1
        if foto_ok(o):
            out.append(o)
            ultimo.append(o["grupo"])
            break
    inicio = (pos + len(out)) % len(PADRAO_LINHA)
    for k_vaga in range(inicio, inicio + len(PADRAO_LINHA) * (n // len(PADRAO_LINHA) + 13)):
        if len(out) >= n or not any(filas.values()) or tentativas > n * 10:
            break
        vez = PADRAO_LINHA[k_vaga % len(PADRAO_LINHA)]
        # 04/11: sem masculino na fila, a vaga "h" volta a ser a vaga feminina que ocupava antes (RESERVA_H) → sem
        # homem, o mix é o 6/3/1 de antes
        if vez.endswith("h") and not any(eh_masculino(x) for x in filas[vez[0]]):
            vez = RESERVA_H[k_vaga % len(PADRAO_LINHA)]
        fila = filas[vez[0]] or next((filas[k] for k in ("B", "M", "C", "O") if filas[k]), [])

        def _livres(f: list, variar: bool = True) -> list:
            lv = [x for x in f if not (variar and len(ultimo) >= 2 and ultimo[-1] == ultimo[-2] == x["grupo"])
                  and not por_vendedor.get(vendedor(x)) and not tipo_na_rodada(x, out)]
            return sem_rajada(lv, (loja_de(y) for g in filas.values() for y in g))  # 08/10: 4º seguido da loja, não
        livres = _livres(fila)
        # 08/10 noite: teto de perfume — se a vaga só tem perfume e o teto encheu, vai o próximo NÃO perfume desta fila
        # ou de outra (se preciso, um 3º seguido da mesma categoria — beleza é a linha do grupo); só passa do teto se não
        # sobrar nada que não seja perfume ou se a rodada ainda não tem nenhum post (o grupo não para)
        cabem = [x for x in livres if perfume_cabe(x)]
        if livres and not cabem:
            for k, variar in [(k, v) for v in (True, False) for k in ("B", "M", "C", "O")]:
                if alt := [x for x in _livres(filas[k], variar) if perfume_cabe(x)]:
                    fila, cabem = filas[k], alt
                    break
            else:
                if not out or all(eh_perfume_post(y) for g in filas.values() for y in g):
                    cabem = livres
        livres = cabem
        # 01/10 (dona): "tem que ter coisas masculinas também" → vagas "h" preferem produto masculino; as outras, não
        quer_h = vez.endswith("h")

        def _pref(x: dict, vez: str = vez) -> int:
            """09/10: "Mb" quer bolsa, "Ms" sapato, "Mv" o tipo de moda que menos saiu hoje (varia bolsa/sapato/
            acessório/pijama); as outras vagas não têm preferência. 13/10: "Ma" quer acessório (pulseira, brinco,
            colar, óculos…) e as vagas de beleza têm subtipo — "Bm" make, "Bk" skincare, "Bp" perfume, "Bc" cabelo,
            "Bo" corpo/unha/outros (tipo_linha); "B" sozinho pega a melhor da fila."""
            if vez.startswith("B") and len(vez) == 2:
                return int(x.get("grupo") not in LINHA_PRINCIPAL or tipo_linha(x) != vez[1])
            if not vez.startswith("M") or x.get("grupo") != "moda":
                return 0
            tp = tipo_moda(x.get("titulo") or "")
            if vez.endswith("b"):
                return int(tp != "bolsa")
            if vez.endswith("a"):
                return int(tp != "acessorio")
            if vez.endswith("s"):
                return int(tp != "sapato")
            if vez.endswith("r"):
                return int(tp != "roupa")
            if vez.endswith("v"):
                return moda_hoje.get(tp, 0) + sum(tipo_moda(y.get("titulo") or "") == tp for y in out
                                                  if y.get("grupo") == "moda")
            return 0
        # 16/10 (dona: "você não está mandando coisa de outras lojas" — 15/10 saíram 150 Shopee e 64 ML contra 11
        # Amazon e 4 Magalu; Shopee/ML enchiam todas as vagas porque a fila só olhava referência, marca e comissão):
        # entre as de mesma preferência (referência na frente, marca conhecida antes), sai primeiro a LOJA que menos
        # apareceu nos últimos LOJA_RODIZIO_JANELA posts — Amazon/Magalu/Océane entram assim que têm oferta válida
        seq_lojas = (antes + [loja_de(y) for y in out])[-LOJA_RODIZIO_JANELA:]

        # 26/10 noite (dona: "variedade de lugares… você não pode deixar falhar"): Magalu com 4 ofertas válidas e 7 dias
        # sem post — as "referências" da frente ganhavam sempre do rodízio. Loja sem post há 24 h passa na frente.
        def _rodizio(x: dict) -> tuple:
            parada = loja_de(x) not in lojas_dia and all(loja_de(y) != loja_de(x) for y in out)
            # 31/10 (dona: "nos outros grupos a maioria é Amazon, Magalu… só tem Shopee"): loja que já passou de
            # LOJA_FARTA_24H posts em 24 h perde para a que teve poucos, mesmo com referência/marca
            farta = posts_dia.get(loja_de(x), 0) >= LOJA_FARTA_24H
            return (not parada, farta, x["id"] not in frente, not marca_conhecida(x), seq_lojas.count(loja_de(x)))
        # 01/10 (Marcos): foto ruim no 1º da fila PERDIA a vaga (o "variado" sumia) → tenta o próximo da mesma vaga
        # 04/11 (dona: masculino "3" em 10): vaga que não é "h" NUNCA leva masculino (espera a vaga dele)
        for o in sorted([x for x in livres if quer_h or not eh_masculino(x)],
                        key=lambda x: (eh_masculino(x) != quer_h, _pref(x), *_rodizio(x)))[:6]:
            fila.remove(o)
            tentativas += 1
            if foto_ok(o):  # foto pequena/borrada de origem → não vai pro grupo (fica pro site, que usa miniatura)
                out.append(o)
                ultimo.append(o["grupo"])
                if vendedor(o):
                    por_vendedor[vendedor(o)] = 1
                break
    if not out and n > 0:
        # 09/10 noite (dona: o grupo NUNCA fica 45 min sem post): rodada com oferta na fila e NENHUMA vaga preenchida só
        # por regra de ESPAÇAMENTO (lojista 1 a cada 10 posts, 3ª seguida da categoria, 4ª seguida da loja, teto de
        # perfume) — em 09/10, 20h45–21h15, "estoque 5 → 0 postadas de 0". Vai a melhor que sobrou com foto boa; as
        # regras da OFERTA (foto, veto, "De", nicho, preço fresco) já foram todas aplicadas em _candidatos.
        for o in dentro_do_teto_dia([x for k in ("B", "M", "C", "O") for x in filas[k]])[:12]:
            if foto_ok(o):
                out.append(o)
                break

    # 04/11 (dona: "um sistema que não vai te deixar errar mais"): TRAVA do mix — a rodada não fecha só com uma loja
    # quando outra tem oferta boa na fila (a que menos postou em 24 h entra; mesmo gênero masculino/feminino da vaga)
    def _motivo_trava(o: dict, atual: list) -> str:
        """21/11 13h42 (Claude): o porquê de a oferta não entrar na rodada ("" = entra). Antes o log da loja da meta
        dizia só "barradas pela regra da rodada (tipo/foto/teto)" e a conferência tinha de adivinhar qual."""
        if por_vendedor.get(vendedor(o)):
            return "vendedor repetido"
        if marca_na_rodada(o, atual):
            return "marca já na rodada"
        if tipo_na_rodada(o, atual):
            return "tipo já na rodada"
        if not loja_cabe(loja_de(o), antes + [loja_de(x) for x in atual]):
            return "loja seguida demais"
        if eh_perfume_post(o) and sum((perf_antes + [eh_perfume_post(x) for x in atual])[-(PERFUME_JANELA - 1):]) >= PERFUME_MAX_JANELA:
            return "perfume demais"
        if not dentro_do_teto_dia([o]):
            return "teto do dia"
        if not foto_ok(o):
            return "foto"
        return ""

    def _pode_trava(o: dict, atual: list) -> bool:
        return not _motivo_trava(o, atual)
    _pode_trava.motivo = _motivo_trava  # lido por cota_lojas.trava_na_fila só para o log
    try:
        from vendas import cota_lojas
        restos = [x for k in ("B", "M", "C", "O") for x in filas[k]]
        atras = cota_lojas.atrasadas(canal)
        masc_livres = cota_lojas.vagas_masculinas(out) if canal == "grupo" else None   # 02/01: 3 em 10, não por rodada
        if canal == "grupo" and n <= MIX_NOITE_MAX_RODADA and not fundo:
            # 22/12 13h: a leitura mais funda da loja da meta só existia no modo cópia. Aqui a fila já vem cortada em
            # RESGATE_META por loja (2 perfumes): se nenhuma coube, lê as próximas dela, com as mesmas regras.
            restos += _mais_da_meta(out, restos, (atras | cota_lojas.muito_atrasadas()) & set(cota_lojas.META_DIA),
                                    _pode_trava, lambda: _fundo_da_meta(horas, so_com_link_curto), masc_livres)
        out = cota_lojas.trava_na_fila(out, restos, n, posts_dia, _pode_trava,
                                       atrasadas=atras, masc_livres=masc_livres,
                                       dobrar=cota_lojas.muito_atrasadas() if canal == "grupo" else None,
                                       sumidas_longas=cota_lojas.sumidas(canal) if canal == "grupo" else None)
    except Exception as e:  # noqa: BLE001 — a trava nunca derruba a rodada
        print(f"trava de lojas: {type(e).__name__}: {str(e)[:120]}")
    if tema and datas.noite_tematica():
        try:
            def _pode_tema(o: dict, atual: list) -> bool:
                return (not por_vendedor.get(vendedor(o)) and not tipo_na_rodada(o, atual)
                        and bool(dentro_do_teto_dia([o])) and bool(foto_ok(o)))
            out = tema_na_vaga_da_loja(out, cand, tema, _pode_tema, protegidos=frente,
                                       maximo=datas.vagas_do_tema(pos, 0, len(out), int(tema.get("em_10", datas.FOCO))))
        except Exception as e:  # noqa: BLE001 — o tema nunca derruba a rodada
            print(f"tema na vaga da loja: {type(e).__name__}: {str(e)[:120]}")
    return dentro_do_teto_dia(out)  # 09/10: guarda final (a grife/pool não pode furar o teto da Shein)


def tema_na_vaga_da_loja(out: list[dict], candidatos: list[dict], tema: dict, pode, protegidos=frozenset(),
                         maximo: int | None = None) -> list[dict]:
    """20/11 03h50 (medido no servidor: o Especial de Natal das 18h, pedido dela em 30/10, abria a noite com a chamada
    e a arte, mas nenhuma oferta da busca de Natal saía desde 13/11; na fila das 19h havia 9, todas da Shopee, e a regra
    de não repetir loja seguida, mais a cota por loja, barravam as 9 no bloco do tema). Sem mudar o mix: troca a oferta
    comum de uma loja pela do tema da MESMA loja, na mesma posição — quantas por loja e a ordem das lojas ficam iguais.
    Pedido da dona, link dela e o que os grupos de referência postaram (`protegidos`) nunca saem. `pode(o, atual)`."""
    from vendas import datas as _dt
    ja = sum(1 for x in out if _dt.casa(x, tema))
    vagas = (maximo if maximo is not None else len(out)) - ja
    if vagas <= 0:
        return out
    ids = {x.get("id") for x in out}
    do_tema = sorted((o for o in candidatos if o.get("id") not in ids and _dt.casa(o, tema) and not o.get("pedido_dona")),
                     key=lambda o: (o.get("score") or 0) + _dt.bonus(o), reverse=True)
    novo = list(out)
    for i in range(len(novo) - 1, -1, -1):          # de trás para a frente: a 1ª da rodada (a melhor) fica
        if vagas <= 0 or not do_tema:
            break
        x = novo[i]
        if x.get("pedido_dona") or x.get("id") in protegidos or _dt.casa(x, tema):
            continue
        resto = novo[:i] + novo[i + 1:]
        o = next((o for o in do_tema if loja_de(o) == loja_de(x) and pode(o, resto)), None)
        if o is None:
            continue
        novo[i] = o
        do_tema.remove(o)
        vagas -= 1
    return novo


# 09/10 (dona: "vamos pôr poucas coisas deles" → "Shein é 1 por DIA no grupo, só isso"): teto RÍGIDO de posts por dia de
# uma fonte, contando o que já saiu hoje (publicado_em) — vale para todas as vagas, pedido da dona e grife inclusive
# 13/10 (dona: "só Océane e às vezes uma marca ou outra… precisamos mudar isso" — eram 12 a 20 por dia, 32% dos posts
# da manhã de 13/10): Océane no máx. 6 por dia
TETO_FONTE_DIA = {"lomadee_shein": 1, "oceane_afiliados": 6}


def postadas_hoje_fonte(fonte: str) -> int:
    r = db.consultar("SELECT COUNT(*) n FROM ofertas WHERE fonte = ? AND date(publicado_em) = date('now','localtime')",
                     (fonte,))
    return (r or [{"n": 0}])[0]["n"]


def dentro_do_teto_dia(lista: list[dict]) -> list[dict]:
    """Tira da lista o que passaria do TETO_FONTE_DIA (mantém a ordem; da fonte com teto fica só a 1ª que ainda cabe)."""
    sobra = {f: t - postadas_hoje_fonte(f) for f, t in TETO_FONTE_DIA.items()}
    out = []
    for o in lista:
        f = o.get("fonte")
        if f in sobra:
            if sobra[f] <= 0:
                continue
            sobra[f] -= 1
        out.append(o)
    return out


MAX_LOJA_SEGUIDA = 3  # 08/10 (revisão: 105 da Shopee seguidos em 07/10) — ver fila_posts
# 08/10 noite (Beto: 22 perfumes seguidos e 8 numa rodada): a linha padrão (PADRAO_LINHA) é beleza variada — perfume no
# máx. 2 em cada 10 posts (fora as vagas do tema do dia e os pedidos da dona)
PERFUME_JANELA, PERFUME_MAX_JANELA = 10, 3  # 26/10 (dona: "permita mais réplica de perfume", tipo Brand Collection): 2 → 3


def eh_perfume_post(o: dict) -> bool:
    """Perfume de gente (para o teto da fila): categoria perfume ou título de perfume — perfume capilar não conta."""
    t = o.get("titulo") or ""
    return eh_perfume(t, o.get("grupo")) and not re.search(r"(?i)capilar|cabelos?\b|\bhair\b", t)
# 08/10 (Beto: 3 Océane em 5 posts, 2 coladas): loja que NÃO é marketplace (Océane, Época, Doce Beleza, Netshoes…) sai
# espaçada — nunca 2 seguidas e no máx. LOJA_MAX_JANELA em cada LOJA_JANELA posts. Marketplace segue MAX_LOJA_SEGUIDA.
# 13/10 (dona: "só Océane"): 2 em cada 5 ainda parecia "só ela" → no máx. 1 em cada 8 posts
LOJA_JANELA, LOJA_MAX_JANELA = 8, 1
MARKETPLACES = ("shopee", "mercadolivre", "amazon", "magalu")
# 13/10 (Claude, depois de "só Océane" e "nunca vejo ML nem Amazon" da dona): Amazon relida saiu 8 em 12 posts
# (14h31–15h03) e a Shopee foi 53 de 72 em 12/10 → nenhum marketplace passa da metade de cada MKT_JANELA posts
MKT_JANELA, MKT_MAX_JANELA = 8, 4
LOJA_RODIZIO_JANELA = 10  # 16/10: rodízio de lojas na vaga (ver fila_posts)
# 31/10: loja com mais que isso de posts em 24 h (a Shopee faz ~80/dia) cede a vaga a ML/Amazon/Magalu/Océane que
# tenham oferta válida — no desempate do tipo (variar) e no rodízio da vaga (fila_posts)
LOJA_FARTA_24H = 25


def loja_cabe(loja: str, seq: list[str]) -> bool:
    """A próxima oferta da `loja` pode sair depois da sequência de lojas `seq` (a mais recente no fim)?"""
    if loja in MARKETPLACES:
        ult = seq[-MAX_LOJA_SEGUIDA:]
        return (not (len(ult) >= MAX_LOJA_SEGUIDA and all(lj == loja for lj in ult))
                and seq[-(MKT_JANELA - 1):].count(loja) < MKT_MAX_JANELA)
    return not seq or (seq[-1] != loja and seq[-(LOJA_JANELA - 1):].count(loja) < LOJA_MAX_JANELA)
_REDES = (("shopee", re.compile(r"shopee|shope\.ee", re.I)),
          ("mercadolivre", re.compile(r"mercado ?livre|mercadoli(?:vre|bre)\.com|meli\.la", re.I)),
          ("amazon", re.compile(r"amazon|amzn\.", re.I)),
          ("magalu", re.compile(r"magalu|magazine ?luiza|magazineluiza", re.I)))


@functools.lru_cache(maxsize=50000)
def _loja_nome(loja: str, link: str, fonte: str) -> str:
    for alvo in (loja, link):
        for nome, rx in _REDES:
            if rx.search(alvo):
                return nome
    return re.sub(r"\W+", "", loja.lower()) or fonte or "?"


def loja_de(o: dict) -> str:
    """08/10: loja da oferta — 'shopee', 'mercadolivre', 'amazon', 'magalu' ou o nome da loja (Promobit: Netshoes…)."""
    return _loja_nome(o.get("loja") or "", o.get("link_loja") or "", o.get("fonte") or "")


def vendedor(o: dict) -> str:
    """Lojista da Shopee pelo link do produto (shopee.com.br/product/<loja>/<item> ou …-i.<loja>.<item>)."""
    m = re.search(r"shopee\.com\.br/(?:product/)?(\d+)/\d+|-i\.(\d+)\.\d+", o.get("link_loja") or "")
    return f"shopee:{m.group(1) or m.group(2)}" if m else ""


FOTO_MIN_PEDIDO = 300  # 27/10: pedido da dona abaixo de 600 px não é barrado — o envio amplia (ver foto_boa)
FOTO_MIN_PX = 600  # maior lado da foto que vai pro grupo (a Promobit guarda 200–300 px → esticada fica borrada)
_FOTO_PX_ARQ = config.DADOS / "achadinhos" / "foto_px.json"


def foto_px(url: str) -> int:
    """Maior lado, em px, da MELHOR versão disponível da foto (cache em dados/achadinhos/foto_px.json)."""
    try:
        cache = json.loads(_FOTO_PX_ARQ.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        cache = {}
    if url in cache:
        return cache[url]
    import io

    from PIL import Image

    from vendas.integracoes.whatsapp import foto_grande
    px = 0
    for u in dict.fromkeys((foto_grande(url), url)):
        try:
            r = httpx.get(u, timeout=20, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code == 200:
                px = max(px, max(Image.open(io.BytesIO(r.content)).size))
        except Exception:  # noqa: BLE001 — foto que não abre = ruim
            pass
    cache[url] = px
    if len(cache) > 5000:
        cache = dict(list(cache.items())[-4000:])
    _FOTO_PX_ARQ.parent.mkdir(parents=True, exist_ok=True)
    _FOTO_PX_ARQ.write_text(json.dumps(cache), encoding="utf-8")
    return px


# 22/11 15h40 (dona, com o print do 212 VIP Black pixelado no grupo: "Q qualidade é wssa"): a foto da Época tinha
# 800x800, mas era uma imagem de ~60 px esticada em blocos; o foto_px mede só o tamanho. Medida da nitidez: na grade
# de blocos que melhor encaixa (6 a 24 px), a variação DENTRO dos blocos de borda dividida pelo salto ENTRE eles.
# Foto esticada em blocos ≈ 0 (0,025 no 212); fotos boas de hoje (Amazon, Shopee, ML, Época, Océane) de 0,198 a 0,485.
FOTO_BLOCOS_MAX = 0.08
_FOTO_NITIDA_ARQ = config.DADOS / "achadinhos" / "foto_nitida.json"


def razao_blocos(img) -> float:
    """Menor razão (variação dentro do bloco / salto entre blocos) nos blocos de borda; ~0 = imagem pequena esticada."""
    import numpy as np
    im = img.convert("L")
    if max(im.size) > 800:
        k = 800 / max(im.size)
        im = im.resize((max(1, int(im.size[0] * k)), max(1, int(im.size[1] * k))))
    a = np.asarray(im, dtype=float)
    ys, xs = np.where(a < 235)   # só a área do produto (o fundo branco não diz nada e pesa a conta)
    if len(ys) > 100:
        a = a[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    melhor = 9.0
    for s in range(6, 25):
        passo = max(1, s // 6)
        for oy in range(0, s, passo):
            for ox in range(0, s, passo):
                b = a[oy:, ox:]
                h, w = (b.shape[0] // s) * s, (b.shape[1] // s) * s
                if h < 4 * s or w < 4 * s:
                    continue
                g = b[:h, :w].reshape(h // s, s, w // s, s)
                dentro, media = g.std(axis=(1, 3)), g.mean(axis=(1, 3))
                salto = np.zeros_like(media)
                salto[:, 1:] = np.maximum(salto[:, 1:], np.abs(np.diff(media, axis=1)))
                salto[1:, :] = np.maximum(salto[1:, :], np.abs(np.diff(media, axis=0)))
                borda = salto > 20
                if borda.sum() < 20:
                    continue
                melhor = min(melhor, float(np.median(dentro[borda]) / np.median(salto[borda])))
    return melhor


def foto_nitida(url: str) -> bool:
    """False só quando a foto é uma imagem pequena esticada em blocos (cache em dados/achadinhos/foto_nitida.json).
    Foto que não baixa fica como True aqui: quem barra foto que não abre é o foto_px (0 px)."""
    try:
        cache = json.loads(_FOTO_NITIDA_ARQ.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        cache = {}
    if url in cache:
        return cache[url]
    import io

    from PIL import Image

    from vendas.integracoes.whatsapp import foto_grande
    nitida, medida = True, False
    for u in dict.fromkeys((foto_grande(url), url)):
        try:
            r = httpx.get(u, timeout=20, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code == 200:
                medida = True
                nitida = razao_blocos(Image.open(io.BytesIO(r.content))) > FOTO_BLOCOS_MAX
                break
        except Exception:  # noqa: BLE001
            pass
    if not medida:
        return True  # sem resposta agora: não guarda, mede de novo na próxima
    cache[url] = nitida
    if len(cache) > 5000:
        cache = dict(list(cache.items())[-4000:])
    _FOTO_NITIDA_ARQ.parent.mkdir(parents=True, exist_ok=True)
    _FOTO_NITIDA_ARQ.write_text(json.dumps(cache), encoding="utf-8")
    return nitida


# 05/10 (Mila, 02/10: "grife 0 de 106" — Beauty Box/Sephora vinham da Promobit com foto de 400 px e a vaga se perdia):
# a foto grande vem da própria página do produto (og:image), 1 vez por link (cache em foto_loja.json)
LOJAS_FOTO = re.compile(r"(beautybox|sephora|epocacosmeticos|belezanaweb|boticario|natura|eudora|quemdisseberenice)"
                        r"\.com\.br", re.I)
_FOTO_LOJA_ARQ = config.DADOS / "achadinhos" / "foto_loja.json"
_OG_IMAGE = (re.compile(r"""<meta[^>]+property=["']og:image(?::secure_url)?["'][^>]*content=["']([^"']+)""", re.I),
             re.compile(r"""<meta[^>]+content=["']([^"']+)["'][^>]*property=["']og:image["']""", re.I))


def foto_da_loja(link: str) -> str | None:
    """Foto principal (og:image) da página do produto na loja; None se não achar. Cache por link."""
    try:
        cache = json.loads(_FOTO_LOJA_ARQ.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        cache = {}
    if link not in cache:
        url = ""
        try:
            html = httpx.get(link, timeout=10, follow_redirects=True, headers=UA).text
            m = next((m for rx in _OG_IMAGE if (m := rx.search(html))), None)
            url = m.group(1).replace("&amp;", "&") if m and m.group(1).startswith("https://") else ""
        except Exception:  # noqa: BLE001 — loja fora do ar = fica com a foto que tinha
            pass
        cache[link] = url
        if len(cache) > 3000:
            cache = dict(list(cache.items())[-2500:])
        _FOTO_LOJA_ARQ.parent.mkdir(parents=True, exist_ok=True)
        _FOTO_LOJA_ARQ.write_text(json.dumps(cache), encoding="utf-8")
    return cache[link] or None


def foto_boa(o: dict) -> bool:
    """30/09 (dona: "sempre que for enviar a imagem, verifique"): só vai pro grupo foto com ≥ FOTO_MIN_PX de verdade.
    Oferta da Promobit que aponta pro ML: usa a foto em alta da coleta do ML do MESMO anúncio, se tivermos.
    05/10: Promobit → Beauty Box/Sephora/Época…: tenta a foto grande da página do produto."""
    f = o.get("foto") or ""
    # 05/10 (dona: "não é pra ficar barrando — corrija e mande"): CORRIGE trocando pela foto REAL grande do mesmo
    # produto — a da coleta do ML/Amazon (mesmo MLB/ASIN) ou a da página da loja (Beauty Box, Natura, Beleza na Web…)
    if "promobit.com.br" in f and (alt := foto_do_mesmo_produto(o)) and foto_px(alt) >= FOTO_MIN_PX:
        o["foto"] = f = alt
    if "promobit.com.br" in f and LOJAS_FOTO.search(o.get("link_loja") or "") and foto_px(f) < FOTO_MIN_PX:
        alt = foto_da_loja(o["link_loja"])
        if alt and foto_px(alt) >= FOTO_MIN_PX:
            o["foto"] = f = alt
    if f and not f.startswith("http") and Path(f).exists() and _AMPLIADAS not in Path(f).parents:
        return True  # arquivo nosso já pronto (kit da loja etc.)
    # 07/10 (verificador do servidor 68%: 7 fotos de 400 px da Promobit e 1 de 442 px da Shopee saíram entre 18h e 21h,
    # com a fila curta): só foto REAL com ≥ 600 px — sem foto boa do mesmo produto, a oferta é PULADA (a ampliação de
    # 05/10 esticava 400 px para 900 e ia borrada; ampliar_foto ficou fora do grupo)
    # 27/10 (dona: "quando tiver coisa baixa dos pixels do mínimo, você resolve aí e posta do mesmo jeito"): pedido
    # DELA com foto real entre FOTO_MIN_PEDIDO e 600 px vai — o envio (whatsapp._quadro_nitido) amplia com nitidez e
    # centraliza no quadro branco 1080×1080
    return (bool(f) and foto_px(f) >= foto_min_de(o)
            and (not f.startswith("http") or foto_nitida(f)))


def foto_min_de(o: dict) -> int:
    """29/11 12h21 (Claude; verificador do servidor: Boca Rosa das 12h04 com foto de 542 px): a folga de 27/10 (300 px,
    ampliada no envio) é para pedido DELA. Desde 17/11 os pedidos que o robô tira das referências, bombas e relâmpagos
    (bombas.py grava no mesmo pedidos_dona.json, com "origem") ganhavam a mesma folga sem ela ter pedido. Esses voltam
    ao mínimo do grupo (600 px)."""
    if o.get("_copia"):  # 30/12 (dona 21/12: "copia de um grupo, copia tudo. Só muda o nosso link"): o envio amplia
        return FOTO_MIN_PEDIDO
    return FOTO_MIN_PEDIDO if o.get("pedido_dona") and not o.get("pedido_origem") else FOTO_MIN_PX


def foto_do_mesmo_produto(o: dict, fotos: dict | None = None) -> str | None:
    """07/10: foto do MESMO produto (mesmo MLB do ML ou ASIN da Amazon) já coletada por outra fonte do radar — a
    Promobit guarda ~400 px; a coleta do ML/Amazon tem a foto grande. Só olha o banco (nada de internet).
    `fotos` = {id: foto} já lido (fotos_de_outras_fontes) para muitas ofertas de uma vez."""
    from vendas.revisao_fila import chave_item
    c = chave_item("", o.get("link_loja")) or ""
    pre, _, num = c.partition(":")
    alvo = {"mlb": f"mlaf:MLB{num}", "amz": f"amzref:{num}"}.get(pre)
    if not alvo or alvo == o.get("id"):
        return None
    if fotos is not None:
        return fotos.get(alvo)
    r = db.consultar("SELECT foto FROM ofertas WHERE id = ? AND foto LIKE 'http%'", (alvo,))
    return r[0]["foto"] if r else None


def fotos_de_outras_fontes() -> dict:
    """{id: foto} das coletas do ML e da Amazon (para foto_do_mesmo_produto em lote)."""
    return {r["id"]: r["foto"] for r in db.consultar(
        "SELECT id, foto FROM ofertas WHERE (id LIKE 'mlaf:%' OR id LIKE 'amzref:%') AND foto LIKE 'http%'")}


_AMPLIADAS = config.DADOS / "achadinhos" / "fotos_ampliadas"


def ampliar_foto(url: str, alvo: int = 900, minimo: int = 280) -> str | None:
    """Foto real pequena (≥ `minimo` px) → mesma foto ampliada para `alvo` px (LANCZOS + nitidez leve), em quadrado
    branco se não for quadrada. Devolve o caminho do arquivo (dentro do projeto, aceito pelo postar) ou None."""
    import hashlib
    import io

    from PIL import Image, ImageFilter
    destino = _AMPLIADAS / (hashlib.sha1(url.encode()).hexdigest()[:16] + ".jpg")
    if destino.exists():
        return str(destino)
    try:
        r = httpx.get(url, timeout=20, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})
        im = Image.open(io.BytesIO(r.content)).convert("RGB")
    except Exception:  # noqa: BLE001
        return None
    if max(im.size) < minimo:
        return None
    esc = alvo / max(im.size)
    im = im.resize((round(im.width * esc), round(im.height * esc)), Image.LANCZOS)
    im = im.filter(ImageFilter.UnsharpMask(radius=1.6, percent=60, threshold=2))
    tela = Image.new("RGB", (alvo, alvo), "white")
    tela.paste(im, ((alvo - im.width) // 2, (alvo - im.height) // 2))
    _AMPLIADAS.mkdir(parents=True, exist_ok=True)
    tela.save(destino, quality=92)
    return str(destino)


LINHA_PRINCIPAL = ("beleza", "cabelo", "perfume")
FONTES_SO_BELEZA = ("oceane_afiliados",)  # 08/10: o grupo da oferta não sai da linha de beleza no reavaliar()
# 08/10: Océane é coletada 1×/dia (de manhã, integracoes/oceane.py) e a marca exige preço oficial → preço visto há até
# 14 h (a coleta das 9h vale até as 23h, o fim do grupo; a de ontem não sai hoje)
OCEANE_VALIDADE_H = 14
# 01/10 (dona + estudo do "Ofertas Entre Mulheres": ~58% beleza / 31% moda / 11% resto) → em cada 10: 6 beleza, 3 moda,
# 1 variado (casa, pet, esporte, infantil, eletrônicos); + a grife que abre a rodada = ~70% beleza
# 01/10 (dona): também público MASCULINO → 2 das 10 vagas ("Bh" beleza, "Mh" moda) preferem produto masculino
# 05/10 (dona: "vamos focar: achadinhos de BELEZA — dermo, make, skincare, cabelo, perfume, bolsa e acessório de luxo;
# tirar brinquedo e o resto"): sem vaga de variado nem de masculino → 8 beleza/cabelo/perfume + 2 bolsa/joia
# 07/10 (dona: "pode incluir coisas de casa bonito"): 1 vaga "C" de casa bonita (decoração, aroma, penteadeira, cama e
# banho); sem casa bonita na fila, a vaga volta para beleza/moda
# 09/10 (dona: "vamos dar uma variada, colocando bolsa, sapato, acessório, essas coisas, pijama e tal") → 6 beleza /
# 3 moda / 1 casa bonita: "Mb" prefere bolsa, "Ms" sapato, "Mv" o tipo de moda (tipo_moda) que menos saiu hoje
# (acessório, pijama…). Sem moda na fila, a vaga volta para beleza (filas vazias caem na próxima)
# 13/10 (dona: "não tá tão variado a beleza… beleza engloba muita coisa… perfume morreu… quero mais bolsas bonitas…
# falta acessórios, pulseiras"): a proporção 6/3/1 dela continua, mas cada vaga agora tem um PEDIDO — beleza: "Bm" make,
# "Bk" skincare, "Bp" perfume, "Bc" cabelo, "Bo" corpo/unha/outros e 1 "B" livre (a melhor da fila); moda: "Mb" bolsa,
# "Ma" acessório (pulseira, brinco, colar, óculos…), "Mv" o tipo que menos saiu hoje (sapato, pijama…). Sem o subtipo
# na fila, a vaga leva a melhor do mesmo grupo (nunca fica vazia)
# 04/11 (dona: "comece a incluir roupas masculinas e acessórios, coisas de homem também… não mais ou igual a coisas de
# mulheres, mas uma quantidade boa" → "3"): em cada 10, 7 para elas (a proporção 6/3/1 reduzida: 4 beleza "Bm" make,
# "Bk" skincare, "Bp" perfume, "Bc" cabelo; 2 moda "Mb" bolsa, "Ma" acessório; 1 "C" casa bonita) e 3 masculinas
# espalhadas: 2 "Mh" moda masculina (roupa, tênis, relógio, carteira, boné, mochila…) e 1 "Bh" beleza masculina
# (perfume de marca, barba, skincare). Sem masculino na fila, a vaga "h" leva a melhor feminina do mesmo grupo.
# 13/11 18h45 (dona: "Põem um pouco de roupas… coisas mais estilosas"): + 1 vaga "Mr" de roupa estilosa no fim (11
# vagas: ~1 roupa a cada 11 posts, umas 4 por dia); sem roupa na fila, a vaga leva a melhor moda (bolsa, sapato…)
PADRAO_LINHA = ("Bm", "Mb", "Mh", "Bk", "C", "Bh", "Bp", "Ma", "Mh", "Bc", "Mr")
# vaga "h" sem masculino na fila → a vaga feminina de antes (6/3/1): "B" livre, "Bo" corpo/unha, "Mv" moda variada
RESERVA_H = {2: "B", 5: "Bo", 8: "Mv"}


def tipo_linha(o: dict) -> str:
    """Subtipo da linha de beleza para as vagas do PADRAO_LINHA: "p" perfume, "c" cabelo, "k" skincare, "m" make,
    "o" corpo/unha/outros."""
    t = o.get("titulo") or ""
    if eh_perfume_post(o):
        return "p"
    if o.get("grupo") == "cabelo" or CABELO_CONTEXTO.search(t):
        return "c"
    if re.search(r"(?i)esmalte|unhas?\b|corporal|\bcorpo\b|desodorante|depila|sabonete [íi]ntimo|\bm[ãa]os\b|\bp[ée]s\b|"
                 r"\bbanho\b", t):
        return "o"
    if MAKE_DE_VERDADE.search(t):
        return "m"
    if (DERMO.search(t) or MARCAS_SKINCARE.search(t) or LIMPEZA_RX.search(t)
            or re.search(r"(?i)s[ée]rum|hidratante|protetor solar|fps ?\d|t[ôo]nico|esfoliante|[áa]cido|retinol|vitamina c|"
                         r"niacinamida|facial|skin ?care|m[áa]scara (?:facial|de argila)|olhos", t)):
        return "k"
    return "m" if MAKE_RX.search(t) else "o"


def marca_conhecida(o: dict) -> bool:
    """13/10 (dona: "não vi nada de marca conhecida"): marca que a pessoa reconhece no feed (CeraVe, La Roche, L'Oréal,
    Kérastase, Natura…). A Océane tem regra própria (pedidos da Odete e teto do dia) e não conta aqui."""
    t = o.get("titulo") or ""
    return o.get("fonte") not in FONTES_SO_BELEZA and bool(
        MARCAS.search(t) or DERMO.search(t) or MARCAS_SKINCARE.search(t) or LUXO.search(t) or MARCA_EXTRA.search(t))


def marca_reconhecida(o: dict) -> bool:
    """26/10 (dona: "quero só coisa conhecida, de nome, de marca… não precisa ser cara"): a oferta só vai ao grupo se a
    cliente reconhece a marca — grife, dermo, marca popular ou que está crescendo (MARCAS_POPULARES). A Océane vem da
    fonte própria. Marca citada como "tipo/estilo/inspirado" não conta. Listas editáveis: config/marcas_conhecidas.json.
    Também passam: loja OFICIAL da marca (Salon Line, Vizzela… com título sem a marca) e produto com pelo menos
    MARCA_VENDIDOS_MIN vendidos (dona 26/10) — réplica de grife ("tipo/estilo/inspirado em X") nunca."""
    if o.get("fonte") in FONTES_SO_BELEZA:
        return True
    t = o.get("titulo") or ""
    ls = listas_marcas()
    if CONTRATIPO_PERFUME.search(t) or (ls["contratipo_perfume"] and ls["contratipo_perfume"].search(_sem_acento(t))):
        return True
    if NAO_E_A_MARCA.search(t):
        return False
    if _tem_marca(t, ls):
        return True
    s = sinais_de(o)
    if s.get("oficial") and _tem_marca(str(s.get("loja_nome") or ""), ls):
        return True
    try:
        vend = int(float(s.get("vendidos_num") or 0)) or _vendidos_num(o.get("vendidos"))
    except (TypeError, ValueError):
        vend = 0
    return vend >= MARCA_VENDIDOS_MIN


def contratipo_marca_propria(t: str) -> bool:
    """26/10: o título traz a marca do FABRICANTE de contratipo (Brand Collection, Fragrance World…) e a grife citada é
    outra ("inspirado no Good Girl") — não é a grife falsificada. "Perfume Lattafa" sozinho em loja comum: False."""
    achados = {_sem_acento(m.group(0)) for m in CONTRATIPO_PERFUME.finditer(t)}
    ls = listas_marcas()
    if ls["contratipo_perfume"]:
        achados |= {m.group(0) for m in ls["contratipo_perfume"].finditer(_sem_acento(t))}
    if not achados:
        return False
    grifes = {_sem_acento(m.group(0)) for m in LUXO.finditer(t)}
    return bool(NAO_E_A_MARCA.search(t)) or not (grifes & achados) or bool(achados - grifes)


def _tem_marca(t: str, ls: dict) -> bool:
    """Marca conhecida como PALAVRA inteira (sem isso "Natural" virava Natura e "Espuma" virava Puma), fora da lista
    "nunca" (laikou, curren, "golden", "oxford"…)."""
    nunca = ls["nunca"]
    s = _sem_acento(t)
    for rx in (ls["populares"], ls["crescendo"]):
        if rx and any(m.group(0).strip() not in nunca and not vichy_de_estampa(m.group(0), t) for m in rx.finditer(s)):
            return True
    for rx in (MARCAS, DERMO, MARCAS_SKINCARE, LUXO, MARCA_EXTRA, MARCAS_POPULARES, _FAIXA_MARCA):
        for m in rx.finditer(t):
            antes = t[m.start() - 1] if m.start() else " "
            depois = t[m.end()] if m.end() < len(t) else " "
            if (not antes.isalnum() and not depois.isalnum() and _sem_acento(m.group(0)).strip() not in nunca
                    and not vichy_de_estampa(m.group(0), t)):
                return True
    return False


def nome_da_marca(titulo: str) -> str | None:
    """A marca conhecida citada no título (minúsculas), ou None."""
    for rx in (DERMO, MARCAS_SKINCARE, LUXO, MARCAS, MARCA_EXTRA):
        m = rx.search(titulo or "")
        if m:
            return m.group(0).lower()
    return None


def chave_variedade(o: dict) -> str:
    """13/10: o "tipo" da regra de variedade da fila (não repete em JANELAS_TIPO_H, 1 por tipo). Marca conhecida conta
    à parte — o protetor solar da La Roche não trava o da ISDIN, nem o shampoo da Wella o da L'Oréal —, porque as
    referências postam várias marcas do mesmo tipo no dia e a dona pediu marca conhecida. Sem marca: chave_produto."""
    k = chave_produto(o.get("titulo") or "")
    m = nome_da_marca(o.get("titulo") or "") if marca_conhecida(o) else None
    return f"{k} · {m}" if m and m not in k else k


# 03/10 (dona: "sinto necessidade de bolsas no grupo" — 11 bolsas em ~420 posts): a 1ª vaga de moda prefere BOLSA
BOLSA = re.compile(r"\bbolsas?\b|\bclutch\b|\btote\b|transversal|tiracolo|baguete", re.I)
NAO_BOLSA = re.compile(r"t[ée]rmica|marmita|lancheira|mochila|escolar|necessaire|cosm[ée]tic|maternidade|viagem", re.I)


def eh_masculino(o: dict) -> bool:
    t = o.get("titulo") or ""
    return bool(MASCULINO.search(t)) and not re.search(r"feminin|unissex|mulher|calcinha|pour femme|for her\b", t, re.I)


# 04/11 (dona: "comece a incluir roupas masculinas e acessórios, coisas de homem também"): o masculino que entra no
# grupo — moda (roupa, tênis, relógio, carteira, boné, mochila, cinto, óculos, corrente) e beleza (perfume de marca,
# barba, skincare, cabelo). As regras de qualidade continuam as mesmas (marca conhecida, sem réplica, "De" honesto…).
MODA_MASCULINA = re.compile(
    r"(?i)\bcamisas?\b|\bcamisetas?\b|\bpolos?\b|\bbermudas?\b|\bcal[çc]as?\b|jaquetas?|moletom|\bblusas?\b|\bregatas?\b|"
    r"\bt[êe]nis\b|sapat[êe]nis|\bsapatos?\b|mocassim|\bchinelos?\b|\bslides?\b|\bbotas?\b|rel[óo]gios?|carteiras?|"
    r"\bbon[ée]s?\b|mochilas?|\bcintos?\b|[óo]culos|\bcorrentes?\b|\bpulseiras?\b|pochete|\bshoulder ?bag|\bbolsas?\b|"
    r"\bmalas?\b|necessaire|\bpijamas?\b|\bsu[ée]ter\b|cardig[ãa]|\bjeans\b")
# fora do masculino do grupo: roupa íntima, ferramenta de barbearia, lâmina/descartável, desodorante de axila (o
# "Desodorante Colônia" é perfume e fica), infantil/juvenil e uniforme/EPI
MASC_FORA = re.compile(r"(?i)cueca|\bboxer\b|\bsungas?\b|m[áa]quin(?:a|inha)s?\b.{0,40}?\b(?:cortar|corte|acabamento)|"
                       r"\baparador(?:es)?\b|barbeador|navalha|gillette|"  # 06/11: "Maquininha Dragão Acabamento… Aparador" passou
                       r"l[âa]minas?\b|old spice|\baxe\b|testosteron|desodorante(?! col[ôo]nia)|infantil|crian[çc]a|"
                       r"\bkids?\b|menino|juvenil|uniforme|\bepi\b|seguran[çc]a do trabalho|\bsex|er[óo]tic")


def no_perfil_masculino(o: dict) -> bool:
    """04/11: produto masculino que pode ir ao grupo (vagas "Mh"/"Bh" do PADRAO_LINHA) e ao site."""
    t = o.get("titulo") or ""
    if not eh_masculino(o) or MASC_FORA.search(t) or MODA_FORA.search(t) or fora_do_perfil(t):
        return False
    if fora_do_nicho_grupo(re.sub(r"(?i)\bfor men\b|\bmen\b", " ", t)):  # "Nivea Men"/"L'Oréal Men Expert" ficam
        return False
    if o.get("grupo") in LINHA_PRINCIPAL:  # relógio/tênis/camisa caídos em "beleza" são categoria errada → fora
        return not MODA_MASCULINA.search(re.sub(r"(?i)necessaire|\bbolsas?\b|\bmalas?\b", " ", t))
    return o.get("grupo") == "moda" and bool(MODA_MASCULINA.search(t))


def masculino_fora(o: dict) -> bool:
    """04/11: masculino que NÃO entra (cueca, barbearia, lâmina, infantil, categoria errada…) — para os relatórios."""
    return eh_masculino(o) and not no_perfil_masculino(o)


def no_perfil_grupo(o: dict) -> bool:
    """04/11: público do grupo = feminino (7 em 10) + masculino do perfil (3 em 10)."""
    return no_perfil_feminino(o) or no_perfil_masculino(o)


def marcar_postado(id_oferta: str) -> None:
    with db.conectar() as con:
        con.execute("UPDATE ofertas SET publicado_em = datetime('now','localtime') WHERE id = ?", (id_oferta,))
    if os.environ.get("HERMES_MAQUINA") == "nuvem":  # 02/10: o que o SERVIDOR postou (o PC traz e usa no plano B)
        arq = config.DADOS / "nuvem" / "meus_posts.jsonl"
        arq.parent.mkdir(parents=True, exist_ok=True)
        with open(arq, "a", encoding="utf-8") as f:
            f.write(json.dumps({"id": id_oferta, "publicado_em": datetime.now().isoformat(sep=" ", timespec="seconds")})
                    + "\n")


LEGENDAS_POSTADAS_MAX = 2 * 1024 * 1024


ARQS_TIPOS_POSTADOS: tuple | None = None   # None = os arquivos de verdade (o teste troca por ())


def tipos_postados_hoje(agora: datetime | None = None, arqs: tuple | None = None) -> list[tuple[str, str]]:
    """14/11 14h15: [(tipo, "AAAA-MM-DD HH:MM:SS")] do que saiu hoje no grupo, lido das legendas enviadas (deste
    aparelho e a cópia do servidor). Título = linha do 🛍️. Nunca derruba a escolha das ofertas."""
    agora = agora or datetime.now()
    hoje = agora.date().isoformat()
    if arqs is None:
        arqs = ARQS_TIPOS_POSTADOS if ARQS_TIPOS_POSTADOS is not None else (
            config.DADOS / "achadinhos" / "legendas_postadas.jsonl",
            config.DADOS / "nuvem" / "legendas_postadas_servidor.jsonl")
    out = []
    for arq in arqs:
        try:
            linhas = Path(arq).read_text(encoding="utf-8").splitlines() if Path(arq).is_file() else []
        except OSError:
            continue
        for ln in linhas:
            try:
                d = json.loads(ln)
            except ValueError:
                continue
            h = str(d.get("hora") or "")
            if d.get("canal") != "grupo" or not h.startswith(hoje):
                continue
            m = re.search(r"🛍️\s*(.+)", d.get("legenda") or "")
            if not m:
                continue
            tit = m.group(1).strip()
            try:
                t = tipo_repetivel({"titulo": tit, "grupo": _grupo_final(_grupo(tit), tit)})
            except Exception:  # noqa: BLE001
                t = None
            if t:
                out.append((t, h[:19].replace("T", " ")))
    return out


def registrar_legenda_postada(o: dict, legenda: str, canal: str = "grupo") -> None:
    """09/11: guarda a legenda enviada (7 dias) para conferir regras como "Black só no anúncio do dia". Nunca derruba o post."""
    try:
        arq = config.DADOS / "achadinhos" / "legendas_postadas.jsonl"
        arq.parent.mkdir(parents=True, exist_ok=True)
        agora = datetime.now()
        linha = {"hora": agora.isoformat(timespec="seconds"), "loja": o.get("fonte"), "id": o.get("id"),
                 "canal": canal, "legenda": legenda}
        with open(arq, "a", encoding="utf-8") as f:
            f.write(json.dumps(linha, ensure_ascii=False) + "\n")
        if arq.stat().st_size > LEGENDAS_POSTADAS_MAX:
            corte = (agora - timedelta(days=7)).isoformat(timespec="seconds")
            novas = []
            for ln in arq.read_text(encoding="utf-8").splitlines():
                try:
                    if json.loads(ln).get("hora", "") >= corte:
                        novas.append(ln)
                except ValueError:
                    continue
            arq.write_text("".join(x + "\n" for x in novas), encoding="utf-8")
    except Exception as e:  # noqa: BLE001 — log não pode derrubar o post
        print(f"legendas_postadas: {e}")


REAVALIAR_DIAS = 4


def reavaliar() -> int:
    """Reaplica as regras (que mudam com os pedidos do usuário) em tudo que está no banco."""
    _tabela()
    # 22/11 20h40 (Claude, lido no servidor): o UPDATE ficava no meio do laço das ~11 mil ofertas, e a escrita segurava o
    # banco do 1º UPDATE até o fim (minutos, com pontuar/aprovada em cada uma). As 5 travas de 21-22/11 ("database is
    # locked": rodada das 20h15 sem WhatsApp, referência sem par → API) caíram todas com o radar rodando. Agora calcula
    # tudo só lendo e grava as mudanças de uma vez, numa transação curta.
    mudou = []
    # 27/11 22h45 (hermes-radar do servidor estourou os 15 min às 22:35; antes levava 10-11 min, 6 min de CPU): a tabela
    # tem ~90 mil linhas (só Promobit reprovado passa de 60 mil) e esta reavaliação refazia pontuar+aprovada em TODAS a
    # cada 20 min. Só interessa o que pode ir ao grupo: aprovada agora (pode ter deixado de valer) ou vista/atualizada
    # nos últimos REAVALIAR_DIAS dias (pode ter passado a valer). A velha e reprovada espera a oferta voltar à coleta
    # (que a atualiza e a traz de volta para esta janela).
    corte = (datetime.now() - timedelta(days=REAVALIAR_DIAS)).isoformat(sep=" ", timespec="seconds")
    with db.conectar() as con:
        linhas = con.execute("SELECT * FROM ofertas WHERE aprovada = 1 OR atualizado_em >= ? OR visto_em >= ?",
                             (corte, corte)).fetchall()
    for r in linhas:
        o = dict(r)
        o["sinais"] = json.loads(o["sinais"] or "{}")
        g = _grupo_final(o["grupo"], o["titulo"])
        # 08/10: loja que só vende beleza (Océane) não troca de grupo ("Toalha Demaquilante" virava casa e saía)
        o["grupo"] = (o["grupo"] if o.get("fonte") in FONTES_SO_BELEZA and o["grupo"] in LINHA_PRINCIPAL
                      and g not in LINHA_PRINCIPAL else g)
        if o.get("fonte") == FONTE_SHEIN:  # 09/10: Shein entra só como moda (bolsa/sapato/acessório/pijama)
            o["grupo"] = "moda"
        o["cupom"] = cupom_valido(o["cupom"])
        o["score"] = pontuar(o)
        ok = int(aprovada(o))
        if (ok, o["grupo"], o["cupom"], o["score"]) != (r["aprovada"], r["grupo"], r["cupom"], r["score"]):
            mudou.append((ok, o["grupo"], o["cupom"], o["score"], o["id"],
                          r["aprovada"], r["grupo"], r["cupom"], r["score"]))
    if mudou:
        # 22/11 21h32 (revisor): entre a leitura e a gravação o radar pode ter mudado a oferta; só grava se os 4 campos
        # ainda estão como foram lidos (senão a próxima reavaliação refaz com o valor novo)
        with db.conectar() as con:
            con.executemany("UPDATE ofertas SET aprovada = ?, grupo = ?, cupom = ?, score = ? WHERE id = ? "
                            "AND aprovada IS ? AND grupo IS ? AND cupom IS ? AND score IS ?", mudou)
    return len(mudou)


def auditar() -> list[str]:
    """Revisão de segurança a cada ciclo (pedido do usuário: 'revê isso sempre'): nenhuma oferta aprovada pode ter
    afiliado de terceiros nem link que não seja página de produto. Achou? Derruba e registra no log."""
    problemas, derrubar = [], []
    with db.conectar() as con:  # 22/11 20h40: lê tudo antes; a escrita (curta) fica no fim, como em reavaliar()
        linhas = con.execute("SELECT id, titulo, link_loja FROM ofertas WHERE aprovada = 1").fetchall()
    # 27/11: a tag da Amazon era relida do arquivo de segredos a CADA oferta (milhares por rodada; a auditoria levava ~3 min
    # no servidor e o hermes-radar estourou os 15 min às 22:35); lê 1 vez
    nosso = config.segredos().get("afiliados", {}).get("amazon_tag")
    for r in linhas:
        link = r["link_loja"]
        final = link_afiliado(link) if link else None
        ruim = tem_afiliado_terceiro(link) or (link and not pagina_de_produto(link))
        if final and "tag=" in final and (not nosso or f"tag={nosso}" not in final):
            ruim = True  # tag de Amazon que não é a nossa
        if ruim:
            problemas.append(f"{r['id']} {link}")
            derrubar.append((r["id"],))
    if derrubar:
        with db.conectar() as con:
            con.executemany("UPDATE ofertas SET aprovada = 0 WHERE id = ?", derrubar)
    if problemas:
        (config.DADOS / "achadinhos").mkdir(parents=True, exist_ok=True)  # na nuvem a pasta não existe
        with open(config.DADOS / "achadinhos" / "auditoria.log", "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M} derrubadas: {problemas}\n")
    return problemas


def promo_valendo(p: dict, agora: datetime | None = None) -> dict | None:
    """Promoção REAL do produto da loja (config/midia.json → promo) valendo AGORA, ou None.
    06/10 (Otto): promo renovada até 31/10, mas 10/10 é só a Oferta Relâmpago (outro preço) → `pausa` = [de, até]."""
    pr = p.get("promo") or {}
    agora_txt = (agora or datetime.now()).strftime("%Y-%m-%d %H:%M")
    pausa = pr.get("pausa") or ["", ""]
    if (pr and pr.get("por") and pr.get("desde", "") <= agora_txt <= pr.get("ate", "")
            and not (pausa[0] and pausa[0] <= agora_txt <= pausa[1])):
        return _com_preco_ao_vivo(p, pr, agora or datetime.now())
    return None


PRECO_VIVO_VALE_H = 6
_PRECOS_VIVOS: dict = {}   # {caminho: (mtime, quando, {id: preço})}: o arquivo só é relido quando muda


def precos_ao_vivo(agora: datetime | None = None, arq: Path | None = None) -> dict[str, float]:
    """{id do anúncio: preço} da ÚLTIMA leitura da nossa loja pela API da Shopee (loja_api, de hora em hora), se ela tem
    menos de PRECO_VIVO_VALE_H horas. Sem leitura, quebrada ou velha: {} (vale o preço da configuração)."""
    agora = agora or datetime.now()
    arq = arq or (config.DADOS / "loja" / "anuncios_shopee_api.jsonl")
    try:
        mt = arq.stat().st_mtime
        if (_PRECOS_VIVOS.get(str(arq)) or (None,))[0] != mt:
            ult = json.loads([ln for ln in arq.read_text(encoding="utf-8").splitlines() if ln.strip()][-1])
            _PRECOS_VIVOS[str(arq)] = (mt, datetime.fromisoformat(str(ult.get("quando"))),
                                       {str(i.get("id")): float(i["preco"]) for i in ult.get("itens") or []
                                        if not i.get("erro") and i.get("preco")})
        _, quando, precos = _PRECOS_VIVOS[str(arq)]
        return precos if timedelta(0) <= agora - quando <= timedelta(hours=PRECO_VIVO_VALE_H) else {}
    except (OSError, ValueError, TypeError, IndexError, KeyError):
        return {}


def _id_shopee(p: dict) -> str | None:
    """14/12 (vitrine com preço velho): id do anúncio da Shopee do produto. O foco troca o link comprido pelo CURTO
    (s.shopee.com.br, sem id), então o preço de hoje nunca era achado e valia o "por" escrito à mão (batom R$ 18,90 com
    o anúncio a R$ 16,99). `_shopee_id` (posto por itens_do_foco) vale antes; sem ele, o id do link comprido."""
    if p.get("_shopee_id"):
        return str(p["_shopee_id"])
    m = _ITEM_SHOPEE.search(str((p.get("links") or {}).get("Shopee") or ""))
    return m.group(1) if m else None


def estoque_shopee_anuncios() -> dict[str, int]:
    """{id do anúncio da Shopee: peças disponíveis} só dos anúncios ATIVOS gravados em estoque_anuncios. {} = sem dado
    (ex.: no servidor): aí ninguém é dado como esgotado."""
    try:
        from vendas import estoque
        out: dict[str, int] = {}
        for a in estoque.anuncios():
            if a["canal"] == "shopee" and a["ativo"]:
                out[str(a["id_externo"])] = out.get(str(a["id_externo"]), 0) + int(a["disponivel"] or 0)
        return out
    except Exception:  # noqa: BLE001 — sem tabela/banco: sem dado
        return {}


def esgotado_na_vitrine(item_id: str | None, mapa: dict[str, int] | None = None) -> bool:
    """14/12: anúncio que o Hermes conhece (estoque_anuncios) e está com 0 peça não aparece no site (Kit 3 Batons
    esgotado aparecia). Sem registro do anúncio = sem opinião (vale a regra de antes)."""
    mapa = estoque_shopee_anuncios() if mapa is None else mapa
    return bool(item_id) and str(item_id) in mapa and mapa[str(item_id)] <= 0


def _com_preco_ao_vivo(p: dict, pr: dict, agora: datetime) -> dict:
    """11/11 (Claude; 07/10 dona: "os preços da nossa lojinha no site tão desatualizados"): o "por" da configuração é
    escrito à mão e a Shopee muda o preço sem avisar (11/11 00h40: blush R$ 13,90 → R$ 13,30 e gloss gold R$ 16,90 →
    R$ 16,10). O preço dito no site e no post passa a ser o que a API leu na Shopee, quando a leitura é fresca, o canal é
    a Shopee e o preço lido continua ABAIXO do "de" (se não, fica o da configuração: não inventa promoção nem a tira)."""
    if pr.get("canal", "Shopee") != "Shopee":
        return pr
    vivo = precos_ao_vivo(agora).get(_id_shopee(p) or "")
    if not vivo:
        return pr
    de, por = _as_valor(str(pr.get("de") or "")), _as_valor(str(pr.get("por") or ""))
    if not (0 < vivo < de) or abs(vivo - por) < 0.005:
        return pr
    return {**pr, "por": f"R$ {vivo:.2f}".replace(".", ","), "por_config": pr["por"]}


def ate_da_promo(pr: dict) -> str:
    """Texto do prazo no post da loja: "até 30/11" (prazo da promoção cadastrada). 11/11 (decisão do Claude): quando o
    preço dito veio da leitura da Shopee e é diferente do cadastrado (ex.: Oferta Relâmpago de 1 dia: blush a R$ 13,30
    só em 11/11), o prazo cadastrado não vale para ESSE preço; dizer "até 30/11" seria prometer o que não é verdade.
    Aí o texto é "preço de hoje"."""
    if pr.get("por_config"):
        return "preço de hoje"
    return f"até {pr['ate'][8:10]}/{pr['ate'][5:7]}"


def preco_loja_site(p: dict, agora: datetime | None = None) -> str:
    """07/10 (dona: "os preços da nossa lojinha no site tão desatualizados"): o site mostrava o preço CHEIO (R$ 24,90)
    com a promoção da Shopee a R$ 18,00 valendo → mostra o preço de agora, com o "de"."""
    pr = promo_valendo(p, agora)
    if pr:
        return f"{pr['por']} na {pr.get('canal', 'Shopee')} (de {pr['de']})"
    texto = p.get("preco", "")
    if p.get("_shopee_id"):   # 14/12: item do foco sem promoção (ex.: Kit 3 Batons) → preço de hoje da API no lugar do escrito à mão
        vivo = precos_ao_vivo(agora).get(str(p["_shopee_id"]))
        if vivo and re.search(r"R\$ ?\d", texto):
            return re.sub(r"R\$ ?\d+(?:,\d{2})?", f"R$ {vivo:.2f}".replace(".", ","), texto, count=1)
    return texto


LOJA_SHOPEE_ID = "254425847"   # Bella Lucce na Shopee (o mesmo de vendas.busca_shopee.LOJA)


def _kits_shopee_site(cfg: dict, precos: dict | None = None, pecas: dict | None = None,
                      anuncios: dict | None = None, agora: datetime | None = None) -> list[dict]:
    """14/12 08h30 (Claude; dona 09/12 "faça esses aí se tornarem campeão de vendas", 14/12 08h00 "Pode tudo"): os kits
    da Shopee sem venda (fora da lista de afiliados, 0 impressão) não estavam no site; só os kits do ML entravam. Entram
    os de config/midia.json → kits_shopee_site [{id, nome, capa}] que têm peça de verdade no Hermes, com o preço de hoje
    (dados/loja/anuncios_shopee_api.jsonl, já com o desconto da loja). SÓ a vitrine do site: nunca o grupo (produto da
    nossa loja é barrado lá de propósito), por isso fica fora do foco_loja. Sem preço ou sem peça, o kit não entra."""
    kits = cfg.get("kits_shopee_site") or []
    if not kits:
        return []
    if precos is None:
        try:
            ult = json.loads((config.DADOS / "loja" / "anuncios_shopee_api.jsonl").read_text(encoding="utf-8").splitlines()[-1])
            precos = {str(x["id"]): x for x in ult.get("itens") or [] if x.get("preco")}
        except (OSError, ValueError, IndexError, KeyError):
            precos = {}
    if pecas is None:
        try:
            from vendas import impulso_ordem
            pecas = impulso_ordem.carregar_estoques([str(k.get("id")) for k in kits])
        except Exception:  # noqa: BLE001 — vitrine é secundária
            pecas = {}
    brl = lambda v: f"R$ {v:.2f}".replace(".", ",")  # noqa: E731
    if anuncios is None:
        anuncios = estoque_shopee_anuncios()
    out = []
    # 23/12 (ensaio do Natal): o nome pode ter `a_partir`, como no foco (o "Kit Natal" vira outro nome em 26/12)
    for k in _foco_do_dia({"itens": kits}, (agora or datetime.now()).strftime("%Y-%m-%d %H:%M"))["itens"]:
        i = str(k.get("id") or "")
        p = precos.get(i)
        if not (i and k.get("nome") and k.get("capa") and p and pecas.get(i, 0) > 0) or esgotado_na_vitrine(i, anuncios):
            continue
        por, de = float(p["preco"]), float(p.get("preco_antigo") or 0)
        preco = f"{brl(por)} na Shopee (de {brl(de)})" if de > por else f"{brl(por)} (Shopee)"
        out.append({"nome": k["nome"], "preco": preco,
                    "links": {"Shopee": f"https://shopee.com.br/product/{LOJA_SHOPEE_ID}/{i}"},
                    "foto": f"https://down-br.img.susercontent.com/file/{k['capa']}"})
    return out


def _publicar_loja(pasta, radar) -> None:
    """Faixa "Da nossa loja" do site: produtos da Bella Lucce COM estoque (config/midia.json + estoque do Hermes) →
    radar/config/loja.json + fotos reduzidas em loja/<sku>.jpg no repositório do site."""
    from PIL import Image

    from vendas import foco_ml, loja_ferias, midia
    cfg = json.loads((config.CONFIG / "midia.json").read_text(encoding="utf-8"))
    prods = cfg["produtos"]
    _sku_do_nome = {p.get("nome"): sku for sku, p in prods.items()}
    em_casa = lambda nome: nome in _sku_do_nome and bool(midia.tem_estoque(_sku_do_nome[nome]))  # noqa: E731
    (pasta / "loja").mkdir(exist_ok=True)
    lista = []
    # 18/11 18h40 (Claude): com a Shopee em férias a vitrine do site mandava para a loja fechada (o 1º link do produto
    # é o da Shopee). Em férias: só o link do NOSSO anúncio no ML e o preço do ML; sem anúncio no ML, o produto não entra;
    # o foco (ofertas da Shopee) fica fora, igual ao post da loja no grupo.
    ferias = bool(loja_ferias.em_ferias())
    esgot = estoque_shopee_anuncios()   # 14/12: anúncio com 0 peça em estoque_anuncios não entra na vitrine
    if ferias:
        prods = {k: {**p, "links": ml, "promo": None,
                     "preco": " · ".join(x for x in str(p.get("preco") or "").split(" · ") if "ML" in x or "Mercado" in x)}
                 for k, p in prods.items()
                 if (ml := {c: u for c, u in (p.get("links") or {}).items() if NAO_PERMITE_WHATSAPP.search(u)})}
    if not ferias and (foco := foco_loja(None, cfg)):  # 14/10 (dona disse SIM à Vitória): na janela do foco a vitrine mostra SÓ os itens dele
        vistos = set()
        for chave, p, ok in itens_do_foco(cfg, foco):
            if not ok or chave in vistos or esgotado_na_vitrine(p.get("_shopee_id"), esgot):  # 27/10: item repetido no foco (mais vezes no grupo) aparece 1× só na vitrine
                continue
            vistos.add(chave)
            p, motivo = foco_ml.conferir(chave, p, foco)   # 22/12: no site também, nada de preço velho do ML
            if p is None:
                print(f"vitrine do site: {chave} fora ({motivo})", flush=True)
                continue
            foto = config.RAIZ / p["foto"]
            nome_arq = chave.replace(":", "_").replace("kit_ml_", "kit_")
            destino = pasta / "loja" / f"{nome_arq}.jpg"
            _foto_no_site(foto, destino)
            lista.append({"nome": p["nome"], "preco": preco_loja_site(p), "links": p["links"], "foto": f"loja/{nome_arq}.jpg"})
        # 15/10 ~20h (dona aprovou e mudou na Shopee: glosses a R$ 16,90 até 31/10, "mostrar no site"): DEPOIS dos itens do
        # foco entram os produtos com promoção da Shopee valendo e estoque — só a vitrine do site; o post do grupo segue o foco
        ja = {it.get("sku") for it in foco.get("itens") or []}
        ja_ids = {str(it["anuncio"]) for it in foco.get("itens") or [] if it.get("anuncio")}   # 22/12: avulso no foco pelo id do anúncio não repete na vitrine
        for sku, p in prods.items():
            foto = config.RAIZ / p.get("foto", "")
            shopee = {c: u for c, u in (p.get("links") or {}).items() if "shopee" in u}
            if sku in ja or _id_shopee({"links": shopee}) in ja_ids \
                    or not (promo_valendo(p) and shopee and foto.is_file() and midia.tem_estoque(sku)) \
                    or esgotado_na_vitrine(_id_shopee({"links": shopee}), esgot):
                continue
            destino = pasta / "loja" / f"{sku}.jpg"
            _foto_no_site(foto, destino)
            lista.append({"nome": p["nome"], "preco": preco_loja_site(p), "links": shopee, "foto": f"loja/{sku}.jpg"})
        lista += _kits_shopee_site(cfg, anuncios=esgot)   # 14/12: kits da Shopee com peça, só na vitrine do site (nunca no grupo)
        _gravar_loja(radar, _com_ficha(lista, cfg["produtos"]), em_casa)
        return
    for sku, p in prods.items():
        foto = config.RAIZ / p.get("foto", "")
        if not (p.get("links") and foto.is_file() and midia.tem_estoque(sku)) or esgotado_na_vitrine(_id_shopee(p), esgot):
            continue
        destino = pasta / "loja" / f"{sku}.jpg"
        _foto_no_site(foto, destino)
        lista.append({"nome": p["nome"], "preco": preco_loja_site(p), "links": p["links"], "foto": f"loja/{sku}.jpg"})
    # 06/10 (Kátia, dona: "impulsiona os KITS no ML"): os kits do ML entram na vitrine do SITE (não é WhatsApp/Telegram;
    # anúncio próprio, sem etiqueta de afiliado) — só os ativos com estoque disponível no Hermes
    try:
        from vendas import estoque
        disp = {a["id_externo"]: a["disponivel"] for a in estoque.anuncios() if a["canal"] == "ml" and a["ativo"]}
    except Exception:  # noqa: BLE001 — vitrine é secundária
        disp = {}
    for k in _foco_do_dia({"itens": json.loads((config.CONFIG / "midia.json").read_text(encoding="utf-8")).get("kits_ml") or []},
                          datetime.now().strftime("%Y-%m-%d %H:%M"))["itens"]:   # 23/12: nome com data (`a_partir`)
        foto = config.RAIZ / k.get("foto", "")
        if k.get("ativo") is False or not (foto.is_file() and disp.get(k["mlb"], 0) > 0):  # 06/10: Íngrid reprovou
            continue
        destino = pasta / "loja" / f"kit_{k['mlb']}.jpg"
        _foto_no_site(foto, destino)
        item = {"nome": k["nome"], "preco": k.get("preco", ""), "foto": f"loja/kit_{k['mlb']}.jpg",
                "links": {"Mercado Livre": f"https://produto.mercadolivre.com.br/{k['mlb'][:3]}-{k['mlb'][3:]}"}}
        # 24/11 10h59 (Claude): os kits de amigo secreto (grupo: true, até grupo_ate) eram os últimos de 16 na faixa
        # "Da nossa loja" do site; na época deles vêm primeiro
        # 24/11 11h35 (dona 11h28 "volta tudo jogando pra Shopee"): só nas férias; com a Shopee vendendo, os itens da
        # Shopee ficam na frente e os kits do ML vão atrás
        if ferias and k.get("grupo") and datetime.now().strftime("%Y-%m-%d") <= str(k.get("grupo_ate") or "0000"):
            lista.insert(sum(1 for x in lista if x.get("_epoca")), {**item, "_epoca": True})
        else:
            lista.append(item)
    if not ferias:   # 14/12: kits da Shopee com peça, só na vitrine do site (nunca no grupo)
        lista += _kits_shopee_site(cfg, anuncios=esgot)
    lista = [{c: v for c, v in x.items() if c != "_epoca"} for x in lista]
    _gravar_loja(radar, _com_ficha(lista, cfg["produtos"]), em_casa)


def _reclonar_site(pasta, git: list) -> None:
    """Troca um .git corrompido do site por um clone novo (só histórico, sem baixar arquivos: --filter=blob:none) e
    remonta o índice a partir do main da nuvem; os arquivos da pasta não são tocados. O .git velho fica ao lado."""
    import shutil
    import subprocess
    url = "https://bellalucce@github.com/bellalucce/bellalucce.github.io.git"
    tmp = pasta.parent / "pages_reclone"
    if tmp.exists():
        shutil.rmtree(tmp)
    subprocess.run(["git", "clone", "-q", "--no-checkout", "--filter=blob:none", url, str(tmp)], check=True, timeout=900)
    (pasta / ".git").rename(pasta.parent / f"pages_git_quebrado_{time.strftime('%Y%m%d_%H%M')}")
    (tmp / ".git").rename(pasta / ".git")
    tmp.rmdir()
    subprocess.run(git + ["config", "credential.helper", "manager"], check=True)
    subprocess.run(git + ["reset", "-q"], check=True)


def _copiar_sem_nome(origem, destino) -> None:
    """19/11 12h10 (verificação de segurança 01h53: "nome pessoal da dona aparece no site público"): o código vai para o
    repositório PÚBLICO do site e um comentário trazia o nome dela. A cópia troca o nome (palavra inteira, com ou sem
    acento) por "dona"; o arquivo do PC fica como está."""
    from pathlib import Path
    texto = Path(origem).read_text(encoding="utf-8")
    nome = str(config.segredos().get("whatsapp_dona") or "")
    if len(nome) > 2:
        variantes = {nome, nome.lower(), nome.upper(), nome.capitalize()}
        if nome[:1].lower() == "i":
            variantes |= {"Í" + nome[1:].lower(), "Í" + nome[1:].upper()}
        texto = re.sub(r"(?<![\wÀ-ÿ])(?:" + "|".join(map(re.escape, sorted(variantes, key=len, reverse=True))) + r")(?![\wÀ-ÿ])",
                       "dona", texto)
    Path(destino).write_text(texto, encoding="utf-8")



def _copiar_config_publica(origem, destino) -> None:
    """23/12: a configuração vai para o repositório PÚBLICO (é de lá que o servidor a lê) sem as anotações "quem" e "nota",
    que trazem falas da dona. O arquivo do PC fica como está. Configuração estragada: vale a cópia que já estava lá."""
    from pathlib import Path

    def sem(x):
        if isinstance(x, dict):
            return {k: sem(v) for k, v in x.items() if not (k in ("quem", "nota") and isinstance(v, str))}
        return [sem(v) for v in x] if isinstance(x, list) else x
    try:
        limpa = sem(json.loads(Path(origem).read_text(encoding="utf-8")))
    except ValueError as e:
        print(f"configuração do grupo estragada, não publiquei: {e}")
        return
    Path(destino).write_text(json.dumps(limpa, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def leitura_depois_do_envio(u, enviado_ts: float) -> bool:
    """A leitura mais nova (texto ISO do banco) é posterior ao último envio do ml.json? Sem leitura válida = não."""
    try:
        return datetime.fromisoformat(str(u)).timestamp() > enviado_ts
    except (ValueError, TypeError):
        return False



def mandar_antes_da_rodada(agora: datetime, enviado_ts: float, leitura_mais_nova) -> bool:
    """Entre :40 e :59 (antes da rodada da hora cheia), com o último envio de 15+ min e leitura mais nova que ele."""
    if not 40 <= agora.minute <= 59 or agora.timestamp() - enviado_ts < 15 * 60:
        return False
    return leitura_depois_do_envio(leitura_mais_nova, enviado_ts)


def publicar_site() -> str:
    """Alimenta o RADAR NA NUVEM (repo bellalucce/bellalucce.github.io, GitHub Actions a cada 20 min — quem monta e
    publica o site é a nuvem, mesmo com o PC desligado). O PC só envia, quando mudam: o código deste módulo, a config,
    os códigos de afiliado (públicos por natureza) e as ofertas do ML da última coleta (radar/dados/ml.json)."""
    import shutil
    import subprocess
    from pathlib import Path
    pasta = config.DADOS / "achadinhos" / "pages"
    if not (pasta / ".git").exists():
        return "sem clone do site"
    radar = pasta / "radar"
    for sub in ("vendas", "config", "dados"):
        (radar / sub).mkdir(parents=True, exist_ok=True)
    _copiar_sem_nome(Path(__file__), radar / "vendas" / "achadinhos.py")
    _copiar_sem_nome(Path(__file__).with_name("ganchos.py"), radar / "vendas" / "ganchos.py")  # achadinhos importa (30/09)
    # 16/12: achadinhos passou a importar gosto_dona (15/12) e a nuvem não o recebia: o site ficou 4 h sem atualizar
    _copiar_sem_nome(Path(__file__).with_name("gosto_dona.py"), radar / "vendas" / "gosto_dona.py")
    # 19/12: achadinhos importa pra_que_serve (16/12) e a nuvem não o recebia (mesmo erro do gosto_dona)
    _copiar_sem_nome(Path(__file__).with_name("pra_que_serve.py"), radar / "vendas" / "pra_que_serve.py")
    _copiar_sem_nome(Path(__file__).with_name("traducao_nome.json"), radar / "vendas" / "traducao_nome.json")  # dicionário que viaja com o código
    if (config.CONFIG / "gosto_dona.json").exists():
        _copiar_sem_nome(config.CONFIG / "gosto_dona.json", radar / "config" / "gosto_dona.json")
    _copiar_config_publica(config.CONFIG / "achadinhos.json", radar / "config" / "achadinhos.json")
    af =config.segredos().get("afiliados") or {}
    publicos = {k: af[k] for k in ("amazon_tag", "magalu_loja", "ml_tool", "ml_etiqueta", "shopee_id") if k in af}
    (radar / "config" / "afiliados.json").write_text(json.dumps(publicos, indent=1), encoding="utf-8")
    # vai para a nuvem: TUDO do ML da última coleta + as aprovadas das outras lojas (a nuvem começa o banco do zero a cada
    # execução e só veria a Promobit daquele instante — 30/09: 12 Amazon no site × 88 no PC). No máx. 1×/hora: cada
    # troca vira um commit de ~2 MB no repositório público.
    arq = radar / "dados" / "ml.json"
    # 10/10: a Océane foi relida DEPOIS do último ml.json → manda já (senão a área /oceane/ ficava até 1 h vazia)
    # 29/11 17h4x (Claude): a Magalu também. O post só sai com preço visto na última hora (PRECO_SEM_RELEITURA_H) e a coleta
    # das 16h57 só chegou ao servidor às 17h33 (ml.json de 17h12, antes de a coleta acabar): as 51 aprovadas perderam as
    # rodadas das 17h e das 18h. Leitura nova da Océane OU da Magalu depois do último ml.json → manda já.
    oce = db.consultar("SELECT MAX(atualizado_em) AS u FROM ofertas WHERE fonte IN ('oceane_afiliados', 'magalu_epoca')")
    oce_nova = arq.exists() and leitura_depois_do_envio(oce[0]["u"] if oce else None, arq.stat().st_mtime)
    # 29/11 17h4x (Claude): o ML também perdia rodadas ("zerou em «com link e foto, preço na validade da loja»"): a
    # rodada é na hora cheia e o ml.json saía de 55 em 55 min, fora de compasso. Agora, entre :40 e :59, se há leitura
    # nova desde o último envio (e ele tem 15+ min), manda antes da rodada; segue no máximo ~1 envio por hora.
    novas = db.consultar("SELECT MAX(atualizado_em) AS u FROM ofertas WHERE fonte = 'ml_afiliados' "
                         "OR (aprovada = 1 AND link_loja IS NOT NULL)")
    antes_da_rodada = arq.exists() and mandar_antes_da_rodada(datetime.now(), arq.stat().st_mtime,
                                                              novas[0]["u"] if novas else None)
    if not arq.exists() or oce_nova or antes_da_rodada or time.time() - arq.stat().st_mtime > 55 * 60:
        ofs = db.consultar("SELECT * FROM ofertas WHERE atualizado_em >= datetime('now', 'localtime', '-36 hours') "
                           "AND (fonte = 'ml_afiliados' OR (aprovada = 1 AND link_loja IS NOT NULL)) ORDER BY id")
        for r in ofs:
            r["publicado_em"] = None
        arq.write_text(json.dumps(ofs, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        # resumo do histórico de preço (só quem tem 7+ dias) → selo "menor preço" também no site montado na nuvem
        (radar / "dados" / "historico.json").write_text(json.dumps(minimos(), separators=(",", ":")), encoding="utf-8")
    _publicar_loja(pasta, radar)
    try:  # 31/10 (E3): os NOSSOS itens da /amigo-secreto/ (a nuvem monta a página com eles + o radar da Shopee)
        (radar / "config" / "amigo_secreto.json").write_text(
            json.dumps(kits_amigo_secreto(pasta), ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as ex:  # noqa: BLE001 — sem os nossos itens a página sai só com o radar
        print("amigo secreto (itens da loja) falhou:", ex)
    try:  # 15/10 (dona: "pode encurtar a Océane"): páginas /o/<codigo>/ + conferência das que já subiram
        from vendas.integracoes import oceane_curto
        print(oceane_curto.ciclo())
    except Exception as ex:  # noqa: BLE001 — link curto é um extra: sem ele o grupo sai com o link comprido
        print("links curtos Océane falharam:", ex)
    try:  # 21/11 13h10 (dona: "Pode, link nosso"): páginas /c/<codigo>/ que contam o clique (todas as lojas)
        from vendas.integracoes import link_contador
        print(link_contador.ciclo())
    except Exception as ex:  # noqa: BLE001 — sem a página, o post sai com o link de sempre
        print("link que conta o clique falhou:", type(ex).__name__, str(ex)[:120])
    try:  # 16/10 (dona: "awin desconectar toda hora"): tidd.ly pela API da Awin, sem painel logado
        from vendas.integracoes import awin
        print("links curtos Awin:", awin.curtos_pendentes(10, log=lambda m: None))
    except Exception as ex:  # noqa: BLE001 — sem token/sem rede: sai o link comprido de sempre
        print("links curtos Awin falharam:", type(ex).__name__)
    # 05/10: logo escolhida pela dona (monograma creme + caramelo, Marca/Achadinhos/site).
    # 13/10 (dona: "não usamos mais!!!"): a logo ROSA antiga de dados/marca saiu até como reserva — sem a nova, não copia nada.
    nova = config.RAIZ / "Marca" / "Achadinhos" / "site"
    for destino in ("logo.png", "favicon.png"):
        fonte = nova / destino
        if fonte.exists():
            shutil.copyfile(fonte, pasta / destino)
    # 11/10 (auditoria): o workflow da nuvem só dispara com mudança em radar/**. Um conserto SÓ na /grupo ou na /links
    # (ex.: a guarda trocando o convite) não publicava sozinho → a impressão digital dessas páginas mora em radar/dados
    # e muda junto com elas.
    import hashlib
    digitais = [f"{sub} {hashlib.sha256((pasta / sub / 'index.html').read_bytes()).hexdigest()[:16]}"
                for sub in ("grupo", "links") if (pasta / sub / "index.html").exists()]
    if (pasta / "o").is_dir():  # 15/10: página /o/ nova também publica sem esperar o cron da nuvem
        digitais.append(f"o {len(list((pasta / 'o').glob('*/index.html')))}")
    if (pasta / "c").is_dir():  # 21/11: idem para o link que conta o clique
        digitais.append(f"c {len(list((pasta / 'c').glob('*/index.html')))}")
    (radar / "dados" / "paginas.txt").write_text("\n".join(digitais) + "\n", encoding="utf-8")
    git = ["git", "-C", str(pasta), "-c", "user.name=bellalucce", "-c", "user.email=bellalucce@users.noreply.github.com",
           "-c", "credential.helper=", "-c", "credential.helper=manager"]
    # 09/10: o PC desligou no meio de um push (08/10 17:32) e zerou index/refs do .git → site parado 3 h. O clone
    # local não guarda nada só dele (a nuvem é a fonte), então: .git quebrado vai para o lado e vem um clone novo.
    ok = subprocess.run(git + ["rev-parse", "-q", "--verify", "HEAD"], capture_output=True).returncode == 0
    r = subprocess.run(git + ["add", "-A"], capture_output=True, text=True) if ok else None
    if r is None or r.returncode != 0:
        _reclonar_site(pasta, git)
        r = subprocess.run(git + ["add", "-A"], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"git add falhou: {r.stderr.strip()[:200]}")
    if subprocess.run(git + ["diff", "--cached", "--quiet"]).returncode == 0:
        # 11/10 (auditoria do caminho do anúncio): push que falhava NÃO era repetido — o commit ficava só no PC até
        # aparecer outra mudança (um conserto do convite podia ficar horas sem ir ao ar)
        adiante = subprocess.run(git + ["rev-list", "--count", "origin/main..HEAD"], capture_output=True, text=True)
        if adiante.returncode == 0 and adiante.stdout.strip() not in ("", "0"):
            subprocess.run(git + ["pull", "-q", "--rebase", "origin", "main"], capture_output=True, text=True, timeout=120)
            r = subprocess.run(git + ["push", "-q", "origin", "main"], capture_output=True, text=True, timeout=120)
            return ("radar na nuvem atualizado (push repetido)" if r.returncode == 0
                    else f"push falhou de novo: {r.stderr.strip()[:200]}")
        return "radar na nuvem: nada novo"
    subprocess.run(git + ["commit", "-qm", "Radar: dados/código do PC"], check=True)
    subprocess.run(git + ["pull", "-q", "--rebase", "origin", "main"], capture_output=True, text=True, timeout=120)
    r = subprocess.run(git + ["push", "-q", "origin", "main"], capture_output=True, text=True, timeout=120)
    return "radar na nuvem atualizado" if r.returncode == 0 else f"push falhou: {r.stderr.strip()[:200]}"
