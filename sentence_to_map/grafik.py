"""Panel, rapor ve PNG için aynı indeks grafiği."""

import math
from datetime import timedelta

from qgis.PyQt.QtCore import QPointF, QRectF, QSize, Qt
from qgis.PyQt.QtGui import QColor, QImage, QPainter, QPen
from qgis.PyQt.QtWidgets import QToolTip, QWidget


EN_AZ_ALAN = 50  # bir günün çizilmesi için görülmesi gereken alan, yüzde
TAM_ALAN = 80  # bunun altında gün içi boş noktayla çizilir: orta değer alanın bir bölümünündür
_KISA_AD = {"NDVI": "Yeşillik", "NBR": "Yangın izi", "NDWI": "Su"}


def cizilir(gun):
    return gun.gecerli_yuzde >= EN_AZ_ALAN


def _baslik(istek, buyuk):
    ad = f"{_KISA_AD.get(istek.indeks, 'İndeks')} ({istek.indeks})"
    if istek.tek_gun:
        return f"{ad}: değerlerin alandaki payı" if buyuk else f"{ad}, alandaki payı"
    return f"{ad}, gün gün" + (": alanın orta değeri" if buyuk else "")


def _not(istek, sonuc, kisa=False):
    """Çizilmeyen günleri söyleyen cümle; yoksa boş."""
    adet = 0 if istek.tek_gun else sum(not cizilir(g) for g in sonuc.gunler)
    if not adet:
        return ""
    return f"{'Az' if kisa else 'Alanın yarısından azı'} görülen {adet} gün çizilmedi."


def _sayi(x, basamak=2):
    return f"{x:.{basamak}f}".replace(".", ",")


def _eksen(alt, ust, adet):
    # Yakın değerler için de etiketler birbirinden farklı kalsın.
    hedef = max(ust - alt, 0.02) / adet
    birim = 10 ** math.floor(math.log10(hedef))
    adim = next(k * birim for k in (1, 2, 2.5, 5, 10) if k * birim >= hedef)
    ilk, son = math.floor(alt / adim), math.ceil(ust / adim)
    if son - ilk < 2:
        ilk -= 1
        son += 1
    return [i * adim for i in range(ilk, son + 1)]


def _ay_ortasi(ay, istek):
    sonraki = (ay + timedelta(days=32)).replace(day=1)
    ilk = max(ay, istek.baslangic)
    son = min(sonraki - timedelta(days=1), istek.bitis)
    return ilk + timedelta(days=(son - ilk).days // 2)


def _tarihler(istek, en, olcu, buyuk):
    ilk = istek.baslangic
    sure = (istek.bitis - ilk).days
    if sure >= 120:
        adlar = "Oca Şub Mar Nis May Haz Tem Ağu Eyl Eki Kas Ara".split()
        son_x = -en
        ay = ilk.replace(day=1)
        aralik = max(olcu.horizontalAdvance(ad) for ad in adlar) + 14
        while ay <= istek.bitis:
            tarih = _ay_ortasi(ay, istek)
            x = (tarih - ilk).days * en / sure
            if x - son_x >= aralik:
                yield tarih, adlar[ay.month - 1]
                son_x = x
            ay = (ay + timedelta(days=32)).replace(day=1)
        return
    bicim = "%d.%m.%y" if buyuk else "%d.%m"
    aralik = olcu.horizontalAdvance(ilk.strftime(bicim)) + 16
    adet = min(sure, 6, int(en / aralik))
    # Günlere yuvarlama iki etiketi birbirine yaklaştırabilir.
    while adet > 1 and (sure // adet) * en / sure < aralik:
        adet -= 1
    for i in range(adet + 1):
        tarih = ilk + timedelta(days=round(sure * i / max(adet, 1)))
        yield tarih, tarih.strftime(bicim)


def ciz(painter, dikdortgen, istek, sonuc, zemin, yazi):
    """Grafiği çizip ipuçları için görünen noktaların konumlarını döndür."""
    painter.save()
    try:
        alan = QRectF(dikdortgen)
        painter.setClipRect(alan, Qt.ClipOperation.IntersectClip)
        painter.fillRect(alan, zemin)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        olcek = max(1., min(alan.width() / 480, alan.height() / 232))
        painter.translate(alan.topLeft())
        painter.scale(olcek, olcek)
        noktalar = _ciz(painter, alan.width() / olcek, alan.height() / olcek,
                       istek, sonuc, QColor(zemin), QColor(yazi))
        return [(alan.topLeft() + konum * olcek, gun) for konum, gun in noktalar]
    finally:
        painter.restore()


def _ciz(p, en, boy, istek, sonuc, zemin, yazi):
    koyu = zemin.lightness() < yazi.lightness()
    vurgu = QColor("#63dccc" if koyu else "#006d65")
    ay_rengi = QColor("#ffc376" if koyu else "#b05115")
    izgara = QColor(yazi)
    izgara.setAlpha(36)
    dikme = QColor(vurgu)
    dikme.setAlpha(115)
    nokta_rengi = QColor(vurgu)
    # Mevsim ve yıl haritası ayların ortalamasıdır: ay çizgisi öne çıkar, günler soluk kalır.
    ay_onde = istek.mod in ("mevsimlik", "yillik") and bool(sonuc.aylar)
    if ay_onde:
        nokta_rengi.setAlpha(95)
        dikme.setAlpha(50)
    orta = Qt.AlignmentFlag.AlignCenter
    sag = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter

    def font(boyut, kalin=False):
        f = p.font()
        f.setPixelSize(boyut)
        f.setBold(kalin)
        p.setFont(f)

    def cizgi(x1, y1, x2, y2, renk, kalinlik=1):
        p.setPen(QPen(renk, kalinlik))
        p.drawLine(QPointF(x1, y1), QPointF(x2, y2))

    def yaz(kutu, metin, hiza=orta):
        p.setPen(yazi)
        p.drawText(kutu, hiza, metin)

    font(12)
    gunluk = istek.tek_gun
    gunler = [g for g in sonuc.gunler if cizilir(g)]
    aylar = [a for a in sonuc.aylar if a.ay not in sonuc.eksik_aylar and a.gun_sayisi]
    toplam = sum(sonuc.ozet.sayilar) if gunluk and sonuc.ozet else 0
    if len(aylar) == 1 and not ay_onde:
        aylar = []  # tek ayın ortası, günlerin yanında bir şey söylemiyor
    if not (toplam if gunluk else gunler or aylar):
        bos = f"Gösterilecek veri yok.\n{_not(istek, sonuc, en < 440)}"
        yaz(QRectF(0, 0, en, boy), bos.strip())
        return []

    buyuk = en >= 440 and boy >= 200
    ay_kalinligi = (3.5 if buyuk else 2.5) if ay_onde else 2
    font(16 if buyuk else 13, True)
    baslik, donem = _baslik(istek, buyuk), ""
    kenar = 14 if buyuk else 5
    if buyuk:
        from .panel import aralik_yaz, tarih_yaz
        if gunluk:
            donem = tarih_yaz(sonuc.tarihler[0] if sonuc.tarihler else istek.baslangic)
        else:
            donem = aralik_yaz(istek.baslangic, istek.bitis)
        # Sığmayan dönem kısaltılmaz, alt satıra iner.
        if p.fontMetrics().horizontalAdvance(f"{baslik}, {donem}") <= en - 2 * kenar - 4:
            baslik, donem = f"{baslik}, {donem}", ""
    baslik = p.fontMetrics().elidedText(baslik, Qt.TextElideMode.ElideRight, int(en - 2 * kenar))
    yaz(QRectF(kenar, 4, en - 2 * kenar, 22), baslik,
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    font(12 if buyuk else 11)
    kay = 0
    if donem:
        yaz(QRectF(kenar, 24, en - 2 * kenar, 18), donem,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        kay = 18
    ust = 38 + kay
    if not gunluk:
        x = kenar + 4
        orta_y = 35 + kay
        bant = "Alanın çoğu bu aralıkta (%10–%90)"
        if p.fontMetrics().horizontalAdvance(f"Gün{bant}Ay") + 80 > en - 2 * kenar:
            bant = "%10–%90"
        kismi = any(g.gecerli_yuzde < TAM_ALAN for g in gunler)
        for tur, etiket in (("gun", "Gün"), ("kismi", "Kısmen görülen gün" if buyuk else "Kısmen"),
                            ("aralik", bant), ("ay", "Ay")):
            if tur == "kismi" and not kismi:
                continue
            if tur == "ay" and not aylar:
                continue
            if tur != "ay" and not gunler:
                continue
            if tur == "gun":
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(nokta_rengi)
                p.drawEllipse(QPointF(x, orta_y), 3., 3.)
            elif tur == "kismi":
                p.setPen(QPen(nokta_rengi, 1.3))
                p.setBrush(zemin)
                p.drawEllipse(QPointF(x, orta_y), 2.7, 2.7)
            elif tur == "aralik":
                cizgi(x, orta_y - 6, x, orta_y + 6, dikme, 2)
            else:
                cizgi(x - 3, orta_y, x + 7, orta_y, ay_rengi, ay_kalinligi)
                x += 6
            genislik = p.fontMetrics().horizontalAdvance(etiket) + 4
            yaz(QRectF(x + 5, orta_y - 10, genislik, 20), etiket)
            x += genislik + 23
        ust = 55 + kay

    alt = boy - (32 if buyuk else 24)
    notu = _not(istek, sonuc)
    if notu:
        if p.fontMetrics().horizontalAdvance(notu) > en - 2 * kenar:
            notu = _not(istek, sonuc, kisa=True)
        alt -= 16
        yaz(QRectF(kenar, boy - (22 if buyuk else 18), en - 2 * kenar, 18), notu,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    if gunluk:
        _dagilim(p, sonuc.ozet, kenar, en, ust, alt, buyuk, vurgu, cizgi, izgara, yaz, sag)
        return []
    degerler = [d for g in gunler for d in (g.p10, g.p90)]
    degerler.extend(a.ortanca for a in aylar)
    adet = max(2, min(6, int((alt - ust) / 29)))
    eksen = _eksen(min(degerler), max(degerler), adet)
    basamak = 3 if any(round(d, 2) != round(d, 3) for d in eksen) else 2
    etiketler = [_sayi(d, basamak) for d in eksen]
    sol = max(p.fontMetrics().horizontalAdvance(e) for e in etiketler) + 9 + kenar
    sag_kenar = en - kenar - (28 if buyuk else 17)
    if alt - ust < 35 or sag_kenar - sol < 65:
        return []

    def y(d):
        return alt - (d - eksen[0]) / (eksen[-1] - eksen[0]) * (alt - ust)

    for i, (d, etiket) in enumerate(zip(eksen, etiketler)):
        if i not in (0, len(eksen) - 1) and (alt - ust) / (len(eksen) - 1) < 16:
            continue
        cizgi(sol, y(d), sag_kenar, y(d), izgara)
        yaz(QRectF(0, y(d) - 9, sol - 7, 18), etiket, sag)

    ilk = istek.baslangic
    sure = (istek.bitis - ilk).days

    def x(tarih):
        oran = (tarih - ilk).days / sure if sure else .5
        return sol + oran * (sag_kenar - sol)

    for tarih, ad in _tarihler(istek, sag_kenar - sol, p.fontMetrics(), buyuk):
        yaz(QRectF(x(tarih) - 45, alt + 4, 90, 18), ad)

    noktalar = []
    for g in gunler:
        xx = x(g.tarih)
        cizgi(xx, y(g.p10), xx, y(g.p90), dikme, 1.5 if buyuk else 1.)
        noktalar.append((QPointF(xx, y(g.ortanca)), g))
    aylik = [QPointF(x(_ay_ortasi(a.ay, istek)), y(a.ortanca)) for a in aylar]
    p.setPen(QPen(ay_rengi, ay_kalinligi))
    for i in range(1, len(aylar)):
        if (aylar[i].ay - aylar[i - 1].ay).days <= 31:
            p.drawLine(aylik[i - 1], aylik[i])
    p.setBrush(zemin)
    for nokta in aylik:
        p.drawEllipse(nokta, ay_kalinligi + 1, ay_kalinligi + 1)
    # Günler en üstte: ayın ortasındaki işaret o günü örtmesin.
    yaricap = 3 if buyuk else 2.3
    for nokta, gun in noktalar:
        kismi = gun.gecerli_yuzde < TAM_ALAN
        p.setPen(QPen(nokta_rengi, 1.3) if kismi else QPen(Qt.PenStyle.NoPen))
        p.setBrush(zemin if kismi else nokta_rengi)
        p.drawEllipse(nokta, yaricap, yaricap)
    return noktalar


def _dagilim(p, ozet, kenar, en, ust, alt, buyuk, renk, cizgi, izgara, yaz, sag):
    """Tek günün haritasında hangi değerin alanın yüzde kaçında olduğu."""
    toplam = sum(ozet.sayilar)
    oranlar = [100 * n / toplam for n in ozet.sayilar]
    # Boş uçları at; ne de olsa değerlerin çoğu dar bir bölgede toplanır.
    dolu = [i for i, oran in enumerate(oranlar) if oran >= 0.1]
    bas, son = max(0, dolu[0] - 1), min(len(oranlar), dolu[-1] + 2)
    while son - bas < 10:
        bas, son = max(0, bas - 1), min(len(oranlar), son + 1)
    eksen = _eksen(0, max(oranlar), max(2, min(4, int((alt - ust) / 29))))
    eksen = [d for d in eksen if d >= 0]
    adlar = [f"%{d:g}".replace(".", ",") for d in eksen]
    sol = max(p.fontMetrics().horizontalAdvance(a) for a in adlar) + 9 + kenar
    sag_kenar = en - kenar - 12
    for d, ad in zip(eksen, adlar):
        y = alt - d / eksen[-1] * (alt - ust)
        cizgi(sol, y, sag_kenar, y, izgara)
        yaz(QRectF(0, y - 9, sol - 7, 18), ad, sag)
    genislik = (sag_kenar - sol) / (son - bas)
    for sira, i in enumerate(range(bas, son)):
        boy = oranlar[i] / eksen[-1] * (alt - ust)
        p.fillRect(QRectF(sol + sira * genislik + 1, alt - boy, genislik - 2, boy), renk)
    alt_deger, ust_deger = ozet.kenarlar[bas], ozet.kenarlar[son]
    adim = next(a for a in (0.1, 0.2, 0.5, 1)
                if a / (ust_deger - alt_deger) * (sag_kenar - sol) >= (44 if buyuk else 36))
    for k in range(math.ceil(alt_deger / adim - 1e-6), math.floor(ust_deger / adim + 1e-6) + 1):
        x = sol + (k * adim - alt_deger) / (ust_deger - alt_deger) * (sag_kenar - sol)
        yaz(QRectF(x - 25, alt + 4, 50, 18), _sayi(k * adim + 0.0, 1))


class Grafik(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.temizle()

    def sizeHint(self):
        return QSize(240, 170)

    def minimumSizeHint(self):
        return QSize(190, 145)

    def temizle(self):
        self.goster(None, None)

    def goster(self, istek, sonuc):
        self._veri = (istek, sonuc)
        self._noktalar = []
        self.update()

    def paintEvent(self, olay):
        p = QPainter(self)
        try:
            palet = self.palette()
            if self._veri[1] is None:
                p.fillRect(self.rect(), palet.base())
                return
            self._noktalar = ciz(p, self.rect(), *self._veri,
                                palet.base().color(), palet.text().color())
        finally:
            p.end()

    def mouseMoveEvent(self, olay):
        from .panel import tarih_yaz
        konum = olay.pos()
        istek, sonuc = self._veri
        if istek and istek.tek_gun and sonuc.ozet and sonuc.tarihler:
            metin = f"{tarih_yaz(sonuc.tarihler[0])}, orta değer {_sayi(sonuc.ozet.ortanca, 3)}"
            QToolTip.showText(self.mapToGlobal(konum), metin, self)
            return
        if self._noktalar:
            nokta, gun = min(self._noktalar, key=lambda n: (n[0] - QPointF(konum)).manhattanLength())
            if (nokta - QPointF(konum)).manhattanLength() <= 12:
                metin = f"{tarih_yaz(gun.tarih)}, orta değer {_sayi(gun.ortanca, 3)}"
                if gun.gecerli_yuzde < TAM_ALAN:
                    metin += f", alanın %{gun.gecerli_yuzde:.0f} kadarı görüldü"
                QToolTip.showText(self.mapToGlobal(konum), metin, self)
                return
        QToolTip.hideText()


def png_yaz(yol, istek, sonuc):
    from .rapor import _dosya, _png

    with _dosya(yol) as dosya:
        resim = QImage(1600, 900, QImage.Format.Format_RGB32)
        p = QPainter(resim)
        try:
            ciz(p, resim.rect(), istek, sonuc, QColor("white"), QColor("#183343"))
        finally:
            p.end()
        _png(dosya, resim)
