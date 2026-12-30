"""Komut çözümleyicisinin QGIS gerektirmeyen testleri."""

import re
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sentence_to_map" / "cekirdek"))
from komut import (
    _ay_sonu,
    ARALIK, AYLIK, GUNLUK, MEVSIMLIK, YILLIK,
    Istek, KomutHatasi, coz, istek_kur, mod_bul,
)


BUGUN = date(2026, 12, 25)


@pytest.mark.parametrize("metin, indeks", [
    ("NDVI'ni çıkar", "NDVI"),
    ("ndvi'sini göster", "NDVI"),
    ("NDVIsini", "NDVI"),
    ("NdVİ’nin haritası", "NDVI"),
    ("ndvı", "NDVI"),
    ("ndwİ", "NDWI"),
    ("NWDı", "NDWI"),
    ("nwdi ile NDWI", "NDWI"),
    ("NBR'yi", "NBR"),
    ("nBr", "NBR"),
    ("bitki örtüsü", "NDVI"),
    ("YEŞİLLİK", "NDVI"),
    ("vegetation map", "NDVI"),
    ("su yüzeyi", "NDWI"),
    ("GÖL", "NDWI"),
    ("water", "NDWI"),
    ("yanık alan", "NBR"),
    ("YANGIN", "NBR"),
    ("burn map", "NBR"),
    ("su ve yangın alanlarının NDVI haritası", "NDVI"),
    ("bitki için nwdi", "NDWI"),
    ("NDVI, ndvi'sini göster", "NDVI"),
    ("su ve göl", "NDWI"),
])
def test_indeks(metin, indeks):
    assert coz(f"{metin} 2024", BUGUN) == Istek(
        indeks, date(2024, 1, 1), date(2024, 12, 31), YILLIK
    )


@pytest.mark.parametrize("metin", [
    "bu sürede", "sonucu", "sulama", "şu", "gölge", "waterfall", "burner",
    "haritayı çıkar",
])
def test_indeks_sozcuk_siniri(metin):
    istek = coz(f"{metin} 2024", BUGUN)
    assert istek.indeks == "NDVI"
    assert istek.varsayilan == ("indeks",)


@pytest.mark.parametrize("metin", [
    "NDVI ve NBR", "ndwi, NDVİ", "nwdi/NBR", "su ve bitki", "vegetation or burn",
])
def test_birden_cok_indeks(metin):
    with pytest.raises(KomutHatasi, match="Birden çok indeks"):
        coz(f"{metin} 2024", BUGUN)


@pytest.mark.parametrize("metin", [
    "2024-07-15", "15.07.2024", "15/07/2024", "15 Temmuz 2024",
    "July 15 2024", "July 15, 2024", "15 July 2024", "15 TEMMUZ 2024'te",
])
def test_tek_gun(metin):
    gun = date(2024, 7, 15)
    assert coz(f"Buranın {metin} NDVI haritasını çıkar.", BUGUN) == Istek(
        "NDVI", gun, gun, GUNLUK
    )


@pytest.mark.parametrize("metin, gun", [
    ("05/07/2024", date(2024, 7, 5)),
    ("29 Şubat 2024", date(2024, 2, 29)),
    ("bugün", BUGUN),
    ("DÜN", date(2026, 12, 24)),
    ("son 1 gün", BUGUN),
    ("01.01.2022", date(2022, 1, 1)),
])
def test_gun_sinirlari(metin, gun):
    assert coz(f"NDWI {metin}", BUGUN) == Istek("NDWI", gun, gun, GUNLUK)


@pytest.mark.parametrize("metin", [
    "Temmuz 2024", "2024 Temmuz", "Temmuz 2024'ün", "07.2024", "2024-07",
    "Temmuz'da 2024", "2024’te Temmuz'da", "2024 Temmuzunda", "July 2024",
    "2024 yılının Temmuz ayında", "Temmuz ayı 2024", "Sentinel-2 Temmuz 2024",
])
def test_ay(metin):
    assert coz(f"{metin} NBR", BUGUN) == Istek(
        "NBR", date(2024, 7, 1), date(2024, 7, 31), AYLIK
    )


@pytest.mark.parametrize("metin, ilk, son, mod", [
    ("2024'te ağustosta", "2024-08-01", "2024-08-31", AYLIK),
    ("ŞUBAT 2024", "2024-02-01", "2024-02-29", AYLIK),
    ("2023-02", "2023-02-01", "2023-02-28", AYLIK),
    ("2024 yazı", "2024-06-01", "2024-08-31", MEVSIMLIK),
    ("yaz 2024", "2024-06-01", "2024-08-31", MEVSIMLIK),
    ("summer 2024", "2024-06-01", "2024-08-31", MEVSIMLIK),
    ("2024'ün yazında", "2024-06-01", "2024-08-31", MEVSIMLIK),
    ("yaz ayları 2024", "2024-06-01", "2024-08-31", MEVSIMLIK),
    ("2024 ilkbaharı", "2024-03-01", "2024-05-31", MEVSIMLIK),
    ("bahar 2024", "2024-03-01", "2024-05-31", MEVSIMLIK),
    ("spring 2024", "2024-03-01", "2024-05-31", MEVSIMLIK),
    ("sonbahar 2024", "2024-09-01", "2024-11-30", MEVSIMLIK),
    ("2024 güz", "2024-09-01", "2024-11-30", MEVSIMLIK),
    ("autumn 2024", "2024-09-01", "2024-11-30", MEVSIMLIK),
    ("kış 2024", "2023-12-01", "2024-02-29", MEVSIMLIK),
    ("2023 KIŞI", "2022-12-01", "2023-02-28", MEVSIMLIK),
    ("winter 2025", "2024-12-01", "2025-02-28", MEVSIMLIK),
    ("2024'te", "2024-01-01", "2024-12-31", YILLIK),
    ("1 Haziran - 10 Ağustos 2024", "2024-06-01", "2024-08-10", ARALIK),
    ("1-15 Temmuz 2024", "2024-07-01", "2024-07-15", ARALIK),
    ("Haziran-Ağustos 2024", "2024-06-01", "2024-08-31", MEVSIMLIK),
    ("Haziran 2023 – Mart 2024", "2023-06-01", "2024-03-31", ARALIK),
    ("2024-06-01 ile 2024-08-10 arası", "2024-06-01", "2024-08-10", ARALIK),
    ("from June 1 to August 10 2024", "2024-06-01", "2024-08-10", ARALIK),
    ("from 2023-12-30 to 2024-01-02", "2023-12-30", "2024-01-02", ARALIK),
    ("from June 2023 to March 2024", "2023-06-01", "2024-03-31", ARALIK),
    ("01.06.2024-10.08.2024", "2024-06-01", "2024-08-10", ARALIK),
    ("2024-06-01-2024-08-10", "2024-06-01", "2024-08-10", ARALIK),
    ("February 2024 to April 2024", "2024-02-01", "2024-04-30", ARALIK),
    ("from July 15, 2024 to July 30, 2024", "2024-07-15", "2024-07-30", ARALIK),
    ("geçen ay", "2026-11-01", "2026-11-30", AYLIK),
    ("last month", "2026-11-01", "2026-11-30", AYLIK),
    ("bu ay", "2026-12-01", "2026-12-25", AYLIK),
    ("geçen yıl", "2025-01-01", "2025-12-31", YILLIK),
    ("bu yıl", "2026-01-01", "2026-12-25", YILLIK),
    ("son 30 gün", "2026-11-26", "2026-12-25", ARALIK),
    ("2022", "2022-01-01", "2022-12-31", YILLIK),
    ("Ocak 2022", "2022-01-01", "2022-01-31", AYLIK),
    ("2026", "2026-01-01", "2026-12-25", YILLIK),
    ("2026-02-01 ile 2027-01-01", "2026-02-01", "2026-12-25", ARALIK),
    ("25-31 Aralık 2026", "2026-12-25", "2026-12-25", ARALIK),
])
def test_donem(metin, ilk, son, mod):
    assert coz(f"NDVI {metin}", BUGUN) == Istek(
        "NDVI", date.fromisoformat(ilk), date.fromisoformat(son), mod
    )


@pytest.mark.parametrize("metin, mesaj", [
    ("31 Şubat", "yılı"),
    ("2023-2025 yaz ayları", "Tek bir dönem"),
    ("2023 - 2025 yaz ayları", "Tek bir dönem"),
    ("2024 yazı veya kışı", "Tek bir dönem"),
    ("2024-07 ile 2024-08-15", "Tek bir dönem"),
    ("2023 ve 2024", "Tek bir dönem"),
    ("Mart 2023, Mayıs 2024", "Tek bir dönem"),
    ("2023 yazı ve 2024 yazı", "Tek bir dönem"),
    ("2024-07 ile 2024-09 ve 2024-11", "Tek bir dönem"),
    ("dün veya bugün", "Tek bir dönem"),
    ("geçen ay 2024", "Tek bir dönem"),
    ("31 Şubat 2024", "Geçersiz"),
    ("29.02.2023", "Geçersiz"),
    ("31/04/2024", "Geçersiz"),
    ("2024-00", "Geçersiz"),
    ("13.2024", "Geçersiz"),
    ("2024-02-30", "Geçersiz"),
    ("2024-07-00", "Geçersiz"),
    ("2024-07-150", "Geçersiz"),
    ("123 Temmuz 2024", "Geçersiz"),
    ("2024-01-01-2024-02-01-33", "Geçersiz"),
    ("2024-06-01 ile", "başlangıç ve bitiş"),
    ("1-31 Nisan 2024", "Geçersiz"),
    ("31 Haziran - 10 Ağustos 2024", "Geçersiz"),
    ("son 0 gün", "sıfırdan büyük"),
    ("15-1 Temmuz 2024", "Bitiş"),
    ("Ağustos-Temmuz 2024", "Bitiş"),
    ("2024-08-10 ile 2024-06-01", "Bitiş"),
    ("2026-12-26", "gelecekte"),
    ("2027", "gelecekte"),
    ("Ocak 2027", "gelecekte"),
])
def test_hata(metin, mesaj):
    with pytest.raises(KomutHatasi, match=mesaj):
        coz(f"NDVI {metin}", BUGUN)


@pytest.mark.parametrize("metin, ilk, son", [
    ("aralık ndvi", "2026-12-01", "2026-12-25"),
    ("Temmuz ndvi", "2026-07-01", "2026-07-31"),
    ("ağustosta ndvi", "2026-08-01", "2026-08-31"),
    ("15 Temmuz ndvi", "2026-07-15", "2026-07-15"),
    ("26 aralık ndvi", "2025-12-26", "2025-12-26"),
    ("1-15 temmuz ndvi", "2026-07-01", "2026-07-15"),
    ("Haziran-Ağustos ndvi", "2026-06-01", "2026-08-31"),
    ("kış ndvi", "2025-12-01", "2026-02-28"),
    ("kışın ndvi nasıldı", "2025-12-01", "2026-02-28"),
    ("bu kış ndvi", "2026-12-01", "2026-12-25"),
    ("sonbahar ndvi", "2026-09-01", "2026-11-30"),
    ("29 şubat ndvi", "2024-02-29", "2024-02-29"),
])
def test_yil_yazilmazsa_en_son_donem(metin, ilk, son):
    istek = coz(metin, BUGUN)
    assert (istek.baslangic.isoformat(), istek.bitis.isoformat()) == (ilk, son)


@pytest.mark.parametrize("metin, mesaj", [
    ("temmuz 24 ndvi", "dört haneyle"),
    ("July 24 NDVI", "dört haneyle"),
    ("31 nisan ndvi", "Geçersiz"),
])
def test_yilsiz_belirsiz_tarih_reddedilir(metin, mesaj):
    with pytest.raises(KomutHatasi, match=mesaj):
        coz(metin, BUGUN)


@pytest.mark.parametrize("metin, indeks", [
    ("ndvi", "NDVI"), ("Buranın NBR haritasını çıkar", "NBR"), ("NDVI harita", "NDVI"),
])
def test_yalniz_indeks_yazilirsa_son_otuz_gun(metin, indeks):
    istek = coz(metin, BUGUN)
    assert istek == Istek(indeks, date(2026, 11, 26), BUGUN, ARALIK)
    assert istek.varsayilan == ("tarih",)


@pytest.mark.parametrize("metin", [
    "31.12.2021",
    "2021",
    "2021 ilkbaharı",
    "31.12.2021 ile 01.01.2022",
    "Aralık 2021 ile Mart 2022",
    "kış 2022",
])
def test_2022_oncesinde_baslayan_donem_reddedilir(metin):
    with pytest.raises(KomutHatasi) as hata:
        coz(f"NDVI {metin}", BUGUN)
    assert str(hata.value) == "2022 öncesi desteklenmiyor. 1 Ocak 2022 veya sonrası bir tarih yazın."


@pytest.mark.parametrize("metin, indeks, ilk, son", [
    ("2024 yazındaki NDWI haritasını çıkarır mısın?", "NDWI", "2024-06-01", "2024-08-31"),
    ("2024 Temmuzundaki bitki örtüsünü göster.", "NDVI", "2024-07-01", "2024-07-31"),
    ("2024 Eylul ayı NDVI haritası lazım.", "NDVI", "2024-09-01", "2024-09-30"),
    ("Map NDWI for Aug 2024.", "NDWI", "2024-08-01", "2024-08-31"),
    ("I want a water map for 15 Aug 2024.", "NDWI", "2024-08-15", "2024-08-15"),
    ("Show the mean NDVI for 2024.", "NDVI", "2024-01-01", "2024-12-31"),
    ("NDVI Temmuz 2024", "NDVI", "2024-07-01", "2024-07-31"),
    ("NDVI Ocak 2022", "NDVI", "2022-01-01", "2022-01-31"),
    ("Buranın 2024 yazının ortalama NDVI'si", "NDVI", "2024-06-01", "2024-08-31"),
    ("2023 ağustosundan bir su haritası getir", "NDWI", "2023-08-01", "2023-08-31"),
    ("Konya ovasının Temmuz 2024 NDVI'si", "NDVI", "2024-07-01", "2024-07-31"),
    ("Konya için Temmuz 2024 NDVI haritası", "NDVI", "2024-07-01", "2024-07-31"),
    ("Evin önündeki alanın 2024 Temmuz NDVI haritası", "NDVI", "2024-07-01", "2024-07-31"),
    ("Buranın 2024 ortalamasını NDVI olarak göster", "NDVI", "2024-01-01", "2024-12-31"),
    ("Van Gölü'nün 2024 yılının Eylül ayındaki NDWI'si", "NDWI", "2024-09-01", "2024-09-30"),
    ("2024’ün Ocağındaki yangın izlerini göster", "NBR", "2024-01-01", "2024-01-31"),
    ("2023 Aralığının su haritasını yap", "NDWI", "2023-12-01", "2023-12-31"),
    ("Subat 2024 icin NDVI cikar", "NDVI", "2024-02-01", "2024-02-29"),
    ("Bu alanın 29 subat 2024 su haritası", "NDWI", "2024-02-29", "2024-02-29"),
    ("2023 agustos ayinda NBR göster", "NBR", "2023-08-01", "2023-08-31"),
    ("Eylul 2022 için su yüzeyi", "NDWI", "2022-09-01", "2022-09-30"),
    ("KASIM 2025'teki NDVI'yi hesapla", "NDVI", "2025-11-01", "2025-11-30"),
    ("Bu tarlanın aralik 2023 bitki örtüsü", "NDVI", "2023-12-01", "2023-12-31"),
    ("Mayis 2024 yangın haritası lazım", "NBR", "2024-05-01", "2024-05-31"),
    ("2024 guz ayları için NBR hesapla", "NBR", "2024-09-01", "2024-11-30"),
    ("Kis 2025 NDVI haritası alabilir miyim?", "NDVI", "2024-12-01", "2025-02-28"),
    ("2024 kışındaki göl alanı nedir?", "NDWI", "2023-12-01", "2024-02-29"),
    ("2024 sonbaharının bitki örtüsünü getir", "NDVI", "2024-09-01", "2024-11-30"),
    ("Buranın 2024 yılı için ortalama NDVI haritası", "NDVI", "2024-01-01", "2024-12-31"),
    ("Bu alanın 2023 NDWI haritasını çıkar", "NDWI", "2023-01-01", "2023-12-31"),
    ("Sentinel-2 2022 yangın haritası lazım", "NBR", "2022-01-01", "2022-12-31"),
    ("2024 için Sentinel-2 NDVI hesapla", "NDVI", "2024-01-01", "2024-12-31"),
    ("Please show the water map for the area in 2025", "NDWI", "2025-01-01", "2025-12-31"),
    ("I need a vegetation map for Jan 2023", "NDVI", "2023-01-01", "2023-01-31"),
    ("Give me NDWI on Feb 29, 2024", "NDWI", "2024-02-29", "2024-02-29"),
    ("Show NBR on 2 Mar 2024", "NBR", "2024-03-02", "2024-03-02"),
    ("Please map the burn area for Apr. 2023", "NBR", "2023-04-01", "2023-04-30"),
    ("Vegetation from May to Jun 2022", "NDVI", "2022-05-01", "2022-06-30"),
    ("Show me NDVI for Jul 15, 2024.", "NDVI", "2024-07-15", "2024-07-15"),
    ("NDWI from Aug 1 to Sep 30 2024", "NDWI", "2024-08-01", "2024-09-30"),
    ("Map NDVI for Sept. 2023 please", "NDVI", "2023-09-01", "2023-09-30"),
    ("Create a water map for Oct 2023", "NDWI", "2023-10-01", "2023-10-31"),
    ("Can I see NDVI for Nov 2024?", "NDVI", "2024-11-01", "2024-11-30"),
    ("I need the burn map for Dec 2024.", "NBR", "2024-12-01", "2024-12-31"),
    ("Son 30 gün için buranın NDWI haritasını göster", "NDWI", "2026-11-26", "2026-12-25"),
    ("Show NDVI for the last 366 days", "NDVI", "2025-12-25", "2026-12-25"),
    ("1 Mart 2023 ile 29 Şubat 2024 arası NDVI", "NDVI", "2023-03-01", "2024-02-29"),
])
def test_dogal_komut(metin, indeks, ilk, son):
    baslangic, bitis = date.fromisoformat(ilk), date.fromisoformat(son)
    assert coz(metin, BUGUN) == Istek(indeks, baslangic, bitis, mod_bul(baslangic, bitis))


@pytest.mark.parametrize("metin", [
    "Show NDVI before 1 January 2022.",
    "15 Temmuz 2024'ten önceki NDVI haritasını çıkar.",
    "Temmuz 2024'ün ilk haftası için NDVI çıkar.",
    "Son 30 gün hariç bu yılın NDWI haritasını göster.",
    "2024 yazının ortasında NDVI nasıldı?",
    "Temmuz 2024 sonunda su haritası çıkar",
    "5 Mayıs 2024'ten önce su haritası lazım",
    "Mart 2024'ten sonra NDVI hesapla",
    "1 Ocak 2023'ten sonraki NDWI",
    "Show water after Aug 2024",
    "Map NBR until 15 Jul 2024",
    "NDVI for 2024 excluding July",
    "2024 yazı hariç NDVI göster",
    "Show the first week of Feb 2024 NDVI",
    "What is the NDWI in the second half of June 2023?",
    "Give me the last three months of 2024 NDVI",
    "2024 yılının son haftasında bitki örtüsü",
    "2024 ortasındaki NDVI değerlerini göster",
    "NDWI için 1 Mayıs 2024 sonrası",
    "2024 Temmuz başlarında NDVI",
    "2024 yazının sonlarında NBR",
    "NDVI 2024-07-xx",
    "NDVI 2024-",
])
def test_belirsiz_sinir(metin):
    with pytest.raises(KomutHatasi, match="Başlangıç ve bitiş"):
        coz(metin, BUGUN)


@pytest.mark.parametrize("metin", [
    "Buranın Temuz-Ağustos 2024 NDVI haritası",
    "Su haritası Temuz ile Ağustos 2024",
    "NDVI 2024 Temmuz ve Agstos",
])
def test_yarim_aralikta_yazim_hatasi(metin):
    with pytest.raises(KomutHatasi, match="demek istediniz"):
        coz(metin, BUGUN)


@pytest.mark.parametrize("metin", [
    "Buranın Temuz 2024 NDVI haritasını çıkar",
    "2024 Temuz için NDVI istiyorum",
    "NDWI haritası Temuz ayı 2024",
    "Show me the vegetation map for Jule 2024",
    "Map water for 15 Ayg 2024",
    "2024'ün yazzındaki su haritası lazım",
    "Yangın için 2024 yılı Agstos haritası",
    "NDVI 2024 yılı için Temuz",
    "NDVI Ocak 2021",
])
def test_tarih_yila_genislemez(metin):
    with pytest.raises(KomutHatasi):
        coz(metin, BUGUN)


@pytest.mark.parametrize("metin", [
    "2024 için NDVI değil su haritası istiyorum.",
    "NDWI yerine bitki örtüsünü göster, 2024 yazı olsun.",
    "Show me vegetation, not NDWI, for July 2024.",
    "I want NBR instead of NDVI for 2024",
    "NDVI degil NBR hesapla 2024 Temmuz için",
])
def test_olumsuzlama(metin):
    with pytest.raises(KomutHatasi, match="istediğiniz konuyu"):
        coz(metin, BUGUN)


@pytest.mark.parametrize("metin", [
    "2024 yılı için MNDWI ile su haritası üret.",
    "Make a vegetation map using SAVI for 2023.",
    "Temmuz 2024 için EVI ile bitki örtüsü hesapla",
    "NDBI ve NDVI istiyorum, 2024 yazı için",
    "Yangın etkisini dNBR ile göster 15 Ağustos 2024",
    "Temmuz 2024 NDVIX bitki örtüsü",
    "mndwi 2024", "nbr2 2024", "xndvi 2024", "ndvix 2024",
])
def test_desteklenmeyen_indeks(metin):
    with pytest.raises(KomutHatasi) as hata:
        coz(metin, BUGUN)
    assert str(hata.value) == "Yalnız NDVI, NBR ve NDWI var."


@pytest.mark.parametrize("metin", [
    "Temmuz 2024 için Landsat NDVI haritası çıkar.",
    "Landsat8 ile su haritası oluştur 2024",
    "Can you show MODIS NDVI for July 2023?",
    "2024 yazında Sentinel-1 ile NDWI hesapla",
    "Sentinel 3 kullanarak 2024 için NDVI üret",
    "Map water using Sentinel-3 for 2024",
])
def test_desteklenmeyen_uydu(metin):
    with pytest.raises(KomutHatasi) as hata:
        coz(metin, BUGUN)
    assert str(hata.value) == "Yalnız Sentinel-2 var."


@pytest.mark.parametrize("metin", [
    "NDVI 2022-01-01 ile 2027-01-01",
    "1 Ocak 2024 ile 1 Ocak 2025 arası su haritası",
    "NDVI için Ocak 2024 - Ocak 2025",
    "Son 367 günün NBR haritasını çıkar",
    "Show water from Jan 1 2026 to Jan 2 2027",
])
def test_uzun_donem(metin):
    with pytest.raises(KomutHatasi) as hata:
        coz(metin, BUGUN)
    assert str(hata.value) == "En çok bir yıllık dönem seçin."


@pytest.mark.parametrize("metin, ilk, son", [
    ("geçen ayki NDVI haritası", date(2026, 11, 1), date(2026, 11, 30)),
    ("dünkü NDVI", date(2026, 12, 24), date(2026, 12, 24)),
    ("geçen yılki NDWI", date(2025, 1, 1), date(2025, 12, 31)),
])
def test_ki_eki(metin, ilk, son):
    istek = coz(metin, date(2026, 12, 25))
    assert (istek.baslangic, istek.bitis) == (ilk, son)


@pytest.mark.parametrize("metin, indeks, ilk, son, mod", [
    ("Harran ovasındaki tarlam bu yaz ne kadar yeşildi?", "NDVI", "2026-06-01", "2026-08-31", MEVSIMLIK),
    ("agustos 2024 yesillik", "NDVI", "2024-08-01", "2024-08-31", AYLIK),
    ("Temmuz 2024 günlük NDVI", "NDVI", "2024-07-01", "2024-07-31", AYLIK),
    ("Temmuz 2024 aylık NDVI", "NDVI", "2024-07-01", "2024-07-31", AYLIK),
    ("2024 aylık NDVI", "NDVI", "2024-01-01", "2024-12-31", YILLIK),
    ("DÜN çekilen görüntüde baraj nasıldı?", "NDWI", "2026-12-24", "2026-12-24", GUNLUK),
    ("Ödevim için bugünkü bitki örtüsünü gösterir misin?", "NDVI", "2026-12-25", "2026-12-25", GUNLUK),
    ("Geçen ay Çukurova'da ekinler nasıldı?", "NDVI", "2026-11-01", "2026-11-30", AYLIK),
    ("Bu ay Konya'da ürün gelişimi nasıl?", "NDVI", "2026-12-01", "2026-12-25", AYLIK),
    ("Geçen yıl tarlamdaki bitki örtüsü nasıldı?", "NDVI", "2025-01-01", "2025-12-31", YILLIK),
    ("Bafra'da bu yıl sulak alanlar ne durumda?", "NDWI", "2026-01-01", "2026-12-25", YILLIK),
    ("Haber için geçen yaz Manavgat'ta yanan alanı göster.", "NBR", "2026-06-01", "2026-08-31", MEVSIMLIK),
    ("Geçen yazki yangın izlerini göster.", "NBR", "2026-06-01", "2026-08-31", MEVSIMLIK),
    ("Son 3 aylık NDVI analizi lazım.", "NDVI", "2026-09-26", "2026-12-25", ARALIK),
    ("Yazın Marmaris'te yangın nerelere yayıldı?", "NBR", "2026-06-01", "2026-08-31", MEVSIMLIK),
    ("Kışın Meriç'teki taşkın alanını çıkar.", "NDWI", "2025-12-01", "2026-02-28", MEVSIMLIK),
    ("Temmuzda göl ne kadar büyüktü acaba?", "NDWI", "2026-07-01", "2026-07-31", AYLIK),
    ("Ağustosun yanık alanlarını işaretler misin?", "NBR", "2026-08-01", "2026-08-31", AYLIK),
    ("Geçen ayın sel haritası habere yetişir mi?", "NDWI", "2026-11-01", "2026-11-30", AYLIK),
    ("Tuz Gölü'nde son 3 ayda su kaldı mı?", "NDWI", "2026-09-26", "2026-12-25", ARALIK),
    ("Son bir yıl boyunca tarlam nasıl gelişti?", "NDVI", "2025-12-26", "2026-12-25", ARALIK),
    ("Son 30 gün Meriç Nehri taşkın haritası", "NDWI", "2026-11-26", "2026-12-25", ARALIK),
    ("2024 yılında Muğla'da yanan ormanlar nerede?", "NBR", "2024-01-01", "2024-12-31", YILLIK),
    ("İzmir için 2024 yangın izlerini getir.", "NBR", "2024-01-01", "2024-12-31", YILLIK),
    ("S2 L2A ile Haziran-Ağustos 2024 NDVI hesapla.", "NDVI", "2024-06-01", "2024-08-31", MEVSIMLIK),
    ("Seçili poligonun 2024-02-01 ile 2024-02-29 NDWI'si", "NDWI", "2024-02-01", "2024-02-29", AYLIK),
    ("1 Ocak - 31 Aralık 2024 NBR ortalaması lazım.", "NBR", "2024-01-01", "2024-12-31", YILLIK),
    ("Aralık 2023 ile Şubat 2024 arasında göl yüzeyi", "NDWI", "2023-12-01", "2024-02-29", MEVSIMLIK),
    ("Map the burned area near Antalya last summer.", "NBR", "2026-06-01", "2026-08-31", MEVSIMLIK),
    ("How green was my field this summer?", "NDVI", "2026-06-01", "2026-08-31", MEVSIMLIK),
    ("Can you show the lake extent for the last 3 months?", "NDWI", "2026-09-26", "2026-12-25", ARALIK),
    ("Show me monthly NDVI for 2024, please.", "NDVI", "2024-01-01", "2024-12-31", YILLIK),
    ("Where was the flooding yesterday?", "NDWI", "2026-12-24", "2026-12-24", GUNLUK),
    ("Map the wetlands this month for my thesis.", "NDWI", "2026-12-01", "2026-12-25", AYLIK),
    ("I need the wildfire map for last year.", "NBR", "2025-01-01", "2025-12-31", YILLIK),
    ("Calculate NDVI for the last 30 days using Sentinel-2.", "NDVI", "2026-11-26", "2026-12-25", ARALIK),
    ("How much water is in the reservoir today?", "NDWI", "2026-12-25", "2026-12-25", GUNLUK),
    ("Map vegetation in this polygon for the last one year.", "NDVI", "2025-12-26", "2026-12-25", ARALIK),
])
def test_cumlede_tarih_ve_indeks(metin, indeks, ilk, son, mod):
    istek = coz(metin, BUGUN)
    assert istek == Istek(indeks, date.fromisoformat(ilk), date.fromisoformat(son), mod)
    assert istek.varsayilan == ()


@pytest.mark.parametrize("metin, indeks", [
    ("Şu tarlamı bir göster bakalım.", "NDVI"),
    ("Tarlamın son durumunu gösterir misin?", "NDVI"),
    ("Yanan tarlaları göster.", "NBR"),
    ("Tarlamdaki su birikintileri nerede?", "NDWI"),
    ("Show me flooding in my field.", "NDWI"),
    ("Ekin gelişimi nasıl gidiyor?", "NDVI"),
    ("urun gelisimini goster", "NDVI"),
    ("Kampüsteki yeşilliği görebilir miyim?", "NDVI"),
    ("Buradaki bitkiler sağlıklı mı?", "NDVI"),
    ("Barajdaki suyu haritada göster.", "NDWI"),
    ("Eymir Gölü ne durumda acaba?", "NDWI"),
    ("Kızılırmak Deltası sulak alan haritası lazım.", "NDWI"),
    ("Sel nereleri etkiledi?", "NDWI"),
    ("Edirne'deki taşkını haber için haritaya dök.", "NDWI"),
    ("YANGIN İZLERİ NEREDE?", "NBR"),
    ("Yanık alanları analiz eder misin?", "NBR"),
    ("Köyümüzde yanan orman ne kadar büyük?", "NBR"),
    ("Could you map the burn scars here?", "NBR"),
    ("How is my crop doing?", "NDVI"),
    ("Show the water surface in the selected area.", "NDWI"),
])
def test_gunluk_dilden_indeks(metin, indeks):
    istek = coz(metin, BUGUN)
    assert istek == Istek(indeks, date(2026, 11, 26), BUGUN, ARALIK)
    assert istek.varsayilan == ("tarih",)


@pytest.mark.parametrize("metin", [
    "göster bakalım", "Şu bölgenin haritasını çıkarır mısın?", "analiz",
    "Hadi hesapla!", "Bana burayı göster.", "Çıkar", "Harita",
    "Please show me this area.", "Can I get a map of the valley?",
])
def test_istek_sozu_yeterli(metin):
    istek = coz(metin, BUGUN)
    assert istek == Istek("NDVI", date(2026, 11, 26), BUGUN, ARALIK)
    assert istek.varsayilan == ("indeks", "tarih")


@pytest.mark.parametrize("metin", [
    "", "  ?! ", "Selam, nasılsın?", "Harran Ovası", "hadi bakalım", "hello there",
])
def test_anlasilamayan_cumle(metin):
    with pytest.raises(KomutHatasi) as hata:
        coz(metin, BUGUN)
    assert str(hata.value) == "Anlaşılamadı. Örneğin “Temmuz 2024 NDVI” yazın."


@pytest.mark.parametrize("metin, beklenen", [
    ("günlük", Istek("NDVI", BUGUN, BUGUN, GUNLUK)),
    ("aylık", Istek("NDVI", date(2026, 11, 1), date(2026, 11, 30), AYLIK)),
    ("mevsimlik", Istek("NDVI", date(2026, 9, 1), date(2026, 11, 30), MEVSIMLIK)),
    ("yıllık", Istek("NDVI", date(2025, 1, 1), date(2025, 12, 31), YILLIK)),
])
def test_yalniz_mod(metin, beklenen):
    istek = coz(metin, BUGUN)
    assert istek == beklenen
    assert istek.varsayilan == ("indeks", "tarih")
    assert istek.tek_gun == (istek.mod == GUNLUK)


@pytest.mark.parametrize("metin, bugun, ilk, son, mod", [
    ("Günlük su haritası lazım.", "2024-02-29", "2024-02-29", "2024-02-29", GUNLUK),
    ("Aylık su yüzeyini hesaplar mısın?", "2025-01-01", "2024-12-01", "2024-12-31", AYLIK),
    ("Mevsimlik NDWI çıkar", "2024-03-01", "2023-12-01", "2024-02-29", MEVSIMLIK),
    ("mevsimlik su", "2025-02-28", "2024-09-01", "2024-11-30", MEVSIMLIK),
    ("YILLIK NDWI", "2025-01-01", "2024-01-01", "2024-12-31", YILLIK),
    ("Show the monthly water map.", "2026-03-05", "2026-02-01", "2026-02-28", AYLIK),
    ("Map seasonal NDWI.", "2026-09-18", "2026-06-01", "2026-08-31", MEVSIMLIK),
    ("Please calculate annual NDWI.", "2025-08-10", "2024-01-01", "2024-12-31", YILLIK),
])
def test_mod_ve_indeks(metin, bugun, ilk, son, mod):
    istek = coz(metin, date.fromisoformat(bugun))
    assert istek == Istek("NDWI", date.fromisoformat(ilk), date.fromisoformat(son), mod)
    assert istek.varsayilan == ("tarih",)


@pytest.mark.parametrize("metin, bugun, ilk, son, mod", [
    ("Bu yaz", "2026-05-31", "2025-06-01", "2025-08-31", MEVSIMLIK),
    ("Bu yaz", "2026-06-01", "2026-06-01", "2026-06-01", MEVSIMLIK),
    ("Geçen yaz", "2026-07-14", "2025-06-01", "2025-08-31", MEVSIMLIK),
    ("Geçen yaz", "2026-09-01", "2026-06-01", "2026-08-31", MEVSIMLIK),
    ("Bu kış", "2024-01-01", "2023-12-01", "2024-01-01", MEVSIMLIK),
    ("Geçen kış", "2024-01-01", "2022-12-01", "2023-02-28", MEVSIMLIK),
    ("Bu ay", "2026-01-01", "2026-01-01", "2026-01-01", AYLIK),
    ("Bu yıl", "2026-01-01", "2026-01-01", "2026-01-01", YILLIK),
    ("Geçen ay", "2024-01-03", "2023-12-01", "2023-12-31", AYLIK),
    ("Son bir yıl", "2024-12-31", "2024-01-01", "2024-12-31", ARALIK),
    ("Son 12 ay", "2024-02-29", "2023-03-01", "2024-02-29", ARALIK),
    ("Son 3 ay", "2024-05-31", "2024-03-01", "2024-05-31", ARALIK),
    ("Son 30 gün", "2026-11-30", "2026-11-01", "2026-11-30", ARALIK),
    ("Haziran-Ağustos 2024", "2024-06-01", "2024-06-01", "2024-06-01", MEVSIMLIK),
    ("1-31 Temmuz 2024", "2024-07-01", "2024-07-01", "2024-07-01", AYLIK),
])
def test_yalniz_tarih(metin, bugun, ilk, son, mod):
    istek = coz(metin, date.fromisoformat(bugun))
    assert istek == Istek("NDVI", date.fromisoformat(ilk), date.fromisoformat(son), mod)
    assert istek.varsayilan == ("indeks",)
    assert not istek.tek_gun


@pytest.mark.parametrize("metin, soz, oneri", [
    ("ndvi temuz", "temuz", "temmuz"),
    ("Temuz 2024", "temuz", "temmuz"),
    ("Agustoss için su haritası", "agustoss", "ağustos"),
    ("Eylüll ayında yangın", "eylüll", "eylül"),
    ("ndiv", "ndiv", "ndvi"),
    ("Göster bakalım, mevsimlk olsun.", "mevsimlk", "mevsimlik"),
    ("İlkbaharr 2024 NBR", "ilkbaharr", "ilkbahar"),
    ("Sonbahr için harita lazım", "sonbahr", "sonbahar"),
    ("2024 Temmuz NDIV çıkar", "ndiv", "ndvi"),
    ("Aylk analiz rica ediyorum.", "aylk", "aylık"),
])
def test_yazim_hatasi_onerisi(metin, soz, oneri):
    with pytest.raises(KomutHatasi) as hata:
        coz(metin, BUGUN)
    assert re.fullmatch(rf"“{soz}” anlaşılamadı\. “{oneri}” m[ıiuü] demek istediniz\?", str(hata.value))


@pytest.mark.parametrize("metin", [
    "Yaza ait NDVI'yi göster.", "Kışlık ekinlerimi göster.", "Ayın evrelerini göster.",
    "Marketin arkasındaki alanı göster.", "Taş ocağım için NDVI hesapla.",
    "Ekinim hazır mı, göster bakalım.", "İnsan etkisini analiz et.",
])
def test_yaygin_sozcukler_yazim_hatasi_sayilmaz(metin):
    assert coz(metin, BUGUN).indeks == "NDVI"


@pytest.mark.parametrize("metin, mesaj", [
    ("2023-2025 yaz", "Birden çok yıl"),
    ("2023 – 2025 yazın NDVI", "Birden çok yıl"),
    ("son 13 ay", "En çok bir yıllık"),
    ("son 2 yıl", "En çok bir yıllık"),
    ("son 0 ay", "sıfırdan büyük"),
    ("NDMI", "Yalnız NDVI, NBR ve NDWI var"),
    ("EVI göster", "Yalnız NDVI, NBR ve NDWI var"),
    ("SAVI", "Yalnız NDVI, NBR ve NDWI var"),
    ("Sentinel-1 göster", "Yalnız Sentinel-2 var"),
    ("Landsat", "Yalnız Sentinel-2 var"),
    ("NDVI ve NDWI", "Birden çok indeks"),
    ("yangın ve su haritası", "Birden çok indeks"),
    ("günlük ve yıllık NDVI", "Tek bir analiz modu"),
])
def test_varsayilanlar_hatayi_ortmez(metin, mesaj):
    with pytest.raises(KomutHatasi, match=mesaj):
        coz(metin, BUGUN)


@pytest.mark.parametrize("ilk, son, mod", [
    ("2024-02-29", "2024-02-29", GUNLUK),
    ("2024-02-01", "2024-02-29", AYLIK),
    ("2024-02-01", "2024-02-28", ARALIK),
    ("2023-12-01", "2024-02-29", MEVSIMLIK),
    ("2024-03-01", "2024-05-31", MEVSIMLIK),
    ("2024-06-01", "2024-08-31", MEVSIMLIK),
    ("2024-09-01", "2024-11-30", MEVSIMLIK),
    ("2024-01-01", "2024-03-31", ARALIK),
    ("2024-06-02", "2024-08-31", ARALIK),
    ("2024-01-01", "2024-12-31", YILLIK),
    ("2023-07-01", "2024-06-30", ARALIK),
])
def test_mod_bul(ilk, son, mod):
    assert mod_bul(date.fromisoformat(ilk), date.fromisoformat(son)) == mod


def test_elle_secim_bugune_kirpilinca_mod_korunur():
    ilk = date(2024, 7, 1)
    istek = istek_kur("NDWI", AYLIK, ilk, date(2024, 7, 31), bugun=ilk)
    assert istek == Istek("NDWI", ilk, ilk, AYLIK)
    assert istek.varsayilan == ()
    assert not istek.tek_gun


def test_varsayilan_esitligi_degistirmez():
    elle = istek_kur("NDVI", AYLIK, date(2024, 7, 1), date(2024, 7, 31))
    metinden = coz("Temmuz 2024", BUGUN)
    assert elle.varsayilan != metinden.varsayilan
    assert elle == metinden
    assert len({elle, metinden}) == 1


@pytest.mark.parametrize("indeks, mod, ilk, son, mesaj", [
    ("EVI", AYLIK, "2024-07-01", "2024-07-31", "Yalnız NDVI"),
    ("NBR", "haftalik", "2024-07-01", "2024-07-07", "Geçersiz"),
    ("NBR", ARALIK, "2024-07-02", "2024-07-01", "Bitiş"),
    ("NDWI", GUNLUK, "2026-12-26", "2026-12-26", "gelecekte"),
    ("NDWI", GUNLUK, "2026-12-20", "2026-12-25", "tek bir gün"),
    ("NDVI", YILLIK, "2021-01-01", "2021-12-31", "2022 öncesi"),
    ("NDVI", ARALIK, "2026-01-01", "2027-01-02", "En çok bir yıllık"),
])
def test_elle_secim_hatalari(indeks, mod, ilk, son, mesaj):
    with pytest.raises(KomutHatasi, match=mesaj):
        istek_kur(indeks, mod, date.fromisoformat(ilk), date.fromisoformat(son), BUGUN)


@pytest.mark.parametrize("metin, indeks, ilk, son, mod", [
    ("ormanlar ne kadar yandı 2025 ağustos", "NBR", date(2025, 8, 1), date(2025, 8, 31), "aylik"),
    ("son bir haftada bitki", "NDVI", date(2026, 12, 19), date(2026, 12, 25), "aralik"),
    ("son 2 hafta ndvi", "NDVI", date(2026, 12, 12), date(2026, 12, 25), "aralik"),
    ("geçen hafta su", "NDWI", date(2026, 12, 14), date(2026, 12, 20), "aralik"),
    ("bu haftaki yeşillik", "NDVI", date(2026, 12, 21), date(2026, 12, 25), "aralik"),
    ("water last week", "NDWI", date(2026, 12, 14), date(2026, 12, 20), "aralik"),
    ("temmuz ağustos 2025 ndvi", "NDVI", date(2025, 7, 1), date(2025, 8, 31), "aralik"),
    ("Temmuz ve Ağustos 2024 NDVI", "NDVI", date(2024, 7, 1), date(2024, 8, 31), "aralik"),
    ("temmuz ve ağustos 2025 ndvi", "NDVI", date(2025, 7, 1), date(2025, 8, 31), "aralik"),
])
def test_hafta_ve_ardisik_aylar(metin, indeks, ilk, son, mod):
    assert coz(metin, date(2026, 12, 25)) == Istek(indeks, ilk, son, mod)


@pytest.mark.parametrize("metin", [
    "temmuz eylül 2025 ndvi", "temmuz 2024 ve ağustos 2025 ndvi", "son 60 hafta ndvi",
])
def test_bitisik_olmayan_aylar_reddedilir(metin):
    with pytest.raises(KomutHatasi):
        coz(metin, date(2026, 12, 25))


def test_karsilastirma_istegi_yol_gosterir():
    with pytest.raises(KomutHatasi, match="kaydırıcıyla"):
        coz("2023 ve 2024 yazını karşılaştır", date(2026, 12, 25))


@pytest.mark.parametrize("metin", [
    "Kış 2026", "Kış 2025-2026", "kış 2025–2026", "kış 2025/2026", "2025-2026 kışı",
    "2025/2026 kış", "2025-2026 kışında", "2025 - 2026 kış ayları", "winter 2025-2026",
])
def test_kisin_iki_yili(metin):
    assert coz(metin, BUGUN) == Istek("NDVI", date(2025, 12, 1), date(2026, 2, 28), MEVSIMLIK)


@pytest.mark.parametrize("metin", [
    "kış 2024-2026", "kış 2026-2025", "yaz 2025-2026", "2025-2026 yazı", "2025-2026 ndvi",
    "kış 2025-2026-01",
])
def test_iki_yil_yalniz_ardisik_kista(metin):
    with pytest.raises(KomutHatasi):
        coz(metin, BUGUN)


# Panelin yazdığı adlar; panelin kendisiyle gidiş-dönüş test_rapor.py'dedir.
@pytest.mark.parametrize("metin, ilk, son, mod", [
    ("NBR, 15 Temmuz 2024", "2024-07-15", "2024-07-15", GUNLUK),
    ("NBR, Aralık 2025", "2025-12-01", "2025-12-31", AYLIK),
    ("NBR, Kış 2025-2026", "2025-12-01", "2026-02-28", MEVSIMLIK),
    ("NBR, Kış 2026-2027", "2026-12-01", "2026-12-25", MEVSIMLIK),
    ("NBR, Yaz 2024", "2024-06-01", "2024-08-31", MEVSIMLIK),
    ("NBR, 2024", "2024-01-01", "2024-12-31", YILLIK),
    ("NBR, 3-15 Temmuz 2024", "2024-07-03", "2024-07-15", ARALIK),
    ("NBR, 5 Aralık 2025 – 7 Ocak 2026", "2025-12-05", "2026-01-07", ARALIK),
])
def test_yazilan_ad_geri_okunur(metin, ilk, son, mod):
    assert coz(metin, BUGUN) == Istek("NBR", date.fromisoformat(ilk), date.fromisoformat(son), mod)


@pytest.mark.parametrize("metin, bugun, ilk, son", [
    ("kış ndvi", "2026-12-31", "2025-12-01", "2026-02-28"),
    ("kış ndvi", "2027-01-01", "2026-12-01", "2027-01-01"),
    ("yaz ndvi", "2026-06-20", "2025-06-01", "2025-08-31"),
    ("yaz ndvi", "2026-07-02", "2026-06-01", "2026-07-02"),
    ("bu yaz ndvi", "2026-06-20", "2026-06-01", "2026-06-20"),
])
def test_yilsiz_mevsim_yeni_basladiysa_onceki(metin, bugun, ilk, son):
    istek = coz(metin, date.fromisoformat(bugun))
    assert (istek.baslangic.isoformat(), istek.bitis.isoformat()) == (ilk, son)


@pytest.mark.parametrize("metin, bugun, ilk, son, mod", [
    ("geçen sene bu zaman ndvi", "2026-12-25", "2025-11-26", "2025-12-25", ARALIK),
    ("Geçen sene bu zamanlar nasıldı", "2026-12-25", "2025-11-26", "2025-12-25", ARALIK),
    ("geçen yıl bu zaman", "2026-12-25", "2025-11-26", "2025-12-25", ARALIK),
    ("geçen yılın bu zamanı", "2026-12-25", "2025-11-26", "2025-12-25", ARALIK),
    ("same time last year", "2024-02-29", "2023-01-30", "2023-02-28", ARALIK),
    ("geçen yılın yazında", "2026-12-25", "2025-06-01", "2025-08-31", MEVSIMLIK),
    ("geçen sene kış", "2026-12-25", "2024-12-01", "2025-02-28", MEVSIMLIK),
    ("geçen yılki temmuz", "2026-12-25", "2025-07-01", "2025-07-31", AYLIK),
    ("geçen yıl 15 temmuz", "2026-12-25", "2025-07-15", "2025-07-15", GUNLUK),
    ("geçen yıl haziran ile ağustos arası", "2026-12-25", "2025-06-01", "2025-08-31", MEVSIMLIK),
    ("bu yıl mart", "2026-12-25", "2026-03-01", "2026-03-31", AYLIK),
    ("summer of last year", "2026-12-25", "2025-06-01", "2025-08-31", MEVSIMLIK),
    ("last year july", "2026-12-25", "2025-07-01", "2025-07-31", AYLIK),
    ("geçen yıl bu ay", "2026-12-25", "2025-12-01", "2025-12-31", AYLIK),
    ("geçen sene bu ayki ndvi", "2026-02-10", "2025-02-01", "2025-02-28", AYLIK),
    ("geçen yılın aynı ayı", "2026-12-25", "2025-12-01", "2025-12-31", AYLIK),
    ("geçen sene", "2026-12-25", "2025-01-01", "2025-12-31", YILLIK),
    ("geçen seneki ndvi", "2026-12-25", "2025-01-01", "2025-12-31", YILLIK),
    ("2024 senesinde ndvi", "2026-12-25", "2024-01-01", "2024-12-31", YILLIK),
])
def test_gecen_yil_bu_zaman(metin, bugun, ilk, son, mod):
    istek = coz(metin, date.fromisoformat(bugun))
    assert istek == Istek("NDVI", date.fromisoformat(ilk), date.fromisoformat(son), mod)
    assert "tarih" not in istek.varsayilan


@pytest.mark.parametrize("metin", ["yesilik", "yeşilik", "yeşiliği göster", "yesillik", "yeşlik", "yeşilliği"])
def test_yesillik_yazim_hatalari(metin):
    istek = coz(metin + " temmuz 2024", BUGUN)
    assert istek.indeks == "NDVI" and istek.varsayilan == ()


@pytest.mark.parametrize("metin, indeks, varsayilan", [
    ("susuz mu", "NDVI", ("indeks", "kuraklik", "tarih")),
    ("Temmuz 2024 susuzluk", "NDVI", ("indeks", "kuraklik")),
    ("kurak yerler temmuz 2024", "NDVI", ("indeks", "kuraklik")),
    ("2024 yazında kuraklık", "NDVI", ("indeks", "kuraklik")),
    ("tarlam temmuz 2024 susuz kaldı mı", "NDVI", ("indeks", "kuraklik")),
    ("2024 kuraklık ndwi", "NDWI", ()),
    ("2024 kuraklıkta göl", "NDWI", ()),
    ("2024 ndvi kuraklık", "NDVI", ()),
])
def test_kuraklik_su_haritasi_degil(metin, indeks, varsayilan):
    istek = coz(metin, BUGUN)
    assert (istek.indeks, istek.varsayilan) == (indeks, varsayilan)


@pytest.mark.parametrize("metin", [
    "gelecek yaz yeşillik", "önümüzdeki yaz nasıl olacak", "seneye yaz ndvi", "gelecek ay su", "next summer ndvi",
])
def test_gelecek_donem(metin):
    with pytest.raises(KomutHatasi, match="gelecekte"):
        coz(metin, date(2026, 12, 25))


@pytest.mark.parametrize("metin", [
    "mayıs ile haziran 2025 arasındaki fark", "Mayıs 2025 ile Haziran 2025 karşılaştır", "2024 ve 2025 haziranı karşılaştır",
])
def test_fark_tek_harita_sanilmaz(metin):
    with pytest.raises(KomutHatasi, match="ayrı analiz"):
        coz(metin, date(2026, 12, 25))


@pytest.mark.parametrize("cumle, oneri", [
    ("2024 yzında su nerede", "“yazında” mı"), ("2024 yazıdna su", "“yazında” mı"),
    ("2024 yaazında su", "“yazında” mı"), ("2024 kşında yeşillik", "“kışında” mı"),
    ("2024 bahrda yeşillik", "“baharda” mı"), ("2024 yzda su", "“yazda” mı"),
    ("2024 gzünde su", "“güzünde” mi"), ("2024 temuz su", "“temmuz” mu"),
])
def test_yanlis_yazilan_mevsim_butun_yila_donmez(cumle, oneri):
    with pytest.raises(KomutHatasi, match=oneri):
        coz(cumle, BUGUN)


@pytest.mark.parametrize("yer", ["yanında", "yakında", "kısmında", "kıyısında", "yayında", "yılında"])
def test_mevsime_benzeyen_gercek_sozcuk_yanlis_sayilmaz(yer):
    assert coz(f"2024 {yer} su", BUGUN).mod == YILLIK


def test_uyarida_sozcuk_yazildigi_gibi_gorunur():
    with pytest.raises(KomutHatasi, match="“yzında” anlaşılamadı"):
        coz("2024 yzında su nerede", BUGUN)
    with pytest.raises(KomutHatasi, match="“kşında” anlaşılamadı"):
        coz("2024 Kşında yeşillik", BUGUN)


@pytest.mark.parametrize("metin, soz", [
    ("Ağustos 2025 nem", "nem"), ("Temmuz 2024 toprak nemini göster", "nemini"),
    ("2024 yazı sıcaklık haritası", "sıcaklık"), ("yağış 2023", "yağış"), ("kar haritası Ocak 2024", "kar"),
    ("July 2024 temperature map", "temperature"), ("Hava kirliliği Mayıs 2024", "kirliliği"),
])
def test_olculemeyen_istek_yesillige_donmez(metin, soz):
    with pytest.raises(KomutHatasi) as hata:
        coz(metin, date(2026, 12, 25))
    assert str(hata.value) == f"“{soz}” haritası yok. Yeşillik, su veya yangın izi yazın."


@pytest.mark.parametrize("metin, indeks", [
    ("nemli tarladaki bitki Temmuz 2024", "NDVI"), ("sıcak ovada Temmuz 2024 NDWI", "NDWI"),
    ("Nemrut haritası Temmuz 2024", "NDVI"), ("Karlıova Temmuz 2024 haritasını çıkar", "NDVI"),
    ("Isparta Temmuz 2024", "NDVI"), ("Temmuz 2024 kuraklık", "NDVI"),
])
def test_olculemez_sozcukler_baska_istekleri_bozmaz(metin, indeks):
    assert coz(metin, date(2026, 12, 25)).indeks == indeks


@pytest.mark.parametrize("metin, indeks, ilk, son", [
    ("evvelki yıl mayısta orman yangını", "NBR", date(2024, 5, 1), date(2024, 5, 31)),
    ("evvelsi yıl temmuz su", "NDWI", date(2024, 7, 1), date(2024, 7, 31)),
    ("geçtiğimiz yıl yeşillik", "NDVI", date(2025, 1, 1), date(2025, 12, 31)),
    ("geçtiğimiz ay su", "NDWI", date(2026, 11, 1), date(2026, 11, 30)),
    ("29 Temmuz 2023'ten 20 Ağustos 2023'e kadar yangın", "NBR", date(2023, 7, 29), date(2023, 8, 20)),
    ("01.06.2023'ten 15.07.2023'e kadar su", "NDWI", date(2023, 6, 1), date(2023, 7, 15)),
    ("hazirandan ağustosa kadar yeşillik", "NDVI", date(2026, 6, 1), date(2026, 8, 31)),
    ("ağustos 2025 deniz", "NDWI", date(2025, 8, 1), date(2025, 8, 31)),
    ("deniz kenarındaki yeşillik temmuz 2024", "NDVI", date(2024, 7, 1), date(2024, 7, 31)),
    ("yıllık temmuz 2024 ile ağustos 2024 ndvi".replace("yıllık ", ""), "NDVI", date(2024, 7, 1), date(2024, 8, 31)),
])
def test_gunluk_dil(metin, indeks, ilk, son):
    istek = coz(metin, date(2026, 12, 25))
    assert (istek.indeks, istek.baslangic, istek.bitis) == (indeks, ilk, son)


@pytest.mark.parametrize("metin", [
    "evvelki yaz yeşillik", "evvelki gün ndvi", "öbür yıl su", "öteki yaz su", "her yaz yeşillik",
    "o yıl su", "bayramda yeşillik", "yılbaşında yeşillik", "geçen pazartesi yeşillik", "eskiden yeşillik",
    "'24 temmuz su", "yazları su", "bıldır yeşillik",
])
def test_cozulemeyen_zaman_sozu_atlanmaz(metin):
    with pytest.raises(KomutHatasi, match="Dönem belirsiz"):
        coz(metin, date(2026, 12, 25))


@pytest.mark.parametrize("metin, dogru", [("bu yaz yangn olmuş mu", "yangın"), ("barj temmuz 2024", "baraj")])
def test_konu_yazim_hatasi(metin, dogru):
    with pytest.raises(KomutHatasi, match=dogru):
        coz(metin, date(2026, 12, 25))


def _uc(yazi, son):
    p = [int(x) for x in yazi.split("-")]
    if len(p) == 3:
        return date(*p)
    return min(BUGUN_25, _ay_sonu(*p)) if son else date(p[0], p[1], 1)


def _uyar(istek, donem):
    gun = (BUGUN_25 - istek.baslangic).days
    if donem == "D30":
        return "tarih" in istek.varsayilan and abs((istek.bitis - istek.baslangic).days - 29) <= 1
    if donem[0] == "R":
        n = int(donem[1:])
        return istek.bitis == BUGUN_25 and abs(gun - n) <= (4 if n > 60 else 1)
    kesin = donem[0] == "="  # bilinçli varsayılan: tarih yazılmamış olabilir
    ilk, _, son = donem.lstrip("=").partition("..")
    return (istek.baslangic, istek.bitis) == (_uc(ilk, False), _uc(son or ilk, True)) and (kesin or "tarih" not in istek.varsayilan)


BUGUN_25 = date(2026, 12, 25)
CUMLELER = [s.split("|") for s in (Path(__file__).with_name("cumleler.txt")).read_text(encoding="utf-8").splitlines()
            if s and not s.startswith("#")]


@pytest.mark.parametrize("metin, konu, donem", CUMLELER)
def test_gunluk_cumleler(metin, konu, donem):
    donemler = donem.split("/")
    try:
        istek = coz(metin, BUGUN_25)
    except KomutHatasi:
        assert "H" in donemler
        return
    ad = "n" if "indeks" in istek.varsayilan else {"NDVI": "N", "NDWI": "S", "NBR": "B"}[istek.indeks]
    assert ad in konu, istek
    assert any(d != "H" and _uyar(istek, d) for d in donemler), istek


@pytest.mark.parametrize("metin, atlanan", [
    ("Konya 2025 yeşillik", ("Konya",)), ("İçmeler ağu 2025 su", ("İçmeler",)), ("temmuz 2024 yeşillik", ()), ("fıstıklı temmuz 2024 su", ("fıstıklı",)),
    ("temmuz 2024 için bitki haritası göster", ()), ("2025 yılında yanan yerler", ()),
])
def test_atlanan_soz_soylenir(metin, atlanan):
    assert coz(metin, BUGUN_25).atlanan == atlanan
