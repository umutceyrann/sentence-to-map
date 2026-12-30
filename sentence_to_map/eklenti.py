"""Sentence to Map eklentisinin QGIS bağlantıları ve alan çizimi."""

import json
import re
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from uuid import uuid4

from qgis.PyQt import sip
from qgis.PyQt.QtCore import QObject, QStandardPaths, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QColor, QIcon
from qgis.PyQt.QtWidgets import QApplication, QFileDialog, QLabel
try:
    from qgis.PyQt.QtGui import QAction
except ImportError:  # Qt 5
    from qgis.PyQt.QtWidgets import QAction

from qgis.core import (
    QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransform,
    QgsCsException, QgsDistanceArea, QgsGeometry, QgsPointXY, QgsProject,
    QgsRasterLayer, QgsRectangle, QgsWkbTypes,
)
from qgis.gui import QgsMapTool, QgsRubberBand

from . import grafik, rapor, stil
from .gorev import HaritaGorevi
from .panel import AD, EN_BUYUK_ALAN_KM2, Panel, ay_yaz, istek_yaz, tarih_yaz

_ALTLIK = (
    "type=xyz&url=https://tile.openstreetmap.org/%7Bz%7D/%7Bx%7D/%7By%7D.png&zmax=19&zmin=0"
)


class AlanAraci(QgsMapTool):
    tamam = pyqtSignal(object)
    vazgec = pyqtSignal()
    uyari = pyqtSignal(str)
    olcu = pyqtSignal(object)

    def __init__(self, tuval, bant):
        super().__init__(tuval)
        self.bant = bant
        self.koseler = []
        self.setCursor(Qt.CursorShape.CrossCursor)

    def activate(self):
        self.koseler.clear()
        self.bant.reset(QgsWkbTypes.PolygonGeometry)
        super().activate()

    def _ciz(self):
        self.bant.reset(QgsWkbTypes.PolygonGeometry)
        if self.koseler:
            for nokta in self.koseler:
                self.bant.addPoint(nokta, False)
            # Son nokta imleci izler. Son eklemede bandı görünür kıl.
            self.bant.addPoint(self.koseler[-1])

    def _ekle(self, nokta):
        if not self.koseler or nokta != self.koseler[-1]:
            self.koseler.append(nokta)
            self._ciz()
            self.uyari.emit("")
            k = self.koseler
            if len(k) > 2:  # bitince yazacak sayı, imleç oynamadan da görünsün
                self.olcu.emit(QgsGeometry.fromPolygonXY([k + k[:1]]))

    def canvasMoveEvent(self, olay):
        if self.koseler:
            self.bant.movePoint(olay.mapPoint())
            if len(self.koseler) > 1:
                self.olcu.emit(QgsGeometry.fromPolygonXY([self.koseler + [olay.mapPoint(), self.koseler[0]]]))

    def canvasReleaseEvent(self, olay):
        if olay.button() == Qt.MouseButton.LeftButton:
            self._ekle(olay.mapPoint())
        elif olay.button() == Qt.MouseButton.RightButton:
            self._bitir()

    def canvasDoubleClickEvent(self, olay):
        if olay.button() == Qt.MouseButton.LeftButton:
            self._ekle(olay.mapPoint())
            self._bitir()

    def keyPressEvent(self, olay):
        if olay.key() == Qt.Key.Key_Escape:
            self.vazgec.emit()
        elif not _silme_tusu(olay):
            super().keyPressEvent(olay)
        elif self.koseler:
            self.koseler.pop()
            self._ciz()
            self.uyari.emit("")
            k = self.koseler
            self.olcu.emit(QgsGeometry.fromPolygonXY([k + k[:1]]) if len(k) > 2 else None)

    def _bitir(self):
        if len({(p.x(), p.y()) for p in self.koseler}) < 3:
            self.uyari.emit("En az üç farklı köşe seçin.")
            return
        halka = self.koseler[:]
        if halka[0] != halka[-1]:
            halka.append(halka[0])
        geometri = QgsGeometry.fromPolygonXY([halka])
        if not geometri.isGeosValid():
            self.uyari.emit("Çokgen kendini kesiyor veya geçersiz. Köşeleri düzeltin.")
            return
        self.tamam.emit(geometri)


class KareAraci(QgsMapTool):
    """İmlecin altında gerçek büyüklükte bir kare gösterir, tıklanan yere koyar."""

    tamam = pyqtSignal(object)
    vazgec = pyqtSignal()
    uyari = pyqtSignal(str)

    def __init__(self, tuval, bant):
        super().__init__(tuval)
        self.bant = bant
        self.km2 = 1
        self.setCursor(Qt.CursorShape.CrossCursor)

    def activate(self):
        self.bant.reset(QgsWkbTypes.PolygonGeometry)
        super().activate()

    def _kare(self, nokta):
        # Kenarlar metreyle ölçülür: kare, yerin kendi UTM kuşağında kurulur.
        crs = self.canvas().mapSettings().destinationCrs()
        baglam = QgsProject.instance().transformContext()
        wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
        yer = QgsCoordinateTransform(crs, wgs84, baglam).transform(nokta)
        kusak = min(60, max(1, int((yer.x() + 180) // 6) + 1))
        utm = QgsCoordinateReferenceSystem(f"EPSG:{(32600 if yer.y() >= 0 else 32700) + kusak}")
        m = QgsCoordinateTransform(wgs84, utm, baglam).transform(yer)
        olcum = QgsDistanceArea()
        olcum.setSourceCrs(utm, baglam)
        olcum.setEllipsoid("WGS84")
        y = (self.km2 * 1e6) ** 0.5 / 2
        for _ in range(2):
            kare = QgsGeometry.fromPolygonXY([[
                QgsPointXY(m.x() + a * y, m.y() + b * y)
                for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1), (-1, -1))
            ]])
            # UTM ölçeği yere göre binde bir değişir; ikinci turda gerçek büyüklüğe getir.
            y *= (self.km2 * 1e6 / olcum.measureArea(kare)) ** 0.5
        kare.transform(QgsCoordinateTransform(utm, crs, baglam))
        return kare

    def canvasMoveEvent(self, olay):
        try:
            self.bant.setToGeometry(self._kare(olay.mapPoint()), None)
        except QgsCsException:
            self.bant.reset(QgsWkbTypes.PolygonGeometry)

    def canvasReleaseEvent(self, olay):
        if olay.button() == Qt.MouseButton.RightButton:
            self.vazgec.emit()
        elif olay.button() == Qt.MouseButton.LeftButton:
            try:
                kare = self._kare(olay.mapPoint())
            except QgsCsException:
                self.uyari.emit("Buraya kare konamıyor. Harita üzerinde bir yere tıklayın.")
                return
            self.tamam.emit(kare)

    def keyPressEvent(self, olay):
        if olay.key() == Qt.Key.Key_Escape:
            self.vazgec.emit()
        elif not _silme_tusu(olay):
            super().keyPressEvent(olay)


class DuzenlemeAraci(QgsMapTool):
    """Çizilmiş alanın köşelerini taşır, ekler ve siler."""

    degisti = pyqtSignal(object)
    bitti = pyqtSignal()
    uyari = pyqtSignal(str)
    YAKIN = 10  # piksel

    def __init__(self, tuval, bant, isaret):
        super().__init__(tuval)
        self.bant = bant
        self.isaret = isaret
        self.koseler = []
        self.tutulan = None
        self.eski = []
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def activate(self):
        self.tutulan = None
        super().activate()
        self._ciz()

    def deactivate(self):
        self.isaret.reset(QgsWkbTypes.PointGeometry)
        super().deactivate()

    def _geometri(self):
        return QgsGeometry.fromPolygonXY([self.koseler + self.koseler[:1]])

    def _ciz(self):
        self.bant.setToGeometry(self._geometri(), None)
        self.isaret.reset(QgsWkbTypes.PointGeometry)
        for nokta in self.koseler:
            self.isaret.addPoint(nokta)

    def _kose_bul(self, nokta):
        yakin = self.YAKIN * self.canvas().mapUnitsPerPixel()
        uzaklik, i = min((nokta.distance(k), i) for i, k in enumerate(self.koseler))
        return i if uzaklik <= yakin else None

    def _kenar_bul(self, nokta):
        yakin = self.YAKIN * self.canvas().mapUnitsPerPixel()
        kare, _, sonraki, _ = self._geometri().closestSegmentWithContext(nokta)
        return sonraki if 0 <= kare <= yakin ** 2 else None

    def _bitir(self):
        self.tutulan = None
        gecerli = self._geometri().isGeosValid()
        if gecerli:
            self.uyari.emit("")
            self.degisti.emit(self._geometri())
        else:
            self.koseler = self.eski
            self.uyari.emit("Alan kendini kesiyor. Son değişiklik geri alındı.")
        self._ciz()

    def canvasPressEvent(self, olay):
        if olay.button() != Qt.MouseButton.LeftButton or self.tutulan is not None:
            return
        nokta = olay.mapPoint()
        self.eski = self.koseler[:]
        self.tutulan = self._kose_bul(nokta)
        if self.tutulan is None:
            self.tutulan = self._kenar_bul(nokta)
            if self.tutulan is not None:
                self.koseler.insert(self.tutulan, nokta)
                self._ciz()

    def canvasMoveEvent(self, olay):
        if self.tutulan is not None:
            self.koseler[self.tutulan] = olay.mapPoint()
            self._ciz()

    def canvasReleaseEvent(self, olay):
        if olay.button() == Qt.MouseButton.LeftButton and self.tutulan is not None:
            self._bitir()
        elif olay.button() == Qt.MouseButton.RightButton and self.tutulan is None:
            i = self._kose_bul(olay.mapPoint())
            if i is None:
                return
            if len(self.koseler) == 3:
                self.uyari.emit("En az üç köşe gerekli. Alanın tamamı için “Sil”e basın.")
                return
            self.eski = self.koseler[:]
            del self.koseler[i]
            self._bitir()

    def keyPressEvent(self, olay):
        if olay.key() in (Qt.Key.Key_Escape, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.bitti.emit()
        elif not _silme_tusu(olay):
            super().keyPressEvent(olay)


def _silme_tusu(olay):
    """Geri ve Sil tuşu QGIS'e geçmesin: düzenlemeye açık katmandaki seçili nesneleri siler.

    QGIS, haritadaki araç olayı yok sayarsa (ignore) tuşu kendisi kullanmaz.
    """
    if olay.key() not in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
        return False
    olay.ignore()
    return True


def _cikti_yolu(istek):
    proje = QgsProject.instance().absoluteFilePath()
    if proje:
        temel = Path(proje).parent
    else:
        belgeler = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        if not belgeler:
            raise OSError("Belgeler klasörü bulunamadı.")
        temel = Path(belgeler)
    klasor = temel / "indeks_haritalari"
    klasor.mkdir(parents=True, exist_ok=True)
    ad = f"{istek.indeks}_{istek.baslangic}_{istek.bitis}_{uuid4().hex[:8]}.tif"
    yol = klasor / ad
    # Var olan klasörün de yazılabildiğini hesap başlamadan denetle.
    yol.touch(exist_ok=False)
    yol.unlink()
    return str(yol)


def _katman_adi(istek, sonuc):
    if istek.tek_gun:
        return f"{istek.indeks}, {tarih_yaz(sonuc.tarihler[0])}"
    return istek_yaz(istek)


def _sonuc_mesaji(istek, sonuc):
    if istek.tek_gun:
        gun = sonuc.tarihler[0]
        if gun == istek.baslangic:
            mesaj = "Harita hazır."
        else:
            mesaj = (
                f"{tarih_yaz(istek.baslangic)} kullanılamadı ({sonuc.neden}). "
                f"En yakın uygun gün kullanıldı: {tarih_yaz(gun)}."
            )
    else:
        mesaj = f"Harita hazır. {len(sonuc.tarihler)} uygun gün kullanıldı."
    yok = [ay_yaz(a) for a in sonuc.eksik_aylar]
    if yok:
        mesaj += f" Şu aylarda kullanılabilir görüntü yok: {', '.join(yok)}."
    if sonuc.tutarsizlik:
        mesaj += " " + rapor.TUTARSIZLIK
    if sonuc.okunamayan:
        mesaj += f" {len(sonuc.okunamayan)} tarih ağ hatası yüzünden okunamadı."
    if sonuc.gecerli_yuzde < 99:
        bos = f"{100 - sonuc.gecerli_yuzde:.1f}".rstrip("0").rstrip(".").replace(".", ",")
        mesaj += f" Alanın %{bos} kadarında değer yok. Oralarda alttaki görüntü görünür."
    return mesaj


@dataclass
class _Analiz:
    """Bir haritanın raporu ve karşılaştırması için gerekenler; katman silinince o da silinir."""
    istek: object
    sonuc: object
    sinir: QgsGeometry
    hektar: float
    halka: QgsGeometry  # yalnız çizilen köşeler
    uydu: str  # uydu görüntüsü katmanının kimliği, yoksa ""
    mesaj: str = ""
    alt: str = ""  # karşılaştırılan katman
    oran: int = 100


# Eklentinin eski adı; kayıtlı projeler açılabilsin diye değiştirilmez.
_OZELLIK = "indeks_haritasi/analiz"
_ASIL = "indeks_haritasi/saydamlik"  # kaydırıcının soluklaştırdığı katmanın kendi saydamlığı


def _ayni_dosya(katman, yol):
    """Dosya adları benzersizdir; klasör, proje taşınınca değişebilir."""
    def ad(metin):
        return re.split(r"[\\/]", str(metin))[-1]
    return katman is not None and katman.isValid() and bool(yol) and ad(katman.source()) == ad(yol)


def _analiz_yaz(a, secili=False):
    """Analizi, projeyle birlikte kaydedilecek metne çevir."""
    return json.dumps({
        "istek": asdict(a.istek), "sonuc": asdict(a.sonuc), "sinir": a.sinir.asWkt(8),
        "hektar": a.hektar, "halka": a.halka.asWkt(8), "uydu": a.uydu, "mesaj": a.mesaj,
        "alt": a.alt, "oran": a.oran, "secili": secili,
    }, default=str)


def _analiz_oku(metin):
    """Analiz ve kaydedilirken seçili olup olmadığı."""
    from .cekirdek import hesap, komut

    def tarihli(sinif, veri, *adlar):
        return sinif(**{**veri, **{ad: date.fromisoformat(veri[ad]) for ad in adlar if veri[ad]}})

    v = json.loads(metin)
    istek = tarihli(komut.Istek, v["istek"], "baslangic", "bitis")
    s = dict(v["sonuc"])
    for ad in ("tarihler", "okunamayan", "eksik_aylar", "atilan_aylar"):
        s[ad] = [date.fromisoformat(t) for t in s.get(ad, ())]
    s["ozet"] = hesap.Ozet(**s["ozet"])
    s["gunler"] = [tarihli(hesap.GunOzeti, g, "tarih") for g in s["gunler"]]
    s["aylar"] = [tarihli(hesap.AyOzeti, g, "ay") for g in s["aylar"]]
    sinir = QgsGeometry.fromWkt(v["sinir"])
    halka = QgsGeometry.fromWkt(v["halka"])
    if sinir.isNull() or halka.isNull():
        raise ValueError("sınır okunamadı")
    return _Analiz(
        istek, tarihli(hesap.Sonuc, s, "uydu_gunu"), sinir, v["hektar"], halka, v["uydu"],
        v["mesaj"], v["alt"], v["oran"],
    ), v["secili"]


class SentenceToMap(QObject):
    def __init__(self, iface):
        super().__init__()
        self.iface = iface
        self.tuval = iface.mapCanvas()
        self.gorev = None
        self.onceki = None
        self.sinir = None  # kenarları bölünmüş, hesaba giden sınır
        self.halka = None  # yalnız çizilen köşeler
        self.hektar = None
        self.bekleyen = False  # komut yazıldı, alan seçilince analiz başlayacak
        self.analizler = {}  # harita katmanının kimliği: _Analiz
        self.secili = ""
        self._gecmis = []  # seçilen haritalar; silinince bir öncekine dönülür
        self._kuruluyor = False  # görünürlüğü biz değiştiriyoruz
        self._soluk = {}  # kaydırıcının soluklaştırdığı katman: kendi saydamlığı
        self._aciliyor = False  # QGIS proje açarken ilk katmanı kendi seçer; o seçim kullanıcının değildir
        self._cizilen = []  # etiketin anlattığı katmanlar
        self._tek = ""  # karşılaştırılan iki katmandan yalnız biri görünürken o katman
        self._soluyor = False  # saydamlığı biz değiştiriyoruz
        self._izlenen = set()  # adını, dosyasını ve saydamlığını izlediğimiz katmanlar
        self._birakilan = []  # projesi kapanmış, bitmesi beklenen görevler

    def initGui(self):
        pencere = self.iface.mainWindow()
        self.panel = Panel(pencere)
        self.iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.panel)
        self.panel.hide()
        self.eylem = QAction(QIcon(str(Path(__file__).with_name("simge.svg"))), AD, pencere)
        self.eylem.setCheckable(True)
        self.eylem.triggered.connect(self._ac_kapat)
        self.panel.visibilityChanged.connect(self._gorunurluk)
        self.iface.addToolBarIcon(self.eylem)
        self.iface.addPluginToMenu(AD, self.eylem)

        self.wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
        self.bant = QgsRubberBand(self.tuval, QgsWkbTypes.PolygonGeometry)
        self.bant.setWidth(3)
        self.bant.setStrokeColor(QColor("#374c58"))
        self.bant.setSecondaryStrokeColor(QColor(255, 255, 255))
        self.bant.setFillColor(QColor(0, 0, 0, 0))
        self.isaret = QgsRubberBand(self.tuval, QgsWkbTypes.PointGeometry)
        self.isaret.setIcon(QgsRubberBand.ICON_BOX)
        self.isaret.setIconSize(9)
        self.isaret.setWidth(2)
        self.isaret.setColor(QColor("#374c58"))
        self.arac = AlanAraci(self.tuval, self.bant)
        self.kare = KareAraci(self.tuval, self.bant)
        self.duzenle = DuzenlemeAraci(self.tuval, self.bant, self.isaret)
        self.arac.olcu.connect(self._olcuyu_goster)
        self.arac.tamam.connect(self._alan_al)
        self.arac.vazgec.connect(self._vazgec)
        self.kare.tamam.connect(self._kare_al)
        self.kare.vazgec.connect(self._vazgec)
        self.duzenle.degisti.connect(self._alan_kaydet)
        self.duzenle.bitti.connect(self._geri_don)
        for arac in (self.arac, self.kare, self.duzenle):
            arac.uyari.connect(self.panel.mesaj)
            arac.deactivated.connect(self._alani_goster)

        # Görünen haritanın adı ve tarihi haritanın üstünde de dursun.
        self.etiket = QLabel(self.tuval)
        self.etiket.setStyleSheet(
            "background: rgba(255,255,255,215); color: #111; padding: 3px 7px; border-radius: 3px;"
        )
        self.etiket.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.etiket.hide()
        self.tuval.extentsChanged.connect(self._etiketi_yerlestir)

        proje = QgsProject.instance()
        self.tuval.destinationCrsChanged.connect(self._crs_degisti)
        proje.cleared.connect(self._sifirla)
        proje.layersAdded.connect(self._altlik_dugmesi)
        proje.layersRemoved.connect(self._altlik_dugmesi)
        proje.layersAdded.connect(self._katman_eklendi)
        proje.layersRemoved.connect(self._katman_silindi)
        self.agac = proje.layerTreeRoot()
        self.agac.visibilityChanged.connect(self._gorunen_degisti)
        self.agac.layerOrderChanged.connect(self._gorunen_degisti)
        self.agac.customLayerOrderChanged.connect(self._gorunen_degisti)
        self.agac.hasCustomLayerOrderChanged.connect(self._gorunen_degisti)
        self.tuval.scaleChanged.connect(self._gorunen_degisti)
        proje.readProject.connect(self._geri_yukle)
        proje.writeProject.connect(self._kaydediliyor)
        self.iface.currentLayerChanged.connect(self._katman_secildi)
        self.liste = self.iface.layerTreeView().selectionModel()
        self.liste.currentChanged.connect(self._dugum_secildi)
        self._altlik_dugmesi()

        p = self.panel
        p.altlik.clicked.connect(self._altlik_ekle)
        p.ciz.clicked.connect(self._ciz)
        p.kare_secildi.connect(self._kare_koy)
        p.duzenle.clicked.connect(self._duzenle)
        p.sil.clicked.connect(self._sil)
        p.git.clicked.connect(lambda *_: self._yakinlas())
        p.basla.connect(self._basla)
        p.iptal.clicked.connect(self._iptal)
        p.saydamlik.valueChanged.connect(self._oran_degisti)
        p.alt_secildi.connect(self._alt_degisti)
        p.aktar_pdf.triggered.connect(lambda *_: self._aktar("pdf"))
        p.aktar_png.triggered.connect(lambda *_: self._aktar("png"))
        p.aktar_grafik.triggered.connect(lambda *_: self._aktar("grafik"))
        p.aktar_csv.triggered.connect(lambda *_: self._aktar("csv"))
        self._geri_yukle()  # eklenti, proje açıkken de etkinleştirilebilir

    def _ac_kapat(self, ac):
        self.panel.setVisible(ac)
        if ac:
            self.panel.raise_()
            self.panel.komut.setFocus()

    def _altlik_dugmesi(self, *_):
        # Boş projede üstüne çizilecek bir harita yok; katman varsa düğme gereksiz.
        self.panel.altlik.setVisible(not QgsProject.instance().mapLayers())

    def _altlik_ekle(self):
        katman = QgsRasterLayer(_ALTLIK, "OpenStreetMap", "wms")
        if not katman.isValid():
            self.panel.mesaj("Altlık harita açılamadı. İnternet bağlantısını kontrol edin.")
            return False
        katman.setAttribution("© OpenStreetMap katkıcıları")
        proje = QgsProject.instance()
        proje.setCrs(katman.crs())
        proje.addMapLayer(katman)
        # QGIS ilk katmanı ekleyince bütün dünyaya yakınlaşıyor; Türkiye'ye ondan sonra git.
        QTimer.singleShot(0, self._turkiye)
        return True

    def _turkiye(self):
        if self.bant is not None and self.sinir is None:
            self._yakinlas(QgsRectangle(25.5, 35.7, 45, 42.3))

    def _gorunurluk(self, gorunur):
        self.eylem.setChecked(gorunur)
        if not gorunur:
            self._vazgec()

    # --- alan

    def _ciz(self):
        if self.tuval.mapTool() in (self.arac, self.kare):
            self._vazgec()
            return
        self._arac_ac(self.arac, "ciz")

    def _kare_koy(self, km2):
        self.kare.km2 = km2
        bekleyen = self.bekleyen  # cümleden sonra çizmek yerine hazır kare seçildi
        if self._arac_ac(self.kare, "kare"):
            self._beklet(bekleyen)

    def _arac_ac(self, arac, kip):
        self._geri_don()
        # Boş projede harita karşılama ekranının altında kalır, tıklamalar boşa gider.
        if not QgsProject.instance().mapLayers() and not self._altlik_ekle():
            return False
        self.onceki = self.tuval.mapTool()
        self.panel.alan_goster(None)
        self.panel.kip(kip)
        self.panel.mesaj("")
        self.tuval.setMapTool(arac)
        self.tuval.setFocus()
        return True

    def _duzenle(self):
        if self.tuval.mapTool() is self.duzenle:
            self._geri_don()
            return
        if self.halka is None:
            return
        self._geri_don()
        geometri = QgsGeometry(self.halka)
        try:
            geometri.transform(self._cevirici(ters=True))
        except QgsCsException:
            self.panel.mesaj("Alan koordinatları dönüştürülemedi.")
            return
        self.duzenle.koseler = geometri.asPolygon()[0][:-1]
        self.onceki = self.tuval.mapTool()
        self.panel.kip("duzenle")
        self.panel.mesaj("")
        self.tuval.setMapTool(self.duzenle)
        self.tuval.setFocus()

    def _sil(self):
        self.sinir = self.halka = self.hektar = None
        self._geri_don()
        self._alani_goster()
        self.panel.mesaj("")

    def _vazgec(self):
        self._beklet(False)
        self._geri_don()

    def _beklet(self, bekleyen):
        self.bekleyen = bekleyen
        self.panel.bekliyor(bekleyen)

    def _geri_don(self):
        etkin = self.tuval.mapTool()
        if etkin in (self.arac, self.kare, self.duzenle):
            self.panel.mesaj("")
            if self.onceki is not None and not sip.isdeleted(self.onceki):
                self.tuval.setMapTool(self.onceki)
            else:
                self.tuval.unsetMapTool(etkin)

    def _crs_degisti(self):
        self._geri_don()
        self._alani_goster()

    def _alani_goster(self):
        self.onceki = None
        self._beklet(False)  # çizim başka bir araçla da kesilebilir
        self.panel.kip(None)
        self.panel.alan_goster(self.hektar)
        self.bant.reset(QgsWkbTypes.PolygonGeometry)
        if self.sinir is not None:
            self.bant.setToGeometry(self.sinir, self.wgs84)
        self._alan_notu()

    def _alan_al(self, geometri):
        if self._alan_kaydet(geometri):
            bekleyen = self.bekleyen
            self._geri_don()
            if bekleyen:
                self._basla()

    def _kare_al(self, geometri):
        if self._alan_kaydet(geometri):
            bekleyen = self.bekleyen
            self._geri_don()
            self._yakinlas()
            if bekleyen:
                self._basla()

    def _olcuyu_goster(self, geometri):
        if geometri is None:
            self.panel.olcu(None)
            return
        try:
            self.panel.olcu(self._olc(geometri, self._cevirici()))
        except QgsCsException:
            pass

    def _cevirici(self, ters=False):
        """Harita koordinatlarından WGS84'e (ters: WGS84'ten haritaya)."""
        harita = self.tuval.mapSettings().destinationCrs()
        uclar = (self.wgs84, harita) if ters else (harita, self.wgs84)
        return QgsCoordinateTransform(*uclar, QgsProject.instance().transformContext())

    def _olc(self, geometri, donusum):
        """Harita koordinatlarındaki alanın gerçek büyüklüğü, hektar."""
        geometri = geometri.densifyByCount(31)
        geometri.transform(donusum)
        olcum = QgsDistanceArea()
        olcum.setSourceCrs(self.wgs84, QgsProject.instance().transformContext())
        olcum.setEllipsoid("WGS84")
        return olcum.measureArea(geometri) / 10000

    def _alan_kaydet(self, geometri):
        geometri = QgsGeometry(geometri)
        geometri.removeDuplicateNodes()  # köşe komşusunun üstüne sürüklenmiş olabilir
        donusum = self._cevirici()
        if not donusum.sourceCrs().isValid():
            self.panel.mesaj("Önce proje koordinat sistemini seçin.")
            return False
        try:
            hektar = self._olc(geometri, donusum)
            halka = QgsGeometry(geometri)
            halka.transform(donusum)
            # Kenarları harita düzleminde böl, sonra ara noktaları da dönüştür.
            geometri = geometri.densifyByCount(31)
            geometri.transform(donusum)
        except QgsCsException:
            self.panel.mesaj("Alan koordinatları dönüştürülemedi.")
            return False
        if halka.boundingBox().width() > 180:
            self.panel.mesaj("Alan 180° boylamını aşıyor. Çizginin bir yanında kalan bir alan seçin.")
            return False
        if not hektar > 0:
            self.panel.mesaj("Alan ölçülemedi. Köşeleri düzeltin.")
            return False
        self.sinir = geometri
        self.halka = halka
        self.hektar = hektar
        self.panel.alan_goster(self.hektar)
        self.panel.mesaj("")
        self._alan_notu()
        return True

    def _yakinlas(self, kutu=None):
        try:
            kapsam = self._cevirici(ters=True).transformBoundingBox(kutu or self.sinir.boundingBox())
        except QgsCsException:
            return
        kapsam.scale(1.1)
        self.tuval.setExtent(kapsam)
        self.tuval.refresh()

    # --- analiz

    def _basla(self):
        istek = self.panel.istek
        if self.gorev is not None or istek is None:
            return
        if self.sinir is None:
            # Yalnız cümle yazıldı: yeri sor, alan bitince analiz kendiliğinden başlasın.
            if self._arac_ac(self.arac, "ciz"):
                self._beklet(True)
            return
        self._geri_don()
        if self.hektar > EN_BUYUK_ALAN_KM2 * 100 * 1.003:
            return  # panel nedenini yazıyor
        try:
            cikti = _cikti_yolu(istek)
        except OSError:
            self.panel.mesaj("Çıktı klasörüne yazılamıyor. Klasör izinlerini kontrol edin.")
            return
        sinir = json.loads(self.sinir.asJson())
        self.gorev = HaritaGorevi(istek, sinir, cikti, self.panel.uydu.isChecked())
        self.gorev.alan = QgsGeometry(self.sinir), self.hektar, QgsGeometry(self.halka)
        self.gorev.ilerleme.connect(self._ilerle)
        self.gorev.iptal_istendi.connect(self._iptal_goster)
        self.gorev.bitti.connect(self._bitti)
        self.panel.calisma(True)
        self.panel.mesaj("")
        QgsApplication.taskManager().addTask(self.gorev)

    def _ilerle(self, yuzde, mesaj):
        if self.gorev is not None and self.sender() is self.gorev and not self.gorev.isCanceled():
            self.panel.ilerleme.setValue(round(yuzde))
            self.panel.mesaj(mesaj)

    def _iptal(self):
        if self.gorev is not None:
            self.gorev.cancel()

    def _iptal_goster(self):
        if self.gorev is not None and self.sender() is self.gorev:
            self.panel.iptal.setEnabled(False)
            self.panel.mesaj("İptal ediliyor…")

    def _bitti(self, gorev):
        if gorev is not self.gorev:
            if gorev in self._birakilan:
                self._birakilan.remove(gorev)
            return
        self.gorev = None
        self.panel.calisma(False)
        if gorev.hata:
            self.panel.mesaj(gorev.hata)
            return
        istek, sonuc = gorev.istek, gorev.sonuc
        mesaj = _sonuc_mesaji(istek, sonuc)
        ad = kok = _katman_adi(istek, sonuc)
        adlar = {self._katman(n).name() for n in self.analizler if self._katman(n)}
        sira = 1
        while ad in adlar:  # aynı istek yinelenince hangisinin yeni olduğu belli olsun
            sira += 1
            ad = f"{kok} ({sira})"
        harita = QgsRasterLayer(sonuc.yol, ad, "gdal")
        if not harita.isValid():
            self.panel.mesaj("Çıktı haritası açılamadı.")
            return
        stil.uygula(harita, istek.indeks)
        katmanlar = [harita]
        if sonuc.uydu:
            uydu = QgsRasterLayer(sonuc.uydu, f"Uydu görüntüsü, {tarih_yaz(sonuc.uydu_gunu)}", "gdal")
            if uydu.isValid():
                stil.gercek_renk(uydu)
                katmanlar.append(uydu)
                if not istek.tek_gun:
                    mesaj += f" Uydu görüntüsü tek bir günü gösterir: {tarih_yaz(sonuc.uydu_gunu)}."
        elif gorev.uydu:
            mesaj += " Uydu görüntüsü okunamadı."
        proje = QgsProject.instance()
        for katman in katmanlar:
            proje.addMapLayer(katman, False)
        uydu_no = katmanlar[1].id() if len(katmanlar) > 1 else ""
        analiz = _Analiz(istek, sonuc, *gorev.alan, uydu_no, mesaj, uydu_no)
        harita.setCustomProperty(_OZELLIK, _analiz_yaz(analiz))
        self.analizler[harita.id()] = analiz
        self._izle(*katmanlar)
        self._kuruluyor = True
        for dugum in self.agac.findGroups():
            if dugum.customProperty("indeks_haritasi"):
                dugum.setExpanded(False)
        grup = self.agac.insertGroup(0, harita.name())
        grup.setCustomProperty("indeks_haritasi", True)
        for katman in katmanlar:
            # Uydu görüntüsünün bant lejantı bir şey söylemiyor.
            grup.addLayer(katman).setExpanded(katman is harita)
        self._kuruluyor = False
        self._sec(harita.id())
        self.iface.setActiveLayer(harita)  # önceki haritaya tıklamak yeniden seçim sayılsın
        self.panel.sonuca_kaydir()
        self._yakinlas(gorev.alan[0].boundingBox())

    # --- sonuçlar: panel, etiket ve görünen katmanlar hep aynı haritayı anlatır

    def _katman(self, no):
        return QgsProject.instance().mapLayer(no) if no else None

    def _uydu(self, a):
        """Analizin uydu görüntüsü; silinmiş veya dosyası değişmişse yok sayılır."""
        katman = self._katman(a.uydu)
        return katman if _ayni_dosya(katman, a.sonuc.uydu) else None

    def _sec(self, no, gorunum=True):
        """Bu haritayı ve karşılaştırıldığı katmanı göster, öteki sonuçları gizle."""
        a = self.analizler[no]
        if no != self.secili and self.gorev is None:
            self.panel.mesaj(a.mesaj)
        self.secili = no
        self._gecmis = [n for n in self._gecmis if n != no] + [no]
        altlar = []
        if self._uydu(a):
            altlar.append((a.uydu, self._uydu(a).name()))
        altlar += [(n, self._katman(n).name()) for n in self._ayni_yerdekiler(no) if n != no]
        if a.alt not in [n for n, _ in altlar]:
            a.alt, a.oran = (altlar[0][0] if altlar else ""), 100
        su = rapor.su_yaz(a.sonuc, a.hektar)
        self.panel.sonuc_goster(self._katman(no).name(), a.istek, a.sonuc, altlar, a.alt, a.oran,
                                f"Su olabilecek alan: {su}." if su else "")
        self._alan_notu()
        if gorunum:
            self._gorunumu_kur()
        self._orani_uygula()

    # Analiz katmanın içinde saklanır: proje yeniden açılınca ya da katman çoğaltılınca geri gelir.

    def _izle(self, *katmanlar):
        for katman in katmanlar:
            if katman is not None and katman.id() not in self._izlenen:
                self._izlenen.add(katman.id())
                katman.nameChanged.connect(self._ad_degisti)
                katman.dataSourceChanged.connect(self._ayikla)
                katman.opacityChanged.connect(self._saydamlik_degisti)

    def _kaydi_al(self, katman):
        """Katmandaki analizi tanı. Kaydedilirken seçili olduğunu döndür."""
        metin = katman.customProperty(_OZELLIK)
        if not metin:
            return False
        try:
            a, secili = _analiz_oku(metin)
        except (KeyError, TypeError, ValueError):
            return False  # başka bir sürümün kaydı; harita yine de kullanılabilir
        if not _ayni_dosya(katman, a.sonuc.yol):
            return False  # dosyası bulunamadı ya da kayıt başka katmanın stiliyle geldi
        self.analizler[katman.id()] = a
        self._izle(katman, self._uydu(a))
        return secili

    def _geri_yukle(self, *_):
        """Kaydedilmiş projedeki haritaların grafiği, raporu ve karşılaştırması geri gelsin."""
        self.analizler, self.secili = {}, ""
        self._aciliyor = True
        QTimer.singleShot(0, self._acildi)
        secili = [no for no, k in QgsProject.instance().mapLayers().items() if self._kaydi_al(k)]
        if self.analizler:
            self._sec((secili or list(self.analizler))[-1], gorunum=False)
            self._gorunen_degisti()
            if self.sinir is None:  # aynı alanda çalışmaya devam edilebilsin
                a = self.analizler[self.secili]
                self.sinir, self.hektar, self.halka = QgsGeometry(a.sinir), a.hektar, QgsGeometry(a.halka)
                self.panel.alan_goster(self.hektar)
                self._alani_goster()

    def _acildi(self):
        if self._katman(self.secili):
            self.iface.setActiveLayer(self._katman(self.secili))
        self._aciliyor = False

    def _kaydediliyor(self, *_):
        """Kaydırıcının geçici soluklaştırması projeye yazılmasın, karşılaştırma yazılsın."""
        for no, a in self.analizler.items():
            if self._katman(no):
                self._katman(no).setCustomProperty(_OZELLIK, _analiz_yaz(a, no == self.secili))
        if self._soluk:
            self._soluklastir()
            QTimer.singleShot(0, self._kaydedildi)

    def _kaydedildi(self):
        with QgsProject.blockDirtying(QgsProject.instance()):
            self._gorunen_degisti()

    def _katman_eklendi(self, katmanlar):
        for katman in katmanlar:
            # Soluk katmandan çoğaltılan kopya görünmez kalmasın; işaret kopyaya da geçer.
            if katman.id() not in self._soluk and katman.customProperty(_ASIL) is not None:
                katman.setOpacity(float(katman.customProperty(_ASIL)))
                katman.removeCustomProperty(_ASIL)
            if katman.id() not in self.analizler:
                self._kaydi_al(katman)
                if katman.id() in self.analizler:
                    self.analizler[katman.id()].oran = 100

    def _ad_degisti(self):
        if self.secili in self.analizler:
            self._sec(self.secili, gorunum=False)

    def _alan_notu(self):
        a = self.analizler.get(self.secili)
        # Kayıtta koordinatlar yuvarlanır; bir metreden küçük fark aynı alandır.
        baska = a is not None and self.sinir is not None and a.sinir.hausdorffDistance(self.sinir) > 1e-5
        self.panel.baska_alan(a.hektar if baska else None)

    def _ayni_yerdekiler(self, no):
        """Alanı bununkiyle örtüşen haritalar. Başka yerdeki harita üstüne konup karşılaştırılamaz."""
        sinir = self.analizler[no].sinir
        return [n for n, b in self.analizler.items() if self._katman(n) and b.sinir.intersects(sinir)]

    def _ekrana_giriyor(self, no):
        kapsam, katman = self.tuval.extent(), self._katman(no)
        return kapsam.isEmpty() or katman is not None and kapsam.intersects(
            self.tuval.mapSettings().layerExtentToOutputExtent(katman, katman.extent()))

    # Neyin göründüğünü QGIS'in katman listesi belirler; panel ona uyar.

    def _gorunur(self, no):
        dugum, katman = self.agac.findLayer(no) if no else None, self._katman(no)
        return (dugum is not None and dugum.isVisible() and katman is not None and katman.isValid()
                and katman.isInScaleRange(self.tuval.scale())
                and self._soluk.get(no, katman.opacity()) > 0)

    def _gorunenler(self):
        """Ekranda görünen harita ve uydu görüntülerimiz, üstten alta: [(katman, analiz)]."""
        sahip = {b.uydu: n for n, b in self.analizler.items() if self._uydu(b)}
        if self.secili in self.analizler and self._uydu(self.analizler[self.secili]):
            sahip[self.analizler[self.secili].uydu] = self.secili
        sahip.update({n: n for n in self.analizler})
        acik = [(k.id(), sahip[k.id()]) for k in self.agac.layerOrder()
                if k.id() in sahip and self._gorunur(k.id())]
        # İki ayrı yerin haritası açıksa bakılan yerdekiler anlatılır.
        yer = next((no for _, no in acik if self._ekrana_giriyor(no)), acik[0][1] if acik else "")
        yakin = self._ayni_yerdekiler(yer) if yer else []
        return [(k, no) for k, no in acik if no in yakin]

    def _gorunumu_kur(self):
        goster = {self.secili, self.analizler[self.secili].alt}
        bizim = {n for no, b in self.analizler.items() for n in (no, b.uydu) if n}
        # Ağacın sinyallerini engelleme: QGIS haritayı onlarla yeniliyor.
        self._kuruluyor = True
        for grup in self.agac.findGroups(True):
            icerik = {d.layerId() for d in grup.findLayers()}
            if grup.customProperty("indeks_haritasi") and icerik and icerik <= bizim - goster:
                # Bütünüyle gizlenen sonucun grubu kapansın: listede kapalı olduğu görülsün, tek tıkla açılsın.
                grup.setItemVisibilityChecked(False)
                for dugum in grup.findLayers():
                    dugum.setItemVisibilityChecked(True)
                bizim -= icerik
        for dugum in filter(None, map(self.agac.findLayer, bizim)):
            if dugum.layerId() in goster:
                dugum.setItemVisibilityCheckedParentRecursive(True)
            else:
                dugum.setItemVisibilityChecked(False)
        self._kuruluyor = False

    def _soluklastir(self, no="", oran=1.0):
        """Yalnız bu katmanı soluklaştır, öncekine kendi saydamlığını geri ver."""
        self._soluyor = True
        for eski in [n for n in self._soluk if n != no or oran == 1]:
            asil = self._soluk.pop(eski)
            if self._katman(eski):
                self._katman(eski).setOpacity(asil)
                self._katman(eski).removeCustomProperty(_ASIL)
                self._katman(eski).triggerRepaint()
        if no and oran < 1:
            katman = self._katman(no)
            asil = self._soluk.setdefault(no, katman.opacity())
            katman.setCustomProperty(_ASIL, asil)
            katman.setOpacity(asil * oran)
            katman.triggerRepaint()
        self._soluyor = False

    def _saydamlik_degisti(self, _):
        """Kullanıcı saydamlığı QGIS'ten verdi: o değer katmanındır, kaydırıcı o katmanın ucuna gider."""
        if self._soluyor or self.secili not in self.analizler:
            return
        no = self.sender().id()
        soluktu = self._soluk.pop(no, None) is not None
        self.sender().removeCustomProperty(_ASIL)
        if no == self.secili:
            self.analizler[no].oran = 100
        elif soluktu:
            self.analizler[self.secili].oran = 0
        self._gorunen_degisti()

    def _orani_uygula(self):
        """Üstteki katmanı soluklaştır. Karşılaştırılan daha üstteyse oran ona ters uygulanır."""
        a, ilk = self.analizler[self.secili], [k for k, _ in self._gorunenler()[:2]]
        cift = set(ilk) == {self.secili, a.alt}
        self._tek = "" if cift or not ilk else ilk[0]
        if not cift:
            a.oran = 0 if ilk and ilk[0] == a.alt else 100  # tek katman görünüyor, kaydırıcı onun ucunda
        self.panel.kaydirici(a.oran)
        oran = a.oran / 100 if ilk and ilk[0] == self.secili else 1 - a.oran / 100
        if cift and oran == 1 and ilk[1] in self.analizler:
            # Alanı daha büyük olan ya da üsttekinin boş piksellerinden görünen alttaki harita karışmasın.
            self._soluklastir(ilk[1], 0)
        else:
            self._soluklastir(ilk[0] if cift else "", oran)
        # Etiketi seçim değil, ekranda gerçekten çizilenler belirler.
        adlar = [self._katman(k).name() for k in ilk[:1 + cift]]
        if cift and oran in (0, 1):
            adlar = adlar[:1] if oran else adlar[1:]
        self.panel.kapali(not self._gorunur(self.secili))
        self.etiket.setText("  +  ".join(adlar))
        self.etiket.adjustSize()
        self._cizilen = ilk[:1 + cift]
        self._etiketi_yerlestir()

    def _oran_degisti(self, oran):
        if self.secili in self.analizler:
            a = self.analizler[self.secili]
            if {k for k, _ in self._gorunenler()[:2]} != {self.secili, a.alt}:
                self._gorunumu_kur()  # kapatılmış olan öteki haritayı geri getir
            a.oran = oran
            self._orani_uygula()

    def _alt_degisti(self, no):
        if self.secili in self.analizler:
            self.analizler[self.secili].alt = no
            self._gorunumu_kur()
            self._orani_uygula()

    def _gorunen_degisti(self, *_):
        """Görünürlük, sıra veya ölçek değişti: panel gerçekten görünen haritaları anlatsın."""
        if self._kuruluyor or self.secili not in self.analizler:
            return
        if self.agac.findLayer(self.secili) is None:
            return  # siliniyor; kalanı _ayikla düzenler
        gorunen, a = self._gorunenler()[:2], self.analizler[self.secili]
        if not gorunen or {k for k, _ in gorunen} == {self.secili, a.alt}:
            if self._tek == a.alt or self._tek == self.secili and gorunen and gorunen[0][0] == a.alt:
                a.oran = 100 if self._tek == a.alt else 0  # kapalı olan açıldı: ekrana o gelsin
            self._orani_uygula()
            return
        (ust, no), alttaki = gorunen[0], gorunen[1][0] if len(gorunen) > 1 else ""
        if ust == a.alt and alttaki != self.secili and ust not in self.analizler:
            alttaki = ust  # yalnız uydu görüntüsü açık
        elif ust != no:
            alttaki = ust
        secenek = {self.analizler[no].uydu, *self._ayni_yerdekiler(no)} - {no}
        if alttaki in secenek and self.analizler[no].alt != alttaki:
            self.analizler[no].alt, self.analizler[no].oran = alttaki, 100
        if no != self.secili and ust == no:
            self.analizler[no].oran = 100  # yeni açılan harita ekrana gelsin
        self._sec(no, gorunum=False)

    def _katman_secildi(self, katman):
        if (katman is not None and katman.id() in self.analizler and katman.id() != self.secili
                and not self._aciliyor):
            self._sec(katman.id())

    def _dugum_secildi(self, *_):
        """Sonucun grubuna tıklamak, içindeki haritaya tıklamak gibidir."""
        dugum = self.iface.layerTreeView().currentNode()
        if dugum is not None and not self._aciliyor and dugum.customProperty("indeks_haritasi"):
            for no in (d.layerId() for d in dugum.findLayers()):
                if no in self.analizler:
                    if no != self.secili:
                        self._sec(no)
                    return

    def _katman_silindi(self, silinen=()):
        self._izlenen.difference_update(silinen)
        for no in silinen:
            self._soluk.pop(no, None)
        if {n for no, a in self.analizler.items() for n in (no, a.uydu)}.intersection(silinen):
            self._ayikla()

    def _ayikla(self):
        """Katmanı silinen ya da dosyası değiştirilen analizleri bırak."""
        giden = [n for n, a in self.analizler.items() if not _ayni_dosya(self._katman(n), a.sonuc.yol)]
        uydular = {self.analizler.pop(n).uydu for n in giden} - {a.uydu for a in self.analizler.values()}
        if not self.analizler:
            self._soluklastir()
            self._sonuclari_birak()
            return
        # Haritası silinen uydu görüntüsü öteki sonuçların önünü kapatmasın.
        self._kuruluyor = True
        for dugum in filter(None, (self.agac.findLayer(u) for u in uydular if u)):
            dugum.setItemVisibilityChecked(False)
        self._kuruluyor = False
        gorunen = [sahip for _, sahip in self._gorunenler()]
        ekrandaydi = bool(set(self._cizilen) & set(giden))
        if self.secili in self.analizler and self.agac.findLayer(self.secili) is None:
            return  # grubu siliniyor, sırası gelecek
        if self.secili in self.analizler:
            # Karşılaştırıldığı harita silindiyse yerine geçen uydu görüntüsü de açılsın.
            self._sec(self.secili, gorunum=self.analizler[self.secili].alt in giden and self._gorunur(self.secili))
        elif ekrandaydi and len(gorunen) == 1 and self._gorunenler()[0][0] == gorunen[0]:
            self._sec(gorunen[0])  # tek harita kaldı: panelde seçili görünen uydu görüntüsü de açılsın
        elif gorunen:  # ekranda hâlâ bir karşılaştırma var, ona dokunma
            self._sec(gorunen[0], gorunum=False)
            self._gorunen_degisti()
        else:
            self._sec(next((n for n in reversed(self._gecmis) if n in self.analizler), next(iter(self.analizler))))

    def _sonuclari_birak(self):
        self.analizler, self.secili, self._gecmis, self._cizilen = {}, "", [], []
        self.panel.mesaj("")
        self.panel.sonuc_gizle()
        self.etiket.hide()

    def _etiketi_yerlestir(self):
        adlar = self.etiket.text()
        cizilen = [k for k in self._cizilen if self._katman(k)]
        # Harita başka yere kaydırıldıysa sonuç ekranda değildir.
        disarida = not any(map(self._ekrana_giriyor, cizilen))
        if disarida and cizilen and self._gorunenler() and self._gorunenler()[0][0] not in cizilen:
            self._gorunen_degisti()  # açık duran başka bir haritanın yerine gelindi
            return
        self.panel.gorunen(adlar if cizilen else "", disarida)
        self.etiket.setVisible(bool(adlar and cizilen) and not disarida)
        # Üstte QGIS'in uyarı çubuğu altında kalırdı. Tuval boyutu değişince kapsam da değişir.
        self.etiket.move(8, self.tuval.height() - self.etiket.height() - 8)

    # --- dışa aktarma

    def _aktar(self, tur):
        a, harita = self.analizler.get(self.secili), self._katman(self.secili)
        if a is None or harita is None:
            return
        baslik, suzgec, uzanti = {
            "pdf": ("Raporu kaydet", "PDF (*.pdf)", ".pdf"),
            "png": ("Raporu kaydet", "PNG (*.png)", ".png"),
            "grafik": ("Grafiği kaydet", "PNG (*.png)", "_grafik.png"),
            "csv": ("Tabloyu kaydet", "CSV (*.csv)", ".csv"),
        }[tur]
        oneri = Path(harita.source()).parent / (harita.name().replace(", ", " ") + uzanti)
        yol, _ = QFileDialog.getSaveFileName(self.iface.mainWindow(), baslik, str(oneri), suzgec)
        if not yol:
            return
        if not Path(yol).suffix:
            yol += Path(uzanti.replace("_grafik", "")).suffix
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            if tur == "csv":
                rapor.csv_yaz(yol, a.istek, a.sonuc, a.hektar, a.sinir)
            elif tur == "grafik":
                grafik.png_yaz(yol, a.istek, a.sonuc)
            else:
                yaz = rapor.pdf_yaz if tur == "pdf" else rapor.png_yaz
                yaz(yol, a.istek, a.sonuc, a.hektar, harita, self._uydu(a), a.sinir)
        except rapor.YazmaHatasi as hata:
            self.panel.mesaj(str(hata))
            return
        except Exception as hata:
            self.panel.mesaj(f"Dosya hazırlanamadı. {hata}")
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.panel.mesaj(f"Kaydedildi: {Path(yol).name}")

    # --- kapanış

    def _sifirla(self):
        if self.gorev is not None:
            # Yeni proje, eski projenin görevinin bitmesini beklemesin.
            gorev, self.gorev = self.gorev, None
            self._birakilan.append(gorev)
            gorev.cancel()
            self.panel.calisma(False)
        self.panel.komut.clear()  # alan gibi istek de kapanan projeye aitti
        self.panel._coz()
        self.sinir = self.halka = self.hektar = None
        self._vazgec()
        self._alani_goster()
        self._sonuclari_birak()

    def unload(self):
        # Okumaları görev kendi iş parçacığında bekler. Ana döngüyü durdurma.
        self._soluklastir()  # kaydırıcı artık yok
        self._sifirla()  # geç gelen sinyaller silinen panele de ulaşmaz
        proje = QgsProject.instance()
        proje.cleared.disconnect(self._sifirla)
        proje.layersAdded.disconnect(self._altlik_dugmesi)
        proje.layersRemoved.disconnect(self._altlik_dugmesi)
        proje.layersRemoved.disconnect(self._katman_silindi)
        proje.layersAdded.disconnect(self._katman_eklendi)
        proje.readProject.disconnect(self._geri_yukle)
        proje.writeProject.disconnect(self._kaydediliyor)
        for katman in filter(None, map(self._katman, self._izlenen)):
            katman.nameChanged.disconnect(self._ad_degisti)
            katman.dataSourceChanged.disconnect(self._ayikla)
            katman.opacityChanged.disconnect(self._saydamlik_degisti)
        self.agac.visibilityChanged.disconnect(self._gorunen_degisti)
        self.agac.layerOrderChanged.disconnect(self._gorunen_degisti)
        self.agac.customLayerOrderChanged.disconnect(self._gorunen_degisti)
        self.agac.hasCustomLayerOrderChanged.disconnect(self._gorunen_degisti)
        self.iface.currentLayerChanged.disconnect(self._katman_secildi)
        self.liste.currentChanged.disconnect(self._dugum_secildi)
        self.tuval.destinationCrsChanged.disconnect(self._crs_degisti)
        self.tuval.extentsChanged.disconnect(self._etiketi_yerlestir)
        self.tuval.scaleChanged.disconnect(self._gorunen_degisti)
        self.panel.visibilityChanged.disconnect(self._gorunurluk)
        for oge in (self.bant, self.isaret):
            self.tuval.scene().removeItem(oge)
        self.arac.bant = self.kare.bant = self.duzenle.bant = self.duzenle.isaret = None
        self.bant = self.isaret = None
        for arac in (self.arac, self.kare, self.duzenle):
            arac.deleteLater()
        self.etiket.deleteLater()
        self.panel.bekle.stop()
        self.iface.removeDockWidget(self.panel)
        self.panel.deleteLater()
        self.iface.removeToolBarIcon(self.eylem)
        self.iface.removePluginMenu(AD, self.eylem)
        self.eylem.deleteLater()
