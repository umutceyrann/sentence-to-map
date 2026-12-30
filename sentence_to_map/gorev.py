"""Hesabı iş parçacığında yürütür, sonucu ana iş parçacığında bildirir."""

from pathlib import Path
from urllib.parse import quote

from qgis.PyQt.QtCore import pyqtSignal
from qgis.PyQt.QtNetwork import QNetworkProxy
from qgis.core import QgsNetworkAccessManager, QgsTask

from .cekirdek import stac


def _vekil():
    """QGIS ayarlarındaki HTTP vekil sunucusu. Bant okumaları için bunu QGIS GDAL'a kendisi bildirir."""
    v = QgsNetworkAccessManager.instance().fallbackProxy()
    if v.type() != QNetworkProxy.ProxyType.HttpProxy or not v.hostName():
        return ""
    kimlik = f"{quote(v.user(), safe='')}:{quote(v.password(), safe='')}@" if v.user() else ""
    return f"http://{kimlik}{v.hostName()}:{v.port()}"


class HaritaGorevi(QgsTask):
    ilerleme = pyqtSignal(float, str)
    iptal_istendi = pyqtSignal()
    bitti = pyqtSignal(object)

    def __init__(self, istek, sinir, cikti, uydu=False):
        super().__init__(f"{istek.indeks} haritası", QgsTask.CanCancel)
        self.istek = istek
        self.sinir = sinir
        self.cikti = cikti
        self.uydu = str(Path(cikti).with_suffix("")) + "_uydu.tif" if uydu else ""
        self.sonuc = None
        self.hata = ""
        stac.vekil = _vekil()  # ağ ayarı yalnız ana iş parçacığında okunur

    def cancel(self):
        # QGIS görev yöneticisinden de iptal edilebilir.
        self.iptal_istendi.emit()
        super().cancel()

    def _bildir(self, yuzde, mesaj):
        if self.isCanceled():
            return
        self.setProgress(yuzde)
        self.ilerleme.emit(yuzde, mesaj)

    def run(self):
        # Panel ve çizim aracı, hesap modülü yüklenmeden de kullanılabilir.
        try:
            from .cekirdek import hesap
        except Exception:
            self.hata = "Hesap modülü yüklenemedi. Eklenti kurulumunu kontrol edin."
            return False
        try:
            self.sonuc = hesap.hesapla(
                self.istek, self.sinir, self.cikti,
                ilerleme=self._bildir, iptal=self.isCanceled, uydu=self.uydu,
            )
            if self.isCanceled():
                return False
            return True
        except hesap.IptalEdildi:
            self.hata = "İptal edildi."
        except hesap.HesapHatasi as hata:
            self.hata = str(hata)
        except Exception as hata:
            # Python istisnası QgsTask.run dışına taşmamalı.
            self.hata = f"Harita oluşturulamadı. {hata}"
        return False

    def finished(self, basarili):
        if self.isCanceled():
            # İptal, dosya yazıldıktan sonra da gelebilir: kullanıcı istemediği haritayı diskte bulmasın.
            self.hata = "İptal edildi."
            for yol in filter(None, (self.cikti, self.uydu)):
                try:
                    Path(yol).unlink(missing_ok=True)
                except OSError:
                    self.hata = f"İptal edildi, ama yarım dosya silinemedi: {yol}"
        elif not basarili and not self.hata:
            self.hata = "Harita oluşturulamadı."
        self.bitti.emit(self)
