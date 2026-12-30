"""İndeks sonuçlarını tek tablo veya tek sayfalık harita olarak dışa aktarır."""

import csv
import io
import math
import os
from calendar import monthrange
from contextlib import contextmanager

from qgis.PyQt.QtCore import QIODevice, QMarginsF, QPointF, QRectF, QSaveFile, Qt
from qgis.PyQt.QtGui import (
    QColor, QFont, QImage, QLinearGradient, QPageLayout, QPageSize, QPainter, QPdfWriter,
    QPolygonF,
)
from qgis.core import (
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsDistanceArea, QgsFeature,
    QgsFillSymbol, QgsGeometry, QgsLayoutExporter, QgsLayoutItemMap, QgsLayoutPoint,
    QgsLayoutSize, QgsPointXY, QgsPrintLayout, QgsProject, QgsSimpleFillSymbolLayer,
    QgsSingleBandPseudoColorRenderer, QgsVectorLayer,
)

from . import grafik, stil
from .panel import INDEKS_ANLAMI, INDEKS_NOTU, YANGIN_NOTU, alan_yaz, donem_yaz, tarih_yaz


class YazmaHatasi(Exception):
    """Doğrudan kullanıcıya gösterilecek çıktı hatası."""


TUTARSIZLIK = "25 Ocak - 12 Mart 2022 görüntülerinin bir bölümü kullanılmadı: kaynaktaki kayıtları tutarsız."
_HATA = "Dosya yazılamadı. Açık dosyayı kapatın, klasör iznini ve boş alanı kontrol edin."


@contextmanager
def _dosya(yol):
    # QSaveFile ancak bütün yazmalar başarılıysa hedefi atomik olarak değiştirir.
    yol = os.fspath(yol)
    dosya = QSaveFile(yol)
    kilit = None
    try:
        if os.path.exists(yol):
            if not os.path.isfile(yol) or not os.access(yol, os.W_OK):
                raise YazmaHatasi(_HATA)
            if os.name == "posix":
                import fcntl
                kilit = open(yol, "rb")
                fcntl.flock(kilit, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not dosya.open(QIODevice.OpenModeFlag.WriteOnly):
            raise YazmaHatasi(_HATA)
        yield dosya
        if not dosya.commit():
            raise YazmaHatasi(_HATA)
    except OSError as hata:
        raise YazmaHatasi(_HATA) from hata
    finally:
        if dosya.isOpen():
            dosya.cancelWriting()
            dosya.commit()  # İptal edilen geçici dosyayı nesnenin silinmesini beklemeden kaldır.
        if kilit:
            kilit.close()


def _png(dosya, resim):
    if not resim.save(dosya, "PNG"):
        raise YazmaHatasi(_HATA)


def _sayi(sayi, basamak=3):
    if sayi is None:
        return ""
    return f"{sayi:.{basamak}f}".replace(".", ",")


def su_yaz(sonuc, hektar):
    """"28,3 km² (geçerli alanın %56,6'sı, NDWI > 0)"; NDWI dışında boş."""
    if sonuc.su_yuzde is None:
        return ""
    yuzde = _sayi(sonuc.su_yuzde, 1)
    ek = "ı i si ü ü i sı si i u".split()[int(yuzde[-1])]
    alan = alan_yaz(hektar * sonuc.gecerli_yuzde / 100 * sonuc.su_yuzde / 100)
    return f"{alan} (geçerli alanın %{yuzde}'{ek}, NDWI > 0)"


def csv_yaz(yol, istek, sonuc, hektar, sinir=None):
    """sinir: WGS84 QgsGeometry; verilmezse merkez sütunları boş kalır."""
    metin = io.StringIO(newline="")
    tablo = csv.writer(metin, delimiter=";")
    su = sonuc.su_yuzde is not None  # NDWI > 0 olan yer
    tablo.writerow(("tur", "baslangic", "bitis", "ortanca", "ortalama", "std", "p10",
                    "p90", "gecerli_yuzde", "gun_sayisi", "indeks", "alan_km2",
                    "merkez_enlem", "merkez_boylam", "kaynak", "grafikte",
                    *(["su_alani_km2", "su_yuzde"] if su else [])))
    merkez = sinir.centroid().asPoint() if sinir is not None else None
    ortak = (istek.indeks, _sayi(hektar / 100, 4), _sayi(merkez and merkez.y(), 5),
             _sayi(merkez and merkez.x(), 5), "Sentinel-2 L2A, Earth Search")

    def satir(tur, ilk, son, ozet, yuzde, adet):
        grafikte = ("evet" if grafik.cizilir(ozet) else "hayir") if tur == "gun" else ""
        ek = []
        if su:
            km2 = hektar / 100 * sonuc.gecerli_yuzde / 100 * sonuc.su_yuzde / 100
            ek = [_sayi(km2, 4), _sayi(sonuc.su_yuzde, 2)] if tur == "harita" else ["", ""]
        sayilar = (ozet.ortanca, ozet.ortalama, getattr(ozet, "std", None),
                   ozet.p10, ozet.p90, yuzde)
        tablo.writerow([tur, ilk, son, *(_sayi(d, 6) for d in sayilar), adet,
                        *ortak, grafikte, *ek])

    ilk, son = istek.baslangic, istek.bitis
    if istek.tek_gun and sonuc.tarihler:
        ilk = son = sonuc.tarihler[0]
    satir("harita", ilk, son, sonuc.ozet, sonuc.gecerli_yuzde, len(sonuc.tarihler))
    # Tek aylık analizde ay satırı harita satırının aynısı olurdu.
    for a in sonuc.aylar if len(sonuc.aylar) > 1 or istek.mod in ("mevsimlik", "yillik") else ():
        son_gun = monthrange(a.ay.year, a.ay.month)[1]
        satir("ay", max(ilk, a.ay), min(son, a.ay.replace(day=son_gun)),
              a, a.gecerli_yuzde, a.gun_sayisi)
    for g in sonuc.gunler:
        satir("gun", g.tarih, g.tarih, g, g.gecerli_yuzde, 1)
    veri = metin.getvalue().encode("utf-8-sig")
    with _dosya(yol) as dosya:
        if dosya.write(veri) != len(veri):
            raise YazmaHatasi(_HATA)


def _haritalar(p, harita, uydu, sinir, indeks):
    """Geçici projenin yerleşimini çiz, ölçek ve lejant bilgilerini al."""
    proje = QgsProject()
    crs = harita.crs()
    proje.setCrs(crs)
    donusum = QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:4326"), crs, proje)
    alan = QgsGeometry(sinir)
    alan.transform(donusum)
    kapsam = alan.boundingBox()
    kapsam.scale(1.08)
    cizgi = QgsVectorLayer("MultiPolygon", "Sınır", "memory")
    cizgi.setCrs(crs)
    oge = QgsFeature()
    oge.setGeometry(alan)
    cizgi.dataProvider().addFeatures([oge])
    cizgi.updateExtents()
    cizgi.renderer().setSymbol(QgsFillSymbol.createSimple({
        "style": "no", "outline_color": "#ffffff", "outline_width": "1.1",
    }))
    # Beyaz dış hat, koyu tarlaların üstünde de çerçeveyi seçtirir.
    cizgi.renderer().symbol().appendSymbolLayer(QgsSimpleFillSymbolLayer.create({
        "style": "no", "outline_color": "#183343", "outline_width": "0.55",
    }))
    proje.addMapLayer(cizgi)

    sayfa = QgsPrintLayout(proje)
    sayfa.initializeDefaults()
    sayfa.pageCollection().pages()[0].setPageSize(QgsLayoutSize(210, 297))
    sayfa.renderContext().setDpi(p.device().logicalDpiX())

    def ekle(kaynak, x, en, indeksli):
        kopya = kaynak.clone()
        if not kopya or not kopya.isValid():
            raise YazmaHatasi("Harita katmanı okunamadı.")
        if indeksli and not isinstance(kopya.renderer(), QgsSingleBandPseudoColorRenderer):
            stil.uygula(kopya, indeks)
        kopya.setOpacity(1.)
        kopya.setScaleBasedVisibility(False)
        kopya.renderer().setOpacity(1.)
        proje.addMapLayer(kopya)
        kutu = QgsLayoutItemMap(sayfa)
        sayfa.addLayoutItem(kutu)
        kutu.attemptResize(QgsLayoutSize(en, 88))
        kutu.attemptMove(QgsLayoutPoint(x, 35))
        kutu.setCrs(crs)
        kutu.setLayers([cizgi, kopya])
        kutu.setBackgroundColor(QColor("#f2f5f5"))
        kutu.setBackgroundEnabled(True)
        kutu.zoomToExtent(kapsam)
        return kutu.extent(), kopya

    en = 90 if uydu is not None else 186
    cerceve, kopya = ekle(harita, 12, en, True)
    duraklar = kopya.renderer().shader().rasterShaderFunction().colorRampItemList()
    if uydu is not None:
        ekle(uydu, 108, 90, False)
    p.save()
    QgsLayoutExporter(sayfa).renderPage(p, 0)
    p.restore()

    olcu = QgsDistanceArea()
    olcu.setSourceCrs(crs, proje.transformContext())
    olcu.setEllipsoid("WGS84")
    y = cerceve.center().y()
    metre = olcu.measureLine(QgsPointXY(cerceve.xMinimum(), y), QgsPointXY(cerceve.xMaximum(), y))
    merkez = sinir.centroid().asPoint()
    a = donusum.transform(merkez)
    b = donusum.transform(merkez.x(), merkez.y() + .0001)
    kuzey = math.degrees(math.atan2(b.x() - a.x(), b.y() - a.y()))
    return metre / (10 * en), kuzey, duraklar


_ANA = QColor("#183343")
_IKINCI = QColor("#435e6b")
_VURGU = QColor("#006d65")
_CIZGI = QColor("#c9d6d8")
_ORTA = Qt.AlignmentFlag.AlignCenter
_SOL = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
_SAG = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


def _yaz(p, x, y, en, metin, boy=32, kalin=False, renk=_ANA, hiza=_SOL):
    font = p.font()
    font.setPixelSize(boy)
    font.setBold(kalin)
    p.setFont(font)
    p.setPen(renk)
    metin = p.fontMetrics().elidedText(metin, Qt.TextElideMode.ElideRight, en - 2)
    p.drawText(QRectF(x, y - boy, en, 2 * boy), hiza, metin)


def _lejant(p, oran, kuzey, duraklar):
    alt, ust = duraklar[0].value, duraklar[-1].value
    rampa = QLinearGradient(0, 0, 1060, 0)
    for d in duraklar:
        oran_d = (d.value - alt) / (ust - alt)
        rampa.setColorAt(oran_d, d.color)
    # Bir öncekine çok yakın durağın yazısı üst üste binerdi; rengi yine şeritte.
    duraklar = [d for i, d in enumerate(duraklar)
                if not i or (d.value - duraklar[i - 1].value) / (ust - alt) > .06]
    for d in duraklar:
        oran_d = (d.value - alt) / (ust - alt)
        _yaz(p, 120 + 1060 * oran_d, 1318, 120, _sayi(d.value, 1), 29, hiza=_ORTA)
    # Sınıf sözü katmanın kendi lejantından gelir: "-0,2  Çıplak/yanmış olabilir".
    font = p.font()
    font.setPixelSize(22)
    font.setBold(False)
    p.setFont(font)
    p.setPen(_IKINCI)
    yerler = [180 + 1060 * (d.value - alt) / (ust - alt) for d in duraklar]
    for i, d in enumerate(duraklar):
        yakin = min(abs(yerler[i] - x) for j, x in enumerate(yerler) if j != i)
        en = min(yakin, 220) - 4
        p.drawText(QRectF(yerler[i] - en / 2, 1342, en, 60),
                   Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop
                   | Qt.TextFlag.TextWordWrap, d.label.partition("  ")[2])
    # Resim olarak: macOS Önizleme, PDF'teki geçişli dolguyu çizmiyor.
    serit = QImage(1060, 23, QImage.Format.Format_RGB32)
    boya = QPainter(serit)
    boya.fillRect(serit.rect(), rampa)
    boya.end()
    p.drawImage(QRectF(180, 1266, 1060, 23), serit)

    hedef = 355 * oran
    birim = 10 ** math.floor(math.log10(hedef))
    metre = max(k * birim for k in (1, 2, 5) if k * birim <= hedef)
    uzunluk = metre / oran
    etiket = f"{metre / 1000:g} km" if metre >= 1000 else f"{metre:g} m"
    x = 1550 - uzunluk / 2
    p.fillRect(QRectF(x, 1272, uzunluk, 15), _ANA)
    p.fillRect(QRectF(x + uzunluk / 2, 1275, uzunluk / 2 - 3, 9), QColor("white"))
    _yaz(p, 1360, 1325, 380, etiket.replace(".", ","), 29, hiza=_ORTA)

    p.save()
    p.translate(1910, 1302)
    p.rotate(kuzey)
    _yaz(p, -30, -34, 60, "K", 29, True, hiza=_ORTA)
    p.setBrush(_ANA)
    p.drawPolygon(QPolygonF([QPointF(0, -10), QPointF(22, 46),
                             QPointF(0, 33), QPointF(-22, 46)]))
    p.restore()


def _ozet(p, istek, sonuc, hektar):
    o = sonuc.ozet
    _yaz(p, 120, 2135, 1860, "Harita özeti", 40, True)
    satirlar = [
        ("Ortanca", _sayi(o.ortanca), "Kullanılan gün", str(len(sonuc.tarihler))),
        ("Ortalama", _sayi(o.ortalama), "Geçerli alan", "%" + _sayi(sonuc.gecerli_yuzde, 1)),
        ("%10–%90 aralığı", f"{_sayi(o.p10)} – {_sayi(o.p90)}", "Standart sapma", _sayi(o.std)),
    ]
    for i, (ad, deger, ad2, deger2) in enumerate(satirlar):
        y = 2213 + 72 * i
        p.fillRect(QRectF(120, y - 36, 1860, 2), _CIZGI)
        for x, etiket, metin in ((120, ad, deger), (1090, ad2, deger2)):
            _yaz(p, x, y, 470, etiket, renk=_IKINCI)
            _yaz(p, x + 470, y, 420, metin, kalin=True, hiza=_SAG)
    p.fillRect(QRectF(120, 2393, 1860, 2), _CIZGI)
    y = 2438
    su = su_yaz(sonuc, hektar)
    if su:
        _yaz(p, 120, y, 1860, "Su olabilecek alan: " + su, 32, True)
        y += 54
    if istek.indeks != "NDWI":
        metin = "Alanda deniz veya göl varsa özet sayılara dahildir."
        if istek.indeks == "NBR" and not istek.tek_gun:
            metin += " " + YANGIN_NOTU
        _yaz(p, 120, y, 1860, metin, 30)
        y += 54
    if istek.mod in ("mevsimlik", "yillik"):
        eksik = ", ".join(f"{ay:%m.%Y}" for ay in sonuc.eksik_aylar) or "Yok"
        _yaz(p, 120, y, 1860, "Eksik aylar: " + eksik, 30)
        y += 54
    if sonuc.tutarsizlik:
        _yaz(p, 120, y, 1860, TUTARSIZLIK, 30)
        y += 54
    _yaz(p, 120, y, 1860, _yontem(istek), 30)


def _yontem(istek):
    if istek.tek_gun:
        return "Alanı en az %90 kapsayan görüntülerden istenen güne en yakın olanı (±15 gün) kullanıldı."
    if istek.mod in ("mevsimlik", "yillik"):
        return "Ayların en az yarısında veri olan pikseller için aylık ortancaların eşit ağırlıklı ortalaması alındı."
    donem = "Ay" if istek.mod == "aylik" else "Tarih aralığı"
    return donem + " içindeki uygun günlerin her piksel için ortanca değeri alındı."


def _sayfa(aygit, istek, sonuc, hektar, harita, uydu, sinir):
    p = QPainter(aygit)
    if not p.isActive():
        raise YazmaHatasi(_HATA)
    try:
        oran, kuzey, duraklar = _haritalar(p, harita, uydu, sinir, istek.indeks)
        # Sayfa koordinatları 0,1 mm. Grafik ve yazılar PDF'de vektör kalır.
        p.scale(aygit.width() / 2100, aygit.height() / 2970)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setFont(QFont("Arial"))
        gun = sonuc.tarihler[0] if istek.tek_gun and sonuc.tarihler else None
        anlam = INDEKS_ANLAMI.get(istek.indeks, "indeks")
        baslik = (f"{anlam[0].upper()}{anlam[1:]} ({istek.indeks}) – "
                  f"{tarih_yaz(gun) if gun else donem_yaz(istek)}")
        # İki tarihli başlık ancak küçük yazıyla sığar.
        _yaz(p, 120, 133, 1860, baslik, 54 if istek.mod == "aralik" else 66, True)
        merkez = sinir.centroid().asPoint()
        konum = (f"{_sayi(abs(merkez.y()), 5)}° {'K' if merkez.y() >= 0 else 'G'}, "
                 f"{_sayi(abs(merkez.x()), 5)}° {'D' if merkez.x() >= 0 else 'B'}")
        alt_baslik = f"{alan_yaz(hektar)}, merkez {konum} (WGS84)"
        if gun and gun != istek.baslangic:
            alt_baslik += f". İstenen gün: {tarih_yaz(istek.baslangic)}"
        _yaz(p, 120, 216, 1860, alt_baslik, 32, renk=_IKINCI)
        _yaz(p, 120, 305, 900, "İndeks haritası", 34, True, _VURGU)
        if uydu is not None:
            ad = "Uydu görüntüsü"
            if sonuc.uydu_gunu:
                ad += ", " + tarih_yaz(sonuc.uydu_gunu)
            _yaz(p, 1080, 305, 900, ad, 34, True, _VURGU)
        _lejant(p, oran, kuzey, duraklar)
        _yaz(p, 120, 1428, 1860, INDEKS_NOTU.get(istek.indeks, ""), 30)
        p.fillRect(QRectF(120, 1466, 1860, 2), _CIZGI)
        grafik.ciz(p, QRectF(85, 1480, 1930, 608), istek, sonuc, QColor("white"), _ANA)
        _ozet(p, istek, sonuc, hektar)
        p.fillRect(QRectF(120, 2670, 1860, 2), _CIZGI)
        tarihler = sonuc.tarihler or (istek.baslangic, istek.bitis)
        yil = "–".join(str(y) for y in sorted({t.year for t in tarihler}))
        kaynak = f"Contains modified Copernicus Sentinel data {yil}; Element 84 Earth Search"
        _yaz(p, 120, 2745, 1860, kaynak, 29, renk=_IKINCI)
        _yaz(p, 120, 2820, 1860, "Arazide doğrulanmadı.", 30, True)
    finally:
        p.end()


def pdf_yaz(yol, istek, sonuc, hektar, harita, uydu, sinir):
    with _dosya(yol) as dosya:
        pdf = QPdfWriter(dosya)
        pdf.setResolution(300)
        pdf.setPageLayout(QPageLayout(QPageSize(QPageSize.PageSizeId.A4),
                                      QPageLayout.Orientation.Portrait, QMarginsF()))
        _sayfa(pdf, istek, sonuc, hektar, harita, uydu, sinir)
        del pdf


def png_yaz(yol, istek, sonuc, hektar, harita, uydu, sinir):
    with _dosya(yol) as dosya:
        ppm = round(200 / .0254)
        resim = QImage(round(.210 * ppm), round(.297 * ppm), QImage.Format.Format_RGB32)
        resim.setDotsPerMeterX(ppm)
        resim.setDotsPerMeterY(ppm)
        resim.fill(QColor("white"))
        _sayfa(resim, istek, sonuc, hektar, harita, uydu, sinir)
        _png(dosya, resim)
