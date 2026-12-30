"""Harita komutundan tek bir indeks ve sınırları dahil bir dönem çıkarır."""

import re
import unicodedata
from calendar import monthrange
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from difflib import get_close_matches
from typing import Optional, Tuple


GUNLUK = "gunluk"
AYLIK = "aylik"
MEVSIMLIK = "mevsimlik"
YILLIK = "yillik"
ARALIK = "aralik"


@dataclass(frozen=True)
class Istek:
    indeks: str
    baslangic: date
    bitis: date
    mod: str
    varsayilan: Tuple[str, ...] = field(default=(), compare=False)
    atlanan: Tuple[str, ...] = field(default=(), compare=False)  # tarihin yanında anlaşılmayan söz

    @property
    def tek_gun(self) -> bool:
        return self.mod == GUNLUK


class KomutHatasi(ValueError):
    """Kullanıcıya doğrudan gösterilebilen komut hatası."""


EN_ERKEN = date(2022, 1, 1)
_TEK_DONEM = "Tek bir dönem yazın. Aralık için iki günü veya iki ayı 'ile' bağlayın."
_GECERSIZ = "Geçersiz tarih. Gün, ay ve yılı kontrol edin."
_SINIRLAR = "Dönem belirsiz. Başlangıç ve bitiş tarihlerini yazın."
_KARSILASTIR = "Her dönem için ayrı analiz yapın, sonra iki haritayı kaydırıcıyla karşılaştırın."
_GELECEKTE = "Dönem gelecekte. Bugünü veya daha eski bir tarihi seçin."
_GELECEK = re.compile(r"\b(?:gelecek|[öo]n[üu]m[üu]zdeki|seneye|yarin(?:ki|a)?|next|upcoming|tomorrow)\b")
_FARK = re.compile(r"\b(?:kar[şs]ila[şs]tir\w*|fark(?:i|ini|lari\w*)?(?!\s*et)|compare|difference)\b")
_UZUN = "En çok bir yıllık dönem seçin."
_EN_COK_GUN = 366
_ANLASILAMADI = "Anlaşılamadı. Örneğin “Temmuz 2024 NDVI” yazın."


def donem_kontrol(ilk: date, son: date) -> None:
    if son < ilk:
        raise KomutHatasi("Bitiş başlangıçtan önce. Tarihlerin sırasını düzeltin.")
    if (son - ilk).days + 1 > _EN_COK_GUN:
        raise KomutHatasi(_UZUN)


_ADLAR = {"ndvi": "NDVI", "nbr": "NBR", "ndwi": "NDWI", "nwdi": "NDWI"}
_KARSILIKLAR = {
    "NDVI": (
        r"bitki\w*|ye[şs]er\w*|gen[çc]le[şs]\w*|ye[şs]il(?:di\w*|len\w*|mi[şs]\w*)?|ye[şs]i?l+i[kğg]\w*|"
        r"ekin(?:ler\w*|im\w*|in\w*|i)?|[üu]r[üu]n\w*\s+geli[şs]\w*|"
        r"vegetation|greenness|crops?"
    ),
    "NDWI": (
        r"su(?:yu\w*|lar\w*|da\w*|yun)?|g[öo]l(?:[üu]\w*|ler\w*|de\w*)?|"
        r"baraj\w*|sulak\w*|ta[şs]kin\w*|sel(?:ler\w*|in|i|den)?|"
        r"water|lakes?|reservoirs?|wetlands?|flood(?:s|ing|ed)?"
    ),
    "NBR": r"yanik\w*|yani[ğg]\w*|yangin\w*|yanan\w*|yanmi[şs]\w*|yandi\w*|yaniyor\w*|yanma(?!d)\w*|yakil\w*|yakti\w*|yanip|alev\w*|ate[şs]\s+[çc]ik\w*|k[üu]le?\s+(?:d[öo]n|ol)\w*|burn(?:s|ed|t)?|(?:wild)?fires?",
}
# Uydu susuzluğu ölçmez: su haritası yerine yeşillik gösterilir, panel bunu not eder.
_KURAKLIK = re.compile(r"\b(?:susuz\w*|kura[kğg]\w*|droughts?)\b")
_SU_YERI = re.compile(r"\b(?:deniz(?:i|in|de(?:ki)?)?|nehir(?:de(?:ki)?|ler\w*)?|nehr(?:i|in)|\w*irma[kğg]\w*|g[öo]le|dere(?:si|nin|de(?:ki)?)?|akarsu\w*|k[öo]rfez\w*|rivers?|sea)\b")
_YER = re.compile(r"\b(?:g[öo]l|baraj|dere|nehir|deniz)\w*\s+(?:[çc]evre|havza|kenar|kiyi|b[öo]lge|yakin|etraf|civar)\w*|"
                  r"\bsu\s+havza\w*|\bbaraj\s+(?:yolu|mahalle)\w*|\byangin\w*\s+(?:sonrasi\w*|(?:g[öo]zetleme\s+)?kule\w*)")
_SU_ZAYIF = re.compile(
    r"\b(?:suyla|suya(?!\s+yakin)|sele|g[öo]let\w*|doluluk\w*|rezervuar\w*|batakli[kğg]\w*|havuz\w*)\b")
# Bu üç indeksle ölçülemeyenler: sessizce yeşillik haritası çıkmasın.
_OLCULEMEZ = re.compile(
    r"\b(nem(?:i\w*|li\w*)?|sicak(?:li[kğg]\w*)?|isi(?:si\w*|nma\w*)?|ya[ğg]i[şs]\w*|ya[ğg]mur\w*|kar|r[üu]zgar\w*|"
    r"kirlilik\w*|kirlili[ğg]\w*|tuzlulu\w*|e[ğg]im\w*|y[üu]kseklik\w*|y[üu]ksekli[ğg]\w*|rakim\w*|n[üu]fus\w*|bina\w*|hava(?!\s+kirli)|"
    r"temperature|moisture|humidity|rain(?:fall)?|snow|pollution|elevation|slope|population)\b"
)
_OLMAZ_AD = (r"(?:nem(?:i\w*)?|sicakli[kğg]\w*|isi(?:si)?|ya[ğg]i[şs]\w*|kirlili[kğg]\w*|tuzlulu[kğg]\w*|e[ğg]im\w*|y[üu]ksekli[kğg]\w*|"
             r"rakim\w*|kalite\w*|stres\w*|risk\w*|temperature|moisture|salinity|quality|pollution|slope)")
_OLMAZ_HARITA = re.compile(rf"\b({_OLMAZ_AD})\s+(?:harita|analiz|da[ğg]ilim|map)")
_INDEKS = re.compile(
    rf"\b({'|'.join(_ADLAR)})(?:'?(?:yi|ni|si|sini|sinin|nin|i|in|ye|de|den|yle))?\b"
)
_DIGER_INDEKS = re.compile(
    r"\b(?:mndwi|[mo]?savi2?|evi2?|ndbi|dnbr|rdnbr|nbr2|ndmi|ndsi|ndre|"
    r"gndvi|arvi|bsi|msi|lai|awei|ndci|ndti|sipi|gci)(?:yi|si|sini|nin)?\b"
)
_INDEKS_HATASI = "Yalnız NDVI, NBR ve NDWI var."


def _indeks(metin: str) -> Optional[str]:
    adlar = "|".join(_ADLAR)
    olumsuz = re.search(rf"\b(?:not|instead\s+of)\b|\b(?:{adlar})\W+(?:de[ğg]il(?!\s+m[iu])|yerine)", metin) or (
        re.search(r"\b(?:de[ğg]il(?!\s+m[iu])\w*|yerine)\b", metin)
        and sum(bool(re.search(rf"\b(?:{desen}|{ad.lower()})\b", metin)) for ad, desen in _KARSILIKLAR.items()) > 1)
    if olumsuz:
        raise KomutHatasi("Yalnız istediğiniz konuyu ve dönemi yazın.")
    if _DIGER_INDEKS.search(metin):
        raise KomutHatasi(_INDEKS_HATASI)
    if re.search(r"\b(?:landsat\w*|modis\w*|sentinel[- ]?[13]\w*|s[13][ab]?)\b", metin):
        raise KomutHatasi("Yalnız Sentinel-2 var.")
    bulunan = {_ADLAR[ad] for ad in _INDEKS.findall(metin)}
    if not bulunan:
        bulunan = {
            ad for ad, desen in _KARSILIKLAR.items()
            if re.search(rf"\b(?:{desen})\b", metin)
        }
    if len(bulunan) > 1:  # "Eğirdir Gölü çevresi bitki örtüsü": göl burada yer
        yersiz = _YER.sub(" ", metin)
        if yersiz != metin:
            bulunan = {ad for ad in bulunan if re.search(rf"\b(?:{_KARSILIKLAR[ad]}|{ad.lower()})\b", yersiz)} or bulunan
    olmaz = not _INDEKS.search(metin) and _OLMAZ_HARITA.search(metin)
    if olmaz:
        raise KomutHatasi(f"“{olmaz[1]}” haritası yok. Yeşillik, su veya yangın izi yazın.")
    if len(bulunan) > 1:
        raise KomutHatasi("Birden çok indeks bulundu. Yalnız bir indeks seçin.")
    if bulunan:
        return bulunan.pop()
    if _SU_ZAYIF.search(metin):
        return "NDWI"
    # "Tarlamdaki su" veya "yanan tarla" derken tarla yalnızca yeri belirtir.
    if re.search(r"\b(?:tarla\w*|fields?)\b", metin) and not _KURAKLIK.search(metin):
        return "NDVI"
    # Yalnız yer söylenmişse: "Temmuz 2024 deniz" suyu, "deniz kenarındaki yeşillik" yeşilliği sorar.
    if _SU_YERI.search(metin) and not _OLCULEMEZ.search(metin) and not _KURAKLIK.search(metin):
        return "NDWI"
    olculemez = _OLCULEMEZ.search(metin)
    if olculemez:
        raise KomutHatasi(f"“{olculemez[1]}” haritası yok. Yeşillik, su veya yangın izi yazın.")
    return None


_TR_AYLAR = {
    "ocak": 1, "şubat": 2, "subat": 2, "mart": 3, "nisan": 4, "mayis": 5,
    "haziran": 6, "temmuz": 7, "ağustos": 8, "agustos": 8, "eylül": 9,
    "eylul": 9, "ekim": 10, "kasim": 11, "aralik": 12,
}
_AYLAR = {
    ad: sira
    for dil in (
        "january february march april may june july august september october november december",
        "jan feb mar apr may jun jul aug sep oct nov dec",
    )
    for sira, ad in enumerate(dil.split(), 1)
}
_AYLAR.update(_TR_AYLAR, sept=9)
# Her mevsimin ilk ayı.
_MEVSIMLER = {
    "ilkbahar": 3, "bahar": 3, "spring": 3,
    "yaz": 6, "summer": 6,
    "sonbahar": 9, "güz": 9, "guz": 9, "autumn": 9, "fall": 9,
    "kiş": 12, "kis": 12, "winter": 12,
}
_AY = "(?:" + "|".join(_AYLAR) + ")"
_MEVSIM = "(?:" + "|".join(_MEVSIMLER) + ")"
_MODLAR = {
    "günlük": GUNLUK, "gunluk": GUNLUK, "daily": GUNLUK,
    "aylik": AYLIK, "monthly": AYLIK,
    "mevsimlik": MEVSIMLIK, "seasonal": MEVSIMLIK,
    "yillik": YILLIK, "annual": YILLIK, "yearly": YILLIK,
}
_ISTEK = re.compile(
    r"\b(?:harita\w*|analiz\w*|g[öo]ster\w*|[çc]ikar\w*|hesapla\w*|"
    r"[üu]ret\w*|hazirla\w*|olu[şs]tur\w*|getir\w*|map|show|calculate|analy[sz]e|analysis)\b"
)
_EK = re.compile(
    rf"\b({'|'.join(_TR_AYLAR)}|{_MEVSIM}|\d{{4}})'?"
    r"(?:[dt][ae](?:n|ki)?|[nys]?[iüu]|[iüu]n[iüu]|n?[iüu]n|y?[ae]|[iüu]n[ae]|[dt][ae]yken|l[ae]r(?:d[ae]|[iüu]nd[ae])|[iüu]n(?:[iüu]n|d[ae](?:n|ki)?))\b"
)
_BAG = r"(?:-|ile|to)"
# Tam tarihler, içerdikleri ay ve yıldan önce denenir. Aralığın solunda
# eksik bırakılmış yıl ve ay ancak sağ uç okunduktan sonra tamamlanır.
_TARIH = re.compile(
    rf"""\b(?:
        (?P<goreli>ge[çc]en\s+yil,?\s+(?:bu|ayni)\s+(?:(?:zaman|vakit|sira|d[öo]nem)\w*|ayi?)
                   |(?:same|this)\s+(?:time|month)\s+last\s+year
                   |bug[üu]n|d[üu]n|today|yesterday
                   |(?:ge[çc]en|bu)\s+(?:hafta|ay|yil|{_MEVSIM})
                   |(?:last|this)\s+(?:week|month|year|{_MEVSIM})
                   |son\s+(?:[0-9]+|bir)\s+(?:g[üu]n|hafta|ay|yil)(?:[iüu]n|nin|d[ae](?:ki|n)?|l[iüu]k|d[iüu]r|y?[ae])?
                   |last\s+(?:[0-9]+|one)\s+(?:days?|weeks?|months?|years?))
        |(?P<iso>\d{{4}}-\d{{1,2}}(?:-\d{{1,2}})?)
        |(?P<sayisal>\d{{1,2}}(?:\.\d{{1,2}}\.|/\d{{1,2}}/|\.)\d{{4}})
        |(?P<yil_once>\d{{4}}\s+(?:{_AY}(?:\s+\d{{1,2}}\b)?|{_MEVSIM}))
        |(?P<ad_once>(?:\d{{1,2}}\s+{_AY}|{_AY}(?:\s+\d{{1,2}}\b)?|{_MEVSIM})
                     (?:,?\s+\d{{4}})?)
        |(?P<yil>\d{{4}})
        |(?P<gun>\d{{1,2}}(?=\s*{_BAG}\s*\d{{1,2}}\s+{_AY}\b))
    )\b""", re.VERBOSE
)


@dataclass(frozen=True)
class _Tarih:
    yil: Optional[int] = None
    ay: Optional[int] = None
    gun: Optional[int] = None
    mevsim: Optional[int] = None

    def birim(self) -> str:
        if self.gun is not None:
            return "gün"
        if self.ay is not None:
            return "ay"
        if self.mevsim is not None:
            return "mevsim"
        return "yıl"

    def sinirlar(self) -> Tuple[date, date]:
        if self.yil is None:
            raise KomutHatasi("Eksik tarih. Ay veya mevsim için yılı da yazın.")
        if self.mevsim == 12:
            # Kış, bittiği yılın adıyla anılır.
            return date(self.yil - 1, 12, 1), _ay_sonu(self.yil, 2)
        if self.mevsim:
            return date(self.yil, self.mevsim, 1), _ay_sonu(self.yil, self.mevsim + 2)
        if self.ay is None:
            return date(self.yil, 1, 1), date(self.yil, 12, 31)
        if self.gun is None:
            return date(self.yil, self.ay, 1), _ay_sonu(self.yil, self.ay)
        gun = date(self.yil, self.ay, self.gun)
        return gun, gun


def _ay_sonu(yil: int, ay: int) -> date:
    return date(yil, ay, monthrange(yil, ay)[1])


def _ay_kaydir(gun: date, fark: int) -> date:
    yil, ay = divmod(gun.year * 12 + gun.month - 1 + fark, 12)
    return date(yil, ay + 1, min(gun.day, monthrange(yil, ay + 1)[1]))


def mod_bul(ilk: date, son: date) -> str:
    """Dönemin kırpılmamış takvim sınırlarını kullan."""
    if ilk == son:
        return GUNLUK
    if ilk.day == 1 and son == _ay_sonu(son.year, son.month):
        ay_sayisi = (son.year - ilk.year) * 12 + son.month - ilk.month + 1
        if ay_sayisi == 1:
            return AYLIK
        if ay_sayisi == 3 and ilk.month % 3 == 0:
            return MEVSIMLIK
        if ay_sayisi == 12 and ilk.month == 1:
            return YILLIK
    return ARALIK


def istek_kur(indeks: str, mod: str, ilk: date, son: date,
              bugun: Optional[date] = None) -> Istek:
    """Elle seçilen ve metinden okunan dönemlere aynı sınırları uygula."""
    bugun = bugun or date.today()
    if indeks not in _ADLAR.values():
        raise KomutHatasi(_INDEKS_HATASI)
    if mod not in (GUNLUK, AYLIK, MEVSIMLIK, YILLIK, ARALIK):
        raise KomutHatasi("Geçersiz analiz modu.")
    donem_kontrol(ilk, son)
    if ilk > bugun:
        raise KomutHatasi(_GELECEKTE)
    if ilk < EN_ERKEN:
        raise KomutHatasi("2022 öncesi desteklenmiyor. 1 Ocak 2022 veya sonrası bir tarih yazın.")
    if mod == GUNLUK and ilk != son:
        raise KomutHatasi("Günlük analiz için tek bir gün seçin.")
    return Istek(indeks, ilk, min(son, bugun), mod)


def _tarih(eslesme: re.Match) -> _Tarih:
    deger = eslesme.group()
    if eslesme.lastgroup == "iso":
        return _Tarih(*map(int, deger.split("-")))
    if eslesme.lastgroup == "sayisal":
        return _Tarih(*map(int, reversed(re.split(r"[./]", deger))))
    if eslesme.lastgroup == "gun":
        return _Tarih(gun=int(deger))

    yil = ay = gun = mevsim = None
    for parca in deger.replace(",", "").split():
        if parca in _AYLAR:
            ay = _AYLAR[parca]
        elif parca in _MEVSIMLER:
            mevsim = _MEVSIMLER[parca]
        elif len(parca) == 4:
            yil = int(parca)
        else:
            gun = int(parca)
    return _Tarih(yil, ay, gun, mevsim)


def _son_sure(sayi: int, birim: str, bugun: date) -> Tuple[date, date, str]:
    if sayi < 1:
        raise KomutHatasi("Süreyi sıfırdan büyük yazın.")
    if birim.startswith(("hafta", "week")):
        sayi, birim = 7 * sayi, "gün"
    if birim.startswith(("g", "day")):
        if sayi > _EN_COK_GUN:
            raise KomutHatasi(_UZUN)
        ilk = bugun - timedelta(days=sayi - 1)
    else:
        ay = sayi * 12 if birim.startswith("y") else sayi
        if ay > 12:
            raise KomutHatasi(_UZUN)
        # Bugün dahil, önceki ay/yıldaki karşılık gelen günden sonrası.
        ilk = _ay_kaydir(bugun, -ay) + timedelta(days=1)
    return ilk, bugun, GUNLUK if ilk == bugun else ARALIK


def _goreli(deger: str, bugun: date) -> Tuple[date, date, str]:
    if deger in ("bugün", "bugun", "today"):
        return bugun, bugun, GUNLUK
    if deger in ("dün", "dun", "yesterday"):
        dun = bugun - timedelta(days=1)
        return dun, dun, GUNLUK
    parcalar = deger.split()
    if len(parcalar) == 4:  # "geçen yıl bu zaman", "geçen yıl bu ay"
        son = _ay_kaydir(bugun, -12)
        if re.search(r"\b(?:ay|ayi|month)\b", deger):
            return son.replace(day=1), _ay_sonu(son.year, son.month), AYLIK
        return son - timedelta(days=29), son, ARALIK
    if len(parcalar) == 3:
        sayi = 1 if parcalar[1] in ("bir", "one") else int(parcalar[1])
        return _son_sure(sayi, parcalar[2], bugun)

    zaman, birim = parcalar
    gecen = zaman in ("geçen", "gecen", "last")
    if birim in ("hafta", "week"):
        ilk = bugun - timedelta(days=bugun.weekday() + (7 if gecen else 0))
        return ilk, ilk + timedelta(days=6), ARALIK
    if birim in ("ay", "month"):
        ilk = _ay_kaydir(bugun.replace(day=1), -1 if gecen else 0)
        return ilk, _ay_sonu(ilk.year, ilk.month), AYLIK
    if birim in ("yil", "year"):
        yil = bugun.year - 1 if gecen else bugun.year
        return date(yil, 1, 1), date(yil, 12, 31), YILLIK

    ay = _MEVSIMLER[birim]
    ilk = date(bugun.year, ay, 1)
    if ilk > bugun:
        ilk = ilk.replace(year=ilk.year - 1)
    if gecen and _ay_kaydir(ilk, 3) > bugun:
        ilk = ilk.replace(year=ilk.year - 1)
    return ilk, _ay_kaydir(ilk, 3) - timedelta(days=1), MEVSIMLIK


def _varsayilan_donem(mod: Optional[str], bugun: date) -> Tuple[date, date, str]:
    if mod == GUNLUK:
        return bugun, bugun, GUNLUK
    if mod == AYLIK:
        return _goreli("geçen ay", bugun)
    if mod == YILLIK:
        return _goreli("geçen yil", bugun)
    if mod == MEVSIMLIK:
        baslangic = _ay_kaydir(bugun.replace(day=1), -(bugun.month % 3))
        return _ay_kaydir(baslangic, -3), baslangic - timedelta(days=1), MEVSIMLIK
    return _son_sure(30, "gün", bugun)


def _yil_bul(sol: _Tarih, sag: _Tarih, bugun: date) -> int:
    """Yıl yazılmadıysa dönemin başladığı en son yıl: Aralık 2026'da "temmuz" Temmuz 2026'dır.

    Yeni başlamış mevsimde birkaç görüntü olur; "kış" o zaman bir önceki kıştır.
    """
    if sol.mevsim:
        bugun -= timedelta(days=31)
    if sol.ay is None and sol.mevsim is None:
        raise KomutHatasi("Eksik tarih. Ayı da yazın.")
    for yil in range(bugun.year + 1, EN_ERKEN.year - 1, -1):
        try:
            ilk = replace(sol, yil=yil).sinirlar()[0]
            replace(sag, yil=yil).sinirlar()
        except ValueError:  # 29 Şubat gibi, o yıl olmayan gün
            continue
        if ilk <= bugun:
            return yil
    raise KomutHatasi(_GECERSIZ)


def _aralik(sol: _Tarih, sag: _Tarih, bugun: date) -> Tuple[date, date]:
    if sol.birim() != sag.birim():
        raise KomutHatasi(_TEK_DONEM)
    # "1-15 Temmuz 2024" ve "Haziran-Ağustos 2024" ortak ay/yıl kullanır.
    if sol.gun is not None and sol.ay is None:
        sol = replace(sol, ay=sag.ay)
    # "Kasım ile şubat arası" yılbaşını aşar: şubat sonraki yılındır.
    asar = int(sol.ay is not None and sag.ay is not None and sag.ay < sol.ay)
    if sol.yil is None and sag.yil is None:
        yil = _yil_bul(sag if asar else sol, sag, bugun)
        sol, sag = replace(sol, yil=yil - asar), replace(sag, yil=yil)
    if sol.yil is None:
        # Altı aydan uzunsa iki uç yer değiştirmiş olabilir: "Ağustos-Temmuz 2025"
        sol = replace(sol, yil=sag.yil - (asar and (sag.ay - sol.ay) % 12 <= 6))
    elif sag.yil is None:
        sag = replace(sag, yil=sol.yil + asar)
    return sol.sinirlar()[0], sag.sinirlar()[1]


# Üç harfli adlar gündelik sözcüklere çok benzer.
_SOZLUK = {ad for ad in (*_AYLAR, *_MEVSIMLER, *_MODLAR) if len(ad) >= 4}
_YAZIM = {
    "subat": "şubat", "mayis": "mayıs", "agustos": "ağustos", "eylul": "eylül",
    "kasim": "kasım", "aralik": "aralık", "aylik": "aylık", "gunluk": "günlük",
    "yillik": "yıllık", "kiş": "kış", "kis": "kış", "guz": "güz",
}


def _oneri(soz: str) -> Optional[str]:
    if re.fullmatch(r"nd[wv]i\w+|nbr\w+|\w+nd[wv]i", soz):
        raise KomutHatasi(_INDEKS_HATASI)
    # Harfleri yer değiştiren "ndiv", difflib'e göre NDWI'ye de aynı uzaklıkta.
    if len(soz) in (3, 4):
        for ad in ("ndvi", "ndwi", "nbr"):
            if sorted(soz) == sorted(ad):
                return ad
    if soz.startswith(("nd", "nb", "nv", "nw")):
        yakin = get_close_matches(soz, ("ndvi", "ndwi", "nbr"), n=1, cutoff=0.75)
        if not yakin and soz.startswith("nd"):
            raise KomutHatasi(_INDEKS_HATASI)
        return yakin[0] if yakin else None
    if len(soz) < 4:
        return None
    kok = re.sub(r"[iüu]nd[ae](ki)?$", "", soz)
    if kok[:-1] in _MEVSIMLER and kok[-1] == kok[-2]:
        return kok[:-1]
    adaylar = [ad for ad in _SOZLUK if abs(len(ad) - len(kok)) <= 1]
    esik = 0.75 if kok.startswith(("jul", "jun")) else 0.8
    yakin = get_close_matches(kok, adaylar, n=1, cutoff=esik)
    return yakin[0] if yakin else None


# Mevsim adı kısa: "yzında" sessizce atlanırsa bütün yıl hesaplanır.
_MEVSIM_SOZU = {
    "yazinda": "yazında", "yazda": "yazda", "kişinda": "kışında", "kisinda": "kışında",
    "baharinda": "baharında", "baharda": "baharda", "güzünde": "güzünde", "guzunde": "güzünde",
}
_GERCEK_SOZ = {"azinda", "yazida", "yaza", "yada", "azda", "isinda", "işinda", "kisminda", "kisida", "yazidan"}


def _mevsim_onerisi(soz: str) -> Optional[str]:
    """Bir harfi eksik, fazla ya da yanındakiyle yer değiştirmiş mevsim sözü."""
    if soz in _MEVSIM_SOZU or soz in _GERCEK_SOZ:
        return None
    for dogru, ad in _MEVSIM_SOZU.items():
        uzun, kisa = (dogru, soz) if len(dogru) > len(soz) else (soz, dogru)
        if len(uzun) == len(kisa) + 1 and any(uzun[:i] + uzun[i + 1:] == kisa for i in range(len(uzun))):
            return ad
        if any(dogru[:i] + dogru[i + 1] + dogru[i] + dogru[i + 2:] == soz for i in range(len(dogru) - 1)):
            return ad
    return None


def _ekli_ay(soz: str) -> Optional[str]:
    """"temuzda", "nisnda", "haziradna", "ocatka": ekli ay adına bir harf uzak söz."""
    if soz in ("kisimda", "kisimdan", "ekinde", "ekinden", "nişanda", "nisanda", "insanda", "insandan", "şartta", "kartta", "partta",
               "sartta", "hartta", "sortta"):
        return None
    kok = re.sub(r"[dt][ae](?:n|ki)?$", "", soz)
    for ad in _TR_AYLAR:
        if kok != soz and len(kok) > 2 and kok != ad and _bir_harf(kok, ad):
            return ad
        ekler = ("ta", "te") if ad[-1] in "kts" else ("da", "de")
        if any(_bir_harf(soz, ad + ek + son) for ek in ekler for son in ("", "n", "ki")):
            return ad
    return None


def _yazim_kontrol(metin: str) -> None:
    # "Tuz Gölü'nde" gibi yer adlarının ekleri indeks değildir.
    metin = re.sub(r"'nd[ae](?:n|ki)?\b", " ", metin)
    for desen in _KARSILIKLAR.values():
        metin = re.sub(rf"\b(?:{desen})\b", " ", metin)
    for soz in re.findall(r"[^\W\d_]+", metin):
        if soz in _MODLAR or soz in _AYLAR or soz in _MEVSIMLER:
            continue
        if soz in ("insan", "anlik", "mevsimin", "hazir", "balik", "kaş") or soz.startswith("hazirla"):
            continue
        yakin = {"ağusta": "ağustos", "agusta": "ağustos", "yzain": "yaz", "yazn": "yaz", "yzin": "yaz"}.get(soz)
        yakin = yakin or _oneri(soz) or _mevsim_onerisi(soz) or _ekli_ay(soz)
        if yakin:
            raise _sor(soz, _YAZIM.get(yakin, yakin))


def _sor(soz: str, ad: str) -> KomutHatasi:
    unlu = re.findall("[aeıioöuü]", ad)[-1:] or ["i"]
    ek = {"a": "mı", "ı": "mı", "o": "mu", "u": "mu", "ö": "mü", "ü": "mü"}.get(unlu[0], "mi")
    return KomutHatasi(f"“{soz}” anlaşılamadı. “{ad}” {ek} demek istediniz?")


def _konu_kontrol(metin: str) -> None:
    """Konu bulunamadıysa yazım hatasına bak: "yangn" sessizce yeşillik olmasın."""
    konular = {"yangin": "yangın", "yeşillik": "yeşillik", "yesillik": "yeşillik", "bitki": "bitki", "baraj": "baraj"}
    for soz in re.findall(r"[^\W\d_]{4,}", metin):
        if soz in _AYLAR or soz in _MODLAR or soz in _MEVSIMLER or soz in ("yeşilli", "yesilli"):  # Yeşilli bir ilçedir
            continue
        yakin = get_close_matches(soz, konular, n=1, cutoff=0.83)
        if yakin:
            raise _sor(soz, konular[yakin[0]])


_KISIT = re.compile(
    r"\b(?:ilk|son|[öo]nce\w*|sonra\w*|hari[çc]\w*|orta(?:si|lar)\w*|sonu(?:n\w*)?|"
    r"(?:ba[şs]|son)lar\w*|ba[şs]i(?:n\w*)?|yarisi\w*|[çc]eyre[kğg]\w*|hafta\w*|ay(?:i|inda|lari)?|d[eğ][kğg]in|dek|"
    r"takip\s+eden|izleyen|m[üu]teakip\w*|akabinde|ardindan|itibaren|kadar|beri|before|after|since|until|excluding|except|first|last|"
    r"early|late|mid|middle|end|half|quarter|weeks?|months?|days?)\b"
)


_ONLAR = {"on": 10, "yirmi": 20, "otuz": 30, "kirk": 40, "elli": 50, "altmiş": 60, "altmis": 60, "yetmiş": 70,
          "yetmis": 70, "seksen": 80, "doksan": 90}
_BIRLER = {"bir": 1, "iki": 2, "üç": 3, "uç": 3, "üc": 3, "uc": 3, "dört": 4, "dort": 4, "dörd": 4, "dord": 4,
           "beş": 5, "bes": 5, "alti": 6, "yedi": 7, "sekiz": 8, "dokuz": 9}
_SAYI = f"(?:(?:{'|'.join(_ONLAR)})(?:\\s?(?:{'|'.join(_BIRLER)}))?|(?:{'|'.join(_BIRLER)}))"
_TR_AY = "(?:" + "|".join(_TR_AYLAR) + ")"
_BIRIM = "(?:g[üu]n|hafta|ay|yil)"
_KISA_AYLAR = {"oca": "ocak", "şub": "şubat", "sub": "şubat", "nis": "nisan", "haz": "haziran", "tem": "temmuz",
               "ağu": "ağustos", "agu": "ağustos", "eyl": "eylül", "eki": "ekim", "kas": "kasim", "ara": "aralik"}
_KISA = "(?:" + "|".join(_KISA_AYLAR) + ")"
_BERI = re.compile(
    r"\b(?:bu\s?yann?a(?:dir)?|bu\s+tarafa|since|beri(?:dir|ye)?|itibaren|(?:bu\s?g[üu]ne|[şs]imdiye|g[üu]n[üu]m[üu]ze)(?:\s+(?:kadar|dek|de[ğg]in))?|[şs]u\s?ana\s+(?:kadar|dek|de[ğg]in))\b")
# Çözülemeyen zaman sözü sessizce atlanırsa başka bir dönem hesaplanır.
_BASKA_ZAMAN = re.compile(
    rf"\bevvel\w*|\b(?:[öo]b[üu]r|[öo]teki|di[ğg]er|ertesi|her|o|(?<!yil )ayni)\s+(?:yil|ay|hafta|g[üu]n|mevsim|{_AY}|{_MEVSIM})\b|"
    rf"\b{_SAYI}\s+{_TR_AY}\b|\biki\s?bin\b|(?<!\w)'\d{{2}}\b|"
    rf"\b(?:{_SAYI}|birka[çc]|ka[çc]|yarim)\s+(?:g[üu]n|hafta|ay|yil|mevsim|sezon)\w*|"
    rf"\b(?:{_AY}|{_MEVSIM}|\d{{4}})\s+di[şs]i(?:nda\w*)?\b|"
    r"\bge[çc]en\s+(?:gece|sabah|ak[şs]am|[öo][ğg]le\w*)\b"
)
# Tam gün de yazılmışsa ("12 Mayıs 2025 pazartesi") bunlar zararsızdır.
_DAR_ZAMAN = re.compile(
    r"\b(?:(?:kurak|ya[ğg]i[şs]li|vejetasyon|b[üu]y[üu]me|[çc]i[çc]eklenme|sulama|geli[şs]me|olgunla[şs]ma|dry|wet|rainy|growing)\s+"
    r"(?:d[öo]nem|periyo|devre|season|period)\w*|periyo\w*|bildir|noel\w*|yilba[şs]\w*|bayram(?:da|i|inda)?|ramazan\w*|eskiden|ge[çc]mi[şs]te|ilkyaz\w*|hasa[td]\w*|"
    r"sezon\w*|mevsim(?!lik)\w*|tatil\w*|(?<!ayni )zaman(?!la\b)\w*|hafta\s*i[çc]i|yil(?:i\w*|dir|dan|da|lar\w*)?|ay(?:dir|lar\w*|da)|"
    r"pazartesi|sali|[çc]ar[şs]amba|per[şs]embe|cuma|cumartesi|pazar\s+g[üu]n\w*)\b"
)
_DAR_ZAMAN_HAM = re.compile(
    rf"\bhafta\s+i[çc]i\b|\b(?:yazlar|ki[şs]lar)(?:i|da|inda)?\b|\b(?:{_AY}|{_MEVSIM})\w*\s+(?:do[ğg]ru|girerken|[çc]ikarken)\b")


def _sayi(soz: str) -> int:
    onlar = next((o for o in sorted(_ONLAR, key=len, reverse=True) if soz.startswith(o)), "")
    return _ONLAR.get(onlar, 0) + _BIRLER.get(soz[len(onlar):].strip(), 0)


def _bir_harf(a: str, b: str) -> bool:
    """Bir harf eksik, fazla, farklı ya da yan yana iki harf yer değiştirmiş mi?"""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        fark = [i for i in range(len(a)) if a[i] != b[i]]
        return len(fark) == 1 or (len(fark) == 2 and fark[1] == fark[0] + 1
                                  and a[fark[0]] == b[fark[1]] and a[fark[1]] == b[fark[0]])
    uzun, kisa = (a, b) if len(a) > len(b) else (b, a)
    return any(uzun[:i] + uzun[i + 1:] == kisa for i in range(len(uzun)))


def _goreli_yazim(metin: str) -> None:
    """"geçn yıl", "geçen yl", "bugğn": atlanırsa başka yıl ya da son 30 gün hesaplanır."""
    for soz in re.findall(rf"\b([^\W\d_]{{4,6}})\s+(?:yil|ay|hafta|{_AY}|{_MEVSIM})\b", metin):
        if soz not in ("geçen", "gecen") and (_bir_harf(soz, "geçen") or _bir_harf(soz, "gecen")):
            raise _sor(soz, "geçen")
    for soz in re.findall(r"\b(?:ge[çc]en|bu|son\s+\d+)\s+([^\W\d_]{2,6})\b", metin):
        if soz in ("yol", "yel", "yile", "yili", "yila", "sende", "seni") or soz in _AYLAR or soz in _MEVSIMLER:
            continue
        for dogru, ad in (("hafta", "hafta"), ("yil", "yıl"), ("sene", "sene")):
            if _bir_harf(soz, dogru):
                raise _sor(soz, ad)
    for soz in re.findall(r"\bb[^\W\d_]{3,5}\b", metin):
        if soz not in ("bugün", "bugun", "bugüne", "bugune", "bugünü", "bugunu") and (
                _bir_harf(soz, "bugün") or _bir_harf(soz, "bugun")):
            raise _sor(soz, "bugün")


def _yil_yani(metin: str, eslesme) -> None:
    """Yalnız yıl bulunduysa hemen yanındaki "ekm", "ocka", "yaaz" ay ya da mevsimdir."""
    adlar = ("ocak", "mart", "nisan", "mayis", "ekim", "eylül", "eylul", "kasim", "yaz", "kiş", "güz")
    sol = re.search(r"([^\W\d_]+)\W*$", metin[:eslesme.start()])
    sag = re.match(r"\W*([^\W\d_]+)", metin[eslesme.end():])
    for soz in (e[1] for e in (sol, sag) if e):
        if len(soz) < 2 or any(re.fullmatch(d, soz) for d in _KARSILIKLAR.values()) or soz in ("yani", "yan", "az", "park", "kaş"):
            continue
        if soz == "yazida":
            raise _sor(soz, "yazında")
        for ad in adlar:
            if _bir_harf(soz, ad):
                raise _sor(soz, _YAZIM.get(ad, ad))


# Tarihin yanında durup dönemi değiştirmeyen sözler
_ZARARSIZ = re.compile(
    r"(?:i[çc]in|ait|tarih\w*|boyu\w*|ara\w*|olan\w*|ol\w*|nas[iı]l\w*|ne\w*|ve|veya|de|da|m[iıuü]\w*|var\w*|yok\w*|[çc]ok|az|en|"
    r"harita\w*|indeks\w*|sentinel\w*|uydu\w*|g[öo]r[üu]nt[üu]\w*|veri\w*|bu|[şs]u|bana|ben\w*|biz\w*|bura\w*|alan\w*|yer\w*|tarla\w*|"
    r"tarim\w*|arazi\w*|orman\w*|a[ğg]a[çc]\w*|bah[çc]e\w*|b[öo]lge\w*|durum\w*|hal\w*|d[öo]nem\w*|ile|gibi|olarak|itibari\w*|yil\w*|ay\w*|"
    r"g[üu]n\w*|hafta\w*|ge[çc]en|son\w*|sadece|yaln[iı]z\w*|l[üu]tfen|acaba|bi|bir|tek|say[iı]n|"
    r"[dt][ae](?:ki|n)?|ki|i[çc]in\w*|i[çc]eri\w*|izi|[çc]ikan|y[üu]zey\w*|civar\w*|bulutsuz|hazir\w*|ak[şs]am\w*|gece\w*|sabah\w*|"
    r"pazar\w*|sali|[çc]ar[şs]amba|per[şs]embe|cuma\w*|"
    r"for|in|on|of|the|during|here|at|this|area|a|an|and|my|please|from|index|image|was|is|how)"
)


def _yanindaki(metin: str, sol, sag) -> Tuple[str, ...]:
    """Tarihe bitişik, anlaşılmayan sözler. Panel gösterir; kullanıcı neyin yok sayıldığını bilsin."""
    adaylar = (re.search(r"([^\W\d_]{2,})(?:'\w*)?\s*$", metin[:sol.start()]),
               re.match(r"\s+([^\W\d_]{2,})", metin[sag.end():]))
    return tuple(
        e[1] for e in adaylar
        if e and not _ZARARSIZ.fullmatch(e[1]) and not _ISTEK.fullmatch(e[1]) and e[1] not in _MODLAR
        and not any(re.fullmatch(d, e[1]) for d in _KARSILIKLAR.values())
        and not _SU_YERI.fullmatch(e[1]) and not _SU_ZAYIF.fullmatch(e[1]) and not _KURAKLIK.fullmatch(e[1])
    )


def _yil_parcasi(eslesme, bugun: date) -> str:
    """"2022'nin ilk çeyreği" → "ocak ile mart 2022"."""
    yil, goreli, sira, parca, uc_ay = eslesme.groups()
    boy = 3 if uc_ay or re.match("[çc]ey", parca) else 6
    adet = 12 // boy
    no = {"i": 1, "b": 1, "s": adet, "ü": 3, "u": 3, "d": 4}.get(sira[0], 0)
    no = 2 if sira == "ikinci" else int(sira[0]) if sira[0].isdigit() else no
    if not 1 <= no <= adet:
        raise KomutHatasi(_SINIRLAR)
    adlar = "ocak şubat mart nisan mayis haziran temmuz ağustos eylül ekim kasim aralik".split()
    yil = yil or str(bugun.year - (goreli != "bu"))
    return f"{adlar[(no - 1) * boy]} ile {adlar[no * boy - 1]} {yil}"


def _duzle(metin: str, bugun: date, atlanan: list) -> str:
    """Günlük söyleyişi _TARIH'in okuduğu biçime çevirir."""
    metin = re.sub(r"\bindeks\s*[-/.,:]\s*", "indeks ", metin)
    metin = re.sub(rf"\b({_AY})[-/.,](?=\d{{4}}\b)", r"\1 ", metin)
    metin = re.sub(r"\b(\d{4})/(\d{1,2})/(\d{1,2})\b", r"\1-\2-\3", metin)
    metin = re.sub(r"(?<![\d./-])(\d{4})/(\d{1,2})(?![\d/])", lambda e: f"{e[1]}-{int(e[2]):02d}", metin)
    metin = re.sub(r"\s+/\s+(?=\d)", " ile ", metin)
    metin = re.sub(r"(?<![\d.-])(\d{1,2})-(\d{1,2})-(\d{4})\b", r"\1.\2.\3", metin)
    metin = re.sub(r"(?<![\d./])(\d{1,2})/(\d{4})\b", r"\1.\2", metin)
    # Tarih olmayan sayılar. Dört haneli yıl hiç silinmez: "Temmuz 2025 Adana".
    metin = re.sub(r"%\s?\d+(?:[.,]\d+)?|\bepsg\s*:?\s*\d+|(?<![\d./-])1\s?[/:]\s?(?!20\d\d\b)\d{3,}\b|\bb\d{1,2}a?\b", " ", metin)
    metin = re.sub(
        r"(?<![\d.,/-])(?!20\d\d\b)\d+\.?\s*(?=(?:d[öo]n[üu]m(?:l[üu]k)?|dekar(?:lik)?|hektar(?:lik)?|ada|parsel\w*|metre\w*|k?m|"
        r"adet|tane|numarali|ki[şs]i\w*|fidan\w*|no'?lu|hane\w*|sinif\w*|tarla\w*|bah[çc]e\w*|a[ğg]a[çc]|k[öo]y|ev|g[öo]l(?:et)?|baraj|kovan|inek|ke[çc]i\w*|koyun\w*|ine[ğg]\w*)\b)", " ", metin)
    metin = re.sub(r"(?<!\d )(?<!\d)[1-9]\s+(?=harita)", " ", metin)
    # Ay ya da mevsim adıyla aynı yazılan sözler. Silinen söz panelde söylenir.
    yilsiz = r"(?<!\d )(?<!\d, )(?<!geçen )(?<!gecen )(?<!bu )(?<!yili )(?<!yilin )(?<!yilinin )"
    yeri = r"(?:alan|saha|b[öo]lge|y[üu]zey|[çc]evre|i[şs]letme|ruhsat)\w*"
    if re.search(rf"\b\d{{4}}\s+(?:ekim|ocak)\s+{yeri}", metin):
        raise KomutHatasi(_SINIRLAR)
    es_adlar = (
        r"\bekim(?:i)?(?=\s+(?:(?:alan|saha|yap[iıtm]|n[öo]bet|makine|i[şs]lem)\w*|olan\b))|\bekime(?=\s+(?:hazir|ba[şs]la)\w*)",
        rf"\bocak(?=\s+{yeri})",
        r"\b(?:ta[şs]|maden|mermer|k[öo]m[üu]r|kum|[çc]ay|kire[çc]|tuz|a[çc]ik|granit|linyit|bakir|agrega|bazalt|kil|al[çc]i|sa[ğg]lik|kapatilan)\s+oca[kğg]\w*",
        r"\b(?!yil|sene|ge[çc]en|bu\b|ve\b|ile\b)[^\W\d_]{3,}\s+oca[ğg]i\b(?!\s+\d)",
        r"\b(?:bir|ilgi|[üu]st|resm[iî]|ekli|k[öo][şs]e|haber|gazete|dergi)\s+yazi\w*",
        r"\byazi(?:m[iı]z|n[iı]z)?\s+(?:gere[ğg]i(?:nce)?|eki(?:nde(?:ki)?)?)\b",
        yilsiz + r"\byazi(?:miz|m)?(?=\s+(?:i[çc]in|lazim|dizisi|hazirl\w*|yaz\w*|hakkinda)\b)",
        rf"\b(?:{_TR_AY}|bahar)\s+(?:amca|day[ii]|abi|abla|bey|hanim|usta|hoca|teyze)\w*",
        r"\b(?:buraya|cevabi|adimi)\s+(?:bir\s+)?yaz\b|\bbana\s+(?:bir\s+yaz\b|yaz\b(?=\s*(?:[,.;:!?]|$)))",
        yilsiz + r"\byaz\s+bakalim\b",
        rf"\b(?:\d{{1,2}}\s+{_TR_AY}|{_MEVSIM})\s+(?:(?:[şs]ehit|hatira)\w*\s+)?"
        r"(?:mahalle\w*|mah\b|park[iı]\w*|cadde\w*|bulvar\w*|ormani(?!n\b)\w*|il[çc]esi\w*|k[öo]pr[üu]s[üu]\w*|stad\w*|meydani\w*)",
    )
    for desen in es_adlar:
        for e in re.finditer(desen, metin):
            atlanan.extend(re.findall(rf"\b(?:oca[kğg]|ekim|yaz|{_TR_AY}|{_MEVSIM})\w*", e[0])[:1])
        metin = re.sub(desen, " ", metin)
    if re.search(r"\bbana\b", metin):
        metin = re.sub(yilsiz + r"\byaz\s*$", " ", metin)
    metin = re.sub(r"\bson\s+bir\s+(hafta|ay|yil)dir\b", r"son bir \1", metin)
    # Resmî ve sesle yazılan söyleyişler
    if re.search(r"\bondan\s+[öo]nceki\b", metin):
        raise KomutHatasi(_SINIRLAR)
    metin = re.sub(rf"\byirmi\s+(yirmi\s+(?:{'|'.join(_BIRLER)}))", lambda e: f"20{_sayi(e[1]):02d}", metin)
    metin = re.sub(r"\b(kurak|ya[ğg]i[şs]li|sicak|so[ğg]uk|[^\W\d_]+s[iüu]z)\s+ge[çc]en\b", r"\1", metin)
    metin = re.sub(r"\b(ge[çc]en\s+yil)\s+bug[üu]nler\w*", r"\1 bu zaman", metin)
    metin = re.sub(r"\byil\s+(?=\d{4}\b)", " ", metin)
    metin = re.sub(r"\b(\d{4})\s+[dt][ae]\b", r"\1", metin)
    metin = re.sub(r"\((\d{4})\)", r"\1", metin)
    iso = r"\d{4}-\d{1,2}-\d{1,2}"
    metin = re.sub(rf"({iso})\s*(?:,|:|\.{{2,3}})\s*({iso})", r"\1 ile \2", metin)
    metin = re.sub(r"(?<![\d.-])(\d{1,2})-(\d{1,2})\.(\d{1,2})\.(\d{4})\b", r"\1.\3.\4 ile \2.\3.\4", metin)
    metin = re.sub(rf"\b({_AY})/({_AY})\b", r"\1 ile \2", metin)
    metin = re.sub(r"\b(son|ilk)\s+bahar", r"\1bahar", metin)
    metin = re.sub(rf"(?<!\d )\bson\s+(?={_MEVSIM}|{_TR_AY})", "geçen ", metin)
    metin = re.sub(rf"\biki\s?bin\s+({_SAYI})(?=\w*\b)", lambda e: f"20{_sayi(e[1]):02d}", metin)
    metin = re.sub(r"\b(?:cari|mevcut|i[çc]inde\s+bulundu[ğg]umuz)\s+(?=(?:yil|ay|hafta))", "bu ", metin)
    metin = re.sub(r"\b(?:bir\s+)?[öo]nceki\s+(?=(?:yil|ay|hafta))", "geçen ", metin)
    metin = re.sub(r"\b(?:past|previous)\s+(?=(?:week|month|year)\b)", "last ", metin)
    metin = re.sub(r"\bcurrent\s+(?=(?:week|month|year)\b)", "this ", metin)
    metin = re.sub(r"\byear\s+to\s+date\b", f"01.01.{bugun.year}'den bugüne", metin)
    metin = re.sub(r"\bila\b", "ile", metin)
    metin = re.sub(r"\btakvim\s+yili", "yili", metin)
    metin = re.sub(rf"\b({_MEVSIM})\s+sezon(?:u\w*)?\b", r"\1", metin)
    metin = re.sub(rf"(\b{_AY}\s+)?\b(\d{{4}})(?:\s+yili(?:nin)?)?\s+ba[şs]indan\b",
                   lambda e: e[0] if e[1] else f"01.01.{e[2]}'den", metin)
    metin = re.sub(r"(?<!\d )\byilin\s+ba[şs]indan\b", f"01.01.{bugun.year}'den", metin)
    metin = re.sub(r"(?<![\d.])(\d{1,2}\.\d{1,2})\.?\s*-\s*(\d{1,2}\.\d{1,2})\.(\d{4})\b", r"\1.\3 ile \2.\3", metin)
    ceyrek = lambda y, q: f"{'ocak nisan temmuz ekim'.split()[int(q) - 1]} ile {'mart haziran eylül aralik'.split()[int(q) - 1]} {y}"  # noqa: E731
    metin = re.sub(r"\b(\d{4})\s*[-/]?\s*q([1-4])\b", lambda e: ceyrek(e[1], e[2]), metin)
    metin = re.sub(r"\bq([1-4])\s*[-/]?\s*(\d{4})\b", lambda e: ceyrek(e[2], e[1]), metin)
    metin = re.sub(r"\b(?:yil|ay|indeks|d[öo]nem|tarih)\s*:", " ", metin)
    metin = re.sub(rf"\b({_SAYI}|\d{{1,3}})\s+(g[üu]n|hafta|ay)d[ae]n\s*(?:beri|bu\s?yana)\b",
                   lambda e: f"son {e[1] if e[1].isdigit() else _sayi(e[1])} {e[2]}", metin)
    metin = re.sub(r"(?<![\d./-])(\d{1,2})\s+(?:y?l[ae]|ile)\s+(?=\d{1,2}\s+[^\W\d])", r"\1 ile ", metin)

    def once(e):
        """"İki ay önce" o takvim ayı, "iki hafta önce" o haftadır."""
        n = int(e[1]) if e[1].isdigit() else _sayi(e[1])
        if e[2] == "ay":
            gun = _ay_kaydir(bugun.replace(day=1), -n)
            return f"{gun:%m.%Y}"
        if e[2] in ("yil", "sene"):
            return str(bugun.year - n)
        ilk = bugun - timedelta(days=bugun.weekday() + 7 * n)
        return f"{ilk:%d.%m.%Y} ile {ilk + timedelta(days=6):%d.%m.%Y}"

    metin = re.sub(rf"(?<!son )\b({_SAYI}|\d{{1,2}})\s+(hafta|ay|yil)\s+[öo]nce(?:ki|sinin|sine|si)?\b"
                   rf"(?!\s+(?:\d{{1,2}}\s+)?(?:{_AY}|{_MEVSIM}|bug[üu]n)|\s*(?:-|ile\b))(?!.*\d{{4}})", once, metin)
    metin = re.sub(rf"\b({_SAYI}|\d{{1,3}})\s+g[üu]n\s+[öo]nce(?:ki)?\b",
                   lambda e: f"{bugun - timedelta(days=int(e[1]) if e[1].isdigit() else _sayi(e[1])):%d.%m.%Y}", metin)
    # "Yolun sonundaki tarla": yer, dönem değil
    metin = re.sub(rf"\b(?!(?:{_AY}|{_MEVSIM}|yil|ay|hafta|sene|d[öo]nem|mevsim))([^\W\d_]{{2,}}[iüu]n)\s+(?:ba[şs]|son|orta)[iu]?s?[iu]nda(?:ki)?\b",
                   r"\1", metin)
    metin = re.sub(r"\b(?:tarih|zaman)\s+arali[ğg]i\w*", " ", metin)
    metin = re.sub(rf"((?:-|ile)\s*(?:[\d./-]+|{_AY}(?:\s+\d{{4}})?)\s+)arali[ğg]i(?:nda\w*|\s+i[çc]in)?\b", r"\1", metin)
    # Çeyrek ve yarıyıl; yılı yazılmamışsa bu yıl
    metin = re.sub(r"\b(?:(\d{4})(?:'?[nd]?[iüu]n|\s+yil(?:i(?:nin)?)?)?\s+|(ge[çc]en|bu)\s+(?:yil|sene)(?:in)?\s+)"
                   r"(ilk|son|birinci|ikinci|[üu][çc][üu]nc[üu]|d[öo]rd[üu]nc[üu]|[1-4]\.?)\s+"
                   r"([çc]ey(?:rek|re[ğg]i)\w*|yari(?:si\w*|yil\w*)?|(?:alti|6)\s+ay(?:i(?:nda)?|lik(?:\s+d[öo]nem\w*)?)?|([üu][çc]|3)\s+ayi?(?:nda)?)(?!\w)",
                   lambda e: _yil_parcasi(e, bugun), metin)
    # "2 yıl önce ağustos", "yıl başından bugüne"
    metin = re.sub(rf"\b({_SAYI}|\d)\s+(?:yil|sene)\s+[öo]nce(?:ki|sinin)?\s+(?=(?:\d{{1,2}}\s+)?(?:{_AY}|{_MEVSIM}))",
                   lambda e: f"{bugun.year - (int(e[1]) if e[1].isdigit() else _sayi(e[1]))} ", metin)
    metin = re.sub(r"\byil\s?ba[şs]indan\b", f"01.01.{bugun.year}'den", metin)
    metin = re.sub(r"\bsenesi(?:nin|nde(?:ki)?|ne)?\b", "yili", metin)
    metin = re.sub(r"\bbu\s+(?:g[üu]n(?=k?[üu]?\b)|sabah|gece|ak[şs]am)", "bugün", metin)
    # süreler
    metin = re.sub(rf"\bson\s+({_SAYI})(?=\s+{_BIRIM})", lambda e: f"son {_sayi(e[1])}", metin)
    metin = re.sub(r"\bson\s+(?=(?:hafta|ay)\b)", "son 1 ", metin)
    metin = re.sub(rf"(?<!son )\b({_SAYI}|\d{{1,3}})\s+({_BIRIM})(?:d[iüu]r|l[iüu]k)\b",
                   lambda e: f"son {e[1] if e[1].isdigit() else _sayi(e[1])} {e[2]}", metin)
    # ay adları
    kisa = lambda e: _KISA_AYLAR[e[1]]  # noqa: E731
    metin = re.sub(rf"\b({_KISA})\b\.?(?=\s*-?\s*(?:\d{{4}}\b|(?:{_KISA}|{_AY})\b))", kisa, metin)
    metin = re.sub(rf"(?<=\d\s)(?!ara|eki)({_KISA})\b\.?", kisa, metin)
    metin = re.sub(r"(?<=\d\s)(ara|eki)\b\.?(?=\s*$|\s+(?:indeks|su|ye[şs]il\w*|yan\w*|bitki)\b)", kisa, metin)
    metin = re.sub(rf"\b({_TR_AY}|{_MEVSIM}|\d{{4}})'?y?l[ae]\s+(?=\d|{_AY}|{_MEVSIM})", r"\1 ile ", metin)
    gun = rf"\b({_TR_AY})(?:'?[iüu]n)?\s+({_SAYI})(?:[iüu]|s[iü])?nd[ae](?:ki)?\b"
    metin = re.sub(gun, lambda e: f"{e[1]} {_sayi(e[2])}", metin)
    metin = re.sub(rf"(?<!bin )\b(?!bir\s)({_SAYI})\s+(?={_TR_AY}\b)", lambda e: f"{_sayi(e[1])} ", metin)

    def ayin(e):
        ilk = _ay_kaydir(bugun.replace(day=1), 0 if e[1] == "bu" else -1)
        return f"{int(e[2]):02d}.{ilk.month:02d}.{ilk.year}"

    metin = re.sub(r"\b(ge[çc]en|bu)\s+ayin\s+(\d{1,2})(?:'?[^\W\d_]+)?\b", ayin, metin)
    return re.sub(rf"\b{_TR_AY}(?:(?:\s*,\s*|\s+ve\s+|\s+){_TR_AY})+(?='?(?:[dt][ae]|[iüu]n)?(?:ki)?\b)", _ardisik_aylar, metin)


def _ardisik_aylar(eslesme) -> str:
    """"haziran, temmuz ve ağustos" → "haziran ile ağustos"; ardışık değilse dokunma."""
    adlar = re.findall(_TR_AY, eslesme[0])
    sira = [_TR_AYLAR[ad] for ad in adlar]
    if all(b == a % 12 + 1 for a, b in zip(sira, sira[1:])):
        return f"{adlar[0]} ile {adlar[-1]}"
    return eslesme[0]


def _den_e(metin: str) -> str:
    """"1 haziran 2024'ten 15 temmuz 2024'e kadar", "1 haziran 2024 ile 15 temmuz 2024" olur."""
    metin = re.sub(r"\b(oca|arali)[ğg](?=a\b)", r"\1k", metin)
    metin = re.sub(rf"\b(\d{{4}}|{_TR_AY})\s+([dt][ae]n|y?[ae])\b", r"\1'\2", metin)
    metin = re.sub(rf"\b({_TR_AY})\s+ayi\b(?=\s*(?:-|ile\b|ve\b|ara))", r"\1", metin)
    metin = re.sub(rf"\b({_TR_AY})\s+ayindan\s+((?:\d{{4}}\s+)?{_TR_AY})\s+ayina\b", r"\1'dan \2'a", metin)
    metin = re.sub(rf"\b({_TR_AY})\s+ayindan\b", r"\1'dan", metin)
    metin = re.sub(rf"\b({_TR_AY})\s*(?:-|ile|ve)\s*({_TR_AY})\s+ara(?:si|larinda)\w*\s+(\d{{4}})", r"\1 ile \2 \3", metin)
    metin = re.sub(rf"\b({_AY}\s+\d{{4}})\s+({_AY}\s+\d{{4}})\b", r"\1 ile \2", metin)
    gun = rf"(?:\d{{1,2}}\s+{_AY}(?:\s+\d{{4}})?|\d{{1,2}}[./]\d{{1,2}}[./]\d{{4}}|\d{{4}}-\d{{1,2}}-\d{{1,2}})"
    ay = rf"(?:{gun}|\d{{4}}\s+{_AY}(?:\s+\d{{1,2}}\b)?|{_AY}(?:\s+\d{{4}})?|\d{{4}}-\d{{1,2}})"  # yalın yıl değil
    uc = rf"(?:{ay}|\d{{4}})"
    metin = re.sub(rf"\b({ay})\s+ba[şs]indan\b", r"\1'den", metin)
    metin = re.sub(rf"\b({ay})\s+sonuna\b", r"\1'e", metin)
    metin = re.sub(rf"\b(\d{{4}})\s+yil(?:i|inin)\s+(?={_TR_AY})", r"\1 ", metin)
    metin = re.sub(rf"\b({uc})\s+(?:tarih|ay)inden\b", r"\1'den", metin)
    metin = re.sub(rf"\b({uc})\s+(?:tarih|ay)in[ae]\b(?=\s+(?:kadar|dek|de[ğg]in))", r"\1'e", metin)
    metin = re.sub(rf"\bba[şs]langi[çc]\w*(?:\s+tarihi)?\s*:?\s*({uc})\s*[,;.]?\s*biti[şs]\w*(?:\s+tarihi)?\s*:?\s*({uc})", r"\1 ile \2", metin)
    metin = re.sub(rf"\b({uc})\s*(?:-|ile)\s*bug[üu]n\b", r"\1'den bugüne", metin)
    metin = re.sub(rf"\bbetween\s+({uc})\s+and\s+({uc})\b", r"\1 ile \2", metin)
    metin = re.sub(rf"\b({ay})\s+(?:ve\s+)?({ay})\s+(?:tarihleri\s+|aylari\s+)?ara(?:si|larinda|sinda)\w*", r"\1 ile \2", metin)
    metin = re.sub(rf"\b({gun})\s+({gun})(?!\w)", r"\1 ile \2", metin)
    return re.sub(rf"\b({uc})'?(?:[iüu]n)?[dt][ae]n\s+({uc})'?(?:[iüu]n|y)?[ae]\b(?:\s+(?:kadar(?:ki)?|dek|de[ğg]in)\b)?", r"\1 ile \2", metin)


def _yili_dagit(metin: str, eslesmeler: list, bugun: date) -> tuple:
    """Yılsız iki uçlu aralığın yılı başta ya da sonda ayrı yazılmışsa sağ uca ekle."""
    for yil, sol, sag in (eslesmeler, (eslesmeler[2], *eslesmeler[:2])):
        goreli = {"geçen yil": 1, "gecen yil": 1, "bu yil": 0}.get(yil.group())
        if (yil.lastgroup == "yil" or goreli is not None) and sol.lastgroup in ("ad_once", "gun") and sag.lastgroup == "ad_once" \
                and not re.search(r"\d{4}", sol.group() + sag.group()) and re.fullmatch(_BAG, metin[sol.end():sag.start()].strip()):
            a, b = _tarih(sol), _tarih(sag)
            if a.ay and b.ay and b.ay < a.ay:
                continue
            rakam = yil.group() if goreli is None else str(bugun.year - goreli)
            metin = metin[:yil.start()] + " " * len(yil.group()) + metin[yil.end():]
            metin = f"{metin[:sag.end()]} {rakam}{metin[sag.end():]}"
            return metin, list(_TARIH.finditer(metin))
    return metin, eslesmeler


def _yili_birlestir(metin: str, eslesmeler: list, bugun: date) -> tuple:
    a, b = eslesmeler
    ara = metin[a.end():b.start()]
    goreli = {"geçen yil": 1, "gecen yil": 1, "bu yil": 0}
    if not re.search(r"\w", ara) or re.search(r"-|\b(?:ile|ve|veya|to|and)\b", ara):
        return metin, eslesmeler
    if a.lastgroup == "yil" and re.match(r"\W*(?:yanan|dikilen|kurulan|a[çc]ilan|yapilan|ekilen)\b", ara):
        raise KomutHatasi(_SINIRLAR)  # "2022'de yanan alanda temmuz": temmuzun yılı yazılmamış
    for yil, ad in ((a, b), (b, a)):
        if (yil.lastgroup == "yil" or yil.group() in goreli) and ad.lastgroup == "ad_once" and not re.search(r"\d{4}", ad.group()):
            rakam = str(bugun.year - goreli[yil.group()]) if yil.group() in goreli else yil.group()
            metin = metin[:yil.start()] + " " * len(yil.group()) + metin[yil.end():]
            metin = f"{metin[:ad.end()]} {rakam}{metin[ad.end():]}"
            return metin, list(_TARIH.finditer(metin))
    return metin, eslesmeler


def _tek_sayi(metin: str, tarih) -> bool:
    """Artan sayı tarihe bitişik değilse tarihin parçası değildir."""
    return not (re.search(r"[\d./'-]\s*$", metin[:tarih.start()]) or re.match(r"\s*[\d./'-]", metin[tarih.end():]))


def _kis_yili(metin: str) -> str:
    """"Kış 2025-2026" ve "2025/2026 kışı", bittiği yılla "kış 2026" olur."""
    def tek_yil(eslesme):
        ilk, son = (int(yil) for yil in eslesme.groups() if yil)
        return f"kiş {son}" if son == ilk + 1 else eslesme.group()

    yillar = r"(\d{4})\s*[-/]\s*(\d{4})"
    kis = "(?:kiş|kis|winter)"
    return re.sub(rf"\b{kis}\s+{yillar}(?![-./]?\d)|(?<![\d./-]){yillar}\s+{kis}\b", tek_yil, metin)


def _yil_sozu(metin: str, bugun: date) -> str:
    """"geçen yıl yaz" ve "last year july" içindeki yıl sözünü rakama çevir."""
    soz = r"(ge[çc]en|bu|last|this)\s+(?:yil|year)"
    ad = rf"(?:\d{{1,2}}\s+)?(?:{_AY}|{_MEVSIM})\b(?:\s+\d{{1,2}}\b)?"
    donem = rf"({ad}(?:(?:\s*{_BAG}\s*|\s*,\s*|\s+(?:(?:ve|and)\s+)?){ad})?)"

    def yil(soz):
        return bugun.year - (soz not in ("bu", "this"))

    metin = re.sub(rf"\b{soz},?\s+{donem}(?!,?\s+\d{{4}})", lambda e: f"{e[2]} {yil(e[1])}", metin)
    return re.sub(rf"\b{donem},?\s+(?:of\s+)?{soz}\b", lambda e: f"{e[1]} {yil(e[2])}", metin)


def _donem(metin: str, bugun: date, atlanan: list) -> Optional[Tuple[date, date, str]]:
    # "Sentinel-2 Temmuz 2024" içindeki 2, ayın günü değildir.
    metin = re.sub(r"\b(?:sentinel[- ]?|s)2[abc]?\b(?:\s+l2a\b)?", "sentinel", metin)
    metin = _INDEKS.sub("indeks", metin)
    metin = re.sub(r"\b(ge[çc]en|bu)(yil|sene|ay|hafta|yaz|ki[şs])", r"\1 \2", metin)
    metin = re.sub(r"\bsene(?=(?:ki|nin|de|deki|den|ye)?\b)", "yil", metin)
    metin = re.sub(r"\b(jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\.", r"\1", metin)
    ham = metin
    metin = re.sub(r"\bge[çc]ti[ğg]imiz\b", "geçen", metin)
    metin = re.sub(r"\bevvel(?:ki|si)\s+yil(?:ki|n?in|d[ae](?:ki|n)?)?\b", str(bugun.year - 2), metin)
    metin = _den_e(_duzle(metin, bugun, atlanan))
    beri = _BERI.search(metin)
    metin = _BERI.sub(" ", metin)
    # "Temmuzdan ..." bir başlangıçtır; bitişi anlaşılmadıysa yalnız temmuz hesaplanmasın.
    if not beri and re.search(
            rf"\b(?:{_TR_AY}|{_MEVSIM}|\d{{4}}|(?:ge[çc]en|bu)\s+(?:hafta|ay|yil))'?[dt][ae]n\b|\b{_TR_AY}\s+ayindan\b", metin):
        raise KomutHatasi(_SINIRLAR)
    metin = re.sub(r"\boca[ğg](?=i(?!m))", "ocak", metin)
    metin = re.sub(r"\barali[ğg](?=i)", "aralik", metin)
    metin = re.sub(rf"\b(d[üu]n|bug[üu]n|hafta|ay|yil|g[üu]n|{_MEVSIM})k[iü]\b", r"\1", metin)
    metin = _EK.sub(r"\1", metin)
    metin = re.sub(r"\b(\d{4})\s+yil(?:i|inin|ina|ini|inda(?:ki|n)?)?(?:\s+boyunca)?\b", r"\1", metin)
    metin = re.sub(rf"\b({_AY}|{_MEVSIM})\s+ay(?:lar)?i(?:nin|na|ni|nda(?:ki|n)?)?\b", r"\1", metin)
    metin = re.sub(r"\b(ge[çc]en|bu)\s+(hafta|ay|yil)(?:n?in|d[ae](?:ki|n)?)\b", r"\1 \2", metin)
    metin = re.sub(rf"\b({_MEVSIM})\s+mevsim(?:i\w*|de)?\b", r"\1", metin)
    metin = re.sub(rf"\b({_AY}|{_MEVSIM}|\d{{4}})\s+d[öo]nem(?:i\w*|de)?\b", r"\1", metin)
    metin = re.sub(r"\b(?:b[üu]t[üu]n|t[üu]m)\s+yil\b", " ", metin)
    # "2025 yılı 15 ağustos" ve "2025 haziran-eylül": yıl sona alınır.
    ay_gun = rf"(?:\d{{1,2}}\s+)?{_AY}"
    def yil_basta(e):
        ilk, son = (_AYLAR[re.search(_AY + "$", parca)[0]] for parca in e.groups()[1:])
        return f"{e[2]} {e[1]} ile {e[3]}" if son < ilk else f"{e[2]} ile {e[3]} {e[1]}"  # "2024 kasım-şubat"

    metin = re.sub(rf"\b(\d{{4}}),?\s+({ay_gun})\s*{_BAG}\s*({ay_gun})\b(?!\s+\d)", yil_basta, metin)
    metin = re.sub(rf"\b(\d{{4}}),?\s+(\d{{1,2}}\s+{_AY})\b(?!\s+\d)", r"\2 \1", metin)
    metin = _yil_sozu(metin, bugun)
    metin = _kis_yili(metin)
    metin = re.sub(r"\b(?:ne\s+kadar|son\s+durum\w*)\b", " ", metin)
    # "Yangın sonrası Temmuz 2025": dönem yazılı, söz yalnız konuyu anlatıyor.
    metin = re.sub(rf"\b(yangin\w*|sel\w*)\s+sonrasi(?:nda(?:ki)?)?\b(?=.*(?:\d{{4}}|{_AY}))", r"\1", metin)
    if re.search(rf"\d{{4}}|{_AY}", metin.split("sonrasi")[0]):
        metin = re.sub(r"\b(yangin\w*|sel\w*|ta[şs]kin\w*)\s+sonrasi(?:nda(?:ki)?)?\b", r"\1", metin)
    kalan = _TARIH.sub(" ", metin)
    _yazim_kontrol(kalan)
    _goreli_yazim(metin)
    if re.search(r"(?<![./\d])\d{4}\s*-\s*\d{4}\b", metin):
        raise KomutHatasi("Tek bir dönem yazın. Birden çok yıl seçilemez.")
    eslesmeler = list(_TARIH.finditer(metin))
    if _BASKA_ZAMAN.search(metin):
        raise KomutHatasi(_SINIRLAR)
    tam_gun = any(e.lastgroup in ("sayisal", "iso") or e.group() in ("bugün", "bugun", "dün", "dun")
                  or re.search(rf"\b\d{{1,2}}\s+{_AY}|{_AY}\s+\d{{1,2}}\b", e.group()) for e in eslesmeler)
    if not tam_gun and (_DAR_ZAMAN.search(kalan) or _DAR_ZAMAN_HAM.search(ham)):
        raise KomutHatasi(_SINIRLAR)
    for soz in re.findall(r"[^\W\d_]+", kalan):  # "temmuzmuş": eki tanınmayan ay atlanmasın
        if re.match(r"(?:[şs]ubat|nisan|mayis|haziran|temmuz|a[ğg]ustos|eyl[üu]l|kasim(?!pa)|ilkbahar|sonbahar)", soz):
            raise KomutHatasi(f"“{soz}” anlaşılamadı. Ayı veya mevsimi yalın yazın.")
    if re.search(r"\b(?:yaz|bahar)in\w*", kalan):
        raise KomutHatasi(_SINIRLAR)
    # "son 30 gün" gibi bütünüyle çözülen ifadeler dışında kısıt kalmasın.
    if _KISIT.search(kalan):
        raise KomutHatasi(_SINIRLAR)
    sayi = re.search(r"\d+", kalan)
    if sayi:
        if len(eslesmeler) == 1 and not re.search(rf"\d\W*{_AY}|{_AY}\W*\d|\d[./-]\d", kalan) and _tek_sayi(metin, eslesmeler[0]):
            raise KomutHatasi(f"“{sayi[0]}” anlaşılamadı. Tarih dışındaki sayıları silin.")
        raise KomutHatasi(_GECERSIZ)
    if not eslesmeler:
        if beri:
            raise KomutHatasi(_SINIRLAR)
        return None
    if len(eslesmeler) == 3:  # "nisandan hazirana kadar yeşillik 2024"
        metin, eslesmeler = _yili_dagit(metin, eslesmeler, bugun)
    if len(eslesmeler) > 2:
        raise KomutHatasi(_TEK_DONEM)
    if len(eslesmeler) == 2:  # "ağustosta yanan yerler 2024": ay ile yıl ayrı yazılmış
        metin, eslesmeler = _yili_birlestir(metin, eslesmeler, bugun)

    sol, sag = eslesmeler[0], eslesmeler[-1]
    once, sonra = metin[:sol.start()], metin[sag.end():]
    if len(eslesmeler) == 1 and sol.lastgroup == "yil":
        _yil_yani(metin, sol)
    atlanan.extend(_yanindaki(metin, sol, sag))
    if once.rstrip().endswith(("-", "/")) or sonra.lstrip().startswith(("-", "/")):
        raise KomutHatasi(_SINIRLAR)
    if len(eslesmeler) == 1:
        if re.search(r"\bfrom\s+$", once) or re.match(r"\s+(?:ile|to)\s*$", sonra):
            raise KomutHatasi("Aralığın başlangıç ve bitiş tarihlerini yazın.")
        if sol.lastgroup == "goreli":
            donem = _goreli(sol.group(), bugun)
            return (donem[0], bugun, mod_bul(donem[0], bugun)) if beri else donem
        gun = _tarih(sol)
        if gun.yil is None and re.fullmatch(r"[^\W\d]+\s+\d{2}", sol.group()):
            # "Temmuz 24": ayın 24'ü mü, 2024 mü belli değil.
            raise KomutHatasi("Yılı dört haneyle yazın. Örneğin 'Temmuz 2024'.")
        if gun.yil is None:
            yil = _yil_bul(gun, gun, bugun)
            # "Geçen aralık", aralık ayındayken bir önceki yıldır.
            gecen = re.search(r"\b(?:ge[çc]en|last)\s+$", once) and gun.gun is None
            gun = replace(gun, yil=yil - bool(gecen and (yil, gun.ay) == (bugun.year, bugun.month)))
        ilk, son = gun.sinirlar()
    else:
        bag = metin[sol.end():sag.start()].strip()
        if "goreli" in (sol.lastgroup, sag.lastgroup):
            raise KomutHatasi(_TEK_DONEM)
        sol, sag = _tarih(sol), _tarih(sag)
        # "temmuz ağustos 2025" ve "temmuz ve ağustos 2025" ardışık iki aydır.
        ardisik = (
            sol.birim() == sag.birim() == "ay" and sol.yil is None
            and sag.ay == sol.ay + 1 and re.fullmatch(r"|,|ve|and", bag)
        )
        if not ardisik and not re.fullmatch(_BAG, bag):
            raise KomutHatasi(_TEK_DONEM)
        if beri:
            raise KomutHatasi(_TEK_DONEM)
        ilk, son = _aralik(sol, sag, bugun)
    if beri:
        son = bugun
    return ilk, son, mod_bul(ilk, son)


def coz(metin: str, bugun: Optional[date] = None) -> Istek:
    """Komutu çöz ve istenen dönemi Sentinel-2 veri aralığına kırp."""
    ozgun = unicodedata.normalize("NFC", metin).casefold().replace("i\u0307", "i").replace("’", "'")
    # Uyarıda sözcük yazıldığı gibi görünsün: "yzında", "yzinda" değil.
    yazilan = {soz.replace("ı", "i"): soz for soz in re.findall(r"[^\W\d_]+", ozgun)}
    try:
        istek = _coz(ozgun.replace("ı", "i"), bugun or date.today())
        ilk_hal = {s.casefold().replace("i\u0307", "i").replace("ı", "i"): s
                   for s in re.findall(r"[^\W\d_]+", unicodedata.normalize("NFC", metin))}
        return replace(istek, atlanan=tuple(ilk_hal[s] for s in istek.atlanan if s in ilk_hal))
    except KomutHatasi as hata:
        raise KomutHatasi(re.sub(
            r"^“(.+?)”", lambda e: f"“{yazilan.get(e[1], e[1])}”", str(hata))) from None


def _coz(metin: str, bugun: date) -> Istek:
    metin = re.sub(r"[‐‑–—−]", "-", metin).replace("_", " ")
    metin = re.sub(r"\bsu\s+(?=(?:an(?:ki|da)?|siralar|bizim|yanan|yangin\w*|ormanin)\b)", "şu ", metin)  # Türkçe harfsiz "şu"
    metin = re.sub(r"\b(?:selin|deniz)\s+(?=(?:[öo][ğg]retmen|hoca|hanim|bey|abla)\w*)", " ", metin)
    if re.search(r"(?<![\d./])\d{1,2}([./])\d{1,2}\1\d{2}(?![\d./])", metin):
        raise KomutHatasi("Yılı dört haneyle yazın. Örneğin '15.07.2024'.")
    if re.search(r"[<>≤≥]", metin):
        raise KomutHatasi("Eşik değeri seçilemez. Yalnız konuyu ve dönemi yazın.")
    metin = re.sub(rf"\b(\d{{4}})(?={_AY}|{_MEVSIM})|\b({_MEVSIM})(?=\d{{4}}\b)", lambda e: e[0] + " ", metin)
    # Bitişik yazım: "ndvi2023", "1haziran2024"
    metin = re.sub(rf"\b((?:\d{{1,2}})?(?:ndvi|ndwi|nbr|{_AY}))(?=\d{{4}}\b)", r"\1 ", metin)
    metin = re.sub(rf"(?<![^\W_])(\d{{1,2}})(?={_AY}\b)", r"\1 ", metin)
    metin = re.sub(r"\bnormali[zs]e\w*\s+(?:edilmi[şs]\s+)?fark\w*|\bnormali[sz]ed\s+difference\b", " ", metin)
    indeks = _indeks(metin)
    if _GELECEK.search(metin):
        raise KomutHatasi(_GELECEKTE)
    if _FARK.search(metin):  # "mayıs ile haziran arasındaki fark" tek aralık sanılmasın
        raise KomutHatasi(_KARSILASTIR)
    atlanan = []
    try:
        donem = _donem(metin, bugun, atlanan)
    except KomutHatasi:
        raise
    except (ValueError, OverflowError) as hata:
        raise KomutHatasi(_GECERSIZ) from hata

    if not indeks:
        _konu_kontrol(metin)
    elif not _INDEKS.search(metin):
        atlanan.extend(e for e in re.findall(rf"\b{_OLMAZ_AD}\b", metin) if e not in atlanan)
    varsayilan = () if indeks else ("indeks",)
    if not indeks and _KURAKLIK.search(metin):
        varsayilan += ("kuraklik",)
    if not donem:
        modlar = {_MODLAR[soz] for soz in re.findall(r"\w+", metin) if soz in _MODLAR}
        if len(modlar) > 1:
            raise KomutHatasi("Tek bir analiz modu seçin.")
        if varsayilan == ("indeks",) and not modlar and not _ISTEK.search(metin):
            raise KomutHatasi(_ANLASILAMADI)
        donem = _varsayilan_donem(next(iter(modlar), None), bugun)
        varsayilan += ("tarih",)
    ilk, son, mod = donem
    istek = istek_kur(indeks or "NDVI", mod, ilk, son, bugun)
    return replace(istek, varsayilan=varsayilan, atlanan=tuple(atlanan))
