# Radar de Canais

Um **repositório de canais novos e de ideias novas**: canais em inglês que começaram a postar há pouco e já estão viralizando. Ele cresce sozinho todo dia, usando a cota grátis da API do YouTube. Quanto antes uma ideia nova aparece, antes dá para criar em cima dela.

- **Descoberta diária:** um script em Python (sem bibliotecas extras) busca os vídeos dos últimos dias com mais views para o público dos EUA (busca geral, 12 categorias e 15 palavras-chave que mudam a cada dia) e fica com os canais de poucos vídeos cujo primeiro vídeo saiu há pouco. Canais novos entram no repositório e **nunca saem**.
- **Atualização diária:** os canais já guardados têm inscritos, views e últimos vídeos atualizados (os mais antigos primeiro), e o histórico de inscritos vai sendo gravado.
- **Site:** uma página só (`site/index.html`). Cada canal é um cartão com inscritos, vídeos, dias de vida, média por vídeo, nicho, selo RARO e os 4 últimos / 4 primeiros vídeos. Dá para buscar, filtrar por nicho, ordenar e salvar canais em pastas.
- **Atualização diária e hospedagem grátis:** GitHub Actions roda a coleta todo dia, e o GitHub Pages publica o site.

## Colocar no ar (uma vez só, cerca de 15 minutos)

### 1. Crie a chave da API do YouTube (grátis)
1. Entre em <https://console.cloud.google.com/> com sua conta Google.
2. No topo, clique no seletor de projetos → **Novo projeto** → dê um nome (ex.: `radar-youtube`) → **Criar**.
3. No menu, vá em **APIs e serviços → Biblioteca**, procure **YouTube Data API v3** e clique em **Ativar**.
4. Vá em **APIs e serviços → Credenciais → Criar credenciais → Chave de API**. Copie a chave.
5. Recomendado: clique na chave → **Restrições de API → Restringir chave** → marque só **YouTube Data API v3** → **Salvar**.

A chave dá **10.000 unidades por dia** de graça. O radar usa até 9.500 por dia (configurável), e para sozinho antes de estourar.

### 2. Crie o repositório no GitHub
1. Em <https://github.com/new>, crie um repositório (ex.: `radar-youtube`).
2. Envie esta pasta para ele (pelo botão **Add file → Upload files**, ou com `git push`).

### 3. Guarde a chave como segredo
No repositório: **Settings → Secrets and variables → Actions → New repository secret**.
- Nome: `YOUTUBE_API_KEY`
- Valor: a chave do passo 1

A chave fica guardada no GitHub e nunca aparece no site nem no código.

### 4. Ligue o GitHub Pages
**Settings → Pages → Build and deployment → Source: GitHub Actions**.

### 5. Rode pela primeira vez
**Actions → Atualizar radar → Run workflow**. Em um ou dois minutos o site aparece no endereço mostrado em **Settings → Pages** (algo como `https://seu-usuario.github.io/radar-youtube/`).

Depois disso, ele se atualiza sozinho todo dia às 06:17 (horário de Brasília).

> No plano gratuito do GitHub, o site do Pages é público. Os dados são públicos do YouTube, mas se quiser o site privado, é preciso um plano pago.

## Ajustar o que ele procura (`config.json`)

**As regras atuais:** canais que **começaram a postar há pouco** (data do primeiro vídeo público, não da criação do canal), com **poucos vídeos**, **conteúdo em inglês** (título em inglês e áudio em inglês quando declarado) e vídeos **viralizando para o público dos EUA**. O país do canal não importa.

| Campo | O que faz | Padrão |
|---|---|---|
| `regioes` | Para qual público buscar o que está bombando (códigos de 2 letras) | `["US"]` |
| `idioma` | Idioma do conteúdo | `"en"` |
| `exigir_titulo_em_ingles` | Descarta vídeos com título em outra língua | `true` |
| `pais_do_canal` | Exigir um país no cadastro do canal (`"US"`), ou `null` para qualquer um | `null` |
| `aceitar_canal_sem_pais` | Com `pais_do_canal` ligado, aceita canais que não informam país | `true` |
| `buscas` | Palavras-chave buscadas todo dia; `""` é a busca geral | `[""]` |
| `categorias` | Categorias do YouTube buscadas uma a uma todo dia. Apague uma linha para desligar; Música é `"10"` e Notícias `"25"` | 12 categorias |
| `buscas_rotativas` | Lista grande de temas; a cada dia entra uma fatia diferente, para cobrir mais assuntos ao longo da semana | ~95 temas |
| `rotativas_por_dia` | Quantos temas da lista rotativa entram por dia | `15` |
| `paginas_por_busca` | Páginas de 50 vídeos por busca (cada página custa 100 unidades) | `2` |
| `incluir_em_alta` | Inclui a lista “em alta” da região | `true` |
| `janela_videos_dias` | Só vídeos postados nos últimos N dias contam como “viralizando” | `7` |
| `min_visualizacoes` | Views mínimas desse vídeo | `10000` |
| `primeiro_video_max_dias` | Só canais cujo primeiro vídeo saiu nos últimos N dias | `60` |
| `max_videos_do_canal` | Só canais com até N vídeos públicos (máx. 50) | `30` |
| `raro_media_minima` / `raro_vezes_inscritos` | Selo RARO: média por vídeo de pelo menos X views **e** pelo menos Y × os inscritos | `50000` / `5` |
| `orcamento_diario` | Teto de unidades gastas por dia | `9500` |
| `reserva_para_atualizar` | Parte do teto guardada para atualizar canais já conhecidos | `1500` |
| `max_atualizacoes_por_dia` | Máximo de canais atualizados por dia | `1500` |

**Conta da cota:** cada busca × página custa cerca de 101 unidades. O padrão faz 28 buscas por dia (1 geral + 12 categorias + 15 rotativas) × 2 páginas ≈ 5.700 unidades; ler os vídeos de cada canal candidato custa 1 a 2 unidades; atualizar canais já guardados custa cerca de 1 unidade por canal. Tudo fica dentro do teto de 9.500.

Os dados ficam em `site/data/canais.json`, que o próprio GitHub Actions grava no repositório a cada dia: o histórico completo fica no Git.

## Rodar no seu computador

```bash
python coletor/radar.py --exemplo          # dados de exemplo, sem chave
python -m http.server -d site 8000         # abra http://localhost:8000
```

Com a chave (PowerShell):

```powershell
$env:YOUTUBE_API_KEY = "sua-chave"; python coletor/radar.py
```

Testes: `python -m unittest discover -s tests`

## Limites
- É uma **amostra**: a API não lista “todos os canais novos do YouTube”. O radar enxerga o que as buscas configuradas e a lista “em alta” trazem; mais palavras-chave = mais cobertura.
- Alguns canais escondem o número de inscritos; nesses, o selo RARO não é calculado.
- Os canais salvos ficam no navegador (não no servidor): em outro computador a lista começa vazia.
- A data do primeiro vídeo considera só vídeos **públicos**: um canal que apagou ou escondeu vídeos antigos pode parecer mais novo do que é.
- A checagem do título em inglês é uma regra simples (alfabeto latino e palavras comuns), não um tradutor: títulos curtos ou cheios de nomes próprios podem escapar dela.
