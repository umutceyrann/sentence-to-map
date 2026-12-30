"""Sentinel-2 bantlarını okur, bulutları ayıklar ve indeks haritasını yazar."""

from __future__ import annotations

import errno
import itertools
import json
import math
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

import numpy as np
from osgeo import gdal, ogr, osr

from . import stac
from .komut import ARALIK, AYLIK, EN_ERKEN, GUNLUK, MEVSIMLIK, YILLIK
from .stac import IptalEdildi, KaynakHatasi, Sahne

# (a - b) / (a + b) ve çözünürlük (m)
INDEKSLER = {
    "NDVI": ("nir", "red", 10),
    "NDWI": ("green", "nir", 10),
    "NBR": ("nir08", "swir22", 20),
}
VERI_YOK = -9999.0
EN_BUYUK_ALAN_KM2 = 250
ALAN_PAYI = 1.005  # 250 km²'lik hazır kare UTM'de ölçülünce binde bir büyük çıkabilir
EN_BUYUK_PENCERE_KM2 = 1000
GUN_FARKI = 15
TEMIZ_ORAN = 0.90
EN_COK_GUN = 366
EN_COK_BELLEK = 1.2e9  # bayt; gün x piksel yığını bundan büyükse geçici dosyada durur
KOPUK_GUN = 6  # art arda bu kadar gün ağ yüzünden okunamazsa iş durur
DILIM = 40  # haritanın değer dağılımındaki sütun sayısı

# Kullanılmayan SCL sınıfları ve bir günün elenme nedeni olarak adları
_KIRLI_SCL = {
    "alanın tamamını kapsamıyor": (0,),
    "bulutlu": (3, 8, 9, 10),
    "karla kaplı": (11,),
    "bant verisi eksik": (1,),
}
_TEMIZ = ~np.isin(np.arange(256), sum(_KIRLI_SCL.values(), ()))
# Aynı çekimin örtüşen karosu "temiz" dese de geçerli kalan sınıflar (veri yok ve bozuk hariç)
_KIRLI = ~_TEMIZ & ~np.isin(np.arange(256), (0, 1))
# Gerçek renkli görüntü: her zaman aynı parlaklık ki görüntüler karşılaştırılabilsin.
_RENKLER = ("red", "green", "blue")
_EN_PARLAK = 0.30  # yansıma
_GAMA = 1.4
_CEVRE = 0.10  # alanın çevresinden de gösterilen pay

_IS_PARCACIGI = 8
_ETKIN_GUN = 12
_OKUMA_BEKLEMELERI = (1, 4, 10)
# Bu kadar saniye ve deneme boyunca hiçbir okuma başarılı olmadıysa yenisi denenmez.
_KOPUK_SURE, _KOPUK_DENEME = 20, 12
_YAVAS_ADIM = 5  # tek okuma isteği bu kadar saniyeyi aşarsa istekler küçültülür
_BLOK = 25_000_000
# Ayarlar adreste durur; böylece QGIS'in genel GDAL ayarlarına dokunulmaz.
# Toplam süre sınırı yok: yavaş ama akan bağlantı kesilmez, 10 saniye boyunca akmayan
# bırakılır. İptal de süren isteğin bitmesini bekler. Yeniden denemeyi _oku yapar.
_UZAK = (
    "/vsicurl?empty_dir=yes&connecttimeout=10"
    "&low_speed_time=10&low_speed_limit=5000&url="
)
_AYLAR = ("Ocak Şubat Mart Nisan Mayıs Haziran Temmuz Ağustos Eylül Ekim Kasım Aralık").split()


class HesapHatasi(Exception):
    """Mesajı kullanıcıya aynen gösterilir."""


class _OkumaHatasi(Exception):
    """Tek bir dosya okunamadı. ag: neden bağlantı; False ise dosyanın kendisi yok veya bozuk."""

    def __init__(self, mesaj, ag=False):
        super().__init__(mesaj)
        self.ag = ag


class _BozukDosya(_OkumaHatasi):
    """Dosyaya ulaşıldı ama içeriği görüntü değil."""


class _KaliciHata(Exception):
    """Sunucu yanıt verdi ama dosyayı vermiyor (404 gibi); yeniden denemek boşuna."""


@dataclass(frozen=True)
class Ozet:
    """Haritanın kendisi: alandaki geçerli pikseller üzerinden."""
    ortanca: float
    ortalama: float
    std: float
    min: float
    maks: float
    p10: float
    p90: float
    kenarlar: list[float]  # -1..1 arası eşit dilimlerin sınırları, sayilar'dan bir fazla
    sayilar: list[int]


@dataclass(frozen=True)
class GunOzeti:
    tarih: date
    ortanca: float
    ortalama: float
    std: float
    p10: float
    p90: float
    gecerli_yuzde: float


@dataclass(frozen=True)
class AyOzeti:
    """Bir ayın piksel ortancasından oluşan bileşik."""
    ay: date  # ayın 1'i
    ortanca: float
    ortalama: float
    p10: float
    p90: float
    gecerli_yuzde: float
    gun_sayisi: int


@dataclass(frozen=True)
class Sonuc:
    yol: str
    tarihler: list[date]
    gecerli_yuzde: float
    okunamayan: list[date] = field(default_factory=list)  # ağ hatası yüzünden atlanan tarihler
    neden: str = ""  # tek günde istenen gün kullanılmadıysa nedeni: "bulutlu", "görüntü yok"...
    uydu: str = ""  # gerçek renkli görüntünün yolu; istenmediyse veya okunamadıysa boş
    uydu_gunu: Optional[date] = None
    ozet: Optional[Ozet] = None
    gunler: list[GunOzeti] = field(default_factory=list)
    aylar: list[AyOzeti] = field(default_factory=list)  # yalnız aralik, mevsimlik ve yillik modda
    eksik_aylar: list[date] = field(default_factory=list)  # hiç kullanılabilir pikseli olmayan
    su_yuzde: Optional[float] = None  # yalnız NDWI: geçerli piksellerin NDWI > 0 olan yüzdesi
    # eksik_aylar'dan, görüntüsü olduğu hâlde stac.KARISIK_ILK - KARISIK_SON arasındaki kayıt
    # tutarsızlığı yüzünden kullanılmayanlar
    atilan_aylar: list[date] = field(default_factory=list)
    tutarsizlik: bool = False  # bu yüzden en az bir gün kullanılamadı


def hesapla(istek, sinir_wgs84: dict, cikti: str, ilerleme=None, iptal=None, uydu="") -> Sonuc:
    """İndeks haritasını cikti yoluna, istenirse aynı günlerden birinin fotoğrafını uydu yoluna yazar."""
    if istek.indeks not in INDEKSLER:
        raise HesapHatasi("İndeks NDVI, NDWI veya NBR olmalı.")
    if istek.mod not in (GUNLUK, AYLIK, ARALIK, MEVSIMLIK, YILLIK):
        raise HesapHatasi("Dönem gün, ay, mevsim, yıl veya tarih aralığı olmalı.")
    baslangic, bitis = _donem(istek)
    if not os.path.isdir(os.path.dirname(os.path.abspath(cikti))):
        raise HesapHatasi("Haritanın kaydedileceği klasör bulunamadı.")
    with _sessiz_gdal():
        izgara = _izgara_kur(sinir_wgs84, INDEKSLER[istek.indeks][2])

    is_ = _Hesap(istek.indeks, izgara, ilerleme, iptal, os.path.dirname(os.path.abspath(cikti)))
    neden = ""
    try:
        gunler = is_.ara(sinir_wgs84, baslangic, bitis)
        if istek.mod == GUNLUK:
            degerler, neden = is_.tek_gun(gunler, istek.baslangic, baslangic, bitis)
        elif istek.mod in (MEVSIMLIK, YILLIK):
            degerler = is_.aylarin_ortalamasi(gunler, baslangic, bitis)
        else:
            degerler = is_.gunlerin_ortancasi(gunler, baslangic, bitis, istek.mod == ARALIK)
        is_.gun_ozetleri.sort(key=lambda g: g.tarih)
        tarihler = [g.tarih for g in is_.gun_ozetleri]
        ozet = _harita_ozeti(degerler)
        atilan, okunamayan = is_.atilan, is_.okunamayan
        if istek.mod == GUNLUK:  # yalnız seçilen günden önce gelenler sonucu etkiler
            secilen = _yakinlik(tarihler[0], istek.baslangic)
            atilan, okunamayan = (
                {t for t in gunleri if _yakinlik(t, istek.baslangic) < secilen}
                for gunleri in (atilan, okunamayan))
        uydu_gunu = is_.uydu_goruntusu(gunler, tarihler, uydu) if uydu else None
        is_.bildir(97, "Harita yazılıyor")
        with _sessiz_gdal():
            _yaz(cikti, istek.indeks, izgara, degerler, tarihler, is_.iptal_denetle)
    except BaseException:
        if uydu and os.path.exists(uydu):
            os.remove(uydu)
        raise
    finally:
        is_.kapat()
    # Dosya yerinde: bundan sonra gelen iptal sonucu değiştirmez.
    if ilerleme is not None:
        ilerleme(100.0, "Bitti")
    return Sonuc(cikti, tarihler, _yuzde(degerler), sorted(okunamayan), neden,
                 uydu if uydu_gunu else "", uydu_gunu,
                 ozet, is_.gun_ozetleri, is_.ay_ozetleri, is_.eksik_aylar,
                 _su_yuzde(degerler) if istek.indeks == "NDWI" else None,
                 [ay for ay in is_.eksik_aylar if any(t.replace(day=1) == ay for t in atilan)],
                 bool(atilan))


def _donem(istek) -> tuple[date, date]:
    bugun = _bugun()
    if istek.baslangic > istek.bitis:
        raise HesapHatasi("Başlangıç tarihi bitişten sonra olamaz.")
    if istek.baslangic < EN_ERKEN:
        raise HesapHatasi(f"{_tarih(EN_ERKEN)} öncesi desteklenmiyor.")
    if istek.baslangic > bugun:
        raise HesapHatasi("Seçilen tarih henüz gelmedi.")
    if istek.mod == GUNLUK:
        fark = timedelta(days=GUN_FARKI)
        return max(EN_ERKEN, istek.baslangic - fark), min(bugun, istek.baslangic + fark)
    bitis = min(bugun, istek.bitis)
    if (bitis - istek.baslangic).days >= EN_COK_GUN:
        raise HesapHatasi(f"Dönem çok uzun. En çok {EN_COK_GUN} gün seçin.")
    return istek.baslangic, bitis


def _bugun() -> date:
    return date.today()


def _tarih(gun: date) -> str:
    return f"{gun.day} {_AYLAR[gun.month - 1]} {gun.year}"


def _yakinlik(gun: date, istenen: date):
    """Tek günde deneme sırası: en yakın gün, eşit uzaklıkta önceki."""
    return abs(gun - istenen), gun


def _donem_aylari(baslangic: date, bitis: date) -> list[date]:
    """Dönemin değdiği ayların ilk günleri. Bitiş bugüne kırpıldığı için gelecek aylar girmez."""
    ay, aylar = baslangic.replace(day=1), []
    while ay <= bitis:
        aylar.append(ay)
        ay = (ay + timedelta(days=32)).replace(day=1)
    return aylar


# --- Alan ve ızgara ---------------------------------------------------------

@dataclass(frozen=True)
class _Izgara:
    epsg: int
    sol: float
    ust: float
    coz: int
    maske: np.ndarray  # poligonun içindeki pikseller

    @property
    def sinir(self):
        boy, en = self.maske.shape
        return self.sol, self.ust - boy * self.coz, self.sol + en * self.coz, self.ust

    @property
    def donusum(self):
        return self.sol, self.coz, 0, self.ust, 0, -self.coz


def _izgara_kur(sinir: dict, coz: int) -> _Izgara:
    geometri = _geometri(sinir)
    merkez = geometri.Centroid()
    kusak = min(60, max(1, int((merkez.GetX() + 180) // 6) + 1))
    epsg = (32600 if merkez.GetY() >= 0 else 32700) + kusak
    # Enlem-boylamda düz olan uzun kenar UTM'de eğridir; ara noktalarla (0,005 derece,
    # sapma santimetreler) doğru yere taşınır.
    geometri.Segmentize(0.005)
    try:
        hata = geometri.Transform(osr.CoordinateTransformation(_srs(4326), _srs(epsg)))
    except RuntimeError:
        hata = 1
    sol, sag, alt, ust = geometri.GetEnvelope()
    if hata or not all(map(math.isfinite, (sol, sag, alt, ust))):
        raise HesapHatasi("Alan harita düzlemine çevrilemedi. Daha küçük bir alan çizin.")

    alan = geometri.GetArea()
    if alan > EN_BUYUK_ALAN_KM2 * ALAN_PAYI * 1e6:
        raise HesapHatasi(
            f"Alan çok büyük ({alan / 1e6:.0f} km²). En çok {EN_BUYUK_ALAN_KM2} km² seçin."
        )
    kucuk = HesapHatasi(f"Alan çok küçük. En az bir piksel ({coz} x {coz} m) içermeli.")
    if alan < 0.99 * coz * coz:  # tam bir piksellik kare, çevrilince kıl payı küçülebilir
        raise kucuk
    sol, alt = (math.floor(v / coz) * coz for v in (sol, alt))
    sag, ust = (math.ceil(v / coz) * coz for v in (sag, ust))
    if (sag - sol) * (ust - alt) > EN_BUYUK_PENCERE_KM2 * 1e6:
        raise HesapHatasi("Alan çok geniş bir yere yayılıyor. Daha derli toplu bir alan çizin.")

    en, boy = int((sag - sol) // coz), int((ust - alt) // coz)
    maske = _doldur(geometri, epsg, (sol, coz, 0, ust, 0, -coz), en, boy)
    if not maske.any():
        raise kucuk
    return _Izgara(epsg, sol, ust, coz, maske)


def _geometri(sinir: dict):
    bozuk = HesapHatasi("Çizilen alan geçersiz. Kenarları kesişmeyen bir poligon çizin.")
    if not isinstance(sinir, dict) or sinir.get("type") not in ("Polygon", "MultiPolygon"):
        raise bozuk
    try:
        geometri = ogr.CreateGeometryFromJson(json.dumps(sinir))
        gecerli = geometri is not None and not geometri.IsEmpty() and geometri.IsValid()
    except (RuntimeError, TypeError, ValueError):
        gecerli = False
    if not gecerli:
        raise bozuk
    sol, sag, alt, ust = geometri.GetEnvelope()
    if not (-180 <= sol <= sag <= 180 and -90 <= alt <= ust <= 90):
        raise HesapHatasi("Alanın koordinatları enlem-boylam sınırlarının dışında.")
    if sag - sol > 10 or ust - alt > 5:
        raise HesapHatasi(f"Alan çok büyük. En çok {EN_BUYUK_ALAN_KM2} km² seçin.")
    geometri.FlattenTo2D()
    return geometri


def _doldur(geometri, epsg, donusum, en, boy) -> np.ndarray:
    """Merkezi poligonun içinde kalan pikselleri işaretler."""
    # OGR'nin "Memory" sürücüsü GDAL 3.11'de "MEM" ile birleşti.
    ad = "MEM" if int(gdal.VersionInfo("VERSION_NUM")) >= 3110000 else "Memory"
    vektor = ogr.GetDriverByName(ad).CreateDataSource("")
    katman = vektor.CreateLayer("alan", _srs(epsg), ogr.wkbUnknown)
    oge = ogr.Feature(katman.GetLayerDefn())
    oge.SetGeometry(geometri)
    katman.CreateFeature(oge)
    raster = _bellek(np.zeros((boy, en), np.uint8), epsg, donusum)
    gdal.RasterizeLayer(raster, [1], katman, burn_values=[1])
    return raster.ReadAsArray().reshape(boy, en) == 1


def _srs(epsg: int):
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(epsg)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return srs


def _bellek(dizi, epsg, donusum):
    """Diziyi bellekte bir GDAL veri kümesi yapar."""
    tur = gdal.GDT_Byte if dizi.dtype == np.uint8 else gdal.GDT_UInt16
    veri = gdal.GetDriverByName("MEM").Create("", dizi.shape[1], dizi.shape[0], 1, tur)
    veri.SetGeoTransform(donusum)
    veri.SetProjection(_srs(epsg).ExportToWkt())
    veri.GetRasterBand(1).WriteArray(dizi)
    return veri


# --- Okuma ------------------------------------------------------------------

@contextmanager
def _sessiz_gdal():
    """Hata yazılarını yalnız bu iş parçacığında susturur ve verilen listede toplar."""
    iletiler = []
    gdal.PushErrorHandler(lambda _tur, _no, ileti: iletiler.append(ileti))
    try:
        yield iletiler
    finally:
        gdal.PopErrorHandler()


class _Ag:
    """Bütün okumaların ortak durumu: iptal, eşzamanlı okuma sayısı, bağlantının sağlığı."""

    def __init__(self):
        self.dur = threading.Event()
        self.yavas = False  # görülünce istekler küçülür ki iptal uzun beklemesin
        self.sinir, self.suren, self.basari = _IS_PARCACIGI, 0, 0
        self.ilk_hata, self.hata = None, 0  # son başarılı okumadan sonraki hatalar
        self.kilit = threading.Condition()

    @property
    def kopuk(self) -> bool:
        return (self.hata >= _KOPUK_DENEME
                and time.monotonic() - self.ilk_hata > _KOPUK_SURE)

    def iptal_denetle(self):
        if self.dur.is_set():
            raise IptalEdildi()

    @contextmanager
    def sira(self):
        """Hat dar ise az okuma birlikte yürür."""
        with self.kilit:
            while self.suren >= self.sinir:
                self.iptal_denetle()
                self.kilit.wait(0.2)
            self.suren += 1
        try:
            yield
        finally:
            with self.kilit:
                self.suren -= 1
                self.kilit.notify()

    def basarili(self):
        with self.kilit:
            self.ilk_hata, self.hata = None, 0
            self.basari += 1
            if self.basari >= 4 and self.sinir < _IS_PARCACIGI:
                self.sinir, self.basari = self.sinir + 1, 0

    def basarisiz(self):
        with self.kilit:
            self.ilk_hata = self.ilk_hata or time.monotonic()
            self.hata += 1
            self.sinir, self.basari = max(2, self.sinir // 2), 0


def _oku(adres: str, izgara: _Izgara, ag: _Ag) -> np.ndarray:
    """Poligon içindeki piksellerin ham değerleri; geçici hatada yeniden dener."""
    uzak = adres.startswith("http")
    yol = _UZAK + adres if uzak else adres
    bozuk = 0
    with _sessiz_gdal() as iletiler:
        for bekleme in (*_OKUMA_BEKLEMELERI, None):
            iletiler.clear()
            try:
                with ag.sira():
                    ag.iptal_denetle()
                    if uzak and ag.kopuk:
                        raise _OkumaHatasi("bağlantı koptu", True)
                    dizi = _oturt(yol, izgara, ag)[izgara.maske]
                if uzak:
                    ag.basarili()
                return dizi
            except _KaliciHata as hata:
                ag.basarili()  # sunucu yanıt veriyor
                raise _OkumaHatasi(str(hata)) from hata
            except (RuntimeError, _OkumaHatasi) as hata:
                son = hata
            if uzak:
                gdal.VSICurlPartialClearCache(yol)  # GDAL başarısız açılışı da hatırlar
                if _bozuk_mu(son, iletiler):
                    ag.basarili()  # dosya indi, içi bozuk
                    bozuk += 1
                    if bozuk == 2:
                        raise _OkumaHatasi(str(son)) from son
                else:
                    ag.basarisiz()
            if bekleme is None or ag.kopuk:
                break
            ag.dur.wait(bekleme)
    raise _OkumaHatasi(str(son), uzak) from son


def _bozuk_mu(hata, iletiler) -> bool:
    """Dosya indiği hâlde çözülemiyor mu? Emin olunamayan hata ağ hatası sayılır."""
    metin = "\n".join((str(hata), *iletiler))
    if re.search(r"Read error|Request for|CURL|response code", metin):
        return False
    return isinstance(hata, _BozukDosya) or re.search(r"[Dd]ecod", metin) is not None


def _ac(yol: str):
    # gdal.Open yanıt vermeyen sunucuyu altı kez yoklar ve iptali geciktirir; bu bir kez.
    gdal.VSIErrorReset()
    try:
        dosya = gdal.VSIFOpenExL(yol, "rb", 1)
    except RuntimeError:
        dosya = None
    if dosya is None:
        mesaj = gdal.VSIGetLastErrorMsg()
        kod = re.search(r"response code: (4\d\d)", mesaj)
        if kod and kod.group(1) not in ("408", "429"):
            raise _KaliciHata(mesaj)
        raise _OkumaHatasi(mesaj)
    gdal.VSIFCloseL(dosya)
    try:
        veri = gdal.Open(yol)
    except RuntimeError as hata:
        raise _BozukDosya(str(hata)) from hata
    if veri is None:
        raise _BozukDosya("dosya açılamadı")
    return veri


def _oturt(yol: str, izgara: _Izgara, ag: _Ag) -> np.ndarray:
    """Dosyanın gereken penceresini ızgaraya oturtur; karonun dışı 0 kalır."""
    veri = _ac(yol)
    x0, dx, _, y0, _, dy = veri.GetGeoTransform()
    kod = (srs := veri.GetSpatialRef()) and srs.GetAuthorityCode(None)
    if not kod:
        raise _BozukDosya("konum bilgisi yok")
    epsg = int(kod)
    sol, alt, sag, ust = izgara.sinir
    if epsg != izgara.epsg:
        sol, alt, sag, ust = _sinir_cevir(izgara.sinir, izgara.epsg, epsg)
        sol, alt, sag, ust = sol - 2 * dx, alt - 2 * dx, sag + 2 * dx, ust + 2 * dx

    s0, s1 = max(0, math.floor((sol - x0) / dx)), min(veri.RasterXSize, math.ceil((sag - x0) / dx))
    r0, r1 = max(0, math.floor((ust - y0) / dy)), min(veri.RasterYSize, math.ceil((alt - y0) / dy))
    bant = veri.GetRasterBand(1)
    tur = np.uint8 if bant.DataType == gdal.GDT_Byte else np.uint16
    if s0 >= s1 or r0 >= r1:
        return np.zeros(izgara.maske.shape, tur)
    parca = _pencere(bant, s0, r0, s1, r1, ag)
    donusum = (x0 + s0 * dx, dx, 0, y0 + r0 * dy, 0, dy)

    if epsg == izgara.epsg:
        return _yerlestir(parca, donusum, izgara)
    hedef = gdal.Warp(
        "", _bellek(parca, epsg, donusum), format="MEM",
        dstSRS=_srs(izgara.epsg).ExportToWkt(),
        outputBounds=izgara.sinir, xRes=izgara.coz, yRes=izgara.coz,
        srcNodata=0, dstNodata=0, errorThreshold=0,
        resampleAlg="near",  # bant ve SCL aynı yerden alınır, bulutlu komşu karışmaz
    )
    if hedef is None:
        raise _OkumaHatasi(yol)
    return hedef.ReadAsArray()


def _pencere(bant, s0, r0, s1, r1, ag: _Ag) -> np.ndarray:
    """Pencereyi blok satırlarıyla, yavaş ağda tek tek bloklarla okur ki iptal beklemesin."""
    blok_en, blok_boy = bant.GetBlockSize()
    en, boy = (b * math.ceil(1024 / b) for b in (blok_en, blok_boy))
    satirlar = []
    while r0 < r1:
        r_son = min(r1, (r0 // boy + 1) * boy)
        parcalar, s = [], s0
        while s < s1:
            ag.iptal_denetle()
            s_son = min(s1, (s // en + 1) * en) if ag.yavas else s1
            basla = time.monotonic()
            parca = bant.ReadAsArray(s, r0, s_son - s, r_son - r0)
            if parca is None:
                raise _OkumaHatasi("pencere okunamadı")
            if time.monotonic() - basla > _YAVAS_ADIM:
                ag.yavas = True
            parcalar.append(parca)
            s = s_son
        satirlar.append(np.concatenate(parcalar, axis=1))
        r0 = r_son
    return np.concatenate(satirlar)


def _sinir_cevir(sinir, kaynak: int, hedef: int):
    """Dikdörtgenin kenar noktalarını çevirip yeni sınırı bulur."""
    sol, alt, sag, ust = sinir
    oran = np.linspace(0, 1, 22)
    xler, yler = sol + oran * (sag - sol), alt + oran * (ust - alt)
    kenar = [(x, y) for x in xler for y in (alt, ust)] + [(x, y) for y in yler for x in (sol, sag)]
    cevir = osr.CoordinateTransformation(_srs(kaynak), _srs(hedef))
    x, y = np.array(cevir.TransformPoints([(float(x), float(y)) for x, y in kenar]))[:, :2].T
    return float(x.min()), float(y.min()), float(x.max()), float(y.max())


def _yerlestir(parca, donusum, izgara: _Izgara) -> np.ndarray:
    """Aynı kuşakta her hedef pikselin merkezine düşen değeri kopyalar."""
    x0, dx, _, y0, _, dy = donusum
    boy, en = izgara.maske.shape
    sutun = np.floor((izgara.sol + (np.arange(en) + 0.5) * izgara.coz - x0) / dx).astype(int)
    satir = np.floor((izgara.ust - (np.arange(boy) + 0.5) * izgara.coz - y0) / dy).astype(int)
    ic_sutun = (sutun >= 0) & (sutun < parca.shape[1])
    ic_satir = (satir >= 0) & (satir < parca.shape[0])
    sonuc = np.zeros((boy, en), parca.dtype)
    sonuc[np.ix_(ic_satir, ic_sutun)] = parca[np.ix_(satir[ic_satir], sutun[ic_sutun])]
    return sonuc


# --- Hesap ------------------------------------------------------------------

@dataclass
class _Gun:
    tarih: date
    sahneler: list[Sahne]
    maskeler: list[np.ndarray] = field(default_factory=list)  # sahnelerin temiz pikselleri (bit)
    oran: float = 0.0  # poligonun kullanılabilen payı; önce SCL'ye, sonra indekse göre
    eksik: dict[str, float] = field(default_factory=dict)  # neden: poligondaki payı
    dusen_gecis: bool = False  # aynı günün iki geçişinden biri okunamadı

    @property
    def neden(self) -> str:
        return max(self.eksik, key=self.eksik.get)


class _Yigin:
    """Gün x piksel yığını. Belleğe sığmayacaksa satırlar geçici bir dosyaya yazılır.

    Geçici dosyayı işletim sistemi kapanınca kendisi siler; program çökse de geride kalmaz.
    """

    def __init__(self, gun_sayisi, piksel, klasor):
        self.piksel, self.adet, self.dosya = piksel, 0, None
        self.bayt = 4 * gun_sayisi * piksel
        if self.bayt <= EN_COK_BELLEK:
            self.dizi = np.empty((gun_sayisi, piksel), np.float32)
            return
        try:
            if shutil.disk_usage(klasor).free < 1.1 * self.bayt:
                raise self._yazilamadi()
            self.dosya = tempfile.TemporaryFile(dir=klasor, prefix="indeks_", suffix=".yarim")
        except OSError as hata:
            raise self._yazilamadi(hata) from hata

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.dizi = None
        if self.dosya is not None:
            try:
                self.dosya.close()
            except OSError:  # dolu diskte tamponda kalan yazılamaz; dosya yine silinir
                pass

    def _yazilamadi(self, hata=None) -> HesapHatasi:
        if hata is not None and hata.errno not in (errno.ENOSPC, errno.EDQUOT, errno.EFBIG):
            return HesapHatasi("Geçici dosya yazılamadı. Haritanın kaydedildiği klasörü "
                               "kontrol edin.")
        boyut = f"{1.1 * self.bayt / 1e9:.1f}".replace(".", ",")
        return HesapHatasi(
            f"Bu hesap için haritanın kaydedildiği diskte geçici olarak {boyut} GB boş yer "
            "gerekiyor. Yer açın, alanı küçültün veya dönemi kısaltın."
        )

    def ekle(self, degerler):
        if self.dosya is None:
            self.dizi[self.adet] = degerler
        else:
            try:
                self.dosya.write(degerler.data)
                self.dosya.flush()
            except OSError as hata:
                raise self._yazilamadi(hata) from hata
        self.adet += 1

    def parca(self, satirlar, ilk, son) -> np.ndarray:
        """Seçilen günlerin ilk:son pikselleri."""
        if self.dosya is None:
            return self.dizi[:self.adet][satirlar, ilk:son]
        esleme = np.memmap(self.dosya, np.float32, "r", shape=(self.adet, self.piksel))
        try:
            return np.array(esleme[satirlar, ilk:son])
        finally:
            del esleme  # Windows eşlemesi süren dosyayı silemez


class _Hesap:
    def __init__(self, indeks, izgara, ilerleme, iptal, klasor):
        self.indeks, self.izgara = indeks, izgara
        self.ilerleme, self.iptal, self.klasor = ilerleme, iptal, klasor
        self.piksel = int(izgara.maske.sum())
        self.okunamayan = set()
        self.kopuk_gunler = set()  # okunamayanlardan nedeni ağ olanlar
        self.art_arda = 0
        self.atilan = frozenset()
        self.gun_ozetleri, self.ay_ozetleri, self.eksik_aylar = [], [], []
        self.yuzde = 0.0
        self.ag = _Ag()
        self.havuz = ThreadPoolExecutor(_IS_PARCACIGI, "indeks")

    def kapat(self):
        """Bekleyen işleri düşürür, süren okumaların bitmesini bekler.

        GDAL okuması sürerken dönülürse QGIS kapanışta çöküyor.
        """
        self.ag.dur.set()
        self.havuz.shutdown(wait=True, cancel_futures=True)

    def iptal_denetle(self):
        if self.iptal is not None and self.iptal():
            raise IptalEdildi()

    def bildir(self, yuzde, mesaj):
        self.iptal_denetle()
        self.yuzde = max(self.yuzde, float(yuzde))  # yedek güne geçince çubuk geri gitmesin
        if self.ilerleme is not None:
            self.ilerleme(self.yuzde, mesaj)

    def _bekle(self, isler):
        wait(isler, timeout=0.2, return_when=FIRST_COMPLETED)
        self.iptal_denetle()

    def _yurut(self, gunler, akis):
        """Günleri birlikte yürütür, bittikçe (gün, sonuç) verir; okunamayan günün sonucu None.

        akis(gun), okunacak adresleri yield eden ve okunan dizileri geri alan bir üreteçtir;
        okunamayan dosyanın yerine hatası gelir. Günü kurtaramıyorsa hatayı fırlatır.
        """
        sira, etkin = iter(gunler), {}
        while True:
            while len(etkin) < _ETKIN_GUN and (gun := next(sira, None)) is not None:
                etkin[gun.tarih] = gun, akis(gun), []
            if not etkin:
                return
            self._bekle([o for *_, okumalar in etkin.values() for o in okumalar if not o.done()])
            for tarih, (gun, ureten, okumalar) in list(etkin.items()):
                if not all(o.done() for o in okumalar):
                    continue
                try:
                    adresler = ureten.send([_okunan(o) for o in okumalar] or None)
                except _OkumaHatasi as hata:
                    # Eksik mozaik üretmemek için gün bütünüyle atlanır.
                    self.okunamayan.add(tarih)
                    sonuc = None
                    self.art_arda = self.art_arda + 1 if hata.ag else 0
                    if hata.ag:
                        self.kopuk_gunler.add(tarih)
                    if self.art_arda >= KOPUK_GUN:
                        raise HesapHatasi("İnternet bağlantısı koptu. "
                                          "Bağlantıyı kontrol edip yeniden deneyin.") from hata
                except StopIteration as son:
                    sonuc, self.art_arda = son.value, 0
                else:
                    okumalar = [self.havuz.submit(_oku, a, self.izgara, self.ag) for a in adresler]
                    etkin[tarih] = gun, ureten, okumalar
                    continue
                del etkin[tarih]
                yield gun, sonuc

    def ara(self, sinir, baslangic, bitis) -> list[_Gun]:
        self.bildir(0, "Görüntüler aranıyor")
        is_ = self.havuz.submit(stac.ara, sinir, baslangic, bitis, None, self.ag.dur.is_set)
        while not is_.done():
            self._bekle([is_])
        try:
            sahneler = is_.result()
        except KaynakHatasi as hata:
            raise HesapHatasi(str(hata)) from hata
        self.atilan = getattr(sahneler, "atilan", self.atilan)
        gunler = {}
        for s in sahneler:
            gunler.setdefault(s.tarih, []).append(s)
        if not gunler:
            raise HesapHatasi(
                f"{_tarih(baslangic)} - {_tarih(bitis)} arasında bu alanın "
                "Sentinel-2 görüntüsü bulunamadı." + _karisik_notu(baslangic, bitis)
            )
        # Hedefle aynı kuşaktaki karo önce gelir ki pikseller kaymasın.
        return [
            _Gun(t, sorted(ss, key=lambda s: (s.epsg != self.izgara.epsg, s.karo)))
            for t, ss in sorted(gunler.items())
        ]

    def tek_gun(self, gunler, istenen, baslangic, bitis):
        gunler = sorted(gunler, key=lambda g: _yakinlik(g.tarih, istenen))
        for i in range(0, len(gunler), 4):
            grup = gunler[i:i + 4]
            for _ in self._yurut(grup, self._scl_akisi):
                self.bildir(5 + 45 * i / len(gunler), "Bulutlar denetleniyor")
            for gun in grup:
                if gun.tarih in self.okunamayan or gun.oran < TEMIZ_ORAN:
                    continue
                self.bildir(50, "Görüntü okunuyor")
                (_, degerler), = self._yurut([gun], self._indeks_akisi)
                # Bantlar okununca oran düşmüş olabilir (veri yok, sıfır payda).
                if degerler is not None and gun.oran >= TEMIZ_ORAN:
                    self._gun_ekle(gun, degerler)
                    return degerler, self._istenen_nedeni(gunler, istenen, gun)

        okunan = [g for g in gunler if g.tarih not in self.okunamayan]
        if not okunan:
            raise _okunamadi()
        en_iyi = max(okunan, key=lambda g: g.oran)
        okunamadi = self.okunamayan or any(g.dusen_gecis for g in gunler)
        eksik = " Bazı görüntüler okunamadı." if okunamadi else ""
        raise HesapHatasi(
            f"{_tarih(baslangic)} - {_tarih(bitis)} arasında alanın en az "
            f"%{100 * TEMIZ_ORAN:.0f} kadarını gösteren görüntü yok. En iyi gün "
            f"{_tarih(en_iyi.tarih)}: %{math.floor(100 * en_iyi.oran + 1e-6)} ({en_iyi.neden})."
            f"{eksik} Bir ay veya tarih aralığı deneyin." + _karisik_notu(baslangic, bitis)
        )

    def _istenen_nedeni(self, gunler, istenen, secilen) -> str:
        if secilen.tarih == istenen:
            return ""
        gun = next((g for g in gunler if g.tarih == istenen), None)
        if gun is None:
            return "görüntü yok"
        return "okunamadı" if istenen in self.okunamayan or gun.dusen_gecis else gun.neden

    def gunlerin_ortancasi(self, gunler, baslangic, bitis, ay_ozetli):
        """Dönemdeki bütün günlerin piksel ortancası; istenirse ayların özeti de çıkarılır."""
        temiz = self._temiz_gunler(gunler)
        aylar = _donem_aylari(baslangic, bitis) if ay_ozetli else []
        with _Yigin(len(temiz), self.piksel, self.klasor) as yigin:
            tarihler = self._yigin_oku(yigin, temiz, 0, len(temiz))
            if not tarihler:
                raise self._bos_donem(gunler, baslangic, bitis)
            self.bildir(92, "Ortanca hesaplanıyor")
            degerler = self._yigin_ortancasi(yigin, slice(None))
            for ay in aylar:
                satirlar = [i for i, t in enumerate(tarihler) if t.replace(day=1) == ay]
                if satirlar:
                    self._ay_ekle(ay, self._yigin_ortancasi(yigin, satirlar), len(satirlar))
                elif not self._agdan_eksik(ay):
                    self.eksik_aylar.append(ay)
        return degerler

    def aylarin_ortalamasi(self, gunler, baslangic, bitis):
        """Ay ortancalarının ortalaması: çok görüntülü yaz ayları kışı ezmez.

        Bellekte her an yalnız bir ayın günleri durur; bir yıl büyük alanda da sığar.
        """
        temiz = self._temiz_gunler(gunler)
        gruplar = {ay: [g for g in temiz if g.tarih.replace(day=1) == ay]
                   for ay in _donem_aylari(baslangic, bitis)}
        for ay, grup in gruplar.items():
            if not grup:
                self._ay_eksik(ay)
        toplam, adet, biten = np.zeros(self.piksel), np.zeros(self.piksel, np.uint8), 0
        for ay, grup in gruplar.items():
            if not grup:
                continue
            with _Yigin(len(grup), self.piksel, self.klasor) as yigin:
                tarihler = self._yigin_oku(yigin, grup, biten, len(temiz))
                biten += len(grup)
                if not tarihler:
                    self._ay_eksik(ay)
                    continue
                bilesik = self._yigin_ortancasi(yigin, slice(None))
            self._ay_ekle(ay, bilesik, len(tarihler))
            dolu = np.isfinite(bilesik)
            toplam[dolu] += bilesik[dolu]
            adet += dolu
        self.eksik_aylar.sort()
        if not self.ay_ozetleri:
            raise self._bos_donem(gunler, baslangic, bitis)
        self.bildir(92, "Ayların ortalaması hesaplanıyor")
        en_az = (len(gruplar) + 1) // 2
        yeterli = adet >= en_az
        if not yeterli.any():
            raise self._az_ay(len(gruplar), en_az, baslangic, bitis)
        degerler = np.full(self.piksel, np.nan, np.float32)
        degerler[yeterli] = toplam[yeterli] / adet[yeterli]
        return degerler

    def _temiz_gunler(self, gunler) -> list[_Gun]:
        for sira, _ in enumerate(self._yurut(gunler, self._scl_akisi), 1):
            self.bildir(5 + 25 * sira / len(gunler), f"Bulutlar denetleniyor: {sira} / {len(gunler)}")
        return [g for g in gunler if g.tarih not in self.okunamayan and g.oran > 0]

    def _agdan_eksik(self, ay) -> bool:
        return any(t.replace(day=1) == ay for t in self.kopuk_gunler)

    def _ay_eksik(self, ay):
        """Hiç değeri olmayan ay ya gerçekten görüntüsüzdür ya da bağlantı yüzünden okunamamıştır."""
        if self._agdan_eksik(ay):
            raise HesapHatasi(
                f"{_AYLAR[ay.month - 1]} {ay.year} görüntüleri bağlantı sorunu yüzünden okunamadı; "
                "bu ay olmadan harita eksik kalır. Bağlantıyı kontrol edip yeniden deneyin."
            )
        self.eksik_aylar.append(ay)

    def _yigin_oku(self, yigin, gunler, biten, toplam) -> list[date]:
        """Günlerin değerlerini okuyup özetler ve yığına ekler; satırların tarihlerini verir.

        biten ve toplam, ilerlemenin bütün dönem üzerinden bildirilmesi içindir.
        """
        tarihler = []
        if not biten:
            self.okuma_basi = time.monotonic()
        for sira, (gun, degerler) in enumerate(self._yurut(gunler, self._indeks_akisi), biten + 1):
            if degerler is not None and gun.oran > 0:
                yigin.ekle(degerler)
                tarihler.append(gun.tarih)
                self._gun_ekle(gun, degerler)
            kalan = (time.monotonic() - self.okuma_basi) / sira * (toplam - sira)
            self.bildir(30 + 60 * sira / toplam,
                        f"Görüntüler okunuyor: {sira} / {toplam}" + _kalan_yaz(sira, kalan))
        return tarihler

    def _yigin_ortancasi(self, yigin, satirlar) -> np.ndarray:
        """Seçilen satırların piksel ortancası; yığının tamamı değil, parçaları kopyalanır."""
        degerler = np.empty(self.piksel, np.float32)
        blok = max(1, _BLOK // yigin.adet)
        for i in range(0, self.piksel, blok):
            self.iptal_denetle()
            degerler[i:i + blok] = _ortanca(yigin.parca(satirlar, i, i + blok))
        return degerler

    def _gun_ekle(self, gun, degerler):
        o = _istatistik(degerler)
        self.gun_ozetleri.append(GunOzeti(gun.tarih, o["ortanca"], o["ortalama"], o["std"],
                                          o["p10"], o["p90"], _yuzde(degerler)))

    def _ay_ekle(self, ay, bilesik, gun_sayisi):
        o = _istatistik(bilesik)
        self.ay_ozetleri.append(AyOzeti(ay, o["ortanca"], o["ortalama"], o["p10"], o["p90"],
                                        _yuzde(bilesik), gun_sayisi))

    def uydu_goruntusu(self, gunler, tarihler, yol) -> Optional[date]:
        """Kullanılan günlerin en açığını gerçek renkle yazar; okunamazsa None, harita yine çıkar."""
        self.bildir(93, "Uydu görüntüsü okunuyor")
        orta = tarihler[len(tarihler) // 2]
        gun = max((g for g in gunler if g.tarih in tarihler),
                  key=lambda g: (round(g.oran, 2), -abs(g.tarih - orta)))
        izgara = _cevre_izgarasi(self.izgara)
        isler = [
            [(self.havuz.submit(_oku, s.varliklar[b], izgara, self.ag), s.olcek[b], s.ofset[b])
             for b in _RENKLER] for s in gun.sahneler
        ]
        while not all(i.done() for sahne in isler for i, *_ in sahne):
            self._bekle([i for sahne in isler for i, *_ in sahne if not i.done()])
        renkler = np.zeros((3, izgara.maske.size), np.uint8)
        try:
            for sahne in isler:
                dnler = [i.result() for i, *_ in sahne]
                yer = (renkler[0] == 0) & np.all([dn > 0 for dn in dnler], axis=0)
                for k, (dn, (_, olcek, ofset)) in enumerate(zip(dnler, sahne)):
                    renkler[k][yer] = _parlaklik(dn[yer] * olcek + ofset)
            with _sessiz_gdal():
                _renkli_yaz(yol, izgara, renkler, gun.tarih)
        except (_OkumaHatasi, OSError, RuntimeError):
            if os.path.exists(yol):
                os.remove(yol)
            return None
        return gun.tarih

    def _bos_donem(self, gunler, baslangic, bitis) -> HesapHatasi:
        nedenler = Counter(
            "okunamadı" if g.tarih in self.okunamayan else g.neden for g in gunler
        )
        if set(nedenler) == {"okunamadı"}:
            return _okunamadi()
        dokum = ", ".join(f"{adet} gün {neden}" for neden, adet in nedenler.most_common())
        return HesapHatasi(
            f"{_tarih(baslangic)} - {_tarih(bitis)} arasında bu alanda kullanılabilir piksel yok "
            f"({dokum}). Başka bir dönem deneyin." + _karisik_notu(baslangic, bitis)
        )

    def _az_ay(self, ay_sayisi, en_az, baslangic, bitis) -> HesapHatasi:
        eksik = ", ".join(f"{_AYLAR[a.month - 1]} {a.year}" for a in self.eksik_aylar)
        return HesapHatasi(
            f"Bu dönemin haritası için her pikselde {ay_sayisi} aydan en az {en_az} tanesinin "
            "açık görüntüsü olmalı; hiçbir piksel bunu sağlamıyor."
            + (f" Verisi olmayan aylar: {eksik}." if eksik else "")
            + (" Bazı görüntüler okunamadı." if self.okunamayan else "")
            + " Bir ay veya tarih aralığı deneyin." + _karisik_notu(baslangic, bitis)
        )

    def _gecisi_cikar(self, gun, gecis, hata):
        """Okunamayan geçiş yarım kullanılmaz; gün öteki uydunun geçişiyle sürer."""
        gun.sahneler = [s for s in gun.sahneler if s.gecis != gecis]
        gun.dusen_gecis = True
        if hata.ag:
            self.kopuk_gunler.add(gun.tarih)

    def _scl_akisi(self, gun):
        """Günün temiz piksellerini bulur, alanı en temiz gösteren geçişi öne alır."""
        okunan = yield [s.varliklar["scl"] for s in gun.sahneler]
        hatalar = {s.gecis: h for s, h in zip(gun.sahneler, okunan) if isinstance(h, _OkumaHatasi)}
        ciftler = [(s, o) for s, o in zip(gun.sahneler, okunan) if s.gecis not in hatalar]
        if not ciftler:
            raise _asil_hata(hatalar.values())
        for gecis, hata in hatalar.items():
            self._gecisi_cikar(gun, gecis, hata)
        scller = [scl for _, scl in ciftler]
        gecisler = {}
        for sahne, scl in ciftler:
            gecisler.setdefault(sahne.gecis, []).append((sahne, scl))
        bos = np.ones(self.piksel, bool)
        sirali = []
        for parcalar in gecisler.values():
            # Örtüşen karolar aynı çekimdir: birinin bulut dediği yer ötekinde de bulutludur.
            kirli = np.any([_KIRLI[scl] for _, scl in parcalar], axis=0)
            temizler = [_TEMIZ[scl] & ~kirli for _, scl in parcalar]
            temiz = np.any(temizler, axis=0)
            bos &= ~temiz
            sirali.append((np.count_nonzero(temiz),
                           [(s, np.packbits(t)) for (s, _), t in zip(parcalar, temizler)]))
        sirali.sort(key=lambda g: -g[0])
        gun.sahneler, gun.maskeler = map(list, zip(*(p for _, grup in sirali for p in grup)))
        sinif = np.zeros(self.piksel, np.uint8)
        for scl in scller:
            sinif = np.where((sinif == 0) & ~_TEMIZ[scl], scl, sinif)
        gun.oran = 1 - np.count_nonzero(bos) / self.piksel
        gun.eksik = {
            neden: np.count_nonzero(np.isin(sinif[bos], siniflar)) / self.piksel
            for neden, siniflar in _KIRLI_SCL.items()
        }

    def _indeks_akisi(self, gun):
        """Günün indeks değerleri. Bir karonun veremediği pikseli sıradaki karo doldurur."""
        bant_a, bant_b, _ = INDEKSLER[self.indeks]
        degerler = np.full(self.piksel, np.nan, np.float32)
        hatalar = []
        ciftler = zip(gun.sahneler, gun.maskeler)
        for gecis, grup in itertools.groupby(ciftler, key=lambda c: c[0].gecis):
            bos = np.isnan(degerler)
            for sahne, maske in grup:
                yer = np.isnan(degerler) & np.unpackbits(maske, count=self.piksel).astype(bool)
                if not yer.any():
                    continue
                a, b = okunan = yield [sahne.varliklar[bant_a], sahne.varliklar[bant_b]]
                dusen = [o for o in okunan if isinstance(o, _OkumaHatasi)]
                if dusen:
                    degerler[bos] = np.nan
                    hatalar.append(_asil_hata(dusen))
                    self._gecisi_cikar(gun, gecis, hatalar[-1])
                    break
                degerler[yer] = _indeks(*(
                    (dn[yer], sahne.olcek[bant], sahne.ofset[bant])
                    for dn, bant in ((a, bant_a), (b, bant_b))
                ), karanlik_su=self.indeks == "NDWI")
        oran = np.count_nonzero(np.isfinite(degerler)) / self.piksel
        if hatalar and not oran:
            raise _asil_hata(hatalar)
        neden = "okunamadı" if hatalar else "bant verisi eksik"
        gun.eksik[neden] = gun.eksik.get(neden, 0.0) + max(0.0, gun.oran - oran)
        gun.oran, gun.maskeler = oran, []
        return degerler


def _okunan(okuma):
    """Okumanın dizisi veya okuma hatası; başka hatalar (iptal gibi) olduğu gibi çıkar."""
    try:
        return okuma.result()
    except _OkumaHatasi as hata:
        return hata


def _asil_hata(hatalar) -> _OkumaHatasi:
    """Aralarında ağ hatası varsa o: bağlantının kopup kopmadığı ondan anlaşılır."""
    return max(hatalar, key=lambda h: h.ag)


def _kalan_yaz(okunan, saniye) -> str:
    """İlk birkaç günün hızı yanıltıcı olduğundan süre dördüncü günden sonra söylenir."""
    if okunan < 4 or saniye <= 30:
        return ""
    return f", yaklaşık {max(1, round(saniye / 60))} dk kaldı"


def _okunamadi() -> HesapHatasi:
    return HesapHatasi("Görüntüler okunamadı. İnternet bağlantısını kontrol edip yeniden deneyin.")


def _karisik_notu(baslangic, bitis) -> str:
    if baslangic <= stac.KARISIK_SON and bitis >= stac.KARISIK_ILK:
        return (
            f" {_tarih(stac.KARISIK_ILK)} - {_tarih(stac.KARISIK_SON)} görüntülerinin çoğu "
            "kaynaktaki tutarsızlık yüzünden kullanılmıyor."
        )
    return ""


def _indeks(a, b, karanlik_su=False) -> np.ndarray:
    """(a - b) / (a + b); her girdi (DN, ölçek, ofset). DN 0 veya payda <= 0 ise NaN.

    karanlik_su: karanlık suda kızılötesi yansıma sıfıra veya biraz altına iner; bu, suyun en açık
    işaretidir. Sıfırın altı 0 sayılır, bantlardan biri artıysa piksel kullanılır (Earth Engine gibi).
    Ofseti kaynakta düşülmüş dosyada bu değer 0 yazılıdır; düşülmemişte DN 0 yalnız veri yok demektir.
    """
    (dn_a, _, ofset_a), (dn_b, _, ofset_b) = a, b
    # Yuvarlama, tam sıfırın ondalık artığa dönüşmesini önler.
    ya, yb = (np.round(dn * olcek + ofset, 6) for dn, olcek, ofset in (a, b))
    dolu = (dn_a > 0) & (dn_b > 0)
    if karanlik_su:
        if ofset_a == ofset_b == 0:
            dolu = (dn_a > 0) | (dn_b > 0)
        ya, yb = np.maximum(ya, 0), np.maximum(yb, 0)
    # Karada payda kırpılmadan denetlenir; yoksa 0,0021 ile -0,0021 sahte bir +1 üretir.
    gecerli = dolu & (np.round(ya + yb, 6) > 0)
    ya, yb = np.maximum(ya, 0), np.maximum(yb, 0)
    sonuc = np.full(ya.shape, np.nan, np.float32)
    np.divide(ya - yb, ya + yb, out=sonuc, where=gecerli, casting="same_kind")
    return sonuc


def _ortanca(yigin: np.ndarray) -> np.ndarray:
    """İlk eksende NaN'ları saymadan ortanca; hiç değer yoksa NaN."""
    sirali = np.sort(yigin, axis=0)  # NaN'lar sona gider
    adet = np.count_nonzero(np.isfinite(yigin), axis=0)
    alt = np.take_along_axis(sirali, np.maximum(adet - 1, 0)[None] // 2, 0)[0]
    ust = np.take_along_axis(sirali, np.minimum(adet // 2, len(yigin) - 1)[None], 0)[0]
    return np.where(adet > 0, (alt + ust) / 2, np.nan)


def _yuzde(degerler) -> float:
    """Değer taşıyan piksellerin yüzdesi."""
    return float(100.0 * np.count_nonzero(np.isfinite(degerler)) / degerler.size)


def _su_yuzde(degerler) -> float:
    """Geçerli piksellerin sıfırdan büyük olan yüzdesi; ek bellek bir blok kadardır."""
    su = gecerli = 0
    for i in range(0, degerler.size, _BLOK):
        blok = degerler[i:i + _BLOK]
        gecerli += np.count_nonzero(np.isfinite(blok))
        su += np.count_nonzero(blok > 0)
    return 100.0 * su / gecerli


def _istatistik(degerler) -> dict[str, float]:
    """Geçerli piksellerin özeti; en az bir geçerli piksel olmalı."""
    gecerli = degerler[np.isfinite(degerler)].astype(np.float64)
    ortalama, std = gecerli.mean(), gecerli.std()
    en_az, p10, ortanca, p90, en_cok = np.percentile(gecerli, (0, 10, 50, 90, 100),
                                                     overwrite_input=True)
    return {ad: float(deger) for ad, deger in (
        ("ortanca", ortanca), ("ortalama", ortalama), ("std", std), ("min", en_az),
        ("maks", en_cok), ("p10", p10), ("p90", p90))}


def _harita_ozeti(degerler) -> Ozet:
    sayilar, _ = np.histogram(degerler[np.isfinite(degerler)], DILIM, (-1, 1))
    return Ozet(**_istatistik(degerler), sayilar=[int(s) for s in sayilar],
                kenarlar=[round(-1 + 2 * k / DILIM, 9) for k in range(DILIM + 1)])


def _parlaklik(yansima) -> np.ndarray:
    """Yansımayı 1-255 yapar; 0 veri yok demektir."""
    oran = np.clip(yansima / _EN_PARLAK, 0, 1) ** (1 / _GAMA)
    return (1 + np.round(254 * oran)).astype(np.uint8)


def _cevre_izgarasi(izgara: _Izgara) -> _Izgara:
    """Alanı çevresiyle birlikte kapsayan 10 m'lik dikdörtgen."""
    sol, alt, sag, ust = izgara.sinir
    pay = 10 * math.ceil(_CEVRE * max(sag - sol, ust - alt) / 10)
    sol, alt, sag, ust = sol - pay, alt - pay, sag + pay, ust + pay
    return _Izgara(izgara.epsg, sol, ust, 10,
                   np.ones((round((ust - alt) / 10), round((sag - sol) / 10)), bool))


def _renkli_yaz(yol, izgara: _Izgara, renkler, gun):
    boy, en = izgara.maske.shape
    gdal.ErrorReset()
    veri = gdal.GetDriverByName("GTiff").Create(
        yol, en, boy, 3, gdal.GDT_Byte,
        ["COMPRESS=DEFLATE", "PREDICTOR=2", "TILED=YES", "PHOTOMETRIC=RGB"],
    )
    if veri is None:
        raise OSError(yol)
    veri.SetGeoTransform(izgara.donusum)
    veri.SetProjection(_srs(izgara.epsg).ExportToWkt())
    veri.SetMetadata({
        "KAYNAK": "Sentinel-2 L2A, Copernicus (Element 84 Earth Search)",
        "TARIHLER": gun.isoformat(),
    })
    for k in range(3):
        bant = veri.GetRasterBand(k + 1)
        bant.SetNoDataValue(0)
        bant.WriteArray(renkler[k].reshape(boy, en))
    veri.FlushCache()
    bant = veri = None
    if gdal.GetLastErrorType() >= gdal.CE_Failure:
        raise OSError(gdal.GetLastErrorMsg())


def _yaz(cikti, indeks, izgara: _Izgara, degerler, tarihler, iptal_denetle):
    """Önce geçici ada yazar; ancak tamamlanınca asıl ada taşır."""
    boy, en = izgara.maske.shape
    dizi = np.full((boy, en), VERI_YOK, np.float32)
    dizi[izgara.maske] = np.where(np.isfinite(degerler), degerler, VERI_YOK)
    gecici = f"{cikti}.{uuid.uuid4().hex[:8]}.yarim"
    try:
        gdal.ErrorReset()
        veri = gdal.GetDriverByName("GTiff").Create(
            gecici, en, boy, 1, gdal.GDT_Float32,
            ["COMPRESS=DEFLATE", "PREDICTOR=3", "TILED=YES"],
        )
        if veri is None:
            raise OSError(gecici)
        veri.SetGeoTransform(izgara.donusum)
        veri.SetProjection(_srs(izgara.epsg).ExportToWkt())
        # Haritanın hangi görüntülerden çıktığı dosyanın kendisinde de dursun.
        veri.SetMetadata({
            "INDEKS": indeks,
            "KAYNAK": "Sentinel-2 L2A, Copernicus (Element 84 Earth Search)",
            "TARIHLER": ",".join(t.isoformat() for t in tarihler),
        })
        bant = veri.GetRasterBand(1)
        bant.SetNoDataValue(VERI_YOK)
        bant.SetDescription(indeks)
        bant.WriteArray(dizi)
        veri.FlushCache()
        bant = veri = None
        if gdal.GetLastErrorType() >= gdal.CE_Failure:
            raise OSError(gdal.GetLastErrorMsg())
        iptal_denetle()
        os.replace(gecici, cikti)
    except (OSError, RuntimeError) as hata:
        raise HesapHatasi("Harita dosyası yazılamadı. Klasörü ve boş alanı kontrol edin.") from hata
    finally:
        if os.path.exists(gecici):
            os.remove(gecici)
