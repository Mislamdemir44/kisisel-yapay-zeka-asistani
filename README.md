# Kişisel Yapay Zeka Asistanı

Windows için, **kendi bilgisayarınızda çalışan** Türkçe sesli asistan. Uygulama içindeki adı Jarvis. Türkçe konuşmayı anlar, sesli yanıt verir, bilgisayarı kontrol eder, araştırma yapar ve kod projesi üretir. API anahtarı gerekmez.

![Jarvis arayüzü](docs/arayuz.jpg)

*Ekran görüntüsündeki sohbet yanıtı örnektir; yanıtlar kullandığınız modele göre değişir.*

## Neler yapabilir?

- **Sohbet:** Ollama üzerindeki yerel modelle Türkçe konuşma; yanıt üretilirken cümle cümle seslendirme
- **Bilgisayar kontrolü:** uygulama ve site açma/kapatma, ses, ekran görüntüsü, not alma, sistem durumu, kapatma ve kilitleme
- **Araştırma:** web'de arar, sayfaları okur ve kaynaklı bir Türkçe rapor yazar
- **Kod üretimi:** isteğe göre proje klasörü oluşturur; kuruluysa [Aider](https://aider.chat) kullanır
- **Arayüz:** canlı sistem bilgisi, işlem listesi, onay penceresi ve acil durdurma

## Mimari

| Parça | Teknoloji | Dosya |
|---|---|---|
| Sunucu ve ses döngüsü | FastAPI, WebSocket | `app.py` |
| Bilgisayar komutları | Kural tabanlı Türkçe komut çözümleme | `tools.py` |
| Araştırma ve kod ajanı | Yerel model, araç çağırma döngüsü | `agent.py` |
| Arayüz | HTML, CSS, JavaScript | `web/index.html` |
| Konuşma tanıma | faster-whisper | |
| Seslendirme | Piper | |
| Dil modeli | Ollama | |

## Kurulum (Windows)

1. [Ollama](https://ollama.com) ve [uv](https://docs.astral.sh/uv/) kurun.
2. Modeli indirin: `ollama pull qwen3.5:4b`
3. `Ses-Indir.bat` ile Türkçe sesi indirin.
4. `Jarvis-Test.bat` ile kurulumu kontrol edin.
5. `Jarvis.bat` ile başlatın.

İsteğe bağlı: `Aider-Kur.bat` daha güçlü kod modelini (yaklaşık 4,7 GB), `Kurulum.bat` masaüstü kısayolunu kurar.

Başka model kullanmak için bu klasöre `ayar.json` ekleyin:

```json
{"model": "qwen3.5:4b", "code_model": "qwen2.5-coder:7b", "user": "Adınız", "auto_approve": false}
```

## Testler

```bash
pip install fastapi httpx psutil uvicorn websockets pytest
pytest
```

## Güvenlik

- Sunucu yalnızca `127.0.0.1` adresinde dinler. Başka web sitelerinden gelen istekler Host ve Origin denetimiyle reddedilir. Kimlik doğrulaması yoktur; dışarıya açmayın.
- **Otomatik onay varsayılan olarak kapalıdır:** ajan bir komut çalıştırmadan önce sorar. Arayüzden veya `ayar.json` içinden açabilirsiniz. Bilgisayarı kapatma, yeniden başlatma ve uyku her zaman onay ister.
- Dosya araçları `Jarvis-Projeler` klasörüyle sınırlıdır ve bazı tehlikeli komutlar engellenir. Bu bir korumalı alan (sandbox) değildir; çalıştırılan komutlar kullanıcı yetkilerinizle çalışır.
- Konuşma ve model yereldir. Araştırma özelliği arama sorgularını DuckDuckGo, Bing ve Vikipedi'ye gönderir.

## İletişim

Muhammet İslam Demir · [LinkedIn](https://www.linkedin.com/in/mislamdemir44/) · [GitHub](https://github.com/Mislamdemir44)
