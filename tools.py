"""Jarvis bilgisayar kontrol araçları (ücretsiz, tamamen yerel).

plan(text) -> Plan | None
    Türkçe bir komutu anlar. Eşleşme yoksa None döner (konuşma LLM'e gider).
"""

from __future__ import annotations

import datetime as dt
import os
import re
import subprocess
import sys
import urllib.parse
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import psutil

IS_WIN = sys.platform.startswith("win")
_NOWIN = 0x08000000 if IS_WIN else 0  # CREATE_NO_WINDOW

_TR = str.maketrans("çğıöşüÇĞİÖŞÜâîû", "cgiosucgiosuaiu")


def norm(s: str) -> str:
    """Türkçe harfleri sadeleştir, noktalama at, küçük harfe çevir."""
    s = s.replace("İ", "i").replace("I", "ı").lower().translate(_TR)
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


@dataclass
class Plan:
    name: str
    desc: str
    level: str  # "safe" | "normal" | "danger"
    run: Callable[[], str]


# ----------------------------------------------------------------- yardımcılar
def _ps(script: str, timeout: int = 25) -> str:
    if not IS_WIN:
        raise RuntimeError("Bu işlem sadece Windows'ta çalışır")
    r = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        timeout=timeout,
        creationflags=_NOWIN,
    )
    return (r.stdout or "").strip()


def _start(target: str) -> None:
    if not IS_WIN:
        raise RuntimeError("Bu işlem sadece Windows'ta çalışır")
    subprocess.Popen(f'start "" {target}', shell=True, creationflags=_NOWIN)


def _kill(proc: str) -> bool:
    r = subprocess.run(
        ["taskkill", "/IM", proc, "/F"],
        capture_output=True,
        text=True,
        creationflags=_NOWIN,
    )
    return r.returncode == 0


# ------------------------------------------------------------- uygulama / site
APPS = {
    "chrome": dict(names=["google chrome", "chrome", "krom"], start="chrome",
                   proc="chrome.exe", label="Chrome"),
    "edge": dict(names=["microsoft edge", "edge"], start="msedge",
                 proc="msedge.exe", label="Edge"),
    "notepad": dict(names=["not defteri", "notdefteri", "notepad"],
                    start="notepad", proc="notepad.exe", label="Not Defteri"),
    "calc": dict(names=["hesap makinesi", "hesap makine", "hesaplayici",
                        "calculator"],
                 start="calc", proc="CalculatorApp.exe", label="Hesap Makinesi"),
    "explorer": dict(names=["dosya gezgini", "gezgin", "explorer"],
                     start="explorer", proc=None, label="Dosya Gezgini"),
    "taskmgr": dict(names=["gorev yoneticisi", "task manager"],
                    start="taskmgr", proc="Taskmgr.exe", label="Görev Yöneticisi"),
    "settings": dict(names=["windows ayarlari", "ayarlar"],
                     start="ms-settings:", proc=None, label="Ayarlar"),
    "cmd": dict(names=["komut istemi", "cmd"], start="cmd",
                proc="cmd.exe", label="Komut İstemi"),
    "powershell": dict(names=["powershell"], start="powershell",
                       proc="powershell.exe", label="PowerShell"),
    "terminal": dict(names=["windows terminal", "terminal"], start="wt",
                     proc="WindowsTerminal.exe", label="Terminal"),
    "spotify": dict(names=["spotify"], start="spotify:", proc="Spotify.exe",
                    label="Spotify"),
    "whatsapp": dict(names=["whatsapp"], start="whatsapp:",
                     proc="WhatsApp.exe", label="WhatsApp"),
    "discord": dict(names=["discord"], start="discord:", proc="Discord.exe",
                    label="Discord"),
    "steam": dict(names=["steam"], start="steam:", proc="steam.exe",
                  label="Steam"),
    "vscode": dict(names=["visual studio code", "vs code", "vscode",
                          "kod editoru"],
                   start="code", proc="Code.exe", label="Visual Studio Code"),
    "word": dict(names=["word"], start="winword", proc="WINWORD.EXE",
                 label="Word"),
    "excel": dict(names=["excel"], start="excel", proc="EXCEL.EXE",
                  label="Excel"),
    "powerpoint": dict(names=["powerpoint", "power point"], start="powerpnt",
                       proc="POWERPNT.EXE", label="PowerPoint"),
    "paint": dict(names=["paint", "boya"], start="mspaint", proc="mspaint.exe",
                  label="Paint"),
    "camera": dict(names=["kamera"], start="microsoft.windows.camera:",
                   proc=None, label="Kamera"),
}

SITES = {
    "whatsapp web": ("https://web.whatsapp.com", "WhatsApp Web"),
    "youtube": ("https://www.youtube.com", "YouTube"),
    "gmail": ("https://mail.google.com", "Gmail"),
    "github": ("https://github.com", "GitHub"),
    "instagram": ("https://www.instagram.com", "Instagram"),
    "linkedin": ("https://www.linkedin.com", "LinkedIn"),
    "chatgpt": ("https://chatgpt.com", "ChatGPT"),
    "claude": ("https://claude.ai", "Claude"),
    "netflix": ("https://www.netflix.com", "Netflix"),
    "trendyol": ("https://www.trendyol.com", "Trendyol"),
    "hepsiburada": ("https://www.hepsiburada.com", "Hepsiburada"),
    "e devlet": ("https://turkiye.gov.tr", "e-Devlet"),
    "twitter": ("https://x.com", "X"),
    "facebook": ("https://www.facebook.com", "Facebook"),
    "haritalar": ("https://maps.google.com", "Haritalar"),
    "google": ("https://www.google.com", "Google"),
}

_OPEN = r"\b(ac|acar|acin|acsana|acarmisin|acarmi|baslat|baslatir|calistir|goster|git|gidelim)\b"
_CLOSE = r"\b(kapat|kapatir|kapatsana|sonlandir|durdur|kapatirmisin)\b"
_FILLER = {
    "jarvis", "cervis", "carvis", "lutfen", "bana", "bir", "su", "sunu", "şunu",
    "efendim", "hadi", "misin", "musun", "mi", "mu", "yi", "yu", "i", "u",
    "ni", "nu", "da", "de", "ta", "te", "ya", "ye", "ve",
}


def _find_app(n: str):
    best = None
    for key, a in APPS.items():
        for name in a["names"]:
            m = re.search(rf"(?<![a-z0-9]){re.escape(name)}", n)
            if m and (best is None or len(name) > best[2]):
                best = (key, a, len(name))
    return best[:2] if best else None


def _find_site(n: str):
    best = None
    for name, (url, label) in SITES.items():
        m = re.search(rf"(?<![a-z0-9]){re.escape(name)}", n)
        if m and (best is None or len(name) > best[3]):
            best = (name, url, label, len(name))
    return best[1:3] if best else None


def _strip(n: str, words) -> str:
    toks = [t for t in n.split() if t not in words]
    return " ".join(toks)


# ----------------------------------------------------------------- eylemler
def _open_app(a) -> str:
    _start(a["start"])
    return f"{a['label']} açılıyor, Efendim."


def _close_app(a) -> str:
    if not a["proc"]:
        return f"{a['label']} kapatılamaz, Efendim."
    if _kill(a["proc"]):
        return f"{a['label']} kapatıldı, Efendim."
    return f"{a['label']} zaten açık görünmüyor, Efendim."


def _open_url(url: str, label: str) -> str:
    webbrowser.open(url)
    return f"{label} açılıyor, Efendim."


def _search(q: str) -> str:
    webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote_plus(q))
    return f"{q} için arama sonuçlarını açıyorum, Efendim."


def _youtube(q: str) -> str:
    if not q:
        webbrowser.open("https://www.youtube.com")
        return "YouTube açılıyor, Efendim."
    webbrowser.open(
        "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(q)
    )
    return f"YouTube'da {q} aratıyorum, Efendim."


def _volume(kind: str) -> str:
    keys = {"up": 175, "down": 174, "mute": 173}[kind]
    reps = 1 if kind == "mute" else 5
    _ps(f"$w=New-Object -ComObject WScript.Shell; 1..{reps} | % {{ $w.SendKeys([char]{keys}) }}")
    return {"up": "Sesi yükselttim, Efendim.", "down": "Sesi kıstım, Efendim.",
            "mute": "Ses kapatıldı veya açıldı, Efendim."}[kind]


def _screenshot() -> str:
    folder = Path.home() / "Pictures" / "Jarvis"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"ekran-{dt.datetime.now():%Y%m%d-%H%M%S}.png"
    _ps(
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
        "$b=[System.Windows.Forms.SystemInformation]::VirtualScreen;"
        "$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
        "$g=[System.Drawing.Graphics]::FromImage($bmp);"
        "$g.CopyFromScreen($b.Left,$b.Top,0,0,$bmp.Size);"
        f"$bmp.Save('{path}',[System.Drawing.Imaging.ImageFormat]::Png)"
    )
    return f"Ekran görüntüsü Resimler klasöründeki Jarvis dizinine kaydedildi, Efendim."


def _now() -> str:
    d = dt.datetime.now()
    return f"Saat {d:%H:%M}, Efendim."


_GUN = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]
_AY = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz",
       "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]


def _today() -> str:
    d = dt.datetime.now()
    return f"Bugün {d.day} {_AY[d.month - 1]} {d.year}, {_GUN[d.weekday()]}, Efendim."


def stats_text() -> str:
    cpu = psutil.cpu_percent(interval=0.4)
    mem = psutil.virtual_memory().percent
    parts = [f"İşlemci yüzde {cpu:.0f}", f"bellek yüzde {mem:.0f}"]
    b = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    if b:
        durum = "şarj oluyor" if b.power_plugged else "şarjda değil"
        parts.append(f"pil yüzde {b.percent:.0f}, {durum}")
    return ", ".join(parts) + ", Efendim."


def _note(text: str) -> str:
    folder = Path.home() / "Documents" / "Jarvis"
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "notlar.txt", "a", encoding="utf-8") as f:
        f.write(f"[{dt.datetime.now():%d.%m.%Y %H:%M}] {text}\n")
    return "Notu kaydettim, Efendim."


def _power(kind: str) -> str:
    if kind == "shutdown":
        subprocess.Popen(["shutdown", "/s", "/t", "30"], creationflags=_NOWIN)
        return "Bilgisayar 30 saniye içinde kapanacak. İptal için kapatmayı iptal et diyebilirsiniz, Efendim."
    if kind == "restart":
        subprocess.Popen(["shutdown", "/r", "/t", "30"], creationflags=_NOWIN)
        return "Bilgisayar 30 saniye içinde yeniden başlayacak, Efendim."
    if kind == "abort":
        subprocess.Popen(["shutdown", "/a"], creationflags=_NOWIN)
        return "Kapatma iptal edildi, Efendim."
    if kind == "lock":
        subprocess.Popen(["rundll32.exe", "user32.dll,LockWorkStation"],
                         creationflags=_NOWIN)
        return "Ekran kilitleniyor, Efendim."
    if kind == "sleep":
        subprocess.Popen(
            ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
            creationflags=_NOWIN,
        )
        return "Uyku moduna geçiyorum, Efendim."
    raise ValueError(kind)


# --------------------------------------------------------------- ana yönlendirme
def plan(text: str) -> Optional[Plan]:
    n = norm(text)
    if not n:
        return None
    toks = set(n.split())

    # güç
    if "kapatmayi iptal" in n or "kapatma iptal" in n:
        return Plan("power", "Kapatmayı iptal et", "safe", lambda: _power("abort"))
    if re.search(r"bilgisayar\w* (kapat|sondur)|sistemi kapat", n):
        return Plan("power", "Bilgisayarı kapat", "danger", lambda: _power("shutdown"))
    if "yeniden baslat" in n and ("bilgisayar" in n or "sistem" in n):
        return Plan("power", "Bilgisayarı yeniden başlat", "danger",
                    lambda: _power("restart"))
    if re.search(r"uyku mod|bilgisayar\w* uyut", n):
        return Plan("power", "Uyku moduna al", "danger", lambda: _power("sleep"))
    if re.search(r"(ekran\w*|bilgisayar\w*) kilitle", n):
        return Plan("power", "Ekranı kilitle", "normal", lambda: _power("lock"))

    # ses
    if re.search(r"\bsess?iz\w* al|\bsesi (kapat|sustur)", n):
        return Plan("volume", "Sesi kapat/aç", "safe", lambda: _volume("mute"))
    if re.search(r"\bses\w*\b", n):
        if re.search(r"\b(ac|artir|arttir|yukselt|yuksalt|yukari)\b", n):
            return Plan("volume", "Sesi yükselt", "safe", lambda: _volume("up"))
        if re.search(r"\b(kis|azalt|dusur|asagi)\b", n):
            return Plan("volume", "Sesi kıs", "safe", lambda: _volume("down"))

    # ekran görüntüsü
    if re.search(r"ekran (goruntu|resm|alinti)|screenshot", n):
        return Plan("screenshot", "Ekran görüntüsü al", "safe", _screenshot)

    # saat / tarih
    if re.search(r"\bsaat (kac|ne)\b|saati soyle", n):
        return Plan("time", "Saati söyle", "safe", _now)
    if re.search(r"\b(bugun|tarih)\b", n) and re.search(
        r"\b(gun|gunlerden|tarih|kacinda|kaci)\b", n
    ):
        return Plan("date", "Tarihi söyle", "safe", _today)

    # çalışma alanı
    if re.search(r"projeler\w* (klasor|dizin)|calisma alani|proje klasor", n):
        def _ws() -> str:
            ws = Path.home() / "Jarvis-Projeler"
            ws.mkdir(parents=True, exist_ok=True)
            _start(f'explorer "{ws}"')
            return "Projeler klasörü açılıyor, Efendim."
        return Plan("workspace", "Projeler klasörünü aç", "safe", _ws)

    # sistem durumu
    if re.search(r"sistem durum|bilgisayar durum|islemci|\bcpu\b|\bram\b|bellek|\bpil\b|batarya", n):
        return Plan("stats", "Sistem durumunu oku", "safe", stats_text)

    # not al
    m = re.match(r"\s*(?:jarvis[\s,]+)?not\s+(?:al|et|yaz)\s*[:,]?\s+(.+)", text, re.I | re.S)
    if m:   # notu kullanıcının yazdığı gibi sakla (Türkçe harfler ve noktalama kaybolmasın)
        note = m.group(1).strip()
        return Plan("note", f"Not kaydet: {note}", "safe", lambda: _note(note))

    # youtube
    if "youtube" in n and not re.search(_CLOSE, n):
        q = re.sub(r"youtube\w*", " ", n)
        q = re.sub(_OPEN, " ", q)
        q = re.sub(r"\b(ara|aratir|arastir|oynat|cal|izle|dinle|izlemek|dinlemek)\b", " ", q)
        q = _strip(q, _FILLER)
        return Plan("youtube", f"YouTube: {q or 'ana sayfa'}", "safe",
                    lambda: _youtube(q))

    # arama
    if re.search(r"\b(ara|aratir|arastir|arar misin)\b", n):
        q = re.sub(r"\b(ara|aratir|arastir|internette|internet|google\w*|arar|misin)\b", " ", n)
        q = _strip(q, _FILLER)
        if q:
            return Plan("search", f"Web'de ara: {q}", "safe", lambda: _search(q))

    # uygulama kapat
    if re.search(_CLOSE, n):
        found = _find_app(n)
        if found:
            _, a = found
            return Plan("close", f"{a['label']} uygulamasını kapat", "normal",
                        lambda a=a: _close_app(a))

    # uygulama / site aç
    if re.search(_OPEN, n):
        site = _find_site(n)
        found = _find_app(n)
        if found and (not site or len(found[1]["names"][0]) >= 0):
            if not site or "web" not in n:
                _, a = found
                return Plan("open", f"{a['label']} uygulamasını aç", "safe",
                            lambda a=a: _open_app(a))
        if site:
            url, label = site
            return Plan("open", f"{label} sitesini aç", "safe",
                        lambda: _open_url(url, label))
        rest = _strip(re.sub(_OPEN, " ", n), _FILLER)
        rest = re.sub(r"\buygulama\w*|\bprogram\w*", " ", rest).strip()
        if 0 < len(rest.split()) <= 3:
            return Plan("unknown", f"Bilinmeyen: {rest}", "safe",
                        lambda: f"{rest} uygulamasını tanımıyorum Efendim, listeme eklememi ister misiniz?")

    return None


if __name__ == "__main__":
    for t in sys.argv[1:]:
        p = plan(t)
        print(t, "->", (p.name, p.desc, p.level) if p else None)
