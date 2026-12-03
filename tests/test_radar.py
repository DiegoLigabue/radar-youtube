import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "coletor"))
import radar  # noqa: E402

AGORA = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
CFG = {"regioes": ["US"], "idioma": "en", "exigir_titulo_em_ingles": True, "pais_do_canal": None,
       "aceitar_canal_sem_pais": True, "janela_videos_dias": 7, "min_visualizacoes": 10000,
       "primeiro_video_max_dias": 60, "max_videos_do_canal": 30, "raro_media_minima": 50000,
       "raro_vezes_inscritos": 5, "buscas": [""], "categorias": {"20": "Gaming"},
       "buscas_rotativas": ["bible", "AI", "cars", "dogs"], "rotativas_por_dia": 2, "paginas_por_busca": 1,
       "incluir_em_alta": True, "orcamento_diario": 9500, "reserva_para_atualizar": 10,
       "max_atualizacoes_por_dia": 100, "duracao_busca": ["medium", "long"], "duracao_minima_minutos": 15,
       "proporcao_minima_longos": 0.8}


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def dias_atras(d):
    return iso(AGORA - timedelta(days=d))


def video(vid, canal, horas, views, titulo="How I made my first game", idioma=None, categoria="20", duracao="PT25M"):
    sn = {"title": titulo, "channelId": canal, "publishedAt": iso(AGORA - timedelta(hours=horas)), "categoryId": categoria}
    if idioma:
        sn["defaultAudioLanguage"] = idioma
    return {"id": vid, "snippet": sn, "statistics": {"viewCount": str(views)}, "contentDetails": {"duration": duracao}}


def canal(cid, criado_dias, inscritos, qtd=5, views=100000, topicos=(), oculto=False):
    return {"id": cid, "snippet": {"title": cid, "publishedAt": dias_atras(criado_dias)},
            "statistics": {"subscriberCount": str(inscritos), "viewCount": str(views), "videoCount": str(qtd),
                           "hiddenSubscriberCount": oculto},
            "topicDetails": {"topicCategories": [f"https://en.wikipedia.org/wiki/{t}" for t in topicos]}}


def playlist(*dias, mais=False):
    r = {"items": [{"snippet": {"title": f"v{d}"}, "contentDetails": {"videoId": f"pl{d}", "videoPublishedAt": dias_atras(d)}}
                   for d in dias]}
    if mais:
        r["nextPageToken"] = "x"
    return r


class ApiFalsa:
    """Simula a API: vídeos, canais e playlists configuráveis; registra as chamadas."""

    def __init__(self, videos=(), em_alta=(), canais=(), playlists=None, busca_ids=("v1",), duracao="PT24M"):
        self.duracao = duracao
        self.videos = {v["id"]: v for v in videos}
        self.em_alta = list(em_alta)
        self.canais = {c["id"]: c for c in canais}
        self.playlists = playlists or {}
        self.busca_ids = list(busca_ids)
        self.chamadas = []

    def __call__(self, recurso, params):
        self.chamadas.append((recurso, params))
        if recurso == "search":
            return {"items": [{"id": {"videoId": i}} for i in self.busca_ids]}
        if recurso == "videos" and params.get("chart"):
            return {"items": self.em_alta}
        if recurso == "videos":
            ids = params["id"].split(",")
            return {"items": [self.videos.get(i) or {"id": i, "statistics": {"viewCount": "777"},
                                                     "contentDetails": {"duration": self.duracao}} for i in ids]}
        if recurso == "channels":
            return {"items": [self.canais[i] for i in params["id"].split(",") if i in self.canais]}
        if recurso == "playlistItems":
            cid = "UC" + params["playlistId"][2:]
            if cid not in self.playlists:
                raise radar.NaoEncontrado(recurso)
            return self.playlists[cid]
        raise AssertionError(recurso)

    def contar(self, recurso):
        return sum(1 for r, _ in self.chamadas if r == recurso)


class Basicos(unittest.TestCase):
    def test_duracao(self):
        self.assertEqual(radar.duracao_segundos("PT45S"), 45)
        self.assertEqual(radar.duracao_segundos("PT1H2M3S"), 3723)
        self.assertEqual(radar.duracao_segundos("P1DT1M"), 86460)
        self.assertEqual(radar.duracao_segundos(""), 0)

    def test_titulos(self):
        for t in ["I tried living on $1 for 7 days", "How to fix your sleep", "MrBeast vs 100 Kids",
                  "Minecraft but every block is TNT", "This changed everything", "Day 12 of building my startup"]:
            self.assertTrue(radar.titulo_em_ingles(t), t)
        for t in ["Como fazer pão em casa", "Cómo ganar dinero con una idea", "Le meilleur jour de ma vie",
                  "Das ist nicht normal", "Cara membuat kopi yang enak", "東京で一番安いラーメン", "Как заработать деньги"]:
            self.assertFalse(radar.titulo_em_ingles(t), t)

    def test_audio_declarado(self):
        self.assertFalse(radar.idioma_aceito(video("v", "c", 1, 1, titulo="Best day ever", idioma="pt-BR"), CFG))
        self.assertTrue(radar.idioma_aceito(video("v", "c", 1, 1, titulo="Best day ever", idioma="en-US"), CFG))

    def test_nicho(self):
        self.assertEqual(radar.nicho_do_canal(canal("c", 1, 1, topicos=["Lifestyle_(sociology)", "Religion"]), "22"), "Religioso")
        self.assertEqual(radar.nicho_do_canal(canal("c", 1, 1, topicos=["Entertainment"]), "28"), "Ciência e Tecnologia")
        self.assertEqual(radar.nicho_do_canal(canal("c", 1, 1, topicos=["Entertainment"]), "24"), "Entretenimento")
        self.assertEqual(radar.nicho_do_canal(canal("c", 1, 1), None), "Outros")

    def test_raro(self):
        self.assertTrue(radar.e_raro({"views_medias": 139000, "inscritos": 10000}, CFG))
        self.assertFalse(radar.e_raro({"views_medias": 14000, "inscritos": 992}, CFG))  # média baixa
        self.assertFalse(radar.e_raro({"views_medias": 90000, "inscritos": 50000}, CFG))  # < 5x inscritos
        self.assertFalse(radar.e_raro({"views_medias": 90000, "inscritos": None}, CFG))

    def test_rodizio_muda_a_cada_dia(self):
        hoje = radar.buscas_do_dia(CFG, AGORA)
        amanha = radar.buscas_do_dia(CFG, AGORA + timedelta(days=1))
        self.assertEqual(hoje[:2], [("", "", ""), ("", "20", "")])
        self.assertEqual(len(hoje), 4)
        self.assertNotEqual(hoje[2:], amanha[2:])

    def test_rodizio_de_nichos_intercala(self):
        cfg = dict(CFG, buscas=[], categorias={}, buscas_rotativas=[], buscas_por_dia=3,
                   nichos={"Mistério": ["unsolved mysteries", "strange disappearances"], "Bíblia": ["book of enoch"],
                           "Guerra": ["ww2 documentary"]})
        self.assertEqual(radar.rodizio_de_nichos(cfg), [("unsolved mysteries", "Mistério"), ("book of enoch", "Bíblia"),
                                                        ("ww2 documentary", "Guerra"), ("strange disappearances", "Mistério")])
        dias = [radar.buscas_do_dia(cfg, AGORA + timedelta(days=d)) for d in range(4)]
        self.assertTrue(all(len(d) == 3 for d in dias))
        self.assertEqual({b for d in dias for b, _, _ in d}, {"unsolved mysteries", "strange disappearances",
                                                               "book of enoch", "ww2 documentary"})

    def test_titulos_de_vlog_e_viral_sao_excluidos(self):
        cfg = dict(CFG, palavras_excluidas=["vlog", "i tried", "#shorts", "reaction", "my wife"])
        self.assertTrue(radar.titulo_excluido("I Tried Living Like a Medieval Peasant", cfg))
        self.assertTrue(radar.titulo_excluido("Paris VLOG day 3", cfg))
        self.assertTrue(radar.titulo_excluido("Reaction to the new trailer #shorts", cfg))
        self.assertFalse(radar.titulo_excluido("The Dark History of the Roman Empire", cfg))
        self.assertFalse(radar.titulo_excluido("Mysterious Reactions in Ancient Alchemy", cfg))  # palavra inteira


class Descoberta(unittest.TestCase):
    def cenario(self, **extra):
        videos = [video("v1", "UCnovo", 10, 50000), video("v-port", "UCport", 10, 90000, titulo="Como fazer pão em casa"),
                  video("v-velho", "UCvelho", 10, 50000), video("v-muitos", "UCmuitos", 10, 50000),
                  video("v-pouco", "UCpouco", 10, 500)]
        canais = [canal("UCnovo", 2000, 1000, qtd=6, topicos=["Religion"]), canal("UCport", 30, 1000),
                  canal("UCvelho", 400, 1000), canal("UCmuitos", 30, 1000, qtd=300), canal("UCpouco", 30, 1000)]
        playlists = {"UCnovo": playlist(1, 3, 5, 8, 12, 20), "UCvelho": playlist(5, 200), "UCport": playlist(5)}
        return ApiFalsa(videos=videos, canais=canais, playlists=playlists,
                        busca_ids=["v1", "v-port", "v-velho", "v-muitos", "v-pouco"], **extra)

    def test_descobre_so_o_canal_certo(self):
        api = self.cenario()
        novos, analisados, aviso = radar.descobrir(radar.Cliente(api), CFG, AGORA, conhecidos=set())
        self.assertIsNone(aviso)
        self.assertEqual([e["id"] for e in novos], ["UCnovo"])
        e = novos[0]
        self.assertEqual(e["nicho"], "Religioso")
        self.assertTrue(e["canal_antigo"])
        self.assertEqual(e["primeiro_video_em"], dias_atras(20))
        self.assertEqual([v["id"] for v in e["primeiros_videos"]], ["pl20", "pl12", "pl8", "pl5"])
        self.assertEqual([v["id"] for v in e["ultimos_videos"]], ["pl1", "pl3", "pl5", "pl8"])
        self.assertEqual(e["primeiros_videos"][0]["views"], 777)
        self.assertEqual(e["descoberto_por"]["id"], "v1")
        # Só lê a playlist de quem passou nos filtros baratos (poucos vídeos):
        lidas = {p["playlistId"] for r, p in api.chamadas if r == "playlistItems"}
        self.assertEqual(lidas, {"UUnovo", "UUvelho"})

    def test_nao_redescobre_canal_conhecido(self):
        novos, _, _ = radar.descobrir(radar.Cliente(self.cenario()), CFG, AGORA, conhecidos={"UCnovo"})
        self.assertEqual(novos, [])

    def test_canal_com_mais_de_50_videos_publicos_fica_de_fora(self):
        api = self.cenario()
        api.playlists["UCnovo"] = playlist(1, 2, mais=True)
        novos, _, _ = radar.descobrir(radar.Cliente(api), CFG, AGORA, conhecidos=set())
        self.assertEqual(novos, [])

    def test_orcamento_corta_as_buscas(self):
        api = self.cenario()
        cliente = radar.Cliente(api, orcamento=250)  # dá para 1 busca (101) + reserva, não para 4
        novos, _, aviso = radar.descobrir(cliente, CFG, AGORA, conhecidos=set())
        self.assertIsNotNone(aviso)
        self.assertLessEqual(cliente.cota_usada, 250)
        self.assertLess(api.contar("search"), 4)

    def test_busca_pede_so_videos_longos(self):
        api = self.cenario()
        radar.descobrir(radar.Cliente(api), CFG, AGORA, conhecidos=set())
        buscas = [p for r, p in api.chamadas if r == "search"]
        self.assertEqual({p["videoDuration"] for p in buscas}, {"medium", "long"})

    def test_video_de_15_minutos_entra_e_de_14_nao(self):
        cfg = CFG
        self.assertTrue(radar.video_viralizando(video("a", "UCx", 5, 20000, duracao="PT15M"), cfg, AGORA))
        self.assertTrue(radar.video_viralizando(video("b", "UCx", 5, 20000, duracao="PT1H5M"), cfg, AGORA))
        self.assertFalse(radar.video_viralizando(video("c", "UCx", 5, 20000, duracao="PT14M30S"), cfg, AGORA))

    def test_nicho_vem_da_busca_e_filtros_de_formato(self):
        cfg = dict(CFG, buscas=[], categorias={}, buscas_rotativas=[], buscas_por_dia=1,
                   nichos={"Bíblia e religião": ["book of enoch"]})
        novos, _, _ = radar.descobrir(radar.Cliente(self.cenario()), cfg, AGORA, conhecidos=set())
        self.assertEqual(novos[0]["nicho"], "Bíblia e religião")
        self.assertNotIn("_nicho", json.dumps(novos))
        # Categoria de jogos excluída: o vídeo gatilho (categoria 20) não conta.
        novos, _, _ = radar.descobrir(radar.Cliente(self.cenario()), dict(cfg, categorias_excluidas=["20"]),
                                      AGORA, conhecidos=set())
        self.assertEqual(novos, [])
        # Canal em que a maioria dos títulos tem cara de vlog fica de fora.
        novos, _, _ = radar.descobrir(radar.Cliente(self.cenario()),
                                      dict(cfg, palavras_excluidas=["v1", "v3", "v5", "v8", "v12", "v20"],
                                           proporcao_maxima_excluidos=0.2), AGORA, conhecidos=set())
        self.assertEqual(novos, [])

    def test_short_viralizando_nao_conta(self):
        api = self.cenario()
        api.videos["v1"] = video("v1", "UCnovo", 10, 900000, duracao="PT45S")
        novos, _, _ = radar.descobrir(radar.Cliente(api), CFG, AGORA, conhecidos=set())
        self.assertEqual(novos, [])

    def test_canal_que_posta_principalmente_shorts_fica_de_fora(self):
        novos, _, _ = radar.descobrir(radar.Cliente(self.cenario(duracao="PT50S")), CFG, AGORA, conhecidos=set())
        self.assertEqual(novos, [])
        novos, _, _ = radar.descobrir(radar.Cliente(self.cenario()), CFG, AGORA, conhecidos=set())
        self.assertEqual(novos[0]["pct_longos"], 1.0)
        self.assertEqual(novos[0]["duracao_media_s"], 24 * 60)

    def test_remove_canais_antigos_de_shorts(self):
        def entrada(cid, segundos):
            lista = [{"id": f"{cid}{i}", "titulo": "t", "publicado_em": dias_atras(20 - i), "duracao_s": segundos}
                     for i in range(5)]
            e = radar.nova_entrada(canal(cid, 30, 100), lista, {"id": "x"}, CFG, AGORA)
            e.pop("pct_longos"), e.pop("duracao_media_s")  # como os guardados antes da regra
            return e
        repo = {"UClongo": entrada("UClongo", 1500), "UCshorts": entrada("UCshorts", 40)}
        self.assertEqual(radar.remover_fora_do_formato(repo, CFG), 1)
        self.assertEqual(list(repo), ["UClongo"])

    def test_remove_canais_achados_pelos_criterios_antigos(self):
        lista = [{"id": "a", "titulo": "t", "publicado_em": dias_atras(9), "duracao_s": 1500}]
        novo = radar.nova_entrada(canal("UCnovo", 30, 100), lista, {"id": "a"}, CFG, AGORA)
        velho = dict(novo, id="UCvelho")
        del velho["criterios"]
        repo = {"UCnovo": novo, "UCvelho": velho}
        self.assertEqual(radar.remover_fora_do_formato(repo, dict(CFG, versao_minima_criterios=2)), 1)
        self.assertEqual(list(repo), ["UCnovo"])


class Atualizacao(unittest.TestCase):
    def test_atualiza_os_mais_antigos_e_marca_removidos(self):
        repo = {"canais": {}}
        for cid, quando in [("UCa", 3), ("UCb", 1), ("UCsumiu", 5)]:
            e = radar.nova_entrada(canal(cid, 30, 100), [{"id": "x", "titulo": "t", "publicado_em": dias_atras(20)}],
                                   {"id": "x"}, CFG, AGORA - timedelta(days=quando))
            repo["canais"][cid] = e
        api = ApiFalsa(canais=[canal("UCa", 30, 5000, qtd=9), canal("UCb", 30, 200)],
                       playlists={"UCa": playlist(0, 2, 4, 6, 20), "UCb": playlist(1)})
        cfg = dict(CFG, max_atualizacoes_por_dia=2)
        n = radar.atualizar(radar.Cliente(api), repo["canais"], cfg, AGORA, pular=set())
        self.assertEqual(n, 1)  # UCsumiu e UCa eram os mais antigos; UCsumiu não existe mais
        self.assertTrue(repo["canais"]["UCsumiu"]["indisponivel"])
        a = repo["canais"]["UCa"]
        self.assertEqual(a["inscritos"], 5000)
        self.assertEqual([v["id"] for v in a["ultimos_videos"]], ["pl0", "pl2", "pl4", "pl6"])
        self.assertEqual(a["historico_inscritos"]["2026-12-03"], 5000)
        self.assertEqual(repo["canais"]["UCb"]["inscritos"], 100)  # ficou para amanhã

    def test_execucao_completa_e_cota_esgotada(self):
        api = Descoberta().cenario()
        repo = radar.executar(radar.Cliente(api), {"canais": {}}, CFG, AGORA)
        self.assertEqual(list(repo["canais"]), ["UCnovo"])
        self.assertEqual(repo["ultima_coleta"]["novos"], 1)

        def sem_cota(recurso, params):
            if recurso == "channels":
                raise radar.CotaEsgotada("quota")
            return api(recurso, params)

        repo2 = radar.executar(radar.Cliente(sem_cota), {"canais": {}}, CFG, AGORA)
        self.assertIsNotNone(repo2["ultima_coleta"]["aviso"])


class Repositorio(unittest.TestCase):
    def test_grava_le_e_acumula(self):
        with tempfile.TemporaryDirectory() as tmp:
            caminho = Path(tmp) / "canais.json"
            repo = radar.executar(radar.Cliente(Descoberta().cenario()), radar.ler_repositorio(caminho), CFG, AGORA)
            radar.gravar_repositorio(repo, caminho)
            salvo = json.loads(caminho.read_text())
            self.assertEqual(salvo["nichos"], {"Religioso": 1})
            self.assertEqual(len(salvo["canais"]), 1)
            de_volta = radar.ler_repositorio(caminho)
            self.assertIn("UCnovo", de_volta["canais"])

    def test_exemplo_nao_se_mistura_com_dados_reais(self):
        with tempfile.TemporaryDirectory() as tmp:
            caminho = Path(tmp) / "canais.json"
            self.assertEqual(radar.main(["--exemplo", "--saida", str(caminho)]), 0)
            salvo = json.loads(caminho.read_text())
            self.assertTrue(salvo["exemplo"])
            self.assertGreater(len(salvo["canais"]), 10)
            self.assertEqual(radar.ler_repositorio(caminho), {"canais": {}})


if __name__ == "__main__":
    unittest.main()
