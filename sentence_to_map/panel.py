"""Sağ panel: cümle yaz, analizi başlat. Elle ayarlar isteğe bağlıdır ve yalnız cümleyi yazar."""

import re
import time
from datetime import date, timedelta

from qgis.PyQt.QtCore import QDate, QLocale, QSignalBlocker, Qt, QTimer, QUrl, pyqtSignal
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDateEdit, QDockWidget, QFormLayout, QFrame, QHBoxLayout,
    QLabel, QLineEdit, QMenu, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSlider,
    QStackedWidget, QToolButton, QVBoxLayout, QWidget,
)

from .cekirdek import komut
from .grafik import Grafik


AD = "Sentence to Map"
KILAVUZ = "https://umutceyran.com/indeks-haritasi/#kilavuz"
EN_BUYUK_ALAN_KM2 = 250  # hesap.py'deki sınırla aynı
HAZIR_KARELER = (1, 10, 50, 100, EN_BUYUK_ALAN_KM2)
INDEKS_ANLAMI = {"NDVI": "bitki yeşilliği", "NBR": "yangın izi", "NDWI": "su"}
ORNEKLER = (
    "Geçen ay yeşillik",
    "2024 yazında su",
    "15 Temmuz 2024 NDVI",
    "2025 yılı bitki örtüsü",
    "Haziran 2022 yangın izi",
)
MOD_ADI = {
    komut.GUNLUK: "Günlük", komut.AYLIK: "Aylık", komut.MEVSIMLIK: "Mevsimlik",
    komut.YILLIK: "Yıllık", komut.ARALIK: "Özel",  # "Aralık" ay adıyla karışır
}
MOD_ANLAMI = {
    komut.GUNLUK: "Seçilen güne en yakın, az bulutlu görüntü.",
    komut.AYLIK: "Aydaki bulutsuz günlerin orta değeri (ortanca).",
    komut.MEVSIMLIK: "Üç ayın ortalaması; her ay eşit ağırlıkta.",
    komut.YILLIK: "On iki ayın ortalaması; her ay eşit ağırlıkta.",
    komut.ARALIK: "İki tarih arasındaki bulutsuz günlerin orta değeri (ortanca).",
}
INDEKS_NOTU = {
    "NDVI": "Yeşil, bitkinin sık olduğu yerdir; ağaç, ekin ve otu ayırmaz. Su üstünde bu değer güvenilir değildir; deniz kahverengi, sarı veya yeşil çıkabilir.",
    "NBR": "Mor ve kahverengi, yanmış veya çıplak yer olabilir. Su üstünde bu değer güvenilir değildir.",
    "NDWI": "Mavi, su olabilir. Gölge, ıslak zemin ve parlak çatılar da mavi çıkabilir. Parlayan açık deniz, otlu veya sığ su eksik kalabilir.",
}
YANGIN_NOTU = "Dönemin sonunda çıkan yangın haritada görünmeyebilir."
_IPUCU = {
    "ciz": "Sol tıkla köşe ekleyin, sağ tıkla bitirin. Geri veya Sil tuşu son köşeyi siler.",
    "kare": "Karenin ortası olacak yere tıklayın; harita oraya yakınlaşır.",
    "duzenle": "Köşeyi sürükleyerek taşıyın. Kenarı sürükleyince yeni köşe eklenir. "
               "Köşeye sağ tıklayınca silinir.",
}
_AYLAR = (
    "Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
    "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık",
)
_MEVSIMLER = {"Kış": 12, "İlkbahar": 3, "Yaz": 6, "Sonbahar": 9}


def tarih_yaz(gun):
    return f"{gun.day} {_AYLAR[gun.month - 1]} {gun.year}"


def ay_yaz(gun):
    return f"{_AYLAR[gun.month - 1]} {gun.year}"


def aralik_yaz(ilk, son):
    if ilk == son:
        return tarih_yaz(ilk)
    if (ilk.year, ilk.month) == (son.year, son.month):
        return f"{ilk.day}-{tarih_yaz(son)}"
    return f"{tarih_yaz(ilk)} – {tarih_yaz(son)}"


def donem_yaz(istek):
    """Dönemin kısa adı: "Yaz 2024", "Temmuz 2024", "2024"."""
    ilk, son = istek.baslangic, istek.bitis
    if istek.mod == komut.AYLIK:
        return ay_yaz(ilk)
    if istek.mod == komut.MEVSIMLIK:
        ad = next(a for a, ay in _MEVSIMLER.items() if ay == ilk.month)
        return f"{ad} {ilk.year}-{ilk.year + 1}" if ilk.month == 12 else f"{ad} {ilk.year}"
    if istek.mod == komut.YILLIK:
        return str(ilk.year)
    return aralik_yaz(ilk, son)


def istek_yaz(istek):
    return f"{istek.indeks}, {donem_yaz(istek)}"


def alan_yaz(hektar):
    """100 hektardan küçükse hektar, büyükse km²."""
    deger, birim = (hektar, "ha") if hektar < 99.95 else (hektar / 100, "km²")
    basamak = 2 if deger < 10 else 1
    return f"{deger:.{basamak}f}".rstrip("0").rstrip(".").replace(".", ",") + " " + birim


def _baslik(metin):
    yazi = QLabel(metin)
    font = yazi.font()
    font.setBold(True)
    yazi.setFont(font)
    return yazi


def _tarih_kutusu():
    kutu = QDateEdit()
    kutu.setLocale(QLocale(QLocale.Language.Turkish, QLocale.Country.Turkey))
    kutu.setDisplayFormat("dd.MM.yyyy")
    kutu.setCalendarPopup(True)
    kutu.setKeyboardTracking(False)  # yarım yazılmış tarih cümleyi değiştirmesin
    # Sınır dışı tarih sessizce değişmesin; nedenini komut.istek_kur söyler.
    kutu.setDateRange(QDate(2000, 1, 1), QDate(2099, 12, 31))
    kutu.setDate(QDate.currentDate())
    return kutu


def _secim(adlar):
    kutu = QComboBox()
    kutu.addItems(adlar)
    return kutu


class _KutuSuzgeci:
    """Paneli kaydırırken üstünden geçilen kutunun değeri değişmesin; tarih baştan yazılabilsin."""

    def eventFilter(self, nesne, olay):
        if olay.type() == olay.Type.Wheel and not nesne.hasFocus():
            olay.ignore()
            return True
        if olay.type() == olay.Type.FocusIn:
            self._yazilan = ""
        if olay.type() == olay.Type.KeyPress and isinstance(nesne, QDateEdit):
            if self._tarih_tamamlandi(nesne, olay):
                return True
            yazi, secilen = nesne.findChild(QLineEdit), nesne.findChild(QLineEdit).selectedText()
            if olay.text().isdigit() and secilen == yazi.text():
                # Qt, tümü seçiliyken yazılan günün ilk rakamını yutuyor; günden başlat.
                nesne.setSelectedSection(QDateEdit.Section.DaySection)
            elif olay.text() and olay.text() in "./- " and secilen.isdigit():
                return True  # iki rakamdan sonra Qt kendisi ilerledi; nokta bir bölüm daha atlatmasın
        return super().eventFilter(nesne, olay)

    def _tarih_tamamlandi(self, kutu, olay):
        """Baştan yazılan tarihi bütün olarak oku: Qt, ay 30 günlükken yazılan 31'i sessizce 30 yapıyor."""
        harf, tab = olay.text(), olay.key() == Qt.Key.Key_Tab
        if harf.isdigit():
            tumu = kutu.findChild(QLineEdit).selectedText() == kutu.text()
            if tumu or not self._yazilan and kutu.currentSection() == QDateEdit.Section.DaySection:
                self._yazilan = harf
            elif self._yazilan:
                self._yazilan += harf
        elif self._yazilan and (tab or harf and harf in "./- "):
            self._yazilan = self._yazilan.rstrip(".") + "."
        else:
            self._yazilan = ""
        parca = (re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", self._yazilan)
                 or re.fullmatch(r"(\d\d)\.?(\d\d)\.?(\d{4})", self._yazilan))
        if not parca:
            return False
        yazilan, self._yazilan = self._yazilan, ""
        gun, ay, yil = map(int, parca.groups())
        tarih = QDate(yil, ay, gun)
        if not tarih.isValid():
            self.bekle.stop()  # az önce yazılmış cümle uyarıyı silmesin
            with QSignalBlocker(kutu):
                kutu.setDate(kutu.date())  # yarım kalan yazıyı eski tarihe döndür
            self.istek, self._tarih_bekliyor = None, False
            self._hazirlik()
            uyari = f"{yazilan} takvimde yok, kutuda {kutu.text()} kaldı. Tarihi yeniden yazın."
            self._olmayan = kutu, kutu.date(), uyari
            self.ozet.setText(uyari)
        elif kutu.minimumDate() <= tarih <= kutu.maximumDate():
            onceki, self._olmayan = kutu.date(), None
            kutu.setDate(tarih)
            if tarih == onceki:
                self._elle()
        else:
            return False
        return True


class Panel(_KutuSuzgeci, QDockWidget):
    basla = pyqtSignal()
    alt_secildi = pyqtSignal(str)
    kare_secildi = pyqtSignal(int)

    def __init__(self, parent):
        super().__init__(AD, parent)
        self.setObjectName("IndeksHaritasiPanel")
        self.istek = None
        self._alan_var = False
        self._buyuk = False
        self._baska = None  # görünen sonuç başka bir alana aitse o alan, hektar
        self._calisiyor = False
        self._bekliyor = False  # komut hazır, alan seçilince başlayacak
        self._kip = None  # None, "ciz", "kare" veya "duzenle"
        self._olmayan = None  # takvimde olmayan tarih yazılan kutu, kutuda kalan tarih, uyarı
        self._yazilan = ""  # tarih kutusuna baştan yazılmakta olan tarih
        self._tarih_bekliyor = False  # kutuya yazılan tarih daha okunmadı
        self._tarih_kaydi = 0.0  # ters girilen tarih yüzünden öteki kutunun değiştiği an
        self._basis = 0.0  # başlat düğmesine basıldığı an
        kaydir = QScrollArea()
        kaydir.setWidgetResizable(True)
        kaydir.setFrameShape(QFrame.Shape.NoFrame)
        kaydir.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        govde = QWidget()
        kaydir.setWidget(govde)
        self.setWidget(kaydir)
        self.kaydir = kaydir
        duzen = QVBoxLayout(govde)
        self._komut_kur(duzen)
        self._ayar_kur(duzen)
        self._alan_kur(duzen)
        self._sonuc_kur(duzen)
        duzen.addStretch()

        # Uzun yazı alt satıra geçsin, paneli genişletip haritayı kaydırmasın.
        for yazi in (self.ozet, self.alan, self.ipucu, self.mod_anlami, self.sonuc, self.tarih_notu,
                     self.sonuc_adi, self.alan_notu, self.indeks_notu, self.gorunen_yazi):
            yazi.setWordWrap(True)
            politika = yazi.sizePolicy()
            politika.setHorizontalPolicy(QSizePolicy.Policy.Ignored)
            yazi.setSizePolicy(politika)
        # Kapalı bölümler açılınca da sığsın; yoksa yazıların kenarı kesiliyor.
        kenar = duzen.contentsMargins().left() + duzen.contentsMargins().right()
        en = max([govde.minimumSizeHint().width()] + [
            b.minimumSizeHint().width() + kenar for b in (self.ayarlar, self.sonuc_kutusu)])
        kaydir.setMinimumWidth(en + kaydir.verticalScrollBar().sizeHint().width() + 2)

        self.bekle = QTimer(self)
        self.bekle.setSingleShot(True)
        self.bekle.setInterval(300)
        self.bekle.timeout.connect(self._coz)
        self.komut.textChanged.connect(self._yazildi)
        self.komut.returnPressed.connect(self._basla)
        self.baslat.pressed.connect(self._basildi)
        self.baslat.clicked.connect(self._basla)
        self.calisma(False)
        self._coz()

    # --- kurulum

    def _komut_kur(self, duzen):
        satir = QHBoxLayout()
        satir.addWidget(_baslik("Ne görmek istiyorsunuz?"), 1)
        self.ornek = QToolButton()
        self.ornek.setText("Örnekler")
        self.ornek.setAutoRaise(True)
        self.ornek.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.ornek)
        for metin in ORNEKLER:
            menu.addAction(metin).triggered.connect(lambda *_, m=metin: self.komut.setText(m))
        self.ornek.setMenu(menu)
        self.ornek.setMinimumWidth(self.ornek.sizeHint().width() + 14)  # ok, yazının üstüne binmesin
        satir.addWidget(self.ornek)
        self.yardim = QToolButton()
        self.yardim.setText("Yardım")
        self.yardim.setToolTip("Kullanım kılavuzunu tarayıcıda açar.")
        self.yardim.setAutoRaise(True)
        self.yardim.clicked.connect(lambda *_: QDesktopServices.openUrl(QUrl(KILAVUZ)))
        satir.addWidget(self.yardim)
        duzen.addLayout(satir)
        self.komut = QLineEdit()
        self.komut.setPlaceholderText("Örneğin: Temmuz 2024 yeşillik")
        self.komut.setClearButtonEnabled(True)
        duzen.addWidget(self.komut)
        self.ozet = self._sabit_yazi(3)  # cümle uzayınca altındaki düğme kaymasın
        duzen.addWidget(self.ozet)
        self.baslat = QPushButton("Analizi başlat")
        suren = QWidget()
        satir = QHBoxLayout(suren)
        satir.setContentsMargins(0, 0, 0, 0)
        self.ilerleme = QProgressBar()
        self.iptal = QPushButton("İptal")
        satir.addWidget(self.ilerleme, 1)
        satir.addWidget(self.iptal)
        self.islem = QStackedWidget()  # düğme ile ilerleme çubuğu aynı yeri kullanır
        self.islem.addWidget(self.baslat)
        self.islem.addWidget(suren)
        self.islem.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        duzen.addWidget(self.islem)

    @staticmethod
    def _sabit_yazi(satir):
        """Yazısı değişince altındaki düğmeleri kaydırmayan etiket."""
        yazi = QLabel()
        yazi.setMinimumHeight(satir * yazi.fontMetrics().lineSpacing() + 2)
        yazi.setAlignment(Qt.AlignmentFlag.AlignTop)
        return yazi

    def _alan_kur(self, duzen):
        duzen.addWidget(_baslik("Alan"))
        self.ciz = QPushButton("Alan çiz")
        self.kare = QToolButton()
        self.kare.setText("Hazır kare")
        self.kare.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.kare.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        menu = QMenu(self.kare)
        for km2 in HAZIR_KARELER:
            menu.addAction(f"{km2} km²").triggered.connect(lambda *_, a=km2: self.kare_secildi.emit(a))
        self.kare.setMenu(menu)
        self.duzenle = QPushButton("Düzenle")
        self.git = QPushButton("Yakınlaş")
        self.sil = QPushButton("Sil")
        # Yazı değişince panel genişleyip çizim sırasında haritayı kaydırmasın.
        for dugme, oteki in ((self.ciz, "Vazgeç"), (self.duzenle, "Bitti")):
            yazi = dugme.text()
            dugme.setText(oteki)
            en = dugme.sizeHint().width()
            dugme.setText(yazi)
            dugme.setMinimumWidth(max(en, dugme.sizeHint().width()))
        for ikili in ((self.ciz, self.kare), (self.duzenle, self.git, self.sil)):
            satir = QHBoxLayout()
            for dugme in ikili:
                satir.addWidget(dugme, 1)
            duzen.addLayout(satir)
        self.alan = QLabel()
        duzen.addWidget(self.alan)
        self.ipucu = self._sabit_yazi(3)
        duzen.addWidget(self.ipucu)
        self.altlik = QPushButton("Altlık harita ekle")
        duzen.addWidget(self.altlik)
        self.sonuc = QLabel()
        self.sonuc.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.sonuc.setTextFormat(Qt.TextFormat.PlainText)
        duzen.addWidget(self.sonuc)

    def _ayar_kur(self, duzen):
        self.ayar_ac = QToolButton()
        self.ayar_ac.setText("Elle ayarla (isteğe bağlı)")
        self.ayar_ac.setCheckable(True)
        self.ayar_ac.setAutoRaise(True)
        self.ayar_ac.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.ayar_ac.setArrowType(Qt.ArrowType.RightArrow)
        duzen.addWidget(self.ayar_ac)
        self.ayarlar = QWidget()
        ic = QVBoxLayout(self.ayarlar)
        ic.setContentsMargins(0, 0, 0, 0)
        satir = QHBoxLayout()
        satir.setSpacing(0)
        self.modlar = QButtonGroup(self)
        self.mod_dugmesi = {}
        for sira, (mod, ad) in enumerate(MOD_ADI.items()):
            dugme = QToolButton()
            dugme.setText(ad)
            dugme.setCheckable(True)
            dugme.setToolTip(MOD_ANLAMI[mod])
            dugme.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            self.modlar.addButton(dugme, sira)
            self.mod_dugmesi[mod] = dugme
            satir.addWidget(dugme)
        ic.addLayout(satir)
        self.mod_anlami = QLabel()
        ic.addWidget(self.mod_anlami)

        yillar = [str(y) for y in range(QDate.currentDate().year(), komut.EN_ERKEN.year - 1, -1)]
        self.gun = _tarih_kutusu()
        self.ay, self.ay_yili = _secim(_AYLAR), _secim(yillar)
        # Kış, bittiği yılla seçilir; aralıkta başlayan kış gelecek yılındır.
        gelecek = [str(int(yillar[0]) + 1)] if QDate.currentDate().month() == 12 else []
        self.mevsim, self.mevsim_yili = _secim(_MEVSIMLER), _secim(gelecek + yillar)
        self.yil = _secim(yillar)
        self.baslangic, self.bitis = _tarih_kutusu(), _tarih_kutusu()
        self.girdiler = QStackedWidget()
        for kutular in (
            (("Gün", self.gun),),
            (("Ay", self.ay), ("Yıl", self.ay_yili)),
            (("Mevsim", self.mevsim), ("Yıl", self.mevsim_yili)),
            (("Yıl", self.yil),),
            (("Başlangıç", self.baslangic), ("Bitiş", self.bitis)),
        ):
            sayfa = QWidget()
            form = QFormLayout(sayfa)
            form.setContentsMargins(0, 0, 0, 0)
            form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            for ad, kutu in kutular:
                form.addRow(ad, kutu)
            self.girdiler.addWidget(sayfa)
        self.girdiler.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        ic.addWidget(self.girdiler)
        # Uyarı kutuların altında çıkar: üstte çıksaydı kutular farenin altından kayardı.
        self.tarih_notu = QLabel("Bitiş başlangıçtan önceydi, öteki tarih kaydırıldı. Kontrol edip başlatın.")
        self.tarih_notu.hide()
        ic.addWidget(self.tarih_notu)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.indeks = QComboBox()
        for ad, anlam in INDEKS_ANLAMI.items():
            self.indeks.addItem(f"{ad} – {anlam}", ad)
        form.addRow("İndeks", self.indeks)
        ic.addLayout(form)
        self.uydu = QCheckBox("Uydu görüntüsünü de ekle")
        self.uydu.setToolTip("Haritanın altına aynı döneme ait gerçek renkli Sentinel-2 görüntüsü gelir.")
        self.uydu.setChecked(True)
        ic.addWidget(self.uydu)
        duzen.addWidget(self.ayarlar)
        self.ayarlar.hide()

        self.ayar_ac.toggled.connect(self._ayar_goster)
        for dugme in self.modlar.buttons():
            dugme.clicked.connect(self._mod_secildi)
        self._kutular = (
            self.gun, self.ay, self.ay_yili, self.mevsim, self.mevsim_yili,
            self.yil, self.baslangic, self.bitis, self.indeks,
        )
        for kutu in self._kutular:
            sinyal = kutu.dateChanged if isinstance(kutu, QDateEdit) else kutu.currentIndexChanged
            sinyal.connect(self._elle)
            kutu.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            kutu.installEventFilter(self)
            if isinstance(kutu, QDateEdit):
                kutu.findChild(QLineEdit).textEdited.connect(self._tarih_yaziliyor)
        self._kutulari_doldur(date.today(), date.today())

    def _sonuc_kur(self, duzen):
        self.sonuc_kutusu = QWidget()
        kutu = QVBoxLayout(self.sonuc_kutusu)
        kutu.setContentsMargins(0, 0, 0, 0)
        self.sonuc_adi = _baslik("")
        kutu.addWidget(self.sonuc_adi)
        self.alan_notu = QLabel()
        self.alan_notu.hide()
        kutu.addWidget(self.alan_notu)
        self.indeks_notu = QLabel()
        kutu.addWidget(self.indeks_notu)
        self.karsilastir = QWidget()
        ic = QVBoxLayout(self.karsilastir)
        ic.setContentsMargins(0, 0, 0, 0)
        ic.addWidget(QLabel("Şununla karşılaştır:"))
        self.alttaki = QComboBox()
        self.alttaki.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.alttaki.activated.connect(lambda *_: self.alt_secildi.emit(self.alttaki.currentData()))
        ic.addWidget(self.alttaki)
        satir = QHBoxLayout()
        ic.addLayout(satir)
        self.saydamlik = QSlider(Qt.Orientation.Horizontal)
        self.saydamlik.setRange(0, 100)
        self.saydamlik.setValue(100)
        self.saydamlik.setToolTip("Sola çekince karşılaştırılan görüntü ortaya çıkar.")
        satir.addWidget(QLabel("Öteki"))
        satir.addWidget(self.saydamlik, 1)
        satir.addWidget(QLabel("Bu harita"))
        self.gorunen_yazi = QLabel()
        ic.addWidget(self.gorunen_yazi)
        kutu.addWidget(self.karsilastir)
        self.grafik = Grafik()
        kutu.addWidget(self.grafik)
        self.aktar = QToolButton()
        self.aktar.setText("Dışa aktar")
        self.aktar.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.aktar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        menu = QMenu(self.aktar)
        # Kaydırıcı öteki haritadayken de hangisinin aktarılacağı görülsün.
        self.aktarilan = menu.addAction("")
        self.aktarilan.setEnabled(False)
        self.aktar_pdf = menu.addAction("Rapor (PDF)…")
        self.aktar_png = menu.addAction("Rapor (PNG)…")
        self.aktar_grafik = menu.addAction("Grafik (PNG)…")
        self.aktar_csv = menu.addAction("Tablo (CSV)…")
        self.aktar.setMenu(menu)
        kutu.addWidget(self.aktar)
        duzen.addWidget(self.sonuc_kutusu)
        self.sonuc_kutusu.hide()

    # --- eklentinin çağırdıkları

    def mesaj(self, metin):
        metin = " ".join(metin.splitlines())
        self.sonuc.setText(metin)
        self.sonuc.setVisible(bool(metin))

    def alan_goster(self, hektar):
        self._alan_var = hektar is not None
        self._buyuk = self._alan_var and hektar > EN_BUYUK_ALAN_KM2 * 100 * 1.003
        if self._alan_var:
            self.alan.setText(f"Alan: {alan_yaz(hektar)}")
        self._hazirlik()

    def kip(self, kip):
        """Alan düğmelerini ve ipucunu çizim veya düzenleme durumuna getir."""
        self._kip = kip
        self._hazirlik()

    def bekliyor(self, bekliyor):
        self._bekliyor = bekliyor
        self._hazirlik()

    def olcu(self, hektar):
        """Çizim sürerken alanı göster; sınır aşılınca hemen söyle. Ölçülecek köşe kalmadıysa None."""
        if hektar is None:
            self.alan.setText("Alan çiziliyor")
            return
        fazla = hektar > EN_BUYUK_ALAN_KM2 * 100 * 1.003
        ek = f" – en çok {EN_BUYUK_ALAN_KM2} km² olabilir" if fazla else ""
        self.alan.setText(f"Çiziliyor: {alan_yaz(hektar)}{ek}")

    def calisma(self, etkin):
        self._calisiyor = etkin
        for parca in (self.komut, self.ornek, self.ciz, self.kare, self.ayarlar):
            parca.setEnabled(not etkin)
        self.islem.setCurrentIndex(int(etkin))
        self.iptal.setEnabled(etkin)
        self.ilerleme.setValue(0)
        self._hazirlik()

    def sonuc_goster(self, ad, istek, sonuc, altlar, alt, oran, ek=""):
        """altlar: [(katman kimliği, ad)] karşılaştırılabilecek katmanlar; alt: seçili olan."""
        self.sonuc_adi.setText(ad)
        self.aktarilan.setText(ad)
        yangin = YANGIN_NOTU + " Sonraki döneme de bakın." if istek.indeks == "NBR" and not istek.tek_gun else ""
        self.indeks_notu.setText(f"{ek} {INDEKS_NOTU[istek.indeks]} {yangin}".strip())
        self.karsilastir.setVisible(bool(altlar))
        self.alttaki.clear()
        for no, alt_adi in altlar:
            self.alttaki.addItem(alt_adi, no)
        self.alttaki.setCurrentIndex(max(0, self.alttaki.findData(alt)))
        with QSignalBlocker(self.saydamlik):
            self.saydamlik.setValue(oran)
        self.grafik.goster(istek, sonuc)
        self.sonuc_kutusu.show()

    def kaydirici(self, oran):
        with QSignalBlocker(self.saydamlik):
            self.saydamlik.setValue(oran)

    def gorunen(self, adlar, disarida=False):
        self.gorunen_yazi.setText(f"{'Görünümün dışında' if disarida else 'Ekranda'}: {adlar}" if adlar else "")

    def baska_alan(self, hektar):
        """Anlatılan sonuç şimdiki alana ait değilse söyle; hektar o sonucun alanıdır."""
        self._baska = hektar
        self.alan_notu.setVisible(hektar is not None)
        self._alan_notunu_yaz()

    def _alan_notunu_yaz(self):
        if self._baska is not None:
            self.alan_notu.setText(f"Bu sonuç başka bir alana ait ({alan_yaz(self._baska)})."
                                   + " Şimdiki alan için analizi başlatın." * self.baslat.isEnabled())

    def kapali(self, kapali):
        """Anlatılan harita ekranda yoksa söyle."""
        ek = " (haritada kapalı)"
        ad = self.sonuc_adi.text()
        ad = ad[:-len(ek)] if ad.endswith(ek) else ad
        self.sonuc_adi.setText(ad + ek * kapali)

    def sonuca_kaydir(self):
        """Küçük ekranda sonuç aşağıda kalmasın."""
        QTimer.singleShot(0, self._sonucu_goster)

    def _sonucu_goster(self):
        self.kaydir.ensureWidgetVisible(self.sonuc_kutusu)
        self.kaydir.horizontalScrollBar().setValue(0)

    def sonuc_gizle(self):
        self.sonuc_kutusu.hide()
        self.grafik.temizle()

    # --- durum

    def _hazirlik(self):
        cizim = self._kip in ("ciz", "kare")
        self.ciz.setText("Vazgeç" if cizim else "Alan çiz")
        self.duzenle.setText("Bitti" if self._kip == "duzenle" else "Düzenle")
        self.duzenle.setEnabled(self._alan_var and not self._calisiyor)
        self.sil.setEnabled(self._alan_var and not self._calisiyor)
        self.git.setEnabled(self._alan_var)
        if not self._alan_var:
            self.alan.setText("Alan çiziliyor" if cizim else "Alan seçilmedi")
        ipucu = self._ipucu_metni()
        self.ipucu.setText(ipucu)
        if self._alan_var and self.istek is None and not self.komut.text().strip() and not self.ozet.text():
            self.ozet.setText("Şimdi isteğinizi yazın. Örneğin: Temmuz 2024 yeşillik")
        # Yazar yazmaz basılan tıklama kaybolmasın: istek o anda, _basla içinde çözülür.
        yeni_yazi = self.bekle.isActive() and bool(self.komut.text().strip())
        self.baslat.setEnabled((self.istek is not None or yeni_yazi) and not self._buyuk and not self._calisiyor and not cizim)
        self._alan_notunu_yaz()

    def _ipucu_metni(self):
        if self._buyuk:
            sinir = f"En çok {EN_BUYUK_ALAN_KM2} km² olabilir."
            if self._kip == "duzenle":
                return f"{sinir} Köşeleri içeri sürükleyin; köşeye sağ tıklayınca silinir."
            return f"{sinir} “Düzenle” ile küçültün veya hazır kare seçin."
        if self._calisiyor:
            return ""
        if self._kip == "ciz" and self._bekliyor:
            return ("Yer adı aranmaz, yeri siz gösterin: yakınlaşın, sol tıkla köşe ekleyin, "
                    "sağ tıkla bitirin. Analiz sonra başlar.")
        if self._kip:
            return _IPUCU[self._kip] + (" Analiz sonra başlar." if self._bekliyor and self._kip == "kare" else "")
        if self._alan_var:
            return "Köşeleri değiştirmek için “Düzenle”ye basın."
        return "Haritada bir alan çizin veya hazır kare koyun."

    # --- cümle

    def _yazildi(self):
        self.istek, self._tarih_bekliyor, self._olmayan = None, False, None
        self.tarih_notu.hide()
        self.ozet.setText("")
        self.bekle.start()
        self._hazirlik()

    def _coz(self):
        self.bekle.stop()
        self.istek, metin = None, ""
        if self.komut.text().strip():
            try:
                self.istek = komut.coz(self.komut.text())
                metin = self._anlasilan()
                self._kutulara_yaz()
            except komut.KomutHatasi as hata:
                metin = str(hata)
        elif not self.ayarlar.isHidden():
            metin = "İsteğinizi yazın veya aşağıdan hesap türünü seçin."
        self.ozet.setText(metin)
        self._hazirlik()

    def _anlasilan(self):
        istek = self.istek
        ad = "Özel dönem" if istek.mod == komut.ARALIK else MOD_ADI[istek.mod]
        metin = f"{ad} {istek.indeks} ({INDEKS_ANLAMI[istek.indeks]}): {donem_yaz(istek)}"
        takvim = istek.mod in (komut.AYLIK, komut.MEVSIMLIK, komut.YILLIK)
        if takvim and istek.bitis == QDate.currentDate().toPyDate():
            metin += " (bugüne kadar)"
        elif istek.mod == komut.MEVSIMLIK:
            metin += f" ({_AYLAR[istek.baslangic.month - 1]}-{_AYLAR[istek.bitis.month - 1]})"
        if "kuraklik" in istek.varsayilan:
            metin += ". Susuzluğu ölçmez, bitki yeşilliğini gösterir"
        elif "indeks" in istek.varsayilan:
            metin += ". Yeşillik, su veya yangın izi yazmadınız; yeşillik seçildi"
        if "tarih" in istek.varsayilan:
            secilen = "son 30 gün" if istek.mod == komut.ARALIK else "en son dönem"
            metin += f". Tarih yazmadınız, {secilen} seçildi"
        if istek.atlanan:
            sozler = ", ".join(f"“{s}”" for s in istek.atlanan)
            metin += f". {sozler} dikkate alınmadı"
        return metin

    def _basildi(self):
        self._basis = time.monotonic()

    def _basla(self):
        # Kutuya yazılıp Enter'a basılmamış tarih de sayılsın, eski tarih hesaplanmasın.
        if not self.ayarlar.isHidden():
            for kutu in (self.gun, self.baslangic, self.bitis):
                if kutu.isVisible():
                    kutu.interpretText()
        basis, self._basis = self._basis or time.monotonic(), 0.0
        kayma, self._tarih_kaydi = self._tarih_kaydi, 0.0
        if kayma > basis - .5:
            return  # bu tıklama öteki tarihi de değiştirdi; kullanıcı önce görsün
        if self.bekle.isActive():
            self._coz()
        if self.istek is None:
            if self._tarih_bekliyor:
                self._elle()  # kutudaki tarih hâlâ geçersiz: nedenini göster
            return
        if self.baslat.isEnabled():
            if kayma:
                self.tarih_notu.hide()  # uyarı görüldü
            self.basla.emit()

    # --- elle ayarlar

    def _ayar_goster(self, acik):
        self.ayar_ac.setArrowType(Qt.ArrowType.DownArrow if acik else Qt.ArrowType.RightArrow)
        self.ayarlar.setVisible(acik)
        if acik and self.modlar.checkedId() < 0:
            self.mod_dugmesi[komut.AYLIK].setChecked(True)
            self._mod_goster(komut.AYLIK)
        if acik and not self.komut.text().strip():
            self._elle()  # kutularda görünen ayar geçerli olsun

    def _mod(self):
        return list(MOD_ADI)[self.modlar.checkedId()]

    def _mod_goster(self, mod):
        self.girdiler.setCurrentIndex(list(MOD_ADI).index(mod))
        self.mod_anlami.setText(MOD_ANLAMI[mod])

    def _tarih_yaziliyor(self, _):
        self.ozet.setText("Yazdığınız tarih, Enter’a basınca veya analizi başlatınca alınır.")
        self._tarih_bekliyor, self._olmayan = True, None
        # Önceki tarih geçersizse de düğme açılsın; yazılan tarih basınca okunup denetlenir.
        self.baslat.setEnabled(not self._buyuk and not self._calisiyor and self._kip not in ("ciz", "kare"))

    def _mod_secildi(self, _):
        # Eski ayarda seçili dönem (yazılıp onaylanmamış tarih dahil) yeni ayara taşınsın.
        eski = list(MOD_ADI)[self.girdiler.currentIndex()]
        for kutu in (self.gun, self.baslangic, self.bitis):
            if kutu.isVisible():
                with QSignalBlocker(kutu):
                    kutu.interpretText()
        if self._mod() != eski:
            ilk, son = (max(komut.EN_ERKEN, min(g, date.today())) for g in self._secili_donem(eski))
            if eski == komut.YILLIK and self._mod() == komut.MEVSIMLIK:
                son = min(son, date(son.year, 11, 30))  # seçilen yılın içinde kalan son mevsim
            self._kutulari_doldur(ilk, son)
        self._mod_goster(self._mod())
        self._elle()

    def _secili_donem(self, mod):
        """Ayar kutularındaki dönemin ilk ve son günü."""
        if mod == komut.GUNLUK:
            ilk = son = self.gun.date().toPyDate()
        elif mod == komut.ARALIK:
            ilk, son = self.baslangic.date().toPyDate(), self.bitis.date().toPyDate()
        else:
            if mod == komut.AYLIK:
                yil, ay, sure = int(self.ay_yili.currentText()), self.ay.currentIndex() + 1, 1
            elif mod == komut.MEVSIMLIK:
                yil, ay, sure = int(self.mevsim_yili.currentText()), _MEVSIMLER[self.mevsim.currentText()], 3
                yil -= ay == 12
            else:
                yil, ay, sure = int(self.yil.currentText()), 1, 12
            sonraki = ay + sure - 1
            ilk = date(yil, ay, 1)
            son = date(yil + sonraki // 12, sonraki % 12 + 1, 1) - timedelta(days=1)
        return ilk, son

    def _kutulari_doldur(self, ilk, son):
        """Bütün ayarları aynı döneme getir: hangisine geçilirse oradan sürsün."""
        engeller = [QSignalBlocker(k) for k in self._kutular]
        self.gun.setDate(QDate(son))
        self.ay.setCurrentIndex(son.month - 1)
        self.ay_yili.setCurrentText(str(son.year))
        ay = son.month // 3 * 3 or 12
        self.mevsim.setCurrentIndex(list(_MEVSIMLER.values()).index(ay))
        self.mevsim_yili.setCurrentText(str(son.year + (son.month == 12)))
        self.yil.setCurrentText(str(son.year))
        if ilk == son:  # tek günden özel döneme geçilirse 30 günlük bir aralık öner
            ilk = max(komut.EN_ERKEN, son - timedelta(days=29))
        self.baslangic.setDate(QDate(ilk))
        self.bitis.setDate(QDate(son))
        self._uzunluk = (son - ilk).days
        del engeller

    def _kutulara_yaz(self):
        """Cümleden anlaşılanı ayarlarda göster."""
        istek = self.istek
        with QSignalBlocker(self.indeks):
            self.indeks.setCurrentIndex(self.indeks.findData(istek.indeks))
        self.mod_dugmesi[istek.mod].setChecked(True)
        self._mod_goster(istek.mod)
        self._kutulari_doldur(istek.baslangic, istek.bitis)

    def _sirala(self):
        """Bitiş başlangıçtan önceye düştüyse öteki tarihi, süreyi koruyarak kaydır."""
        fark = self.baslangic.date().daysTo(self.bitis.date())
        if fark >= 0:
            self._uzunluk = fark
            return False
        if self.sender() is self.bitis:
            with QSignalBlocker(self.baslangic):
                self.baslangic.setDate(self.bitis.date().addDays(-self._uzunluk))
        else:
            with QSignalBlocker(self.bitis):
                self.bitis.setDate(self.baslangic.date().addDays(self._uzunluk))
        return True

    def _elle(self, *_):
        """Seçilen ayarı kullan ve cümle olarak da göster."""
        if self.modlar.checkedId() < 0:
            return
        self._tarih_bekliyor = False
        if self._olmayan and self._olmayan[0].isVisible() and self._olmayan[0].date() == self._olmayan[1]:
            # Enter'a basmak ya da başka ayarı değiştirmek, kutuda kalan eski tarihi onaylamaz.
            self.istek = None
            self._hazirlik()
            self.ozet.setText(self._olmayan[2])
            return
        self._olmayan = None
        mod, indeks, kaydi = self._mod(), self.indeks.currentData(), self._sirala()
        self._tarih_kaydi = time.monotonic() if kaydi else 0.0
        ilk, son = self._secili_donem(mod)
        # 1 Haziran - 31 Ağustos cümlede "yaz" diye okunur; elle seçilen ayar olduğu gibi kullanılır.
        donem = (f"{tarih_yaz(ilk)} - {tarih_yaz(son)}" if mod == komut.ARALIK
                 else donem_yaz(komut.Istek(indeks, ilk, son, mod)))
        self.komut.setText(f"{donem} {indeks}")
        self.bekle.stop()
        try:
            self.istek = komut.istek_kur(indeks, mod, ilk, son)
            metin = self._anlasilan() + " (bugüne kadar)" * (mod == komut.ARALIK and son > date.today())
        except komut.KomutHatasi as hata:
            self.istek, metin = None, str(hata)
        self.tarih_notu.setVisible(kaydi)
        self.ozet.setText(metin)
        self._hazirlik()
