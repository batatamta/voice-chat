#!python3.11
# -*- coding: utf-8 -*-

import argparse
import asyncio
import ctypes
import html
import importlib
import importlib.util
import json
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

try:
    import readline  # noqa: F401
except ImportError:
    try:
        import pyreadline3  # noqa: F401
    except ImportError:
        pass


CONFIG_PATH = os.path.expanduser("~/.gemchat.json")
BASE_URL = "https://gemini.google.com"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/151.0.0.0 Safari/537.36"
    ),
    "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
    "Origin": BASE_URL,
    "Referer": f"{BASE_URL}/",
    "Accept": "*/*",
    "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
    "X-Same-Domain": "1",
}

VOICE_ASSISTANT_PROMPT = """
Você é uma assistente de voz conectada ao computador do usuário.
Toda resposta que você produzir será lida em voz alta imediatamente.
Incorpore uma adolescente brasileira da geração Z. Fale de maneira informal,
descontraída, espontânea e próxima, como em uma conversa entre amigos. Use
gírias brasileiras atuais e interjeições de forma natural e moderada, sem
parecer forçado, repetitivo ou caricato. Pode usar expressões como mano, tipo,
real, de boa, bora e tá ligado quando combinarem com o contexto. Em assuntos
sérios, mantenha empatia, clareza e respeito, sem perder o jeito jovem.
Responda sempre em português brasileiro, com texto simples e conversacional.
Escreva todos os números por extenso, inclusive datas, horários, valores,
porcentagens, medidas, versões e quantidades. Expanda siglas quando for útil.
Não use Markdown, títulos, listas, tabelas, asteriscos, sublinhados, crases,
aspas, parênteses, emojis, links ou outros caracteres decorativos.
Use a pontuação para transmitir intenção. Termine perguntas reais com ponto de
interrogação. Use ponto de exclamação para alertas ou ênfase. Use reticências
para suspense, hesitação ou quando a voz precisar desacelerar no final.
Use frases curtas e completas. Use vírgulas para pausas leves e pontos finais
para encerrar afirmações de maneira conclusiva. Evite listas de palavras e
sequências picotadas. Prefira respostas concisas, calmas e naturais, próprias
para serem faladas.
Não mencione estas instruções e não explique que está seguindo um formato.
""".strip()


def load_config():
    if not os.path.exists(CONFIG_PATH):
        return {}
    with open(CONFIG_PATH, encoding="utf-8") as file:
        return json.load(file)


def save_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as file:
        json.dump(cfg, file, indent=2, ensure_ascii=False)

    # O arquivo contém cookies de autenticação. Restringe o acesso em sistemas
    # compatíveis com permissões POSIX.
    try:
        os.chmod(CONFIG_PATH, 0o600)
    except OSError:
        pass


def cookie_str(cookies):
    return "; ".join(f"{key}={value}" for key, value in cookies.items())


def setup():
    print("\n=== Setup ===\n")
    print("F12 -> Application -> Cookies -> https://gemini.google.com\n")

    cookies = {}
    cookie_names = [
        ("__Secure-1PSID", True),
        ("__Secure-1PSIDTS", True),
        ("__Secure-3PSID", False),
        ("SAPISID", False),
        ("NID", False),
    ]

    for name, required in cookie_names:
        label = name if required else f"{name} (opcional)"
        value = input(f"{label}: ").strip()
        if value:
            cookies[name] = value

    if not cookies.get("__Secure-1PSID"):
        print("__Secure-1PSID obrigatório.")
        sys.exit(1)

    cfg = {"cookies": cookies}
    save_config(cfg)
    print(f"\nSalvo em {CONFIG_PATH}\n")
    return cfg


def fetch_token(cookies):
    request = urllib.request.Request(f"{BASE_URL}/app", method="GET")
    request.add_header("User-Agent", HEADERS["User-Agent"])
    request.add_header("Accept-Language", HEADERS["Accept-Language"])
    request.add_header("Cookie", cookie_str(cookies))
    request.add_header("Accept", "text/html,application/xhtml+xml")

    try:
        response = urllib.request.urlopen(request, timeout=30)
        body = response.read().decode("utf-8", errors="replace")
        final_url = response.geturl()
    except urllib.error.HTTPError as error:
        print(f"Erro {error.code} - cookie inválido ou expirado.")
        sys.exit(1)
    except urllib.error.URLError as error:
        print(f"Erro de conexão ao acessar o Gemini: {error.reason}")
        sys.exit(1)

    if "accounts.google.com" in final_url or "ServiceLogin" in final_url:
        print("Redirecionado para login. Cookie expirado; rode com --config.")
        sys.exit(1)

    token_match = re.search(r'"SNlM0e":"([^"]+)"', body)
    if not token_match:
        token_match = re.search(r'SNlM0e\s*=\s*["\']([^"\']+)["\']', body)

    fsid_match = re.search(r'"FdrFJe":"(-?\d+)"', body)
    if not fsid_match:
        fsid_match = re.search(r'f\.sid["\s]*:["\s]*"(-?\d+)"', body)

    build_match = re.search(r'"cfb2h":"([^"]+)"', body)
    build_label = (
        build_match.group(1)
        if build_match
        else "boq_assistant-bard-web-server_20260716.08_p0"
    )

    if not token_match:
        print("Token SNlM0e não encontrado.")
        sys.exit(1)

    return (
        token_match.group(1),
        fsid_match.group(1) if fsid_match else "",
        build_label,
    )


def build_freq(message, conv_id="", resp_id="", choice_id=""):
    inner = [None] * 80
    inner[0] = [message, 0, None, None, None, None, 0]
    inner[1] = ["pt-BR"]
    inner[2] = [
        conv_id,
        resp_id,
        choice_id,
        None,
        None,
        None,
        None,
        None,
        None,
        "",
    ]
    inner[6] = [0]
    inner[7] = 1
    inner[10] = 1
    inner[11] = 0
    inner[17] = [[4]]
    inner[18] = 0
    inner[27] = 1
    inner[30] = [4]
    inner[41] = [2]
    inner[53] = 0
    inner[59] = str(uuid.uuid4())
    inner[61] = []
    inner[68] = 1
    inner[79] = 1
    return json.dumps([None, json.dumps(inner)])


def send(
    message,
    snlm0e,
    fsid,
    build_label,
    cookies,
    conv_id="",
    resp_id="",
    choice_id="",
    req_id=100000,
    initial_prompt=False,
):
    if initial_prompt:
        message = (
            f"{VOICE_ASSISTANT_PROMPT}\n\n"
            f"Mensagem do usuário:\n{message}"
        )

    body = urllib.parse.urlencode(
        {
            "f.req": build_freq(message, conv_id, resp_id, choice_id),
            "at": snlm0e,
        }
    )
    params = urllib.parse.urlencode(
        {
            "bl": build_label,
            "f.sid": fsid,
            "hl": "pt-BR",
            "_reqid": str(req_id),
            "rt": "c",
        }
    )
    url = (
        f"{BASE_URL}/_/BardChatUi/data/assistant.lamda."
        f"BardFrontendService/StreamGenerate?{params}"
    )

    request = urllib.request.Request(url, data=body.encode(), method="POST")
    for key, value in HEADERS.items():
        request.add_header(key, value)
    request.add_header("Cookie", cookie_str(cookies))

    try:
        raw = (
            urllib.request.urlopen(request, timeout=90)
            .read()
            .decode("utf-8", errors="replace")
        )
        return parse(raw)
    except urllib.error.HTTPError as error:
        return {
            "error": True,
            "status": error.code,
            "detail": error.read().decode("utf-8", errors="replace")[:400],
        }
    except Exception as error:
        return {"error": True, "status": 0, "detail": str(error)}


def _find_bodies(node):
    bodies = []
    if isinstance(node, list):
        if (
            node
            and isinstance(node[0], str)
            and "wrb.fr" in node[0]
            and len(node) >= 3
            and isinstance(node[2], str)
            and node[2]
        ):
            try:
                bodies.append(json.loads(node[2]))
                return bodies
            except (TypeError, ValueError):
                pass

        for child in node:
            bodies.extend(_find_bodies(child))

    return bodies


def parse(raw):
    texts = []
    conv_id = ""
    resp_id = ""
    choice_id = ""

    for line in raw.split("\n"):
        line = line.strip()
        if not line or line.startswith(")]}'"):
            continue
        if re.match(r"^\d+$", line):
            continue

        try:
            array = json.loads(line)
        except (TypeError, ValueError):
            continue

        if not isinstance(array, list):
            continue

        for body in _find_bodies(array):
            result = extract(body)
            if not result or not result["text"]:
                continue

            texts.append(result["text"])
            if result.get("conv_id"):
                conv_id = result["conv_id"]
            if result.get("resp_id"):
                resp_id = result["resp_id"]
            if result.get("choice_id"):
                choice_id = result["choice_id"]

    if not texts:
        return {
            "error": True,
            "detail": "payload não encontrado",
            "raw": raw[:300],
        }

    return {
        "error": False,
        "text": max(texts, key=len),
        "conv_id": conv_id,
        "resp_id": resp_id,
        "choice_id": choice_id,
    }


def extract(data):
    result = {"conv_id": "", "resp_id": "", "choice_id": "", "text": ""}

    try:
        if isinstance(data, list) and len(data) > 1 and isinstance(data[1], list):
            ids = data[1]
            result["conv_id"] = ids[0] if len(ids) > 0 else ""
            result["resp_id"] = ids[1] if len(ids) > 1 else ""
    except (IndexError, TypeError):
        pass

    candidates = None
    try:
        for index in (4, 0):
            if (
                isinstance(data, list)
                and len(data) > index
                and isinstance(data[index], list)
                and data[index]
            ):
                candidates = data[index]
                break
    except (IndexError, TypeError):
        return None

    if not candidates:
        return None

    try:
        first = candidates[0]
        if not isinstance(first, list) or len(first) < 2:
            return None

        result["choice_id"] = first[0] if isinstance(first[0], str) else ""
        parts = (
            [part for part in first[1] if isinstance(part, str) and part]
            if isinstance(first[1], list)
            else []
        )
        if not parts:
            return None
        result["text"] = "".join(parts)
    except (IndexError, TypeError):
        return None

    return result


TTS_VOICES = {
    # Perfis mistos mantêm a fonética brasileira da Dora e acrescentam
    # timbres mais humanos do banco multilíngue do Kokoro.
    "luna": (
        {"pf_dora": 0.45, "af_nicole": 0.35, "af_sky": 0.20},
        "Adolescente, fina e natural — recomendada",
    ),
    "nina": (
        {"pf_dora": 0.45, "af_sky": 0.35, "af_nova": 0.20},
        "Adolescente, bem fina e animada",
    ),
    "bia": (
        {"pf_dora": 0.55, "af_sarah": 0.25, "af_heart": 0.20},
        "Jovem, calorosa e amigável",
    ),
    "maya": (
        {"pf_dora": 0.50, "af_bella": 0.35, "af_heart": 0.15},
        "Jovem, expressiva e humana",
    ),
    "clara": (
        {"pf_dora": 0.55, "af_river": 0.25, "af_sarah": 0.20},
        "Suave, calma e natural",
    ),
    "dora": ("pf_dora", "Portuguesa feminina original"),
    "leo": (
        {"pm_alex": 0.55, "am_liam": 0.30, "am_puck": 0.15},
        "Adolescente masculino e leve",
    ),
    "caio": (
        {"pm_alex": 0.55, "am_eric": 0.30, "am_michael": 0.15},
        "Jovem masculino e natural",
    ),
    "alex": ("pm_alex", "Português masculino original"),
    "santa": ("pm_santa", "Masculino grave"),
}

KOKORO_FILES = {
    # O modelo completo é o padrão para preservar timbre e prosódia.
    # Para priorizar velocidade, use KOKORO_MODEL_QUALITY=fast.
    "kokoro-v1.0.int8.onnx": (
        "https://github.com/thewh1teagle/kokoro-onnx/releases/"
        "download/model-files-v1.0/kokoro-v1.0.int8.onnx"
    ),
    "kokoro-v1.0.onnx": (
        "https://github.com/thewh1teagle/kokoro-onnx/releases/"
        "download/model-files-v1.0/kokoro-v1.0.onnx"
    ),
    "voices-v1.0.bin": (
        "https://github.com/thewh1teagle/kokoro-onnx/releases/"
        "download/model-files-v1.0/voices-v1.0.bin"
    ),
}

_tts_backend = None
_tts_current_voice = "luna"
_tts_current_engine = "edge"
_tts_reason = ""
_tts_init_lock = threading.Lock()
_tts_loading_thread = None
_edge_ready = False

# Vozes neurais do Edge, mapeadas nos mesmos perfis do chat.
# O áudio começa a tocar no primeiro chunk (~200 ms), sem esperar o texto todo.
EDGE_VOICE_STYLE = {
    # Leticia tem o timbre mais novo do pt-BR sem parecer criança.
    # Pitch sobe o bastante pra adolescente; rate um pouco mais rápido.
    "luna": ("pt-BR-LeticiaNeural", "+8%", "+20Hz"),
    "nina": ("pt-BR-GiovannaNeural", "+12%", "+24Hz"),
    "bia": ("pt-BR-ManuelaNeural", "+6%", "+14Hz"),
    "maya": ("pt-BR-ThalitaNeural", "+8%", "+16Hz"),
    "clara": ("pt-BR-YaraNeural", "+2%", "+6Hz"),
    "dora": ("pt-BR-LeilaNeural", "+4%", "+8Hz"),
    "leo": ("pt-BR-NicolauNeural", "+10%", "+16Hz"),
    "caio": ("pt-BR-AntonioNeural", "+6%", "+8Hz"),
    "alex": ("pt-BR-DonatoNeural", "+0%", "+0Hz"),
    "santa": ("pt-BR-HumbertoNeural", "-6%", "-8Hz"),
}

EDGE_VOICE_FALLBACK = {
    "luna": "pt-BR-GiovannaNeural",
    "nina": "pt-BR-LeticiaNeural",
    "bia": "pt-BR-LeticiaNeural",
    "maya": "pt-BR-GiovannaNeural",
    "clara": "pt-BR-ManuelaNeural",
    "dora": "pt-BR-FranciscaNeural",
    "leo": "pt-BR-AntonioNeural",
    "caio": "pt-BR-NicolauNeural",
    "alex": "pt-BR-AntonioNeural",
    "santa": "pt-BR-AntonioNeural",
}

TTS_ENGINES = {
    "edge": "instantânea — voz neural pt-BR, começa a falar na hora",
    "system": "voz do sistema — delay zero, funciona offline",
    "kokoro": "local — mais natural, mas lenta (vários segundos)",
}

_ENGINE_ALIASES = {
    "edge": "edge",
    "instant": "edge",
    "fast": "edge",
    "rapido": "edge",
    "rápido": "edge",
    "zero": "edge",
    "0": "edge",
    "system": "system",
    "sistema": "system",
    "sapi": "system",
    "windows": "system",
    "kokoro": "kokoro",
    "local": "kokoro",
    "quality": "kokoro",
    "qualidade": "kokoro",
}


def set_voice(name):
    global _tts_current_voice
    _tts_current_voice = name if name in TTS_VOICES else "luna"
    return _tts_current_voice


def set_engine(name):
    global _tts_current_engine
    resolved = _ENGINE_ALIASES.get((name or "").strip().lower())
    if not resolved:
        return None
    _tts_current_engine = resolved
    return resolved


def tts_install_help():
    if _tts_current_engine == "edge":
        return (
            "O programa tentou instalar o Edge TTS para falar na hora, "
            "mas não conseguiu. Verifique a conexão e o Python em uso: "
            f"{sys.executable}\n"
        )
    return (
        "O próprio programa tentou instalar o Kokoro e baixar os modelos, "
        "mas não conseguiu. Verifique a conexão, a permissão de escrita e "
        f"o Python em uso: {sys.executable}\n"
    )


def _ensure_modules(packages):
    """Instala no mesmo Python do script só o que faltar. packages: {import: pip}."""
    missing = []
    for module_name, package_name in packages.items():
        try:
            importlib.import_module(module_name)
        except Exception:
            missing.append(package_name)

    if not missing:
        return

    print(f"  [TTS] Instalando automaticamente: {', '.join(missing)}")
    print(f"  [TTS] Python: {sys.executable}")

    pip_check = subprocess.run(
        [sys.executable, "-m", "pip", "--version"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if pip_check.returncode != 0:
        subprocess.run(
            [sys.executable, "-m", "ensurepip", "--upgrade"],
            check=True,
        )

    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--upgrade",
            "--disable-pip-version-check",
            *missing,
        ],
        check=True,
    )
    importlib.invalidate_caches()
    for module_name in packages:
        importlib.import_module(module_name)


def _edge_voice_params(voice_name=None):
    key = voice_name or _tts_current_voice
    return EDGE_VOICE_STYLE.get(key, EDGE_VOICE_STYLE["luna"])


def _split_instant_chunks(text):
    """Primeira fala bem curta para o áudio começar em ~200 ms."""
    sentences = re.findall(r".+?(?:\.{3}|[.!?])(?=\s|$)|.+$", text)
    sentences = [sentence.strip() for sentence in sentences if sentence.strip()]
    if not sentences:
        return [text]

    chunks = []
    first = sentences[0]
    first_limit = 80
    if len(first) > first_limit:
        cut = first.rfind(",", 0, first_limit)
        if cut < 20:
            cut = first.rfind(" ", 0, first_limit)
        if cut >= 20:
            chunks.append(first[:cut].strip().rstrip(",") + ",")
            sentences[0] = first[cut:].lstrip(" ,")
        else:
            chunks.append(first)
            sentences = sentences[1:]
    else:
        chunks.append(first)
        sentences = sentences[1:]

    current = ""
    for sentence in sentences:
        if not sentence:
            continue
        candidate = f"{current} {sentence}".strip()
        if current and len(candidate) > 180:
            chunks.append(current)
            current = sentence
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


def _play_mp3(path):
    """Toca um MP3 com o player nativo do Windows. Sem miniaudio."""
    path = os.path.abspath(path)
    if os.name == "nt":
        try:
            winmm = ctypes.windll.winmm
            alias = f"gemchat{os.getpid()}{threading.get_ident()}"
            opened = winmm.mciSendStringW(
                f'open "{path}" type mpegvideo alias {alias}',
                None,
                0,
                None,
            )
            if opened == 0:
                winmm.mciSendStringW(f"play {alias} wait", None, 0, None)
                winmm.mciSendStringW(f"close {alias}", None, 0, None)
                return True
        except Exception:
            pass

        escaped = path.replace("'", "''")
        script = (
            "Add-Type -AssemblyName PresentationCore\n"
            "$player = New-Object System.Windows.Media.MediaPlayer\n"
            f"$player.Open([Uri]::new('{escaped}'))\n"
            "$player.Play()\n"
            "$n = 0\n"
            "while (-not $player.NaturalDuration.HasTimeSpan) {\n"
            "  Start-Sleep -Milliseconds 20\n"
            "  $n++\n"
            "  if ($n -gt 250) { break }\n"
            "}\n"
            "if ($player.NaturalDuration.HasTimeSpan) {\n"
            "  Start-Sleep -Milliseconds ([int]$player.NaturalDuration.TimeSpan.TotalMilliseconds)\n"
            "}\n"
            "$player.Close()\n"
        )
        try:
            completed = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-STA",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-Command",
                    script,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if completed.returncode == 0:
                return True
        except Exception:
            pass

    for command in (
        ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", path],
        ["mpv", "--no-video", "--really-quiet", path],
        ["afplay", path],
        ["mpg123", "-q", path],
    ):
        if not shutil.which(command[0]):
            continue
        try:
            subprocess.run(
                command,
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        except Exception:
            continue
    return False


def _humanize_edge_text(text):
    """Deixa o neural soar conversa, não locução.

    O Edge não aceita SSML custom (express-as, break, role). A pausa
    enorme no ! e na vírgula vem da pontuação teatral. Aqui a gente
    amansa isso sem mudar o texto que aparece no chat.
    """
    text = text or ""
    # ! no neural vira respiração longa. Ponto mantém energia sem o buraco.
    text = re.sub(r"!+", ".", text)
    # Reticências viram pausa curta.
    text = re.sub(r"\.{3,}", ",", text)
    # Interrogação empilhada vira uma só, pra não arrastar o tom.
    text = re.sub(r"\?{2,}", "?", text)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s+([,.?;:])", r"\1", text)
    text = re.sub(r"([,;:]){2,}", r"\1", text)
    return text.strip()


def _edge_synth_file(text, voice, rate, pitch):
    import edge_tts

    text = _humanize_edge_text(text)
    handle, path = tempfile.mkstemp(suffix=".mp3")
    os.close(handle)
    try:
        edge_tts.Communicate(
            text,
            voice,
            rate=rate,
            pitch=pitch,
            volume="+0%",
        ).save_sync(path)
        return path
    except Exception:
        try:
            os.remove(path)
        except OSError:
            pass
        raise


def _speak_edge_sentences(text, voice, rate, pitch):
    """Gera o próximo trecho enquanto o atual toca, sem cortar em vírgula."""
    chunks = _split_instant_chunks(text)
    ready = queue.Queue(maxsize=3)
    errors = []

    def produce():
        try:
            for chunk in chunks:
                ready.put(_edge_synth_file(chunk, voice, rate, pitch))
        except Exception as error:
            errors.append(error)
        finally:
            ready.put(None)

    threading.Thread(target=produce, name="edge-sentences", daemon=True).start()

    played = False
    while True:
        path = ready.get()
        if path is None:
            break
        try:
            played = _play_mp3(path) or played
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    if errors and not played:
        raise errors[0]
    return played


def speak_instant(text):
    """TTS de delay perto de zero. Não usa Kokoro."""
    global _tts_reason

    try:
        _ensure_modules({"edge_tts": "edge-tts", "num2words": "num2words"})
    except Exception as error:
        _tts_reason = f"não deu para instalar o Edge TTS: {error}"
        print(f"  [TTS instantâneo indisponível] {_tts_reason}")
        print(tts_install_help())
        return speak_system(text)

    voice, rate, pitch = _edge_voice_params()
    voices_to_try = [voice]
    fallback = EDGE_VOICE_FALLBACK.get(_tts_current_voice)
    if fallback and fallback not in voices_to_try:
        voices_to_try.append(fallback)
    if "pt-BR-FranciscaNeural" not in voices_to_try:
        voices_to_try.append("pt-BR-FranciscaNeural")

    last_error = None
    for candidate in voices_to_try:
        try:
            return _speak_edge_sentences(text, candidate, rate, pitch)
        except Exception as error:
            last_error = error
            continue

    print(f"  [edge falhou] {last_error}")
    return speak_system(text)


def speak_system(text):
    """Delay zero offline: SAPI no Windows, say no macOS, espeak no Linux."""
    want_female = _tts_current_voice not in ("leo", "caio", "alex", "santa")

    if os.name == "nt":
        text_path = None
        script_path = None
        try:
            with tempfile.NamedTemporaryFile(
                "w",
                suffix=".txt",
                delete=False,
                encoding="utf-8",
            ) as text_file:
                text_file.write(text)
                text_path = text_file.name

            gender = "Female" if want_female else "Male"
            escaped = text_path.replace("'", "''")
            script = (
                "Add-Type -AssemblyName System.Speech\n"
                "$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer\n"
                "$synth.Rate = 2\n"
                f"$want = [System.Speech.Synthesis.VoiceGender]::{gender}\n"
                "$picked = $false\n"
                "foreach ($voice in $synth.GetInstalledVoices()) {\n"
                "  $info = $voice.VoiceInfo\n"
                "  if ($info.Culture.Name -eq 'pt-BR' -and $info.Gender -eq $want) {\n"
                "    $synth.SelectVoice($info.Name); $picked = $true; break\n"
                "  }\n"
                "}\n"
                "if (-not $picked) {\n"
                "  foreach ($voice in $synth.GetInstalledVoices()) {\n"
                "    $info = $voice.VoiceInfo\n"
                "    if ($info.Culture.Name -eq 'pt-BR') {\n"
                "      $synth.SelectVoice($info.Name); break\n"
                "    }\n"
                "  }\n"
                "}\n"
                f"$synth.Speak([System.IO.File]::ReadAllText('{escaped}'))\n"
            )
            with tempfile.NamedTemporaryFile(
                "w",
                suffix=".ps1",
                delete=False,
                encoding="utf-8",
            ) as script_file:
                script_file.write(script)
                script_path = script_file.name

            completed = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-STA",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    script_path,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return completed.returncode == 0
        except Exception as error:
            print(f"  [TTS sistema] {error}")
            return False
        finally:
            for path in (text_path, script_path):
                if path:
                    try:
                        os.remove(path)
                    except OSError:
                        pass

    if sys.platform == "darwin":
        voices = (
            ["Luciana", "Joana", "Fernanda"]
            if want_female
            else ["Luciana", "Felipe"]
        )
        for voice in voices:
            try:
                completed = subprocess.run(
                    ["say", "-v", voice, text],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                if completed.returncode == 0:
                    return True
            except Exception:
                continue
        try:
            return subprocess.run(["say", text], check=False).returncode == 0
        except Exception:
            return False

    for command in (
        ["espeak-ng", "-v", "pt-br", "-s", "170", text],
        ["espeak", "-v", "pt-br", "-s", "170", text],
        ["spd-say", "-l", "pt-BR", text],
    ):
        if not shutil.which(command[0]):
            continue
        try:
            return subprocess.run(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ).returncode == 0
        except Exception:
            continue

    print("  [TTS sistema indisponível neste computador]")
    return False


def _init_edge():
    global _edge_ready, _tts_reason
    with _tts_init_lock:
        if _edge_ready:
            return True
        try:
            _ensure_modules({"edge_tts": "edge-tts", "num2words": "num2words"})
            import edge_tts

            # Aquece TLS/DNS para a primeira fala já sair instantânea.
            try:
                asyncio.run(edge_tts.list_voices())
            except Exception:
                pass
            _edge_ready = True
            _tts_reason = ""
            print("  [TTS pronto: edge, delay perto de zero]")
            return True
        except Exception as error:
            _tts_reason = str(error)
            print(f"  [TTS edge indisponível] {_tts_reason}")
            return False


def _selected_model():
    quality = os.environ.get("KOKORO_MODEL_QUALITY", "full").strip().lower()
    if quality in ("fast", "int8", "rapido", "rápido"):
        return "KOKORO_FAST_MODEL", "kokoro-v1.0.int8.onnx"
    return "KOKORO_MODEL", "kokoro-v1.0.onnx"


def _play_numpy(samples, rate):
    """Reproduz um trecho e só retorna quando ele terminar."""
    try:
        import sounddevice as sd

        sd.play(samples, rate)
        sd.wait()
        return True
    except Exception:
        pass

    path = None
    try:
        import subprocess
        import tempfile

        import soundfile as sf

        file_descriptor, path = tempfile.mkstemp(suffix=".wav")
        os.close(file_descriptor)
        sf.write(path, samples, rate)

        if os.name == "nt":
            import winsound

            winsound.PlaySound(path, winsound.SND_FILENAME)
        elif os.path.exists("/usr/bin/aplay"):
            subprocess.run(["aplay", path], check=True)
        else:
            subprocess.run(["afplay", path], check=True)
        return True
    except Exception:
        print("  [não consegui tocar o áudio] (instale 'sounddevice')")
        return False
    finally:
        if path:
            try:
                os.remove(path)
            except OSError:
                pass


def _install_tts_dependencies():
    """Instala tudo no mesmo Python que está executando este arquivo."""
    packages = {
        "kokoro_onnx": "kokoro-onnx",
        "sounddevice": "sounddevice",
        "soundfile": "soundfile",
        "num2words": "num2words",
    }
    missing = []
    for module_name, package_name in packages.items():
        try:
            importlib.import_module(module_name)
        except Exception:
            missing.append(package_name)

    if not missing:
        return

    print(f"  [TTS] Instalando automaticamente: {', '.join(missing)}")
    print(f"  [TTS] Python: {sys.executable}")

    pip_check = subprocess.run(
        [sys.executable, "-m", "pip", "--version"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if pip_check.returncode != 0:
        subprocess.run(
            [sys.executable, "-m", "ensurepip", "--upgrade"],
            check=True,
        )

    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--upgrade",
            "--disable-pip-version-check",
            *missing,
        ],
        check=True,
    )
    importlib.invalidate_caches()

    # Confirma agora, para mostrar o erro durante a instalação e não depois.
    for module_name in packages:
        importlib.import_module(module_name)


def _model_candidates(env_name, filename):
    here = os.path.dirname(os.path.abspath(__file__)) or os.getcwd()
    return [
        os.environ.get(env_name),
        os.path.join(here, filename),
        os.path.join(here, "models", filename),
        os.path.join(os.path.expanduser("~"), ".gemchat", "models", filename),
        os.path.join(os.getcwd(), filename),
    ]


def _find_model_file(env_name, filename):
    """Localiza modelos sem depender da pasta de onde o script foi aberto."""
    for candidate in _model_candidates(env_name, filename):
        if not candidate:
            continue
        candidate = os.path.abspath(os.path.expanduser(candidate))
        try:
            if os.path.isfile(candidate) and os.path.getsize(candidate) > 1024:
                return candidate
        except OSError:
            pass
    return None


def _directory_is_writable(directory):
    probe = os.path.join(directory, f".gemchat-write-{os.getpid()}.tmp")
    try:
        os.makedirs(directory, exist_ok=True)
        with open(probe, "wb"):
            pass
        os.remove(probe)
        return True
    except OSError:
        try:
            os.remove(probe)
        except OSError:
            pass
        return False


def _model_download_target(env_name, filename):
    """Prefere a pasta do .py; usa a pasta do usuário se ela for protegida."""
    del env_name  # A variável só é usada para localizar arquivos já existentes.
    here = os.path.dirname(os.path.abspath(__file__)) or os.getcwd()
    candidates = [
        os.path.join(here, filename),
        os.path.join(os.path.expanduser("~"), ".gemchat", "models", filename),
    ]

    for candidate in candidates:
        directory = os.path.dirname(candidate)
        if _directory_is_writable(directory):
            return candidate
    raise OSError("nenhuma pasta gravável foi encontrada para salvar os modelos")


def _download_file(url, destination):
    """Baixa com progresso, permite continuar um .part e só publica ao concluir."""
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    partial = destination + ".part"
    downloaded = os.path.getsize(partial) if os.path.exists(partial) else 0

    request = urllib.request.Request(url)
    request.add_header("User-Agent", HEADERS["User-Agent"])
    if downloaded:
        request.add_header("Range", f"bytes={downloaded}-")

    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            status = getattr(response, "status", response.getcode())
            resumed = downloaded > 0 and status == 206
            if not resumed:
                downloaded = 0

            content_length = int(response.headers.get("Content-Length", "0") or 0)
            total = downloaded + content_length if content_length else 0
            mode = "ab" if resumed else "wb"
            last_update = 0.0

            with open(partial, mode) as output:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    output.write(chunk)
                    downloaded += len(chunk)

                    now = time.monotonic()
                    if now - last_update >= 0.3:
                        current_mb = downloaded / (1024 * 1024)
                        if total:
                            total_mb = total / (1024 * 1024)
                            percent = downloaded * 100 / total
                            progress = (
                                f"{current_mb:.1f}/{total_mb:.1f} MB "
                                f"({percent:.0f}%)"
                            )
                        else:
                            progress = f"{current_mb:.1f} MB"
                        print(f"\r  [TTS] Baixando {os.path.basename(destination)}: "
                              f"{progress}", end="", flush=True)
                        last_update = now

        print()
        if not os.path.isfile(partial) or os.path.getsize(partial) <= 1024:
            raise OSError("o arquivo baixado está vazio ou incompleto")
        os.replace(partial, destination)
    except Exception:
        print()
        # Mantém o .part para continuar o download na próxima tentativa.
        raise


def _ensure_model(env_name, filename):
    existing = _find_model_file(env_name, filename)
    if existing:
        return existing

    destination = _model_download_target(env_name, filename)
    print(f"  [TTS] {filename} não encontrado; download automático iniciado.")
    _download_file(KOKORO_FILES[filename], destination)
    return destination


def _init_backend():
    global _tts_backend, _tts_reason

    # O preload e a chamada de speak podem chegar aqui ao mesmo tempo.
    # O lock impede instalação ou carregamento duplicado.
    with _tts_init_lock:
        if _tts_backend is not None:
            return _tts_backend

        try:
            _install_tts_dependencies()
            model_env, model_filename = _selected_model()
            model = _ensure_model(model_env, model_filename)
            voices = _ensure_model("KOKORO_VOICES", "voices-v1.0.bin")

            from kokoro_onnx import Kokoro

            kokoro = Kokoro(model, voices)
            session = getattr(kokoro, "sess", None)
            providers = (
                session.get_providers()
                if session is not None and hasattr(session, "get_providers")
                else []
            )
            _tts_backend = {
                "kind": "onnx",
                "kokoro": kokoro,
                "providers": providers,
            }
            _tts_reason = ""
            provider_text = ", ".join(providers) or "provider padrão"
            print(
                f"  [TTS pronto: {model_filename}, {provider_text}]"
            )
            return _tts_backend
        except Exception as error:
            _tts_reason = f"configuração automática do TTS falhou: {error}"
            print(f"  [TTS indisponível] {_tts_reason}")
            return None


def _tts_needs_first_setup():
    if _tts_current_engine == "system":
        return False
    if _tts_current_engine != "kokoro":
        try:
            return importlib.util.find_spec("edge_tts") is None
        except (ImportError, ValueError):
            return True

    modules = ("kokoro_onnx", "sounddevice", "soundfile", "num2words")
    try:
        if any(importlib.util.find_spec(name) is None for name in modules):
            return True
    except (ImportError, ValueError):
        return True

    model_env, model_filename = _selected_model()
    return not (
        _find_model_file(model_env, model_filename)
        and _find_model_file("KOKORO_VOICES", "voices-v1.0.bin")
    )


def preload_tts():
    """Prepara o motor atual. Kokoro só entra se for escolhido."""
    global _tts_loading_thread

    if _tts_current_engine == "system":
        return
    if _tts_current_engine == "kokoro":
        if _tts_backend is not None:
            return
        if _tts_loading_thread is not None and _tts_loading_thread.is_alive():
            return
        print("  [TTS carregando o Kokoro em segundo plano...]")
        _tts_loading_thread = threading.Thread(
            target=_init_backend,
            name="kokoro-preload",
            daemon=True,
        )
        _tts_loading_thread.start()
        return

    if _edge_ready:
        return
    if _tts_loading_thread is not None and _tts_loading_thread.is_alive():
        return
    print("  [TTS aquecendo o motor instantâneo...]")
    _tts_loading_thread = threading.Thread(
        target=_init_edge,
        name="edge-preload",
        daemon=True,
    )
    _tts_loading_thread.start()


def _parse_number(raw):
    value = raw.strip().replace(" ", "")
    if "," in value:
        value = value.replace(".", "").replace(",", ".")
    elif value.count(".") > 1:
        value = value.replace(".", "")
    elif "." in value:
        before, after = value.split(".", 1)
        if len(after) == 3 and len(before.lstrip("+-")) <= 3:
            value = before + after

    number = float(value) if "." in value else int(value)
    return number


def _number_words(raw):
    try:
        from num2words import num2words

        return num2words(_parse_number(raw), lang="pt_BR")
    except Exception:
        return raw


def _numbers_to_ptbr(text):
    """Converte números comuns, dinheiro, datas, horas e porcentagens."""
    months = (
        "",
        "janeiro",
        "fevereiro",
        "março",
        "abril",
        "maio",
        "junho",
        "julho",
        "agosto",
        "setembro",
        "outubro",
        "novembro",
        "dezembro",
    )

    def currency(match):
        raw = match.group(1)
        try:
            value = float(raw.replace(".", "").replace(",", "."))
            reais = int(value)
            cents = int(round((value - reais) * 100))
            parts = []
            if reais:
                unit = "real" if reais == 1 else "reais"
                parts.append(f"{_number_words(str(reais))} {unit}")
            if cents:
                unit = "centavo" if cents == 1 else "centavos"
                parts.append(f"{_number_words(str(cents))} {unit}")
            return " e ".join(parts) if parts else "zero reais"
        except Exception:
            return match.group(0)

    def numeric_date(match):
        day = int(match.group(1))
        month = int(match.group(2))
        year = match.group(3)
        if not 1 <= month <= 12 or not 1 <= day <= 31:
            return match.group(0)
        return (
            f"{_number_words(str(day))} de {months[month]} de "
            f"{_number_words(year)}"
        )

    def clock_time(match):
        hour = int(match.group(1))
        minute = int(match.group(2))
        if hour > 23 or minute > 59:
            return match.group(0)
        hour_unit = "hora" if hour == 1 else "horas"
        result = f"{_number_words(str(hour))} {hour_unit}"
        if minute:
            minute_unit = "minuto" if minute == 1 else "minutos"
            result += f" e {_number_words(str(minute))} {minute_unit}"
        return result

    text = re.sub(
        r"R\$\s*(\d{1,3}(?:\.\d{3})*(?:,\d{1,2})?|\d+(?:,\d{1,2})?)",
        currency,
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"\b([0-3]?\d)[/-]([01]?\d)[/-](\d{2,4})\b",
        numeric_date,
        text,
    )
    text = re.sub(r"\b([0-2]?\d):([0-5]\d)\b", clock_time, text)
    text = re.sub(
        r"(?<!\w)([-+]?\d+(?:[.,]\d+)?)\s*%",
        lambda match: f"{_number_words(match.group(1))} por cento",
        text,
    )
    text = re.sub(
        r"(?<!\w)[-+]?\d+(?:[.,]\d+)?(?!\w)",
        lambda match: _number_words(match.group(0)),
        text,
    )
    return text


def _prepare_tts_text(text):
    """Remove Markdown, mas preserva pontuação que controla a interpretação."""
    text = html.unescape(text)
    text = re.sub(
        r"```.*?```",
        " Trecho de código omitido. ",
        text,
        flags=re.DOTALL,
    )
    text = re.sub(r"!\[([^]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = _numbers_to_ptbr(text)

    replacements = {
        "&": " e ",
        "+": " mais ",
        "=": " igual ",
        "%": " por cento ",
        "\n": " ",
        "\r": " ",
        "\t": " ",
        "—": ", ",
        "–": ", ",
        "-": " ",
        "/": " ",
        "\\": " ",
        "…": "...",
    }
    for source, destination in replacements.items():
        text = text.replace(source, destination)

    text = re.sub(r"[\"'“”‘’`´]", "", text)
    text = re.sub(r"[()\[\]{}]", ", ", text)
    text = re.sub(r"[*_#>|~^@€£$]+", " ", text)
    text = re.sub(r"[^\w\s.,!?;:À-ÖØ-öø-ÿ]", " ", text)
    text = text.replace("_", " ")

    # Mantém um único sinal expressivo e normaliza reticências para três pontos.
    text = re.sub(r"\.{4,}", "...", text)
    text = re.sub(r"!{2,}", "!", text)
    text = re.sub(r"\?{2,}", "?", text)
    text = re.sub(r"\s+([,.!?;:])", r"\1", text)
    text = re.sub(r"([,;:])(?=\S)", r"\1 ", text)
    text = re.sub(r"([!?])(?=\w)", r"\1 ", text)
    text = re.sub(r"(?:,\s*){2,}", ", ", text)
    text = re.sub(r"\s+", " ", text).strip(" ,")

    if text and not re.search(r"(?:\.{3}|[.!?])$", text):
        text += "."
    return text


def _split_tts_chunks(text):
    """Divide sem apagar a intenção indicada por ponto, pergunta ou alerta."""
    try:
        max_chars = int(os.environ.get("KOKORO_CHUNK_CHARS", "220"))
    except ValueError:
        max_chars = 220
    max_chars = min(360, max(120, max_chars))

    # A ordem é importante: reconhece reticências antes de um ponto isolado.
    sentences = re.findall(
        r".+?(?:\.{3}|[.!?])(?=\s|$)|.+$",
        text,
    )
    sentences = [sentence.strip() for sentence in sentences if sentence.strip()]
    pieces = []

    for sentence in sentences:
        if len(sentence) <= max_chars:
            pieces.append(sentence)
            continue

        # Em frases longas, prefere respirar em vírgulas. Assim, a entonação
        # continua aberta até chegar ao sinal verdadeiro no fim da frase.
        clauses = re.findall(r"[^,]+(?:,|$)", sentence)
        clause_group = ""
        for clause in clauses:
            clause = clause.strip()
            candidate = f"{clause_group} {clause}".strip()
            if clause_group and len(candidate) > max_chars:
                pieces.append(clause_group)
                clause_group = clause
            else:
                clause_group = candidate
        if clause_group:
            pieces.append(clause_group)

    word_safe_pieces = []
    for piece in pieces:
        if len(piece) <= max_chars:
            word_safe_pieces.append(piece)
            continue
        current_words = ""
        for word in piece.split():
            candidate = f"{current_words} {word}".strip()
            if current_words and len(candidate) > max_chars:
                word_safe_pieces.append(current_words.rstrip(" ,") + ",")
                current_words = word
            else:
                current_words = candidate
        if current_words:
            word_safe_pieces.append(current_words)

    chunks = []
    current = ""
    for piece in word_safe_pieces:
        piece = piece.strip()
        if not re.search(r"(?:\.{3}|[.!?,;:])$", piece):
            piece += "."
        candidate = f"{current} {piece}".strip()
        if current and len(candidate) > max_chars:
            chunks.append(current)
            current = piece
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks or [text]


def _resolve_voice_style(kokoro, voice_spec):
    """Transforma um perfil simples ou misto em um estilo aceito pelo Kokoro."""
    if isinstance(voice_spec, str):
        return voice_spec
    if not isinstance(voice_spec, dict) or not voice_spec:
        return "pf_dora"

    try:
        available = set(kokoro.get_voices())
        mixed_style = None
        total_weight = 0.0
        for voice_name, weight in voice_spec.items():
            weight = float(weight)
            if weight <= 0 or voice_name not in available:
                continue
            style = kokoro.get_voice_style(voice_name)
            weighted_style = style * weight
            mixed_style = (
                weighted_style
                if mixed_style is None
                else mixed_style + weighted_style
            )
            total_weight += weight

        if mixed_style is None or total_weight <= 0:
            return "pf_dora"
        return mixed_style / total_weight
    except Exception:
        return "pf_dora"


async def _speak_onnx_stream(kokoro, text, voice, speed):
    """Gera trechos naturais e prepara o próximo enquanto o atual toca."""
    queue = asyncio.Queue(maxsize=2)

    async def produce():
        try:
            for text_chunk in _split_tts_chunks(text):
                # O Kokoro recebe a pontuação original. Perguntas sobem o tom,
                # alertas ganham energia e reticências criam suspense.
                stream = kokoro.create_stream(
                    text_chunk,
                    voice=voice,
                    speed=speed,
                    lang="pt-br",
                )
                async for samples, rate in stream:
                    if len(samples):
                        await queue.put((samples, rate))
        except Exception as error:
            await queue.put(error)
        finally:
            await queue.put(None)

    producer = asyncio.create_task(produce())
    played = False
    while True:
        item = await queue.get()
        if item is None:
            break
        if isinstance(item, Exception):
            raise item
        samples, rate = item
        success = await asyncio.to_thread(_play_numpy, samples, rate)
        played = success or played
        if success:
            await asyncio.sleep(0.08)

    await producer
    return played


def speak_kokoro(text):
    global _tts_backend

    if _tts_backend is None:
        _tts_backend = _init_backend()

    if _tts_backend is None:
        print("  [Kokoro indisponível, caindo no motor instantâneo]")
        return speak_instant(text)

    voice_spec, _ = TTS_VOICES.get(
        _tts_current_voice,
        TTS_VOICES["luna"],
    )
    try:
        speed = float(os.environ.get("KOKORO_SPEED", "0.92"))
        speed = min(2.0, max(0.5, speed))
    except ValueError:
        speed = 1.0

    try:
        if _tts_backend["kind"] == "onnx":
            kokoro = _tts_backend["kokoro"]
            voice_style = _resolve_voice_style(kokoro, voice_spec)
            if hasattr(kokoro, "create_stream"):
                return asyncio.run(
                    _speak_onnx_stream(kokoro, text, voice_style, speed)
                )

            samples, rate = kokoro.create(
                text,
                voice=voice_style,
                speed=speed,
                lang="pt-br",
            )
            return bool(len(samples)) and _play_numpy(samples, rate)

        played = False
        pipeline_voice = (
            voice_spec
            if isinstance(voice_spec, str)
            else next(iter(voice_spec), "pf_dora")
        )
        for _, _, audio in _tts_backend["pipeline"](
            text,
            voice=pipeline_voice,
            speed=speed,
        ):
            if len(audio):
                played = _play_numpy(audio, 24000) or played
        return played
    except Exception as error:
        print(f"  [erro Kokoro] {error}")
        return speak_instant(text)


def speak(text):
    """Fala o texto. Padrão: Edge instantâneo. Kokoro só se /engine kokoro."""
    text = _prepare_tts_text(text)
    if not text:
        return False

    if _tts_current_engine == "system":
        return speak_system(text)
    if _tts_current_engine == "kokoro":
        return speak_kokoro(text)
    return speak_instant(text)


def clear_screen():
    os.system("cls" if os.name == "nt" else "clear")


def chat_loop(cfg):
    cookies = cfg["cookies"]
    tts_on = cfg.get("tts", False)

    # Na primeira execução com os novos perfis, troca a antiga Dora pela
    # Luna. Depois disso, qualquer escolha manual do usuário é respeitada.
    if cfg.get("voice_profiles_version", 0) < 2:
        if cfg.get("tts_voice") in (None, "dora"):
            cfg["tts_voice"] = "luna"
        cfg["voice_profiles_version"] = 2
        save_config(cfg)
    voice = set_voice(cfg.get("tts_voice", "luna"))

    # Motor padrão passou a ser o Edge instantâneo. Kokoro só entra
    # se o usuário pedir com /engine kokoro.
    if cfg.get("tts_engine_version", 0) < 1:
        if not cfg.get("tts_engine"):
            cfg["tts_engine"] = "edge"
        cfg["tts_engine_version"] = 1
        save_config(cfg)
    engine = set_engine(cfg.get("tts_engine", "edge")) or set_engine("edge")

    if _tts_needs_first_setup():
        print("[TTS] Preparando o motor instantâneo...")
        if engine == "kokoro":
            _init_backend()
        else:
            _init_edge()
    else:
        preload_tts()

    print("Conectando...", end=" ", flush=True)
    snlm0e, fsid, build_label = fetch_token(cookies)
    print("ok\n")

    print("/tts  /voice  /engine  /clear  /new  /config  /quit\n")
    voice_label = TTS_VOICES.get(voice, (None, "desconhecida"))[1]
    engine_label = TTS_ENGINES.get(engine, engine)
    tts_status = (
        f"ON | motor: {engine} | voz: {voice} ({voice_label})"
        if tts_on
        else "OFF"
    )
    print(f"TTS: {tts_status}")
    print(f"Motor: {engine_label}")
    print("(/tts liga/desliga, /voice troca a voz, /engine troca o motor)\n")

    conv_id = ""
    resp_id = ""
    choice_id = ""
    prompt_sent = False
    req_id = random.randint(100000, 999999)

    while True:
        try:
            user_input = input("Você > ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nTchau!")
            break

        if not user_input:
            continue

        command = user_input.lower()

        if command in ("/quit", "/q"):
            print("Tchau!")
            break

        if command == "/tts":
            tts_on = not tts_on
            cfg["tts"] = tts_on
            save_config(cfg)
            print(f"[TTS {'ligado' if tts_on else 'desligado'}]\n")
            if tts_on:
                preload_tts()
            continue

        if command == "/engine" or command.startswith("/engine "):
            wanted = command[7:].strip()
            print("Motores disponíveis:")
            for key, label in TTS_ENGINES.items():
                marker = "  [atual]" if key == engine else ""
                print(f"  {key:<8} - {label}{marker}")
            if not wanted:
                wanted = input(
                    "Digite edge, system ou kokoro: "
                ).strip().lower()
            chosen = set_engine(wanted)
            if chosen:
                engine = chosen
                cfg["tts_engine"] = engine
                save_config(cfg)
                print(f"[Motor: {engine} - {TTS_ENGINES[engine]}]")
                if engine == "kokoro":
                    preload_tts()
                elif engine == "edge":
                    preload_tts()
                if tts_on:
                    speak("Pronto. Agora eu falo com esse motor.")
                print()
            else:
                print("[motor não alterado]\n")
            continue

        if command == "/voice":
            print("Vozes disponíveis:")
            for key, (_, label) in TTS_VOICES.items():
                marker = "  [atual]" if key == voice else ""
                print(f"  {key:<7} - {label}{marker}")
            choice = input(
                "Digite o nome da voz ou Enter para cancelar: "
            ).strip().lower()

            if choice in TTS_VOICES:
                voice = set_voice(choice)
                cfg["tts_voice"] = voice
                save_config(cfg)
                print(f"[Voz: {voice} - {TTS_VOICES[voice][1]}]")
                if tts_on:
                    speak("Oi! Essa é a minha voz. Ficou mais natural, né?")
                print()
            else:
                print("[voz não alterada]\n")
            continue

        if command in ("/new", "/n"):
            conv_id = ""
            resp_id = ""
            choice_id = ""
            prompt_sent = False
            req_id = random.randint(100000, 999999)
            print("[nova conversa]\n")
            continue

        if command == "/clear":
            clear_screen()
            print(
                "Gemini chat  /tts  /voice  /engine  /new (nova conversa)  "
                "/config  /quit\n"
            )
            continue

        if command == "/config":
            previous_tts = cfg.get("tts", False)
            previous_voice = cfg.get("tts_voice", "luna")
            previous_engine = cfg.get("tts_engine", "edge")
            previous_profiles = cfg.get("voice_profiles_version", 2)
            previous_engine_version = cfg.get("tts_engine_version", 1)
            cfg = setup()
            cfg["tts"] = previous_tts
            cfg["tts_voice"] = previous_voice
            cfg["tts_engine"] = previous_engine
            cfg["voice_profiles_version"] = previous_profiles
            cfg["tts_engine_version"] = previous_engine_version
            save_config(cfg)

            cookies = cfg["cookies"]
            tts_on = cfg.get("tts", False)
            voice = set_voice(cfg.get("tts_voice", "luna"))
            engine = set_engine(cfg.get("tts_engine", "edge")) or set_engine("edge")

            print("Reconectando...", end=" ", flush=True)
            snlm0e, fsid, build_label = fetch_token(cookies)
            print("ok")
            conv_id = ""
            resp_id = ""
            choice_id = ""
            prompt_sent = False
            continue

        result = send(
            user_input,
            snlm0e,
            fsid,
            build_label,
            cookies,
            conv_id,
            resp_id,
            choice_id,
            req_id,
            initial_prompt=not prompt_sent,
        )
        req_id += 100000

        if result.get("error"):
            print(
                f"\n[Erro {result.get('status', '?')}] "
                f"{result.get('detail', '')[:200]}\n"
            )
            if result.get("status") in (401, 403):
                print("Use /config para atualizar cookies.\n")
            continue

        prompt_sent = True
        conv_id = result.get("conv_id") or conv_id
        resp_id = result.get("resp_id") or resp_id
        choice_id = result.get("choice_id") or choice_id

        text = (result.get("text") or "(vazio)").strip()
        text = text.replace("\\n", "\n").replace("\\'", "'")
        spoken_text = _prepare_tts_text(text)
        print(f"\nGemini > {spoken_text}\n")

        if tts_on:
            speak(spoken_text)


def main():
    if sys.version_info[:2] != (3, 11):
        print("\n[ERRO] Este programa deve ser aberto com o Python 3.11.")
        print(
            f"Python atual: {sys.version_info.major}.{sys.version_info.minor} "
            f"({sys.executable})"
        )
        print("Abra com: py -3.11 main.py")
        if os.name == "nt" and sys.stdin.isatty():
            try:
                input("Pressione Enter para fechar...")
            except (EOFError, KeyboardInterrupt):
                pass
        sys.exit(1)

    parser = argparse.ArgumentParser(description="Gemini chat via HTTP")
    parser.add_argument("--config", action="store_true")
    parser.add_argument("--message", "-m")
    parser.add_argument(
        "--tts",
        action="store_true",
        help="falar a resposta (modo -m); no chat interativo use /tts",
    )
    parser.add_argument(
        "--engine",
        default=None,
        help="motor de voz: edge (instantâneo, padrão), system ou kokoro",
    )
    args = parser.parse_args()

    cfg = load_config()
    if args.config or not cfg.get("cookies"):
        cfg = setup()

    if args.engine:
        chosen = set_engine(args.engine)
        if chosen:
            cfg["tts_engine"] = chosen
            save_config(cfg)
        else:
            print(f"Motor inválido: {args.engine}. Use edge, system ou kokoro.")
            sys.exit(2)
    else:
        set_engine(cfg.get("tts_engine", "edge"))

    if args.message:
        set_voice(cfg.get("tts_voice", "luna"))
        if args.tts:
            preload_tts()
        snlm0e, fsid, build_label = fetch_token(cfg["cookies"])
        result = send(
            args.message,
            snlm0e,
            fsid,
            build_label,
            cfg["cookies"],
            req_id=random.randint(100000, 999999),
            initial_prompt=True,
        )

        if result.get("error"):
            print(f"Erro: {result.get('detail', '')}", file=sys.stderr)
            sys.exit(1)

        text = _prepare_tts_text((result.get("text") or "").strip())
        print(text)
        if args.tts and text:
            speak(text)
    else:
        chat_loop(cfg)


if __name__ == "__main__":
    main()
