"""Earth Search'te Sentinel-2 L2A görüntüsü arar (yalnız standart kütüphane)."""

from __future__ import annotations

import gzip
import http.client
import json
import re
import threading
import time
import urllib.error
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date

vekil = ""  # QGIS'te elle girilmiş vekil sunucu; boşsa sistem ayarı geçerli

ADRES = "https://earth-search.aws.element84.com/v1/search"
C1 = "sentinel-2-c1-l2a"
L2A = "sentinel-2-l2a"
YANSIMA_BANTLARI = ("blue", "red", "green", "nir", "nir08", "swir22")
BANTLAR = YANSIMA_BANTLARI + ("scl",)

# Bu tarihlerde bayraksız l2a dosyalarında +1000 duruyor, sonrasında durmuyor.
KARISIK_ILK, KARISIK_SON = date(2022, 1, 25), date(2022, 3, 12)

_ZAMAN_ASIMI = 20  # yanıtsız geçen süre
_TOPLAM_SURE = 60  # bir sayfanın bütünü
_BEKLEMELER = (1, 3, 8)
_SAYFA_BOYU = 200
_EN_COK_SAYFA = 100
_AG_HATALARI = (OSError, http.client.HTTPException, EOFError, zlib.error, ValueError)


class KaynakHatasi(Exception):
    """Görüntü kaynağına ulaşılamadı; mesajı kullanıcıya gösterilebilir."""


class IptalEdildi(Exception):
    """Kullanıcı işi durdurdu."""


@dataclass(frozen=True)
class Sahne:
    kimlik: str
    tarih: date
    bulut: float
    varliklar: dict[str, str]
    ofset: dict[str, float]
    olcek: dict[str, float]
    karo: str = ""
    epsg: int = 0
    gecis: str = ""  # uydu ve geçişi: aynı gün aynı yeri iki uydu görebilir


class Sahneler(list):
    """ara() sonucu. atilan: kayıt tutarsızlığı yüzünden kullanılmayan görüntülerin tarihleri."""
    atilan: frozenset = frozenset()


def ara(sinir_wgs84: dict, baslangic: date, bitis: date, getir=None, iptal=None) -> Sahneler:
    """Sınıra değen sahneleri tarih sırasıyla döndürür; karo ve çekim başına bir sahne.

    getir(adres, govde) -> dict, sınama veya başka bir ağ katmanı için değiştirilebilir.
    """
    sinir_wgs84 = _yinelenensiz(sinir_wgs84)
    dur = threading.Event()  # aramalardan biri düşünce öteki de beklemesin

    def durdu():
        return dur.is_set() or (iptal is not None and iptal())

    def koleksiyon(ad):
        try:
            return _kayitlar(ad, sinir_wgs84, baslangic, bitis,
                             getir or (lambda adres, govde: _getir(adres, govde, durdu)), durdu)
        except BaseException:
            dur.set()
            raise

    with ThreadPoolExecutor(2) as havuz:  # çıkarken iki aramanın da bitmesini bekler
        isler = [havuz.submit(koleksiyon, ad) for ad in (C1, L2A)]
    hatalar = [i.exception() for i in isler if i.exception()]
    if hatalar:
        raise next((h for h in hatalar if not isinstance(h, IptalEdildi)), hatalar[0])
    kayitlar = [k for i in isler for k in i.result()]

    secilen, atilan = {}, set()
    for kayit in kayitlar:
        try:
            anahtar = _anahtar(kayit)
            if _tutarsiz(kayit):
                atilan.add(anahtar)
                continue
            okunan = _sahne(kayit)
        except (AttributeError, KeyError, TypeError, ValueError) as hata:
            raise KaynakHatasi("Görüntü kaynağının yanıtı beklenen biçimde değil.") from hata
        if okunan is None:
            continue
        sahne, oncelik = okunan
        if anahtar not in secilen or oncelik > secilen[anahtar][1]:
            secilen[anahtar] = (sahne, oncelik)
    sahneler = Sahneler(sorted((s for s, _ in secilen.values()),
                               key=lambda s: (s.tarih, s.karo, s.gecis, s.kimlik)))
    sahneler.atilan = frozenset(tarih for tarih, *_ in atilan - set(secilen))
    return sahneler


def _yinelenensiz(sinir: dict) -> dict:
    """Art arda aynı köşeleri teke indirir; arama sunucusu onları HTTP 400 ile reddediyor."""
    def halka(noktalar):
        return [n for i, n in enumerate(noktalar) if i == 0 or n[:2] != noktalar[i - 1][:2]]

    if sinir["type"] == "Polygon":
        koordinatlar = [halka(h) for h in sinir["coordinates"]]
    else:
        koordinatlar = [[halka(h) for h in p] for p in sinir["coordinates"]]
    return {**sinir, "coordinates": koordinatlar}


def _anahtar(kayit: dict) -> tuple[date, str, str, str]:
    """(tarih, karo, geçiş, şerit): yinelenen kayıtlarda (iki koleksiyon, yeniden işleme) aynıdır.

    Bir geçiş aynı karoda birbirini tamamlayan iki şerit olarak yayımlanabilir; onlar ayrı kalır.
    """
    ozellik = kayit["properties"]
    # GS2A_20250616T083741_052142_N05.11: sondaki parça işleme sürümüdür
    gecis = "_".join((ozellik.get("s2:datatake_id") or "").split("_")[:3])
    serit = re.search(r"_S(\d{8}T\d{6})", ozellik.get("s2:datastrip_id") or "")
    return (date.fromisoformat(ozellik["datetime"][:10]),
            ozellik["grid:code"].split("-")[-1].lstrip("0"),
            gecis or ozellik.get("platform") or "", serit.group(1) if serit else "")


def _tutarsiz(kayit: dict) -> bool:
    """Dosyasında +1000 olup olmadığı metaveriden anlaşılamayan kayıt."""
    ozellik = kayit["properties"]
    return (
        kayit["collection"] != C1
        and ozellik.get("earthsearch:boa_offset_applied") is not True
        and (_surum(ozellik.get("s2:processing_baseline")) or (0, 0)) >= (4, 0)
        and KARISIK_ILK <= date.fromisoformat(ozellik["datetime"][:10]) <= KARISIK_SON
    )


def _sahne(kayit: dict):
    """Kaydı (Sahne, öncelik) yapar; veri kuralına göre kullanılmayacaksa None."""
    ozellik = kayit["properties"]
    tarih, karo, gecis, _ = _anahtar(kayit)
    surum = _surum(ozellik.get("s2:processing_baseline"))
    c1 = kayit["collection"] == C1
    if not c1 and surum is None and ozellik.get("earthsearch:boa_offset_applied") is not True:
        return None

    varliklar = {b: kayit["assets"].get(b, {}).get("href", "") for b in BANTLAR}
    if not all(adres.startswith("https://") for adres in varliklar.values()):
        return None

    bulut = ozellik.get("eo:cloud_cover")
    # l2a metaverisindeki offset değeri yanlış; dosyalarda düzeltme zaten yapılmış.
    sahne = Sahne(
        kimlik=kayit["id"],
        tarih=tarih,
        bulut=100.0 if bulut is None else float(bulut),
        varliklar=varliklar,
        ofset=dict.fromkeys(YANSIMA_BANTLARI, -0.1 if c1 else 0.0),
        olcek=dict.fromkeys(YANSIMA_BANTLARI, 0.0001),
        karo=karo,
        epsg=int(ozellik.get("proj:epsg") or str(ozellik.get("proj:code", "0")).split(":")[-1]),
        gecis=gecis,
    )
    return sahne, (c1, surum or (0, 0), kayit["id"])


def _surum(metin):
    try:
        ana, alt = str(metin).split(".")
        return int(ana), int(alt)
    except ValueError:
        return None


def _kayitlar(koleksiyon, sinir, baslangic, bitis, getir, iptal) -> list[dict]:
    adres = ADRES
    govde = {
        "collections": [koleksiyon],
        "intersects": sinir,
        "datetime": f"{baslangic}T00:00:00Z/{bitis}T23:59:59Z",
        "limit": _SAYFA_BOYU,
    }
    kayitlar = []
    for _ in range(_EN_COK_SAYFA):
        sayfa = _dene(getir, adres, govde, iptal)
        kayitlar += sayfa["features"]
        sonraki = next((b for b in sayfa.get("links", []) if b.get("rel") == "next"), None)
        if not sonraki or not sayfa["features"]:
            return kayitlar
        adres = sonraki.get("href", ADRES)
        if not adres.startswith("https://"):
            raise KaynakHatasi("Görüntü kaynağından beklenmeyen bir yanıt geldi.")
        yeni = sonraki.get("body", {})
        govde = {**govde, **yeni} if sonraki.get("merge") else yeni
    raise KaynakHatasi("Çok fazla görüntü bulundu. Daha kısa bir dönem seçin.")


def _dene(getir, adres, govde, iptal) -> dict:
    """Geçici hatalarda artan beklemeyle yeniden dener."""
    for bekleme in (*_BEKLEMELER, None):
        _iptal_denetle(iptal)
        try:
            sayfa = getir(adres, govde)
            if not isinstance(sayfa, dict) or not isinstance(sayfa.get("features"), list):
                raise ValueError("features yok")
            return sayfa
        except urllib.error.HTTPError as hata:
            if hata.code != 429 and hata.code < 500:
                raise KaynakHatasi(f"Görüntü kaynağı aramayı reddetti (HTTP {hata.code}).") from hata
            son = hata
        except _AG_HATALARI as hata:
            son = hata
        if bekleme is not None:
            _bekle(bekleme, iptal)
    if isinstance(son, urllib.error.HTTPError):
        raise KaynakHatasi(
            f"Görüntü kaynağı şu an yanıt vermiyor (HTTP {son.code}). Biraz sonra yeniden deneyin."
        ) from son
    raise KaynakHatasi(
        "Görüntü kaynağına ulaşılamadı. İnternet bağlantısını kontrol edin."
    ) from son


def _getir(adres: str, govde: dict, iptal) -> dict:
    """Yanıtı parça parça okur ki yavaş bağlantıda iptal beklemesin."""
    son = time.monotonic() + _TOPLAM_SURE
    istek = urllib.request.Request(
        adres,
        json.dumps(govde).encode(),
        {"Content-Type": "application/json", "Accept-Encoding": "gzip"},
    )
    if vekil:
        ac = urllib.request.build_opener(urllib.request.ProxyHandler({"https": vekil})).open
    else:
        ac = urllib.request.urlopen
    with ac(istek, timeout=_ZAMAN_ASIMI) as yanit:
        parcalar = []
        while parca := yanit.read1(65536):
            parcalar.append(parca)
            _iptal_denetle(iptal)
            if time.monotonic() > son:
                raise TimeoutError("yanıt çok yavaş")
        veri = b"".join(parcalar)
        if yanit.headers.get("Content-Encoding") == "gzip":
            veri = gzip.decompress(veri)
    return json.loads(veri)


def _bekle(saniye, iptal):
    bitis = time.monotonic() + saniye
    while (kalan := bitis - time.monotonic()) > 0:
        _iptal_denetle(iptal)
        time.sleep(min(0.2, kalan))


def _iptal_denetle(iptal):
    if iptal():
        raise IptalEdildi()
