"""Jarvis yazılım geliştirme + araştırma ajanı (ücretsiz, yerel).

Model her adımda tek bir JSON ile bir araç seçer; araç çalışır, sonuç modele
geri verilir; görev bitene kadar döner. Hiçbir bulut servisi kullanılmaz
(web araması hariç; o da ücretsiz DuckDuckGo/Bing sayfalarıdır).
"""

from __future__ import annotations

import html as _html
import json
import os
import re
import subprocess
import sys
import threading
import urllib.parse
from pathlib import Path
from typing import Callable

import shutil
import httpx

import logging

import tools

log = logging.getLogger("jarvis")

WORKSPACE = Path.home() / "Jarvis-Projeler"
CODE_MODEL = ""  # app.py doldurur
MAX_STEPS = 16
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

# ------------------------------------------------------------ görev tanıma
_CODE_NOUN = r"\b(proje|projesi|uygulama|program|script|betik|web sitesi|website|site|oyun|bot|api|kod|kodu|fonksiyon|modul|arayuz|sayfa|landing)\w*"
_CODE_VERB = r"\b(yap|yaz|olustur|gelistir|hazirla|kodla|uret|insa|tasarla|duzelt|ekle)\w*"
_RESEARCH = r"\b(arastirma|arastir|incele|inceleme|rapor|karsilastir|kaynak)\w*"


def is_agent_task(text: str) -> bool:
    n = tools.norm(text)
    words = n.split()
    if n.startswith(("ajan ", "gorev ")):
        return True
    if re.search(_CODE_NOUN, n) and re.search(_CODE_VERB, n) and len(words) >= 4:
        return True
    if re.search(r"\barastirma yap|\brapor (hazirla|yaz)|\bdetayli arastir|\bkapsamli arastir|\binternette arastir", n):
        return True
    if re.search(_RESEARCH, n) and len(words) >= 6:
        return True
    return False


# ------------------------------------------------------------ web araçları
def _clean_html(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header).*?</\1>", " ", raw)
    raw = re.sub(r"(?is)<!--.*?-->", " ", raw)
    raw = re.sub(r"(?s)<br\s*/?>|</p>|</div>|</li>|</h\d>", "\n", raw)
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    raw = _html.unescape(raw)
    raw = re.sub(r"[ \t\r\f\v]+", " ", raw)
    raw = re.sub(r"\n\s*\n+", "\n", raw)
    return raw.strip()


def _ddg(q: str) -> list[dict]:
    r = httpx.get("https://html.duckduckgo.com/html/", params={"q": q},
                  headers={"User-Agent": UA}, timeout=15, follow_redirects=True)
    out = []
    chunks = re.split(r'(?=<a[^>]*class="result__a")', r.text)[1:]
    for ch in chunks:
        m = re.search(r'(?s)<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', ch)
        if not m:
            continue
        href, title = _html.unescape(m.group(1)), m.group(2)
        sm = re.search(r'(?s)class="result__snippet"[^>]*>(.*?)</a>', ch)
        if "uddg=" in href:
            href = urllib.parse.unquote(href.split("uddg=")[1].split("&")[0])
        elif href.startswith("//"):
            href = "https:" + href
        out.append({"title": _clean_html(title), "url": href,
                    "snippet": _clean_html(sm.group(1)) if sm else ""})
    return out


def _wiki(q: str, lang: str) -> list[dict]:
    """Vikipedi resmi API'si: bot engeline takılmaz, ücretsiz."""
    r = httpx.get(f"https://{lang}.wikipedia.org/w/api.php",
                  params={"action": "query", "list": "search", "srsearch": q, "format": "json",
                          "srlimit": 5, "utf8": 1},
                  headers={"User-Agent": "JarvisApp/1.0 (kisisel asistan)"}, timeout=15)
    out = []
    for it in r.json().get("query", {}).get("search", []):
        t = it["title"]
        out.append({"title": f"{t} - Vikipedi ({lang})",
                    "url": f"https://{lang}.wikipedia.org/wiki/" + t.replace(" ", "_"),
                    "snippet": _clean_html(it.get("snippet", ""))})
    return out


def _bing_real(u: str) -> str:
    """Bing yönlendirme bağlantısından (ck/a ... u=a1<base64>) gerçek adresi çıkarır."""
    try:
        import base64
        from urllib.parse import urlparse, parse_qs
        v = parse_qs(urlparse(u).query).get("u", [""])[0]
        if v.startswith("a1"):
            v = v[2:]
            v += "=" * (-len(v) % 4)
            real = base64.urlsafe_b64decode(v).decode("utf-8", "ignore")
            if real.startswith("http"):
                return real
    except Exception:
        pass
    return u


def _bing(q: str) -> list[dict]:
    r = httpx.get("https://www.bing.com/search", params={"q": q, "setlang": "tr", "cc": "TR", "mkt": "tr-TR"},
                  headers={"User-Agent": UA}, timeout=15, follow_redirects=True)
    out = []
    for ch in r.text.split('<li class="b_algo"')[1:]:
        m = re.search(r'(?s)<h2[^>]*><a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', ch)
        if not m:
            continue
        pm = re.search(r'(?s)<p[^>]*>(.*?)</p>', ch)
        out.append({"title": _clean_html(m.group(2)), "url": _bing_real(_html.unescape(m.group(1))),
                    "snippet": _clean_html(pm.group(1)) if pm else ""})
    return out


def web_search(q: str, n: int = 6) -> str:
    res: list[dict] = []
    for fn in (_ddg, _bing):
        try:
            res = [x for x in fn(q) if x["url"].startswith("http")]
        except Exception:
            res = []
        if res:
            break
    if not res:
        return "Arama sonucu alınamadı (internet bağlantısını kontrol edin)."
    return "\n".join(f"{i+1}. {x['title']}\n   {x['url']}\n   {x['snippet'][:200]}"
                     for i, x in enumerate(res[:n]))


def read_page(url: str, limit: int = 4500) -> str:
    try:
        r = httpx.get(url, headers={"User-Agent": UA}, timeout=20, follow_redirects=True)
        ct = r.headers.get("content-type", "")
        if "html" not in ct and "text" not in ct and "json" not in ct:
            return f"Okunamayan içerik türü: {ct}"
        txt = _clean_html(r.text) if "html" in ct else r.text
        return txt[:limit] + ("\n[...kısaltıldı]" if len(txt) > limit else "")
    except Exception as exc:
        return f"Sayfa açılamadı: {exc}"


# ------------------------------------------------------------ dosya/komut araçları
_BLOCK = re.compile(
    r"\b(format|diskpart|shutdown|bcdedit|cipher\s+/w|takeown|icacls|net\s+user|"
    r"reg\s+delete|rm\s+-rf\s+/|del\s+/[sqf]|rmdir\s+/s|rd\s+/s|mkfs|"
    r"remove-item\s+.*-recurse)\b|c:\\windows|system32", re.I)


class Ctx:
    """Ajanın uygulama ile konuştuğu köprü."""

    def __init__(self, chat: Callable[..., str], note: Callable[[str], None],
                 op: Callable[..., None], approve: Callable[[str], bool],
                 cancel: threading.Event, auto: Callable[[], bool]):
        self.chat, self.note, self.op = chat, note, op
        self.approve, self.cancel, self.auto = approve, cancel, auto
        self.project: Path | None = None
        self.bg: list[subprocess.Popen] = []

    # yol güvenliği: sadece çalışma alanı içi
    def _path(self, rel: str) -> Path:
        base = self.project or WORKSPACE
        p = (base / rel).resolve() if not os.path.isabs(rel) else Path(rel).resolve()
        if WORKSPACE.resolve() not in [p, *p.parents]:
            raise PermissionError(f"Sadece {WORKSPACE} içinde çalışabilirim")
        return p

    # --- araçlar
    def proje_olustur(self, ad: str) -> str:
        ad = re.sub(r"[^\w\- ]+", "", ad, flags=re.U).strip().replace(" ", "-") or "proje"
        self.project = WORKSPACE / ad
        self.project.mkdir(parents=True, exist_ok=True)
        return f"Proje klasörü hazır: {self.project}"

    def dosya_yaz(self, yol: str, icerik: str) -> str:
        p = self._path(yol)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(icerik, encoding="utf-8")
        return f"Yazıldı: {p} ({len(icerik)} karakter)"

    def dosya_oku(self, yol: str) -> str:
        p = self._path(yol)
        t = p.read_text(encoding="utf-8", errors="replace")
        return t[:6000] + ("\n[...kısaltıldı]" if len(t) > 6000 else "")

    def dizin_listele(self, yol: str = ".") -> str:
        p = self._path(yol)
        items = sorted(p.iterdir(), key=lambda x: (x.is_file(), x.name.lower()))
        return "\n".join(("[D] " if i.is_dir() else "[F] ") + i.name for i in items[:100]) or "(boş)"

    def komut_calistir(self, komut: str, saniye: int = 90) -> str:
        if _BLOCK.search(komut):
            return "REDDEDİLDİ: Bu komut güvenlik nedeniyle engellendi."
        if not self.auto() and not self.approve(f"Komut çalıştır: {komut}"):
            return "Kullanıcı komutu reddetti."
        cwd = str(self.project or WORKSPACE)
        Path(cwd).mkdir(parents=True, exist_ok=True)
        try:
            r = subprocess.run(komut, shell=True, cwd=cwd, capture_output=True,
                               timeout=min(int(saniye), 180), creationflags=tools._NOWIN)
            dec = lambda b: b.decode("utf-8", "replace") if sys.platform != "win32" else _win_dec(b)
            out = (dec(r.stdout) + dec(r.stderr)).strip()
            return f"[çıkış kodu {r.returncode}]\n" + (out[-3500:] or "(çıktı yok)")
        except subprocess.TimeoutExpired:
            return "Zaman aşımı: komut bitmedi. Sunucu ise arkaplanda_baslat kullanın."

    def arkaplanda_baslat(self, komut: str) -> str:
        if _BLOCK.search(komut):
            return "REDDEDİLDİ: Bu komut güvenlik nedeniyle engellendi."
        if not self.auto() and not self.approve(f"Arkaplanda başlat: {komut}"):
            return "Kullanıcı reddetti."
        cwd = str(self.project or WORKSPACE)
        p = subprocess.Popen(komut, shell=True, cwd=cwd, creationflags=tools._NOWIN,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.bg.append(p)
        return f"Arkaplanda başlatıldı (pid {p.pid})."

    def web_ara(self, sorgu: str) -> str:
        return web_search(sorgu)

    def sayfa_oku(self, url: str) -> str:
        return read_page(url)

    def tarayicida_ac(self, url: str) -> str:
        import webbrowser
        if not url.lower().startswith(("http://", "https://")):
            return "Yalnızca http ve https adresleri açılabilir."
        webbrowser.open(url)
        return "Tarayıcıda açıldı."

    def vscode_ac(self) -> str:
        tools._start(f'code "{self.project or WORKSPACE}"')
        return "VS Code açıldı."

    def klasoru_ac(self) -> str:
        tools._start(f'explorer "{self.project or WORKSPACE}"')
        return "Klasör açıldı."


def _win_dec(b: bytes) -> str:
    for enc in ("utf-8", "cp857", "cp1254"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            continue
    return b.decode("utf-8", "replace")


TOOL_HELP = """\
proje_olustur {"ad": "proje-adi"}                 -> yeni proje klasörü açar ve onu aktif yapar
dosya_yaz {"yol": "main.py", "icerik": "..."}     -> dosyayı TAM içeriğiyle yazar (klasörleri kendisi açar)
dosya_oku {"yol": "main.py"}                      -> dosyayı okur
dizin_listele {"yol": "."}                        -> klasör içeriği
komut_calistir {"komut": "python main.py"}        -> aktif proje klasöründe komut çalıştırır (90 sn)
arkaplanda_baslat {"komut": "python server.py"}   -> sunucu gibi uzun süren işler için
web_ara {"sorgu": "..."}                          -> internette arar (başlık, bağlantı, özet)
sayfa_oku {"url": "https://..."}                  -> bir web sayfasının metnini okur
tarayicida_ac {"url": "https://..."}              -> sayfayı kullanıcının tarayıcısında açar
vscode_ac {}                                      -> projeyi VS Code'da açar
klasoru_ac {}                                     -> proje klasörünü Dosya Gezgini'nde açar
bitti {"mesaj": "Türkçe kısa sonuç özeti"}        -> görevi bitirir"""

SYSTEM = f"""Sen JARVIS'in yazılım geliştirme ve araştırma ajanısın. Kullanıcıya "Efendim" de.
Görevi araçlarla ADIM ADIM yaparsın. Her yanıtında YALNIZCA TEK bir JSON nesnesi ver:
{{"dusunce": "kısa Türkçe düşünce", "arac": "arac_adi", "args": {{...}}}}

ARAÇLAR:
{TOOL_HELP}

KURALLAR:
- Yazılım görevinde önce proje_olustur, sonra dosya_yaz ile TAM ve ÇALIŞIR kod yaz, sonra komut_calistir ile test et; hata varsa düzelt.
- Dosya içeriğinde yer tutucu ("...", "kodunuz buraya") bırakma; eksiksiz yaz. README.md ekle.
- Araştırmada web_ara ile ara, en az 2 sayfayı sayfa_oku ile oku, sonra bulguları ve kaynak URL'lerini içeren bir rapor dosyası (rapor.md) yaz ve bitti mesajına kısa özet koy.
- Sadece çalışma alanı içinde ({WORKSPACE}) çalış. Tehlikeli komut verme.
- Uydurma yapma; bilmiyorsan araştır. En fazla {MAX_STEPS} adım. Bitince mutlaka bitti aracını çağır.
- Yanıtın SADECE JSON olsun, başka yazı ekleme."""


def _parse(raw: str):
    raw = re.sub(r"(?s)<think>.*?</think>", "", raw).strip()
    raw = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()
    try:
        return json.loads(raw)
    except Exception:
        pass
    m = re.search(r"\{.*\}", raw, re.S)
    if m:
        try:
            return json.loads(m.group(0))
        except Exception:
            return None
    return None


def _slug(task: str) -> str:
    stop = {"bana", "bir", "ve", "ile", "icin", "yap", "yaz", "olustur", "gelistir",
            "hazirla", "proje", "projesi", "uygulama", "uygulamasi", "program",
            "programi", "kodu", "kod", "arastirma", "arastir", "rapor", "detayli",
            "konuda", "su", "bu", "ajan", "gorev", "sunu", "yapan", "lutfen"}
    w = [x for x in tools.norm(task).split() if x not in stop and len(x) > 2][:4]
    return "-".join(w) or "proje"


def _clean_query(task: str) -> str:
    t = task.replace("İ", "i").replace("I", "ı").lower()
    t = re.sub(r"(?<!\w)(detaylı|kapsamlı|internette|araştırma yap\w*|araştır\w*|rapor hazırla\w*|rapor yaz\w*|ve|bir|bana|lütfen|şu konuda|konusunda|hakkında|incele\w*|ajan|görev|kısa|uzun|üzerine|ile ilgili|de|da)(?!\w)", " ", t)
    t = re.sub(r"(?<!\w)(\w+)'(de|da|nin|nın|un|ün)(?!\w)", r"\1", t)
    t = re.sub(r"[^\w\s]+", " ", t)
    return re.sub(r"\s+", " ", t).strip() or task


def research(task: str, ctx: Ctx) -> str:
    """Model JSON araç seçimine ihtiyaç duymayan sağlam araştırma hattı."""
    base = _clean_query(task)
    queries = [" ".join(base.split()[:7])]
    try:
        out = ctx.chat([
            {"role": "system", "content": "Türkçe anahtar kelimeleri İngilizce web arama sorgusuna çevir. Yalnızca çeviriyi tek satır yaz, başka hiçbir şey ekleme.\nÖrnek: yerel yapay zeka modelleri -> local AI language models\nÖrnek: elektrikli araç pazarı -> electric vehicle market"},
            {"role": "user", "content": base}], json_mode=False, predict=24, model="chat")
        out = re.sub(r"(?s)<think>.*?</think>", "", out).strip().splitlines()
        en = re.sub(r"[^\w\s\-]", " ", out[0] if out else "").strip()
        if 2 <= len(en.split()) <= 10:
            queries.append(en)
    except Exception as exc:
        log.warning("sorgu üretilemedi: %s", exc)
    ctx.note("▸ Arıyorum: " + " | ".join(queries))
    ctx.op("web_ara", "running")
    merged: list[dict] = []
    per_query = []
    for q in queries:
        found: list[dict] = []
        for fn in (_ddg, _bing):
            try:
                found = [x for x in fn(q) if x["url"].startswith("http")]
            except Exception as exc:
                log.warning("arama hatası %s: %s", fn.__name__, exc)
                found = []
            if found:
                break
        log.info("arama %r -> %d sonuç", q, len(found))
        per_query.append(found)
    for q, lang in zip(queries, ("tr", "en")):
        try:
            w = _wiki(q, lang)
            log.info("vikipedi %s %r -> %d", lang, q, len(w))
            per_query.insert(0, w)
        except Exception as exc:
            log.warning("vikipedi hatası: %s", exc)
    seen: set[str] = set()
    for i in range(8):
        for found in per_query:
            if i < len(found) and found[i]["url"] not in seen:
                seen.add(found[i]["url"])
                merged.append(found[i])
    res = merged
    if not res:
        ctx.op("web_ara", "error", "sonuç yok")
        return "İnternette sonuç alamadım Efendim, bağlantınızı kontrol eder misiniz?"
    ctx.op("web_ara", "done")
    geo = {"turkiye", "turkey", "turk", "turkce", "turkish", "ulke", "ulkesi"}
    keysets = [{w for w in tools.norm(q).split() if len(w) > 3 and w not in geo} for q in queries]
    keysets = [k for k in keysets if k]
    sources, blocks = [], []
    for x in res[:10]:
        if ctx.cancel.is_set():
            return "Görev durduruldu, Efendim."
        if len(sources) >= 3:
            break
        ctx.note(f"▸ Okuyorum: {x['title'][:70]}")
        txt = read_page(x["url"], 2200)
        if txt.startswith(("Sayfa açılamadı", "Okunamayan")) or len(txt) < 300:
            continue
        nt = tools.norm(txt)
        ok = any(sum(1 for w in ks if w in nt) >= max(1, round(len(ks) * 0.6)) for ks in keysets) if keysets else True
        if not ok:   # konuyla ilgisiz sayfa
            ctx.note("   ↳ konuyla ilgisiz, atlandı")
            continue
        sources.append(x)
        blocks.append(f"[{len(sources)}] {x['title']} ({x['url']})\n{txt}")
    if not blocks:  # sayfalar okunamadıysa arama özetlerini kullan
        blocks = [f"[{i+1}] {x['title']} ({x['url']})\n{x['snippet']}" for i, x in enumerate(res[:5])]
        sources = res[:5]
    ctx.note("▸ Rapor yazılıyor…")
    msgs = [
        {"role": "system", "content": "Sen titiz bir araştırma asistanısın. Yalnızca verilen kaynaklara dayanarak, akıcı ve doğru TÜRKÇE bir rapor yaz. Kaynakta olmayan bilgiyi uydurma. Köşeli parantezle kaynak numarası ver, örn. [1]."},
        {"role": "user", "content": f"KONU: {task}\n\nKAYNAKLAR:\n" + "\n\n".join(blocks) +
         "\n\nÇIKTI BİÇİMİ: İlk satır 'ÖZET: ' ile başlayan 2 cümlelik özet. Sonra boş satır ve markdown rapor (başlıklar: Giriş, Ana Bulgular, Sonuç)."},
    ]
    out = ctx.chat(msgs, json_mode=False, model="chat").strip()
    out = re.sub(r"(?s)<think>.*?</think>", "", out).strip()
    m = re.match(r"(?is)\s*[ÖO]ZET\s*:\s*(.+?)\n\s*\n(.*)", out)
    summary, body = (m.group(1).strip(), m.group(2).strip()) if m else (out.split("\n")[0][:300], out)
    summary = re.sub(r"\s*\[\d+\]", "", summary)
    folder = WORKSPACE / f"arastirma-{_slug(task)}"
    folder.mkdir(parents=True, exist_ok=True)
    refs = "\n".join(f"{i+1}. {x['title']} - {x['url']}" for i, x in enumerate(sources))
    (folder / "rapor.md").write_text(f"# {task}\n\n**Özet:** {summary}\n\n{body}\n\n## Kaynaklar\n{refs}\n", encoding="utf-8")
    ctx.project = folder
    ctx.op("rapor.md yazıldı", "done")
    try:
        ctx.klasoru_ac()
    except Exception:
        pass
    return f"{summary} Raporu {folder.name} klasörüne kaydettim Efendim."


_FENCE = re.compile(r"```([\w+#.-]*)[ \t]*\n(.*?)(?:\n```|\Z)", re.S)
_NAME = re.compile(r"([\w\-./\\]+\.(?:py|js|ts|html|css|json|md|txt|java|c|cpp|cs|go|rs|php|sh|bat|yml|yaml|toml|sql|ini|cfg))\b", re.I)
_LANG_DEFAULT = {"python": "main.py", "py": "main.py", "html": "index.html", "javascript": "script.js",
                 "js": "script.js", "css": "style.css", "markdown": "README.md", "md": "README.md",
                 "java": "Main.java", "json": "data.json", "bash": "run.sh", "sh": "run.sh", "cpp": "main.cpp", "c": "main.c"}


def extract_files(out: str) -> list[tuple[str, str]]:
    """Modelin yanıtından (dosya_adı, içerik) çiftlerini toleranslı biçimde çıkarır."""
    files: list[tuple[str, str]] = []
    used: set[str] = set()
    for m in _FENCE.finditer(out):
        lang, code = m.group(1).lower(), m.group(2).rstrip()
        if not code.strip():
            continue
        before = out[max(0, m.start() - 160):m.start()].strip().splitlines()
        hint = before[-1] if before else ""
        nm = _NAME.search(hint) or _NAME.search(code.splitlines()[0] if code else "")
        name = nm.group(1).replace("\\", "/") if nm else _LANG_DEFAULT.get(lang)
        if not name:
            continue
        name = name.lstrip("/.") or name
        base, n = name, 2
        while name in used:  # aynı ad tekrar ederse son sürümü yaz
            used.discard(name)
            files = [f for f in files if f[0] != name]
        used.add(name)
        files.append((name, code))
    return files


_FILE_RX = re.compile(r"(?s)###\s*dosya\s*:\s*([^\n`]+?)\s*\n```[^\n]*\n(.*?)\n```")


def aider_path() -> str | None:
    p = shutil.which("aider")
    if p:
        return p
    for cand in (Path.home() / ".local" / "bin" / "aider.exe",
                 Path.home() / ".local" / "bin" / "aider"):
        if cand.exists():
            return str(cand)
    return None


def codegen_aider(task: str, ctx: "Ctx") -> str | None:
    """Aider (açık kaynak) ile kod üretimi: biçim doğrulama, lint ve onarım döngüsü dahil."""
    exe = aider_path()
    if not exe:
        return None
    proj = ctx.proje_olustur(_slug(task))
    ctx.note(f"▸ Aider kod motoru çalışıyor · model: {CODE_MODEL} · {proj}")
    folder = ctx.project
    (folder / ".aider.model.settings.yml").write_text(
        f"- name: ollama_chat/{CODE_MODEL}\n  edit_format: whole\n  use_repo_map: false\n"
        f"  extra_params:\n    num_ctx: 8192\n    temperature: 0.2\n", encoding="utf-8")
    prompt = (f"{task}\n\nKurallar: Eksiksiz çalışan, temiz ve okunabilir kod yaz; yer tutucu bırakma; "
              "Türkçe yorum satırları ekle; hata durumlarını ele al; kısa bir README.md ekle. "
              "Tek dosya yeterliyse main.py (web için index.html) kullan.")
    env = dict(os.environ, OLLAMA_API_BASE="http://127.0.0.1:11434",
               PYTHONIOENCODING="utf-8", AIDER_ANALYTICS_DISABLE="1")
    cmd = [exe, "--model", f"ollama_chat/{CODE_MODEL}", "--model-settings-file",
           str(folder / ".aider.model.settings.yml"), "--edit-format", "whole",
           "--no-git", "--yes-always", "--no-show-model-warnings", "--no-check-update",
           "--no-pretty", "--no-stream", "--no-suggest-shell-commands", "--no-auto-commits", "--message", prompt]
    log.info("aider başlıyor: %s", " ".join(cmd[:6]))
    try:
        p = subprocess.Popen(cmd, cwd=str(folder), env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                             errors="replace", creationflags=tools._NOWIN)
    except Exception as exc:
        log.exception("aider başlatılamadı")
        return None
    last = 0.0
    import time as _t
    t0 = _t.time()
    for line in p.stdout:  # type: ignore[union-attr]
        if ctx.cancel.is_set():
            p.kill()
            return "Görev durduruldu, Efendim."
        line = line.strip()
        if line:
            log.info("aider> %s", line[:200])
            if _t.time() - last > 4 and not line.startswith(("Tokens", "Model:", "Aider v")):
                ctx.note("   ▸ " + line[:140])
                last = _t.time()
        if _t.time() - t0 > 1500:
            p.kill()
            break
    p.wait(timeout=30)
    made = [f for f in folder.rglob("*") if f.is_file() and not f.name.startswith(".aider")]
    if not made:
        ctx.note("▸ Aider dosya üretemedi.")
        return None
    problems = []
    for f in made:
        if f.suffix == ".py":
            try:
                compile(f.read_text(encoding="utf-8"), str(f), "exec")
            except SyntaxError as exc:
                problems.append(f"{f.name} satır {exc.lineno}")
    ctx.note("   ↳ " + ", ".join(f.relative_to(folder).as_posix() for f in made))
    try:
        ctx.klasoru_ac()
    except Exception:
        pass
    if problems:
        return f"Kod yazıldı ama sözdizimi hatası kaldı: {', '.join(problems)}. Klasörde bakabilirsiniz Efendim."
    return f"Proje hazır Efendim. {len(made)} dosya {folder.name} klasöründe."


def codegen(task: str, ctx: Ctx) -> str | None:
    """Küçük modellerde JSON kaçışına gerek kalmadan çok dosyalı proje üretir."""
    proj = ctx.proje_olustur(_slug(task))
    ctx.note(f"▸ {proj}")
    sysmsg = ("Sen kıdemli bir yazılım geliştiricisin. İsteği EKSİKSİZ ÇALIŞAN bir projeye dönüştür. "
              "Çıktı biçimi SADECE şudur: her dosya için bir '### dosya: yol/ad.uzanti' satırı, hemen altında o dosyanın TAM içeriğini içeren bir kod bloğu (```). "
              "En sonda '### özet:' satırı ve 1-2 cümle Türkçe özet. "
              "Yer tutucu ('...', 'buraya kod') bırakma. Tek dosya yeterliyse tek dosya yaz (Python için main.py, web için index.html). "
              "Python ise standart kütüphane tercih et. Kısa bir README.md ekle. Kod yorumları Türkçe olsun.")
    msgs = [{"role": "system", "content": sysmsg}, {"role": "user", "content": task}]
    for rnd in range(3):
        if ctx.cancel.is_set():
            return "Görev durduruldu, Efendim."
        ctx.note("▸ Kod yazılıyor…" if rnd == 0 else "▸ Hatalar düzeltiliyor…")
        out = ctx.chat(msgs, json_mode=False, predict=4096)
        out = re.sub(r"(?s)<think>.*?</think>", "", out)
        files = _FILE_RX.findall(out) or extract_files(out)
        log.info("codegen tur %d: %d dosya, %d karakter | %s", rnd, len(files), len(out), out[:300].replace("\n", " \\n "))
        if not files:
            if rnd == 0:
                msgs += [{"role": "assistant", "content": out},
                         {"role": "user", "content": "Biçime uymadın. Yalnızca '### dosya: yol' satırı + kod bloğu biçimini kullan."}]
                continue
            return None
        errors = []
        for path, code in files:
            path = path.strip().strip("`'\" ")
            try:
                ctx.dosya_yaz(path, code + "\n")
                ctx.op(f"dosya_yaz {path}", "done")
            except Exception as exc:
                ctx.op(f"dosya_yaz {path}", "error", str(exc)[:80])
                errors.append(f"{path}: {exc}")
                continue
            if path.endswith(".py"):
                try:
                    compile(code, path, "exec")
                except SyntaxError as exc:
                    errors.append(f"{path} satır {exc.lineno}: {exc.msg}")
        if not errors:
            sm = re.search(r"(?is)###\s*[öo]zet\s*:\s*(.+)$", out)
            summary = sm.group(1).strip().split("\n")[0] if sm else "Proje hazır."
            ctx.note("   ↳ " + ", ".join(p.strip() for p, _ in files))
            try:
                ctx.klasoru_ac()
            except Exception:
                pass
            return f"{summary} Dosyalar {ctx.project.name} klasöründe, Efendim."
        ctx.note("   ↳ Sorunlar: " + "; ".join(errors)[:200])
        msgs += [{"role": "assistant", "content": out},
                 {"role": "user", "content": "Şu hatalar bulundu:\n" + "\n".join(errors) +
                  "\nHatalı dosyaların DÜZELTİLMİŞ TAM halini aynı biçimde ver."}]
    return "Kod yazıldı ama bazı hatalar kaldı Efendim; dosyalar proje klasöründe, bakabilirsiniz."


def run(task: str, ctx: Ctx) -> str:
    WORKSPACE.mkdir(parents=True, exist_ok=True)
    n = tools.norm(task)
    explicit = n.startswith(("ajan ", "gorev "))
    is_code = bool(re.search(_CODE_NOUN, n) and re.search(_CODE_VERB, n))
    if not explicit:
        if re.search(_RESEARCH, n) and not is_code:
            return research(task, ctx)
        res = codegen_aider(task, ctx) or codegen(task, ctx)
        if res:
            return res
        ctx.note("▸ Tek seferde üretim olmadı, adım adım ajan moduna geçiyorum…")
    msgs = [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": f"GÖREV: {task}\nÇalışma alanı: {WORKSPACE}"}]
    bad = 0
    for step in range(1, MAX_STEPS + 1):
        if ctx.cancel.is_set():
            return "Görev durduruldu, Efendim."
        raw = ctx.chat(msgs)
        log.info("ajan adım %d ham yanıt: %s", step, raw[:300].replace("\n", " "))
        obj = _parse(raw)
        if not isinstance(obj, dict) or "arac" not in obj:
            bad += 1
            if bad >= 3:
                return "Model geçerli bir adım üretemedi Efendim. Daha güçlü bir kod modeli önerilir."
            msgs += [{"role": "assistant", "content": raw},
                     {"role": "user", "content": 'Geçersiz biçim. Yalnızca {"dusunce":..., "arac":..., "args":{...}} JSON ver.'}]
            continue
        tool = str(obj["arac"])
        args = obj.get("args") or {}
        if obj.get("dusunce"):
            ctx.note(f"▸ {obj['dusunce']}")
        if tool == "bitti":
            if step <= 2 and not any(m["content"].startswith("SONUÇ:") for m in msgs):
                msgs += [{"role": "assistant", "content": raw},
                         {"role": "user", "content": "Henüz hiçbir araç kullanmadın. Görevi araçlarla yap, sonra bitti de."}]
                continue
            return str(args.get("mesaj") or "Görev tamamlandı, Efendim.")
        fn = getattr(ctx, tool, None)
        if tool.startswith("_") or not callable(fn) or tool in ("approve", "chat", "note", "op", "auto"):
            result = f"Bilinmeyen araç: {tool}"
        else:
            label = f"{tool} {json.dumps(args, ensure_ascii=False)[:70]}"
            ctx.op(label, "running")
            try:
                result = str(fn(**args))
                ctx.op(label, "done")
            except TypeError as exc:
                result = f"Hatalı argüman: {exc}"
                ctx.op(label, "error", result[:80])
            except Exception as exc:
                result = f"Araç hatası: {exc}"
                ctx.op(label, "error", str(exc)[:80])
        ctx.note(f"   ↳ {result[:160].replace(chr(10), ' ')}")
        msgs += [{"role": "assistant", "content": raw},
                 {"role": "user", "content": "SONUÇ:\n" + result[:3500]}]
        if len(msgs) > 14:  # bağlamı kısa tut
            msgs = msgs[:2] + msgs[-10:]
    return "Adım sınırına ulaştım Efendim; yapılanlar proje klasöründe duruyor."
