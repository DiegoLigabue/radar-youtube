"""Radar de Canais: um repositório, que cresce todo dia, de canais em inglês que
começaram a postar há pouco e já estão viralizando.

Foco: ideias de canais "dark" (sem rosto: narração, documentário, histórias),
com vídeos longos, buscados por nicho.

Uso:
    YOUTUBE_API_KEY=... python coletor/radar.py          # coleta real (descobre + atualiza)
    python coletor/radar.py --exemplo                     # recria o repositório com dados de exemplo

Cada execução:
  1. DESCOBRE canais novos: busca os vídeos mais vistos dos últimos dias para o
     público dos EUA, por nicho (um rodízio diário de buscas em inglês), descarta
     vlog, Shorts e viral de entretenimento, e guarda os canais de poucos vídeos cujo primeiro vídeo
     saiu há pouco e cujo conteúdo é em inglês.
  2. ATUALIZA os canais já guardados (inscritos, vídeos novos), começando pelos
     que estão há mais tempo sem atualizar.
Tudo dentro de um orçamento diário de cota. O repositório fica em
site/data/canais.json. Só usa a biblioteca padrão do Python (3.9+).
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple

RAIZ = Path(__file__).resolve().parent.parent
ARQUIVO_REPOSITORIO = RAIZ / "site" / "data" / "canais.json"
API = "https://www.googleapis.com/youtube/v3/"

# Custo de cada chamada na cota diária da API (10.000 unidades grátis por dia).
CUSTO = {"search": 100, "videos": 1, "channels": 1, "playlistItems": 1}

# Um canal criado tanto tempo antes do primeiro vídeo ganha a etiqueta
# "canal antigo, começou agora".
DIAS_CANAL_ANTIGO = 180
VIDEOS_POR_LISTA = 4
# Sobe quando as regras de descoberta mudam de verdade; com "versao_minima_criterios"
# no config, canais achados por regras antigas saem do repositório.
VERSAO_CRITERIOS = 2
DIAS_HISTORICO_INSCRITOS = 90


class CotaEsgotada(Exception):
    """A cota diária da API acabou; a coleta salva o que já tem."""


class NaoEncontrado(Exception):
    """O recurso não existe (por exemplo, um canal sem vídeos públicos)."""


# ---------------------------------------------------------------------------
# Nichos: tópicos que o YouTube atribui ao canal, e categorias de vídeo
# ---------------------------------------------------------------------------

TOPICOS = {
    "Religion": "Religioso", "Christianity": "Religioso", "Islam": "Religioso", "Spirituality": "Espiritualidade",
    "Video_game_culture": "Games", "Action_game": "Games", "Action-adventure_game": "Games",
    "Casual_game": "Games", "Music_video_game": "Games", "Puzzle_video_game": "Games", "Racing_video_game": "Games",
    "Role-playing_video_game": "Games", "Simulation_video_game": "Games", "Sports_game": "Games",
    "Strategy_video_game": "Games",
    "Music": "Música", "Hip_hop_music": "Música", "Pop_music": "Música", "Rock_music": "Música",
    "Electronic_music": "Música", "Country_music": "Música", "Classical_music": "Música",
    "Christian_music": "Música", "Jazz": "Música", "Rhythm_and_blues": "Música", "Soul_music": "Música",
    "Independent_music": "Música", "Reggae": "Música", "Music_of_Latin_America": "Música",
    "Film": "Filmes", "Television_program": "TV e Séries", "Performing_arts": "Artes",
    "Humour": "Humor", "Entertainment": "Entretenimento",
    "Society": "Sociedade", "Politics": "Política", "Military": "Militar", "Business": "Negócios",
    "Knowledge": "Conhecimento", "Technology": "Tecnologia", "Health": "Saúde",
    "Food": "Comida", "Fashion": "Moda", "Physical_attractiveness": "Beleza", "Physical_fitness": "Fitness",
    "Lifestyle_(sociology)": "Estilo de vida", "Hobby": "Hobbies", "Pet": "Pets", "Tourism": "Viagens",
    "Vehicle": "Carros e Veículos",
    "Sport": "Esportes", "Association_football": "Esportes", "American_football": "Esportes",
    "Baseball": "Esportes", "Basketball": "Esportes", "Boxing": "Esportes", "Cricket": "Esportes",
    "Golf": "Esportes", "Ice_hockey": "Esportes", "Mixed_martial_arts": "Esportes", "Motorsport": "Esportes",
    "Professional_wrestling": "Esportes", "Tennis": "Esportes", "Volleyball": "Esportes",
}
# Tópicos genéricos só valem quando o canal não tem nenhum mais específico.
TOPICOS_GENERICOS = {"Entretenimento", "Estilo de vida", "Sociedade", "Conhecimento"}

CATEGORIAS = {
    "1": "Filmes e Animação", "2": "Carros e Veículos", "10": "Música", "15": "Pets", "17": "Esportes",
    "19": "Viagens", "20": "Games", "22": "Pessoas e Blogs", "23": "Humor", "24": "Entretenimento",
    "25": "Notícias e Política", "26": "Estilo e Como fazer", "27": "Educação", "28": "Ciência e Tecnologia",
    "29": "Ativismo",
}


def nicho_do_canal(canal: dict, categoria_id: Optional[str]) -> str:
    nomes: List[str] = []
    for url in canal.get("topicDetails", {}).get("topicCategories", []):
        nome = TOPICOS.get(url.rsplit("/", 1)[-1])
        if nome and nome not in nomes:
            nomes.append(nome)
    especificos = [n for n in nomes if n not in TOPICOS_GENERICOS]
    if especificos:
        return especificos[0]
    if categoria_id in CATEGORIAS and CATEGORIAS[categoria_id] not in ("Entretenimento", "Pessoas e Blogs"):
        return CATEGORIAS[categoria_id]
    return nomes[0] if nomes else CATEGORIAS.get(categoria_id or "", "Outros")


# ---------------------------------------------------------------------------
# Acesso à API
# ---------------------------------------------------------------------------

Buscador = Callable[[str, Dict[str, str]], dict]


def buscador_http(chave: str) -> Buscador:
    def buscar(recurso: str, params: Dict[str, str]) -> dict:
        # A chave vai no cabeçalho, não na URL, para não aparecer em logs.
        consulta = urllib.parse.urlencode(params)
        req = urllib.request.Request(API + recurso + "?" + consulta,
                                     headers={"Accept": "application/json", "X-Goog-Api-Key": chave})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as erro:
            corpo = erro.read().decode("utf-8", "replace")
            if erro.code == 403 and "quota" in corpo.lower():
                raise CotaEsgotada(corpo[:300]) from erro
            if erro.code == 404:
                raise NaoEncontrado(recurso) from erro
            raise RuntimeError(f"YouTube API {recurso} respondeu {erro.code}: {corpo[:300]}") from erro

    return buscar


class Cliente:
    def __init__(self, buscar: Buscador, orcamento: int = 10 ** 9):
        self._buscar = buscar
        self.orcamento = orcamento
        self.cota_usada = 0

    def pode_gastar(self, unidades: int) -> bool:
        return self.cota_usada + unidades <= self.orcamento

    def _chamar(self, recurso: str, params: Dict[str, str]) -> dict:
        self.cota_usada += CUSTO[recurso]
        return self._buscar(recurso, params)

    def buscar_ids(self, *, busca: str, regiao: str, idioma: str, depois_de: datetime, paginas: int,
                   categoria: str = "", duracao: str = "") -> List[str]:
        ids: List[str] = []
        token = ""
        for _ in range(paginas):
            params = {
                "part": "id",
                "type": "video",
                "order": "viewCount",
                "maxResults": "50",
                "publishedAfter": depois_de.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "regionCode": regiao,
                "relevanceLanguage": idioma,
            }
            if busca:
                params["q"] = busca
            if categoria:
                params["videoCategoryId"] = categoria
            if duracao:
                params["videoDuration"] = duracao  # "long" = mais de 20 min; "medium" = 4 a 20 min
            if token:
                params["pageToken"] = token
            resposta = self._chamar("search", params)
            ids += [i["id"]["videoId"] for i in resposta.get("items", []) if i.get("id", {}).get("videoId")]
            token = resposta.get("nextPageToken", "")
            if not token:
                break
        return ids

    def em_alta(self, regiao: str, paginas: int = 4) -> List[dict]:
        videos: List[dict] = []
        token = ""
        for _ in range(paginas):
            params = {"part": "snippet,statistics,contentDetails", "chart": "mostPopular",
                      "regionCode": regiao, "maxResults": "50"}
            if token:
                params["pageToken"] = token
            resposta = self._chamar("videos", params)
            videos += resposta.get("items", [])
            token = resposta.get("nextPageToken", "")
            if not token:
                break
        return videos

    def videos(self, ids: Iterable[str]) -> List[dict]:
        return self._em_lotes("videos", "snippet,statistics,contentDetails", ids)

    def canais(self, ids: Iterable[str]) -> List[dict]:
        return self._em_lotes("channels", "snippet,statistics,topicDetails", ids)

    def uploads(self, canal_id: str) -> Tuple[List[dict], bool]:
        """Vídeos públicos do canal, do mais antigo para o mais novo, e se há mais de 50.

        A playlist de uploads de um canal "UCxxxx" é "UUxxxx". A primeira página
        traz os 50 mais recentes por 1 unidade; com até 50 vídeos, traz todos.
        """
        try:
            resposta = self._chamar("playlistItems", {"part": "snippet,contentDetails", "maxResults": "50",
                                                      "playlistId": "UU" + canal_id[2:]})
        except NaoEncontrado:
            return [], False
        itens = []
        for item in resposta.get("items", []):
            cd, sn = item.get("contentDetails", {}), item.get("snippet", {})
            if cd.get("videoId") and cd.get("videoPublishedAt"):
                itens.append({"id": cd["videoId"], "titulo": sn.get("title", ""), "publicado_em": cd["videoPublishedAt"]})
        itens.sort(key=lambda v: ler_data(v["publicado_em"]))
        return itens, bool(resposta.get("nextPageToken"))

    def _em_lotes(self, recurso: str, partes: str, ids: Iterable[str]) -> List[dict]:
        unicos = list(dict.fromkeys(ids))
        itens: List[dict] = []
        for i in range(0, len(unicos), 50):
            resposta = self._chamar(recurso, {"part": partes, "id": ",".join(unicos[i:i + 50]), "maxResults": "50"})
            itens += resposta.get("items", [])
        return itens


# ---------------------------------------------------------------------------
# Regras
# ---------------------------------------------------------------------------

def ler_data(texto: str) -> datetime:
    return datetime.fromisoformat(texto.replace("Z", "+00:00"))


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def duracao_segundos(texto: str) -> int:
    """Converte a duração ISO 8601 do YouTube (ex.: PT1H2M3S) em segundos."""
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", texto or "")
    if not m:
        return 0
    dias, horas, minutos, segundos = (int(g) if g else 0 for g in m.groups())
    return ((dias * 24 + horas) * 60 + minutos) * 60 + segundos


def num(estatisticas: dict, campo: str) -> Optional[int]:
    valor = estatisticas.get(campo)
    return int(valor) if valor is not None else None


PALAVRAS_INGLES = set("""
the a an and or of to in on for with is are was were be been this that these those it its you your my
i we they he she his her our their what why how who when where which can will just not no do does did
have has had vs from at by about best new day days first last every get got make made try tried
""".split())
PALAVRAS_OUTRAS = set("""
de da do das dos que para com não uma um os as em na no por mais como meu minha você é
el la los las del por para con una un es en lo que más mi tu y o pero muy cómo qué
le les des du est et une un pour avec dans sur pas mon ma vous je
der die das und ist nicht ein eine mit für auf ich du sie zu den dem
il lo gli di che per con non sono una un della
yang dan di ini itu untuk dengan tidak aku kamu
""".split()) - PALAVRAS_INGLES


def titulo_em_ingles(titulo: str) -> bool:
    """Regra simples: alfabeto latino e mais palavras típicas do inglês que de outras línguas."""
    letras = [ch for ch in titulo if ch.isalpha()]
    if not letras:
        return False
    nao_latinas = sum(1 for ch in letras if ord(ch) > 0x24F)  # fora do latim básico e estendido
    if nao_latinas / len(letras) > 0.2:
        return False
    palavras = re.findall(r"[a-zà-ÿ']+", titulo.lower())
    ingles = sum(p in PALAVRAS_INGLES for p in palavras)
    outras = sum(p in PALAVRAS_OUTRAS for p in palavras)
    return ingles >= outras


def idioma_aceito(video: dict, cfg: dict) -> bool:
    """O idioma declarado do áudio (se houver) e o título precisam ser do idioma alvo."""
    alvo = (cfg.get("idioma") or "").lower()
    if not alvo:
        return True
    sn = video.get("snippet", {})
    declarado = (sn.get("defaultAudioLanguage") or sn.get("defaultLanguage") or "").lower()
    if declarado and declarado.split("-")[0] != alvo:
        return False
    if alvo == "en" and cfg.get("exigir_titulo_em_ingles", True):
        return titulo_em_ingles(sn.get("title", ""))
    return True


def pais_aceito(canal: dict, cfg: dict) -> bool:
    alvo = cfg.get("pais_do_canal")
    if not alvo:
        return True
    pais = canal.get("snippet", {}).get("country")
    return pais == alvo if pais else cfg.get("aceitar_canal_sem_pais", True)


def video_viralizando(video: dict, cfg: dict, agora: datetime) -> bool:
    sn = video.get("snippet", {})
    if "publishedAt" not in sn or "channelId" not in sn:
        return False
    recente = agora - ler_data(sn["publishedAt"]) <= timedelta(days=cfg["janela_videos_dias"])
    views = num(video.get("statistics", {}), "viewCount") or 0
    longo = duracao_segundos(video.get("contentDetails", {}).get("duration", "")) >= duracao_minima_s(cfg)
    categoria_ok = sn.get("categoryId") not in cfg.get("categorias_excluidas", [])
    return (recente and longo and categoria_ok and views >= cfg["min_visualizacoes"] and idioma_aceito(video, cfg)
            and not titulo_excluido(sn.get("title", ""), cfg))


def titulo_excluido(titulo: str, cfg: dict) -> bool:
    """Título com cara de vlog, Short ou viral de entretenimento (fácil de reconhecer, difícil de replicar)."""
    t = titulo.lower()
    return any(re.search(r"(?<!\w)" + re.escape(p.lower()) + r"(?!\w)", t) for p in cfg.get("palavras_excluidas", []))


def faixas_de_duracao(cfg: dict) -> List[str]:
    """Faixas do filtro de duração da busca ("medium" = 4 a 20 min, "long" = mais de 20 min)."""
    faixas = cfg.get("duracao_busca", "")
    return [faixas] if isinstance(faixas, str) else list(faixas) or [""]


def duracao_minima_s(cfg: dict) -> int:
    return int(cfg.get("duracao_minima_minutos", 0) * 60)


def perfil_de_duracao(videos: List[dict], cfg: dict) -> dict:
    """Que parte dos vídeos do canal é longa, e a duração média."""
    duracoes = [v["duracao_s"] for v in videos if v.get("duracao_s")]
    if not duracoes:
        return {}
    longos = sum(d >= duracao_minima_s(cfg) for d in duracoes)
    return {"pct_longos": round(longos / len(duracoes), 2), "duracao_media_s": round(sum(duracoes) / len(duracoes))}


def formato_aceito(entrada: dict, cfg: dict) -> bool:
    """Canal de vídeos longos: a maior parte dos vídeos passa da duração mínima."""
    pct = entrada.get("pct_longos")
    if pct is not None and pct < cfg.get("proporcao_minima_longos", 0):
        return False
    vistos = {v["id"]: v for v in entrada.get("primeiros_videos", []) + entrada.get("ultimos_videos", [])}
    excluidos = sum(titulo_excluido(v.get("titulo", ""), cfg) for v in vistos.values())
    return not vistos or excluidos / len(vistos) <= cfg.get("proporcao_maxima_excluidos", 1)


def canal_candidato(canal: dict, cfg: dict) -> bool:
    """Filtros baratos, antes de gastar cota lendo os vídeos do canal."""
    qtd = num(canal.get("statistics", {}), "videoCount")
    return qtd is not None and 0 < qtd <= cfg["max_videos_do_canal"] and pais_aceito(canal, cfg)


def e_raro(canal: dict, cfg: dict) -> bool:
    """Média por vídeo bem acima do tamanho do canal."""
    media, inscritos = canal.get("views_medias"), canal.get("inscritos")
    if media is None or inscritos is None:
        return False
    return media >= cfg["raro_media_minima"] and media >= cfg["raro_vezes_inscritos"] * max(inscritos, 1)


def rodizio_de_nichos(cfg: dict) -> List[Tuple[str, str]]:
    """(busca, nicho) intercalando os nichos, para cada dia tocar em muitos nichos."""
    listas = [[(b, nicho) for b in buscas] for nicho, buscas in cfg.get("nichos", {}).items()]
    return [lista[i] for i in range(max(map(len, listas), default=0)) for lista in listas if i < len(lista)]


def buscas_do_dia(cfg: dict, agora: datetime) -> List[Tuple[str, str, str]]:
    """(busca, categoria, nicho): fixas + categorias + uma fatia do rodízio de nichos, que muda a cada dia."""
    rodizio = rodizio_de_nichos(cfg) + [(b, "") for b in cfg.get("buscas_rotativas", [])]
    k = min(cfg.get("buscas_por_dia", cfg.get("rotativas_por_dia", 0)), len(rodizio))
    inicio = (agora.toordinal() * k) % len(rodizio) if rodizio else 0
    fatia = [rodizio[(inicio + i) % len(rodizio)] for i in range(k)]
    return ([(b, "", "") for b in cfg.get("buscas", [])] + [("", c, "") for c in cfg.get("categorias", {})]
            + [(b, "", nicho) for b, nicho in fatia])


# ---------------------------------------------------------------------------
# O repositório
# ---------------------------------------------------------------------------

def aplicar_estatisticas(entrada: dict, canal: dict, cfg: dict, agora: datetime) -> None:
    sn, st = canal.get("snippet", {}), canal.get("statistics", {})
    entrada["nome"] = sn.get("title", entrada.get("nome", ""))
    entrada["avatar"] = sn.get("thumbnails", {}).get("default", {}).get("url") or entrada.get("avatar")
    entrada["pais"] = sn.get("country")
    entrada["inscritos"] = None if st.get("hiddenSubscriberCount") else num(st, "subscriberCount")
    entrada["views_totais"] = num(st, "viewCount")
    entrada["qtd_videos"] = num(st, "videoCount")
    qtd, total = entrada["qtd_videos"], entrada["views_totais"]
    entrada["views_medias"] = round(total / qtd) if total is not None and qtd else None
    if entrada["inscritos"] is not None:
        historico = entrada.setdefault("historico_inscritos", {})
        historico[agora.strftime("%Y-%m-%d")] = entrada["inscritos"]
        for dia in sorted(historico)[:-DIAS_HISTORICO_INSCRITOS]:
            del historico[dia]
    entrada["raro"] = e_raro(entrada, cfg)
    entrada["atualizado_em"] = iso(agora)


def nova_entrada(canal: dict, lista: List[dict], gatilho: dict, cfg: dict, agora: datetime) -> dict:
    criado = ler_data(canal["snippet"]["publishedAt"])
    primeiro = ler_data(lista[0]["publicado_em"])
    entrada = {
        "id": canal["id"],
        "criado_em": canal["snippet"]["publishedAt"],
        "primeiro_video_em": lista[0]["publicado_em"],
        "canal_antigo": (primeiro - criado).days >= DIAS_CANAL_ANTIGO,
        "descoberto_em": iso(agora),
        "criterios": VERSAO_CRITERIOS,
        "nicho": gatilho.get("_nicho") or nicho_do_canal(canal, gatilho.get("snippet", {}).get("categoryId")),
        "descoberto_por": {"id": gatilho["id"], "titulo": gatilho.get("snippet", {}).get("title", "")},
        "primeiros_videos": [dict(v) for v in lista[:VIDEOS_POR_LISTA]],
        "ultimos_videos": [dict(v) for v in reversed(lista[-VIDEOS_POR_LISTA:])],
        **perfil_de_duracao(lista, cfg),
    }
    aplicar_estatisticas(entrada, canal, cfg, agora)
    return entrada


def detalhar(cliente: Cliente, listas: List[List[dict]]) -> None:
    """Views, duração e miniatura de todos os vídeos das listas (1 unidade a cada 50 vídeos)."""
    alvos = [v for lista in listas for v in lista]
    if not alvos or not cliente.pode_gastar(len(alvos) // 50 + 1):
        return
    dados = {v["id"]: v for v in cliente.videos(v["id"] for v in alvos)}
    for v in alvos:
        d = dados.get(v["id"])
        v["thumb"] = f"https://i.ytimg.com/vi/{v['id']}/mqdefault.jpg"
        if d:
            v["views"] = num(d.get("statistics", {}), "viewCount")
            v["duracao_s"] = duracao_segundos(d.get("contentDetails", {}).get("duration", ""))


def descobrir(cliente: Cliente, cfg: dict, agora: datetime, conhecidos: set) -> Tuple[List[dict], int, Optional[str]]:
    """Novos canais para o repositório; devolve (entradas, vídeos analisados, aviso)."""
    depois_de = agora - timedelta(days=cfg["janela_videos_dias"])
    reserva = cfg["reserva_para_atualizar"]
    paginas = cfg["paginas_por_busca"]
    faixas = faixas_de_duracao(cfg)
    aviso = None
    videos: List[dict] = []
    for regiao in cfg["regioes"]:
        if cfg.get("incluir_em_alta", False) and cliente.pode_gastar(4 + reserva):
            videos += cliente.em_alta(regiao)
        for busca, categoria, nicho in buscas_do_dia(cfg, agora):
            if not cliente.pode_gastar(len(faixas) * paginas * (CUSTO["search"] + 1) + reserva):
                aviso = "O orçamento diário acabou antes de todas as buscas; o restante fica para amanhã."
                break
            ids: List[str] = []
            for duracao in faixas:
                ids += cliente.buscar_ids(busca=busca, regiao=regiao, idioma=cfg["idioma"], depois_de=depois_de,
                                          paginas=paginas, categoria=categoria, duracao=duracao)
            ja_vistos = {v["id"] for v in videos}
            achados = cliente.videos(i for i in ids if i not in ja_vistos)
            for v in achados:
                v["_nicho"] = nicho
            videos += achados

    # O vídeo mais visto de cada canal desconhecido é o "gatilho" da descoberta.
    gatilhos: Dict[str, dict] = {}
    for v in videos:
        cid = v.get("snippet", {}).get("channelId")
        if cid in conhecidos or not video_viralizando(v, cfg, agora):
            continue
        atual = gatilhos.get(cid)
        if not atual or num(v["statistics"], "viewCount") > num(atual["statistics"], "viewCount"):
            gatilhos[cid] = v
    if not gatilhos:
        return [], len(videos), aviso

    canais = cliente.canais(gatilhos)
    limite = timedelta(days=cfg["primeiro_video_max_dias"])
    pares = []
    for canal in canais:
        if not canal_candidato(canal, cfg):
            continue
        if not cliente.pode_gastar(3):
            aviso = "O orçamento diário acabou no meio da descoberta; o restante fica para amanhã."
            break
        lista, mais = cliente.uploads(canal["id"])
        if mais or not lista or agora - ler_data(lista[0]["publicado_em"]) > limite:
            continue
        pares.append((canal, lista))
    detalhar(cliente, [lista for _, lista in pares])
    novos = [nova_entrada(canal, lista, gatilhos[canal["id"]], cfg, agora) for canal, lista in pares]
    return [e for e in novos if formato_aceito(e, cfg)], len(videos), aviso


def atualizar(cliente: Cliente, repositorio: Dict[str, dict], cfg: dict, agora: datetime, pular: set) -> int:
    """Atualiza os canais há mais tempo sem atualizar, até o limite e o orçamento."""
    fila = sorted((e for e in repositorio.values() if e["id"] not in pular and not e.get("indisponivel")),
                  key=lambda e: e["atualizado_em"])
    escolhidos = []
    for e in fila[:cfg["max_atualizacoes_por_dia"]]:
        # ~1 do playlistItems + frações de channels e videos por canal.
        if not cliente.pode_gastar(len(escolhidos) * 2 + 4):
            break
        escolhidos.append(e)
    if not escolhidos:
        return 0
    dados = {c["id"]: c for c in cliente.canais(e["id"] for e in escolhidos)}
    atualizados = []
    listas = []
    for e in escolhidos:
        canal = dados.get(e["id"])
        if not canal:
            e["indisponivel"] = True
            e["atualizado_em"] = iso(agora)
            continue
        aplicar_estatisticas(e, canal, cfg, agora)
        if not cliente.pode_gastar(2):
            break
        lista, _ = cliente.uploads(e["id"])
        listas.append((e, lista))
        atualizados.append(e)
    detalhar(cliente, [lista for _, lista in listas])
    for e, lista in listas:
        if lista:
            e["ultimos_videos"] = [dict(v) for v in reversed(lista[-VIDEOS_POR_LISTA:])]
            e.update(perfil_de_duracao(lista, cfg))
    return len(atualizados)


def remover_fora_do_formato(repositorio: Dict[str, dict], cfg: dict) -> int:
    """Tira do repositório os canais que postam principalmente vídeos curtos.

    Canais guardados antes dessa regra são avaliados pelos vídeos já mostrados.
    """
    fora = []
    for cid, e in repositorio.items():
        if "pct_longos" not in e:
            vistos = {v["id"]: v for v in e.get("primeiros_videos", []) + e.get("ultimos_videos", [])}
            e.update(perfil_de_duracao(list(vistos.values()), cfg))
        if not formato_aceito(e, cfg) or e.get("criterios", 1) < cfg.get("versao_minima_criterios", 1):
            fora.append(cid)
    for cid in fora:
        del repositorio[cid]
    return len(fora)


def ler_repositorio(caminho: Path) -> dict:
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"canais": {}}
    if dados.get("exemplo"):
        return {"canais": {}}  # dados de exemplo nunca se misturam com os reais
    return {**dados, "canais": {c["id"]: c for c in dados.get("canais", [])}}


def gravar_repositorio(repo: dict, caminho: Path) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    nichos: Dict[str, int] = {}
    for c in repo["canais"].values():
        nichos[c["nicho"]] = nichos.get(c["nicho"], 0) + 1
    saida = {**repo, "nichos": nichos,
             "canais": sorted(repo["canais"].values(), key=lambda c: c["descoberto_em"], reverse=True)}
    temp = caminho.with_suffix(".json.tmp")
    temp.write_text(json.dumps(saida, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    temp.replace(caminho)


def executar(cliente: Cliente, repo: dict, cfg: dict, agora: datetime) -> dict:
    aviso = None
    novos: List[dict] = []
    analisados = atualizados = 0
    try:
        novos, analisados, aviso = descobrir(cliente, cfg, agora, set(repo["canais"]))
        for e in novos:
            repo["canais"][e["id"]] = e
        atualizados = atualizar(cliente, repo["canais"], cfg, agora, {e["id"] for e in novos})
    except CotaEsgotada:
        aviso = "A cota da API acabou no meio da coleta; o que já foi coletado está salvo."
        for e in novos:
            repo["canais"][e["id"]] = e
    removidos = remover_fora_do_formato(repo["canais"], cfg)
    repo["atualizado_em"] = iso(agora)
    repo["exemplo"] = False
    repo["ultima_coleta"] = {"em": iso(agora), "novos": len(novos), "atualizados": atualizados, "removidos": removidos,
                             "videos_analisados": analisados, "cota_usada": cliente.cota_usada, "aviso": aviso}
    return repo


# ---------------------------------------------------------------------------
# Dados de exemplo (para ver o site sem chave de API)
# ---------------------------------------------------------------------------

def repositorio_de_exemplo(cfg: dict, agora: datetime, semente: int = 7) -> dict:
    rnd = random.Random(semente)
    titulos = ["The Dark History of the Roman Empire", "What Happened to the Lost Colony of Roanoke?",
               "The Book of Enoch: The Forbidden Story", "Why the Ocean Floor Still Terrifies Scientists",
               "The Rise and Fall of the Richest Man Who Ever Lived", "History for Sleep: Life in Medieval London",
               "The Plane That Vanished Over the Pacific", "Stoicism: How to Stay Calm in Chaos",
               "The Strangest Cult in American History", "Inside the Largest Megaproject Ever Abandoned",
               "Greek Gods Nobody Talks About", "The Spy Who Fooled Two Empires", "3 Hours of Unsolved Mysteries",
               "How Pirates Really Lived", "The Untold Story of the Titanic's Sister Ship"]
    nichos = list(cfg.get("nichos", {})) or ["História", "Mistério", "Bíblia e religião"]
    nomes = ["Prime", "Daily", "Labs", "Explained", "Studio", "Kitchen", "Garage", "Plays", "Tested", "Vault"]
    repo = {"canais": {}}
    for i in range(18):
        dias = rnd.randint(3, 58)
        antigo = rnd.random() < 0.3
        criado = agora - timedelta(days=dias + (rnd.randint(400, 3000) if antigo else rnd.randint(0, 3)))
        qtd = rnd.randint(3, 28)
        inscritos = int(10 ** rnd.uniform(2.5, 5.1))
        datas = sorted(agora - timedelta(days=dias * rnd.random()) for _ in range(qtd - 1)) + [agora - timedelta(days=dias)]
        datas.sort()
        lista = [{"id": f"ex{i:02d}{j:02d}", "titulo": rnd.choice(titulos), "publicado_em": iso(d),
                  "views": int(inscritos * 10 ** rnd.uniform(-0.5, 1.6)), "duracao_s": rnd.choice([935, 1012, 1388, 1745, 2410, 3540]),
                  "thumb": ""} for j, d in enumerate(datas)]
        views_totais = sum(v["views"] for v in lista)
        cid = f"UCexemplo{i:02d}xxxxxxxxxxxxx"
        canal = {"id": cid, "snippet": {"title": f"{rnd.choice(nomes)} {rnd.choice(['Discovery', 'Channel', 'TV', 'Lab'])} {i + 1}",
                                         "publishedAt": iso(criado), "thumbnails": {}},
                 "statistics": {"subscriberCount": str(inscritos), "viewCount": str(views_totais), "videoCount": str(qtd)}}
        gatilho = {"id": lista[-1]["id"], "snippet": {"title": lista[-1]["titulo"]}}
        e = nova_entrada(canal, lista, gatilho, cfg, agora - timedelta(days=rnd.randint(0, 6)))
        e["nicho"] = rnd.choice(nichos)
        aplicar_estatisticas(e, canal, cfg, agora)
        repo["canais"][cid] = e
    repo.update({"atualizado_em": iso(agora), "exemplo": True,
                 "ultima_coleta": {"em": iso(agora), "novos": 4, "atualizados": 14, "videos_analisados": 0,
                                   "cota_usada": 0, "aviso": None}})
    return repo


def estimar_cota(cfg: dict) -> int:
    buscas = (len(cfg.get("buscas", [])) + len(cfg.get("categorias", {}))
              + cfg.get("buscas_por_dia", cfg.get("rotativas_por_dia", 0))) \
        * len(faixas_de_duracao(cfg))
    por_regiao = buscas * cfg["paginas_por_busca"] * (CUSTO["search"] + 1) + 4
    return min(len(cfg["regioes"]) * por_regiao + cfg["reserva_para_atualizar"], cfg["orcamento_diario"])


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default=str(RAIZ / "config.json"))
    parser.add_argument("--saida", default=str(ARQUIVO_REPOSITORIO))
    parser.add_argument("--exemplo", action="store_true", help="recria o repositório com dados de exemplo")
    args = parser.parse_args(argv)

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    caminho = Path(args.saida)
    agora = datetime.now(timezone.utc).replace(microsecond=0)

    if args.exemplo:
        repo = repositorio_de_exemplo(cfg, agora)
    else:
        chave = os.environ.get("YOUTUBE_API_KEY", "").strip()
        if not chave:
            print("Defina YOUTUBE_API_KEY (ou use --exemplo).", file=sys.stderr)
            return 2
        print(f"Orçamento: até {cfg['orcamento_diario']} de 10.000 unidades (previsto ~{estimar_cota(cfg)}).")
        repo = executar(Cliente(buscador_http(chave), cfg["orcamento_diario"]), ler_repositorio(caminho), cfg, agora)

    gravar_repositorio(repo, caminho)
    c = repo["ultima_coleta"]
    print(f"Repositório: {len(repo['canais'])} canais. Hoje: {c['novos']} novos, {c['atualizados']} atualizados, "
          f"{c['videos_analisados']} vídeos analisados, cota usada {c['cota_usada']}.")
    if c.get("aviso"):
        print("Aviso:", c["aviso"], file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
