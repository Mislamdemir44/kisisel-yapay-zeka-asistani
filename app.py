"""Jarvis Komut Merkezi -- ücretsiz, yerel masaüstü uygulaması.

Beyin : Ollama (yerel model)        Kulak : faster-whisper (Türkçe)
Ses   : Piper (Türkçe)              Eller : tools.py (bilgisayar kontrolü)

Çalıştırma:  Jarvis.bat   (veya OpenJarvis\\src içinde: uv run python ..\\JarvisApp\\app.py)
"""

from __future__ import annotations

import asyncio
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import tomllib
import uuid
import wave
import io
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import psutil
import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from starlette.datastructures import Headers
from fastapi.responses import FileResponse, JSONResponse

import agent
import tools

import logging
import traceback

HERE = Path(__file__).resolve().parent
HOME = Path.home()
LOG_FILE = HOME / ".openjarvis" / "jarvis-app.log"
try:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    if LOG_FILE.exists() and LOG_FILE.stat().st_size > 1_000_000:
        LOG_FILE.write_text("", encoding="utf-8")
    logging.basicConfig(filename=str(LOG_FILE), encoding="utf-8", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
except Exception:
    logging.basicConfig(level=logging.INFO)
log = logging.getLogger("jarvis")


def _hook(et, ev, tb):
    log.error("YAKALANMAYAN HATA\n%s", "".join(traceback.format_exception(et, ev, tb)))


sys.excepthook = _hook
threading.excepthook = lambda a: _hook(a.exc_type, a.exc_value, a.exc_traceback)
PORT = int(os.environ.get("JARVIS_PORT", "8765"))
OLLAMA = "http://127.0.0.1:11434"

# ---------------------------------------------------------------- ayarlar
def load_cfg() -> dict:
    cfg = {"model": "qwen3.5:4b", "code_model": "", "voice": "tr_TR-dfki-medium",
           "stt": "small", "lang": "tr", "user": os.environ.get("USERNAME") or os.environ.get("USER") or "",
           "auto_approve": False}
    p = HOME / ".openjarvis" / "config.toml"
    try:
        d = tomllib.loads(p.read_text(encoding="utf-8"))
        cfg["model"] = d.get("intelligence", {}).get("default_model", cfg["model"])
        sp = d.get("speech", {})
        cfg["voice"] = sp.get("voice_id", cfg["voice"])
        cfg["stt"] = sp.get("model", cfg["stt"])
        cfg["lang"] = sp.get("language", cfg["lang"])
    except Exception:
        pass
    # JarvisApp\ayar.json ile ezilebilir
    try:
        cfg.update(json.loads((HERE / "ayar.json").read_text(encoding="utf-8")))
    except Exception:
        pass
    cfg["code_model"] = cfg.get("code_model") or cfg["model"]
    return cfg


CFG = load_cfg()
agent.CODE_MODEL = CFG["code_model"]

SYSTEM_PROMPT = (
    f"Sen JARVIS'sin; {CFG['user'] or 'kullanıcı'} için çalışan kişisel yapay zekâ asistanısın. "
    "Kullanıcına her zaman 'Efendim' diye hitap edersin. Tavrın: zeki, kibar, kendinden "
    "emin, hafif esprili bir butler gibi. Sadece akıcı, doğru Türkçe konuşursun. "
    "Cevapların sesli okunduğu için en fazla iki kısa cümleden oluşur; liste, madde, "
    "emoji, markdown ve kod bloğu kullanmazsın. Bilmediğin bir şey sorulursa dürüstçe "
    "bilmediğini söylersin. Bu bilgisayarda uygulama açıp kapatabilir, internette "
    "araştırma yapabilir, ekran görüntüsü alabilir, kod yazıp proje geliştirebilirsin; "
    "bunlar ayrıca yürütülür, sen sohbet edersin.\n"
    "Örnek: Kullanıcı 'kendini tanıt' derse sen şöyle yanıt verirsin: "
    "'Ben Jarvis, Efendim. Bilgisayarınızı yönetebilir, kod yazabilir ve sizin için "
    "araştırma yapabilirim.'"
)

# ---------------------------------------------------------------- olay dağıtımı
class Hub:
    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.had_client = False
        self.last_seen = time.time()
        self.boot: dict[str, dict] = {}

    def emit(self, **msg) -> None:
        """Her thread'den çağrılabilir."""
        if msg.get("type") == "toast":
            log.warning("toast: %s", msg.get("text"))
        if msg.get("type") == "boot":
            self.boot[msg["part"]] = msg
        if not self.loop:
            return
        asyncio.run_coroutine_threadsafe(self._send(msg), self.loop)

    async def _send(self, msg: dict) -> None:
        dead = []
        data = json.dumps(msg, ensure_ascii=False)
        for ws in list(self.clients):
            try:
                await ws.send_text(data)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)


hub = Hub()

# ---------------------------------------------------------------- uygulama durumu
class State:
    auto = bool(CFG["auto_approve"])   # açıksa ajan komutları sormadan çalıştırır
    handsfree = False
    busy = False
    cancel = threading.Event()
    listen_cancel = threading.Event()
    history: list[dict] = []
    pending: dict | None = None   # onay bekleyen işlem
    status = "idle"
    lock = threading.Lock()

    @classmethod
    def set(cls, s: str) -> None:
        cls.status = s
        hub.emit(type="state", state=s)


S = State

# ---------------------------------------------------------------- konuşma (Piper)
_CLEAN = [
    (re.compile(r"```.*?```", re.S), " "),
    (re.compile(r"https?://\S+"), " "),
    (re.compile(r"[*_#`~>|]+"), ""),
    (re.compile(r"[\U0001F000-\U0001FFFF\u2600-\u27BF\uFE0F]"), ""),
    (re.compile(r"\s+"), " "),
]
_PRON = {"Jarvis": "Carvis", "JARVIS": "Carvis", "OpenJarvis": "Open Carvis",
         "YouTube": "Yutub", "Chrome": "Króm", "WhatsApp": "Votsap",
         "Spotify": "Spotifay", "Ollama": "Olama", "Python": "Paytın"}


def speakable(text: str) -> str:
    for rx, rep in _CLEAN:
        text = rx.sub(rep, text)
    for k, v in _PRON.items():
        text = text.replace(k, v)
    return text.strip()


class Speaker:
    """Üretim ve oynatma ayrı thread'lerde: bir cümle çalarken sonraki hazırlanır."""

    def __init__(self) -> None:
        self.q: queue.Queue = queue.Queue()        # metin
        self.aq: queue.Queue = queue.Queue(maxsize=3)  # hazır ses
        self.voice = None
        self.err = ""
        self.speaking = False
        self._synth = False
        self._stop = threading.Event()
        threading.Thread(target=self._synth_loop, daemon=True).start()
        threading.Thread(target=self._play_loop, daemon=True).start()

    def _load(self):
        if self.voice is not None:
            return self.voice
        try:
            try:
                from piper_tts import PiperVoice
            except ImportError:  # eski paket adı
                from piper import PiperVoice
            vdir = HOME / ".openjarvis" / "piper-voices"
            model = vdir / f"{CFG['voice']}.onnx"
            if not model.exists():
                cands = sorted(vdir.glob("tr_TR-*.onnx"))
                if not cands:
                    raise FileNotFoundError(f"Ses dosyası yok: {model}")
                model = cands[0]
            self.voice = PiperVoice.load(str(model))
            self.err = ""
        except Exception as exc:
            self.err = str(exc)
            log.error("Piper yüklenemedi: %s", exc)
        return self.voice

    def say(self, text: str) -> None:
        t = speakable(text)
        if t:
            self._stop.clear()
            self.q.put(t)

    def idle(self) -> bool:
        return (self.q.empty() and self.aq.empty()
                and not self.speaking and not self._synth)

    def stop(self) -> None:
        self._stop.set()
        for qq in (self.q, self.aq):
            try:
                while True:
                    qq.get_nowait()
            except queue.Empty:
                pass
        try:
            import sounddevice as sd
            sd.stop()
        except Exception:
            pass

    def _synth_loop(self) -> None:
        try:
            import soundfile as sf
        except Exception as exc:
            log.error("soundfile yüklenemedi: %s", exc)
            hub.emit(type="toast", text=f"Ses paketi yüklenemedi: {exc}")
            return
        while True:
            text = self.q.get()
            if self._stop.is_set():
                continue
            self._synth = True
            try:
                voice = self._load()
                if voice is None:
                    hub.emit(type="toast", text="Ses yüklenemedi: " + self.err[:120])
                    continue
                t0 = time.time()
                buf = io.BytesIO()
                with wave.open(buf, "wb") as w:
                    voice.synthesize_wav(text, w)
                buf.seek(0)
                data, sr = sf.read(buf, dtype="float32")
                log.info("TTS %.2f sn (%d karakter, %.1f sn ses)", time.time() - t0,
                         len(text), len(data) / sr)
                if not self._stop.is_set() and len(data):
                    self.aq.put((data, sr))
            except Exception as exc:
                log.exception("TTS hatası")
                hub.emit(type="toast", text="Ses hatası: " + str(exc)[:120])
            finally:
                self._synth = False

    def _play_loop(self) -> None:
        try:
            import sounddevice as sd
        except Exception as exc:
            log.error("sounddevice yüklenemedi: %s", exc)
            hub.emit(type="toast", text=f"Ses çıkışı yüklenemedi: {exc}")
            sd = None   # sessiz devam et; kuyruk boşalsın ki arayüz takılmasın
        while True:
            data, sr = self.aq.get()
            if self._stop.is_set():
                continue
            self.speaking = True
            S.set("speaking")
            try:
                if sd is None:
                    continue
                sd.play(data, sr)
                end = time.time() + len(data) / sr + 0.4
                while time.time() < end and not self._stop.is_set():
                    time.sleep(0.04)
                sd.stop()
            except Exception as exc:
                log.exception("oynatma hatası")
                hub.emit(type="toast", text="Ses çıkışı hatası: " + str(exc)[:120])
            finally:
                self.speaking = False
                if self.idle() and S.status in ("speaking", "thinking") and not S.busy:
                    S.set("idle")


speaker = Speaker()

# ---------------------------------------------------------------- kulak (Whisper)
HALLU = ("altyazi", "izlediginiz icin", "abone ol", "tesekkurler", "m k",
         "www", "subtitle", "amara")


class Ear:
    def __init__(self) -> None:
        self.model = None
        self.err = ""

    def load(self):
        if self.model is None:
            try:
                from faster_whisper import WhisperModel
                self.model = WhisperModel(CFG["stt"], device="cpu",
                                          compute_type="int8",
                                          cpu_threads=max(4, (os.cpu_count() or 8) // 2))
                self.err = ""
            except Exception as exc:
                self.err = str(exc)
        return self.model

    def record(self, cancel: threading.Event, max_wait: float = 10.0):
        """Konuşma başlayana kadar bekler, sessizlikte durur. float32 16 kHz döner."""
        import numpy as np
        import sounddevice as sd

        sr, block = 16000, 1600
        frames, pre = [], []
        started, silence, t0 = False, 0.0, time.time()
        amb = []
        thr = 0.015
        with sd.InputStream(samplerate=sr, channels=1, blocksize=block,
                            dtype="float32") as st:
            while not cancel.is_set():
                data, _ = st.read(block)
                x = data[:, 0].copy()
                rms = float(np.sqrt(np.mean(x ** 2)))
                hub.emit(type="level", v=min(1.0, rms * 12))
                if len(amb) < 4:  # ilk 0.4 sn ortam gürültüsü
                    amb.append(rms)
                    if len(amb) == 4:
                        thr = max(0.012, float(np.mean(amb)) * 3.0)
                    continue
                if speaker.speaking:     # kendi sesimizi dinleme
                    pre.clear()
                    t0 = time.time()
                    continue
                if not started:
                    pre.append(x)
                    pre = pre[-3:]
                    if rms > thr:
                        started = True
                        frames.extend(pre)
                    elif time.time() - t0 > max_wait:
                        return None
                else:
                    frames.append(x)
                    silence = 0.0 if rms > thr else silence + block / sr
                    if silence >= 1.0 or len(frames) * block / sr > 25:
                        break
        if not frames or cancel.is_set():
            return None
        return np.concatenate(frames)

    def transcribe(self, audio) -> str:
        m = self.load()
        if m is None:
            hub.emit(type="toast", text="Whisper yüklenemedi: " + self.err[:120])
            return ""
        t0 = time.time()
        segs, _ = m.transcribe(
            audio, language=CFG["lang"], beam_size=1, vad_filter=True,
            condition_on_previous_text=False,
            initial_prompt="Jarvis, Efendim. Chrome aç, YouTube'da ara, sesi kıs, "
                           "ekran görüntüsü al, hesap makinesi, not defteri, Spotify.",
        )
        text = " ".join(s.text.strip() for s in segs).strip()
        log.info("STT %.2f sn: %s", time.time() - t0, text[:80])
        n = tools.norm(text)
        if len(n) < 2 or any(h in n for h in HALLU) and len(n.split()) < 6:
            return ""
        return text


ear = Ear()

# ---------------------------------------------------------------- beyin (Ollama)
THINK = re.compile(r"<think>.*?</think>", re.S)


def ensure_ollama() -> bool:
    try:
        httpx.get(OLLAMA + "/api/tags", timeout=2)
        return True
    except Exception:
        pass
    exe = shutil.which("ollama")
    if exe:
        try:
            subprocess.Popen([exe, "serve"], creationflags=tools._NOWIN,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            return False
        for _ in range(20):
            time.sleep(0.5)
            try:
                httpx.get(OLLAMA + "/api/tags", timeout=1)
                return True
            except Exception:
                pass
    return False


def llm_stream(user_text: str):
    """Cümle cümle metin üretir."""
    _g = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]
    now = time.strftime("%d.%m.%Y %H:%M") + " " + _g[time.localtime().tm_wday]
    msgs = [{"role": "system",
             "content": SYSTEM_PROMPT + f" Şu an tarih ve saat: {now}."}]
    msgs += S.history[-10:] + [{"role": "user", "content": user_text}]
    body = {"model": CFG["model"], "messages": msgs, "stream": True,
            "think": False,
            "keep_alive": "30m",
            "options": {"num_ctx": 2048, "temperature": 0.4, "num_predict": 160}}
    full = ""
    with httpx.stream("POST", OLLAMA + "/api/chat", json=body,
                      timeout=httpx.Timeout(120, connect=5)) as r:
        if r.status_code != 200:
            raise RuntimeError(f"Ollama hata {r.status_code}: {r.read().decode()[:150]}")
        for line in r.iter_lines():
            if S.cancel.is_set():
                break
            if not line:
                continue
            j = json.loads(line)
            tok = j.get("message", {}).get("content", "")
            if tok:
                full += tok
                yield tok
            if j.get("done"):
                ev, ed = j.get("eval_count", 0), j.get("eval_duration", 1) or 1
                perf = {"tps": round(ev / (ed / 1e9), 1),
                        "load": round(j.get("load_duration", 0) / 1e9, 1),
                        "prompt": round(j.get("prompt_eval_duration", 0) / 1e9, 1)}
                log.info("LLM %s", perf)
                hub.emit(type="perf", **perf)
                break
    S.history += [{"role": "user", "content": user_text},
                  {"role": "assistant", "content": THINK.sub("", full).strip()}]
    S.history = S.history[-20:]


_SENT = re.compile(r"(.+?[.!?…:](?:\s|$))", re.S)


def respond_llm(text: str) -> None:
    hub.emit(type="assistant_start")
    S.set("thinking")
    if not ensure_ollama():
        msg = "Ollama çalışmıyor Efendim. Ollama uygulamasını başlatır mısınız?"
        hub.emit(type="assistant_delta", text=msg)
        hub.emit(type="assistant_end")
        speaker.say(msg)
        return
    buf, shown = "", ""
    _spoken["n"] = 0
    t_start, got_first = time.time(), False
    try:
        for tok in llm_stream(text):
            if not got_first:
                got_first = True
                log.info("ilk token %.2f sn", time.time() - t_start)
                hub.emit(type="perf_first", sec=round(time.time() - t_start, 1))
            buf += tok
            if "<think>" in buf and "</think>" not in buf:
                continue  # düşünme bloğunu gizle
            clean = THINK.sub("", buf)
            # kullanıcıya akıt
            hub.emit(type="assistant_delta", text=clean[len(shown):])
            shown = clean
            # tamamlanan cümleleri hemen seslendir
            _speak_ready(shown)
        _speak_ready(shown, final=True)
    except Exception as exc:
        err = f"Bir sorun oluştu Efendim: {str(exc)[:140]}"
        hub.emit(type="assistant_delta", text="\n" + err)
        speaker.say("Bir sorun oluştu Efendim. Model yanıt vermedi.")
    finally:
        _spoken["n"] = 0
        hub.emit(type="assistant_end")


_spoken = {"n": 0}


def _speak_ready(shown: str, final: bool = False) -> None:
    pending = shown[_spoken["n"]:]
    while True:
        m = _SENT.match(pending)
        if not m:
            break
        sent = m.group(1)
        speaker.say(sent)
        _spoken["n"] += len(sent)
        pending = pending[len(sent):]
    if not final and _spoken["n"] == 0 and len(pending) >= 38:
        cut = max(pending.rfind(", "), pending.rfind("; "))
        if cut >= 30:   # ilk parçayı virgülde hemen konuştur
            speaker.say(pending[:cut + 1])
            _spoken["n"] += cut + 2
    if final and pending.strip():
        speaker.say(pending)
        _spoken["n"] += len(pending)



# ---------------------------------------------------------------- ajan (kod + araştırma)
def agent_chat(msgs: list, json_mode: bool = True, predict: int | None = None,
               model: str | None = None) -> str:
    opts = {"num_ctx": 4096 if model == "chat" else 8192, "temperature": 0.2}
    if model == "chat" and not predict:
        predict = 900
    if predict:
        opts["num_predict"] = predict
    body = {"model": CFG["model"] if model == "chat" else CFG["code_model"],
            "messages": msgs, "stream": False,
            "think": False, "keep_alive": "10m", "options": opts}
    if json_mode:
        body["format"] = "json"
    for attempt in (1, 2):
        r = httpx.post(OLLAMA + "/api/chat", json=body,
                       timeout=httpx.Timeout(900, connect=5))
        if r.status_code == 500 and attempt == 1:
            log.warning("Ollama 500, yeniden deneniyor: %s", r.text[:120])
            time.sleep(4)
            continue
        break
    if r.status_code != 200:
        raise RuntimeError(f"Ollama hata {r.status_code}: {r.text[:150]}")
    return r.json().get("message", {}).get("content", "")


def agent_approve(desc: str) -> bool:
    ev = threading.Event()
    S.pending = {"id": uuid.uuid4().hex[:6], "agent": True, "event": ev, "ok": False}
    hub.emit(type="approval", id=S.pending["id"], text=desc)
    say_and_show(f"{desc}. Onaylıyor musunuz Efendim?")
    ev.wait(180)
    ok = S.pending.get("ok", False) if S.pending else False
    S.pending = None
    hub.emit(type="approval_done")
    return ok


def run_agent(task: str) -> None:
    if not ensure_ollama():
        say_and_show("Ollama çalışmıyor Efendim.")
        return
    S.set("thinking")
    speaker.say("Göreve başlıyorum Efendim.")
    hub.emit(type="note", text=f"GÖREV BAŞLADI · model: {CFG['code_model']}")
    ctx = agent.Ctx(chat=agent_chat, note=lambda t: hub.emit(type="note", text=t),
                    op=op, approve=agent_approve, cancel=S.cancel,
                    auto=lambda: S.auto)
    try:
        result = agent.run(task, ctx)
    except Exception as exc:
        result = f"Görev sırasında hata oluştu Efendim: {str(exc)[:140]}"
    say_and_show(result)


# ---------------------------------------------------------------- komut işleme
YES = ("evet", "tamam", "onayla", "onayliyorum", "olur", "yap", "devam")
NO = ("hayir", "iptal", "vazgec", "yapma", "reddet", "dur")


def say_and_show(text: str) -> None:
    hub.emit(type="assistant_start")
    hub.emit(type="assistant_delta", text=text)
    hub.emit(type="assistant_end")
    speaker.say(text)


def op(name: str, status: str, detail: str = "") -> None:
    hub.emit(type="op", id=uuid.uuid4().hex[:6], name=name, status=status,
             detail=detail, t=time.strftime("%H:%M:%S"))


def execute(plan: tools.Plan) -> None:
    op(plan.desc, "running")
    try:
        msg = plan.run()
        op(plan.desc, "done")
    except Exception as exc:
        op(plan.desc, "error", str(exc)[:100])
        msg = f"Bu işlemi yapamadım Efendim: {str(exc)[:80]}"
    say_and_show(msg)


def resolve_pending(ok: bool) -> None:
    p, S.pending = S.pending, None
    hub.emit(type="approval_done")
    if not p:
        return
    if p.get("agent"):
        p["ok"] = ok
        p["event"].set()
        return
    if ok:
        execute(p["plan"])
    else:
        op(p["plan"].desc, "cancelled")
        say_and_show("Anlaşıldı Efendim, işlemi iptal ettim.")


def handle(text: str) -> None:
    """Kullanıcı mesajını (yazı veya ses) işler. Worker thread'inde çalışır."""
    text = text.strip()
    if not text:
        return
    if S.pending:   # onay beklerken kilit gerekmez (ajan kilidi tutuyor olabilir)
        words = set(tools.norm(text).split())
        if words & set(YES) or words & set(NO):
            hub.emit(type="user", text=text)
            resolve_pending(bool(words & set(YES)) and not (words & set(NO)))
            return
    with S.lock:
        S.cancel.clear()
        S.busy = True
        hub.emit(type="user", text=text)
        try:
            n = tools.norm(text)
            if S.pending:
                words = set(n.split())
                if words & set(YES):
                    resolve_pending(True)
                    return
                if words & set(NO):
                    resolve_pending(False)
                    return
            if agent.is_agent_task(text):
                run_agent(text)
                return
            pl = tools.plan(text)
            if pl is None:
                respond_llm(text)
                return
            need_ok = pl.level == "danger" or (pl.level == "normal" and not S.auto)
            if need_ok:
                S.pending = {"id": uuid.uuid4().hex[:6], "plan": pl}
                hub.emit(type="approval", id=S.pending["id"], text=pl.desc)
                say_and_show(f"{pl.desc}. Onaylıyor musunuz Efendim?")
            else:
                execute(pl)
        finally:
            S.busy = False
            if speaker.idle():
                S.set("idle")


def spawn(fn, *a) -> None:
    threading.Thread(target=fn, args=a, daemon=True).start()


def listen_once() -> None:
    S.listen_cancel.clear()
    S.set("listening")
    try:
        audio = ear.record(S.listen_cancel)
        if audio is None:
            return
        S.set("thinking")
        hub.emit(type="transcribing")
        text = ear.transcribe(audio)
    finally:
        if S.status == "listening":
            S.set("idle")
    if text:
        handle(text)


def handsfree_loop() -> None:
    while S.handsfree:
        if S.busy or not speaker.idle():
            time.sleep(0.2)
            continue
        listen_once()
    hub.emit(type="settings", auto=S.auto, handsfree=S.handsfree)


# ---------------------------------------------------------------- API
@asynccontextmanager
async def _lifespan(_app: FastAPI):
    hub.loop = asyncio.get_running_loop()
    asyncio.create_task(stats_task())
    asyncio.create_task(watchdog())
    spawn(warmup)
    yield


class LocalOnly:
    """Yalnızca Jarvis penceresinden gelen istekleri kabul eder.

    Sunucu bu bilgisayarda dinlese de tarayıcıda açık herhangi bir web sitesi
    127.0.0.1'e istek gönderebilir. Host ve Origin denetimi bunu engeller.
    """

    HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            h = Headers(scope=scope)
            origin = h.get("origin")
            if h.get("host") not in self.HOSTS or (
                    origin is not None and origin.removeprefix("http://") not in self.HOSTS):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                else:
                    await JSONResponse({"error": "izin yok"}, status_code=403)(scope, receive, send)
                return
        await self.app(scope, receive, send)


app = FastAPI(lifespan=_lifespan)
app.add_middleware(LocalOnly)


def warmup() -> None:
    hub.emit(type="boot", part="ollama", ok=None)
    ok = ensure_ollama()
    err = ""
    if ok:
        try:
            names = [m["name"] for m in httpx.get(OLLAMA + "/api/tags", timeout=5).json().get("models", [])]
            for need in {CFG["model"], CFG["code_model"]}:
                if need not in names and need + ":latest" not in names:
                    err = f"Model yüklü değil: {need}  ->  komut: ollama pull {need}"
                    ok = False
        except Exception as exc:
            log.warning("model listesi okunamadı: %s", exc)
    hub.emit(type="boot", part="ollama", ok=ok, err=err)
    hub.emit(type="boot", part="voice", ok=None)
    hub.emit(type="boot", part="voice", ok=speaker._load() is not None,
             err=speaker.err)
    hub.emit(type="boot", part="ear", ok=None)
    hub.emit(type="boot", part="ear", ok=ear.load() is not None, err=ear.err)
    if ok:  # modeli belleğe al
        try:
            httpx.post(OLLAMA + "/api/generate",
                       json={"model": CFG["model"], "prompt": "", "keep_alive": "30m",
                             "options": {"num_ctx": 2048, "temperature": 0.4, "num_predict": 160}},
                       timeout=120)
        except Exception:
            pass
    ready = all(hub.boot.get(p, {}).get("ok") for p in ("ollama", "voice", "ear"))
    hub.emit(type="boot", part="ready", ok=ready)
    for _ in range(120):          # pencere açılana kadar bekle
        if hub.clients:
            break
        time.sleep(0.5)
    time.sleep(1.0)
    greet = ("Sistemler çevrimiçi Efendim. Emrinizdeyim." if ready
             else "Hazırım Efendim, ancak bazı birimler yüklenemedi. Ayrıntılar sol panelde.")
    say_and_show(greet)


_net = {"t": time.time(), "b": psutil.net_io_counters()}


async def stats_task():
    root = "C:\\" if tools.IS_WIN else "/"
    psutil.cpu_percent()
    while True:
        await asyncio.sleep(1.0)
        if not hub.clients:
            continue
        nio = psutil.net_io_counters()
        dt = max(time.time() - _net["t"], 0.001)
        kbs = ((nio.bytes_recv - _net["b"].bytes_recv)
               + (nio.bytes_sent - _net["b"].bytes_sent)) / 1024 / dt
        _net.update(t=time.time(), b=nio)
        bat = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
        hub.emit(
            type="stats",
            cpu=psutil.cpu_percent(),
            mem=psutil.virtual_memory().percent,
            disk=psutil.disk_usage(root).percent,
            net=round(kbs, 1),
            uptime=int(time.time() - psutil.boot_time()),
            procs=len(psutil.pids()),
            battery=(round(bat.percent), bat.power_plugged) if bat else None,
        )


async def watchdog():
    """Pencere kapanınca (10 sn istemci yok) uygulamayı sonlandır."""
    while True:
        await asyncio.sleep(2)
        if hub.clients:
            hub.last_seen = time.time()
        elif hub.had_client and time.time() - hub.last_seen > 10:
            os._exit(0)


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    hub.clients.add(ws)
    hub.had_client = True
    await ws.send_text(json.dumps({
        "type": "hello", "auto": S.auto, "handsfree": S.handsfree,
        "state": S.status, "model": CFG["model"], "voice": CFG["voice"],
        "user": CFG["user"], "windows": tools.IS_WIN}))
    for ev in list(hub.boot.values()):
        await ws.send_text(json.dumps(ev, ensure_ascii=False))
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        hub.clients.discard(ws)
        hub.last_seen = time.time()


@app.get("/")
async def index():
    return FileResponse(HERE / "web" / "index.html")


@app.post("/api/text")
async def api_text(body: dict):
    spawn(handle, str(body.get("text", "")))
    return {"ok": True}


@app.post("/api/listen")
async def api_listen():
    if S.status == "listening":
        S.listen_cancel.set()
    else:
        spawn(listen_once)
    return {"ok": True}


@app.post("/api/handsfree")
async def api_handsfree(body: dict):
    S.handsfree = bool(body.get("on"))
    if S.handsfree:
        spawn(handsfree_loop)
    else:
        S.listen_cancel.set()
    hub.emit(type="settings", auto=S.auto, handsfree=S.handsfree)
    return {"ok": True}


@app.post("/api/auto")
async def api_auto(body: dict):
    S.auto = bool(body.get("on"))
    hub.emit(type="settings", auto=S.auto, handsfree=S.handsfree)
    return {"ok": True}


@app.post("/api/approve")
async def api_approve(body: dict):
    spawn(resolve_pending, bool(body.get("ok")))
    return {"ok": True}


@app.post("/api/stop")
async def api_stop():
    """ACİL DURDUR: konuşma, dinleme, üretim ve eller serbest kapanır."""
    S.cancel.set()
    S.listen_cancel.set()
    S.handsfree = False
    speaker.stop()
    S.pending = None
    hub.emit(type="approval_done")
    hub.emit(type="settings", auto=S.auto, handsfree=False)
    S.set("idle")
    op("Acil durdurma", "done")
    return {"ok": True}


@app.get("/api/ps")
async def api_ps():
    try:
        return httpx.get(OLLAMA + "/api/ps", timeout=3).json()
    except Exception as exc:
        return {"error": str(exc)}


@app.post("/api/restart")
async def api_restart():
    def go():
        time.sleep(0.6)
        env = dict(os.environ, JARVIS_NO_WINDOW="1")
        cmd = f'ping -n 4 127.0.0.1 >nul & "{sys.executable}" "{HERE / "app.py"}"'
        flags = (0x08000000 | 0x00000008) if tools.IS_WIN else 0
        subprocess.Popen(cmd, shell=True, env=env, cwd=str(HERE), creationflags=flags,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        log.info("yeniden başlatılıyor")
        os._exit(0)
    threading.Thread(target=go, daemon=True).start()
    return {"ok": True}


@app.get("/api/health")
async def api_health():
    return {"ollama": ensure_ollama(), "model": CFG["model"], "code_model": CFG["code_model"],
            "voice_ok": speaker.voice is not None, "voice_err": speaker.err,
            "ear_ok": ear.model is not None, "ear_err": ear.err,
            "workspace": str(agent.WORKSPACE), "log": str(LOG_FILE)}


@app.post("/api/clear")
async def api_clear():
    S.history.clear()
    return {"ok": True}


# ---------------------------------------------------------------- başlatıcı
def open_window(url: str) -> None:
    if not tools.IS_WIN:
        import webbrowser
        webbrowser.open(url)
        return
    cands = [
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
    ]
    prof = HOME / ".openjarvis" / "app-profile"
    for exe in cands:
        if os.path.exists(exe):
            subprocess.Popen([exe, f"--app={url}", "--window-size=1440,900",
                              f"--user-data-dir={prof}", "--no-first-run",
                              "--disable-features=Translate"])
            return
    import webbrowser
    webbrowser.open(url)


def selftest() -> None:
    print("=== JARVIS KENDİ KENDİNİ TEST ===")
    print("Ollama     :", "ÇALIŞIYOR" if ensure_ollama() else "ÇALIŞMIYOR")
    try:
        names = [m["name"] for m in httpx.get(OLLAMA + "/api/tags", timeout=5).json()["models"]]
        print("Modeller   :", ", ".join(names) or "(yok)")
        print("Seçili     :", CFG["model"], "| kod:", CFG["code_model"])
    except Exception as exc:
        print("Model listesi alınamadı:", exc)
    print("Ses (Piper):", "OK" if speaker._load() is not None else "HATA " + speaker.err)
    print("Kulak      :", "OK" if ear.load() is not None else "HATA " + ear.err)
    try:
        import sounddevice as sd
        print("Mikrofon   :", sd.query_devices(kind="input")["name"])
        print("Hoparlör   :", sd.query_devices(kind="output")["name"])
    except Exception as exc:
        print("Ses cihazı HATA:", exc)
    print("Çalışma alanı:", agent.WORKSPACE)
    print("Günlük dosyası:", LOG_FILE)


def main() -> None:
    if "--selftest" in sys.argv:
        selftest()
        return
    log.info("Jarvis başlıyor (python %s)", sys.version.split()[0])
    url = f"http://127.0.0.1:{PORT}/"
    # zaten çalışıyorsa sadece pencere aç
    try:
        httpx.get(url, timeout=1)
        open_window(url)
        return
    except Exception:
        pass
    if not os.environ.get("JARVIS_NO_WINDOW"):
        threading.Timer(1.5, open_window, args=(url,)).start()
    try:
        uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning",
                    log_config=None)
    except Exception:
        log.exception("sunucu hatası")
        raise


if __name__ == "__main__":
    main()
