# Sentence to Map (Cümleden Haritaya)

[English](README.md)

QGIS eklentisi. Bir cümle yazıp haritaya alan çizersin, Sentinel-2 uydu görüntülerinden indeks haritası, grafik ve rapor çıkar.

> 2024 yazında tarlalar ne kadar yeşildi?

## Kurulum
QGIS'te **Eklentiler > Eklentileri Yükle ve Yönet > ZIP dosyasından yükle**, sonra `sentence_to_map.zip` dosyasını seç. Hesap, API anahtarı veya ek paket gerekmez, internet gerekir.

## Kullanım
1. Araç çubuğundaki **Sentence to Map** düğmesine bas.
2. Ne görmek istediğini yaz, Enter'a bas. Eklenti ne anladığını kutunun altında gösterir.
3. Alanı çiz: sol tıkla köşe ekle, sağ tıkla bitir. İstersen **Hazır kare** ile 1, 10, 50, 100 veya 250 km² seç. Analiz kendiliğinden başlar.
4. Sonuçta harita, aynı döneme ait gerçek renkli uydu görüntüsü ve grafik gelir. Kaydırıcıyla haritayı uydu görüntüsüyle veya başka bir haritayla karşılaştırabilirsin.
5. **Dışa aktar**: PDF veya PNG rapor, grafik (PNG), tablo (CSV, Türkçe Excel'de doğrudan açılır).

Harita dosyaları (GeoTIFF) projenin yanındaki `indeks_haritalari` klasörüne kaydedilir; proje kayıtlı değilse Belgeler klasörüne. Alanı sonradan **Düzenle** ile değiştirebilir, **Sil** ile kaldırabilirsin.

## Ne yazabilirsin?
Tarih yazmazsan son 30 gün, indeks yazmazsan NDVI seçilir ve bu ekranda söylenir. Yılı yazmazsan o dönemin en son yılı alınır. Yazım hatasında tahmin yürütülmez, "temmuz mu demek istediniz?" diye sorulur. İngilizce de yazılabilir. İstersen her şeyi **Elle ayarla** bölümünden de seçebilirsin.

| Hesap | Örnek | Harita nasıl hesaplanır |
|---|---|---|
| Günlük | `15 Temmuz 2024 NDVI` | En yakın bulutsuz görüntü (en çok 15 gün uzak). Gerçek tarih haritanın adında yazar. |
| Aylık | `geçen ay su` | Aydaki uygun günlerin ortancası. |
| Mevsimlik | `2024 yazı bitki örtüsü` | Önce her ayın ortancası, sonra ayların ortalaması. |
| Yıllık | `2023 NDVI` | Mevsimlik gibi, on iki ayla. |
| Özel | `15 Ağustos - 20 Eylül 2022 yangın izi`, `son 2 hafta` | Aralıktaki uygun günlerin ortancası. |

Mevsimlik ve yıllık hesapta her ay eşit ağırlıktadır. Yoksa bulutsuz yaz günleri kışı bastırır. Ayların yarısından azında veri olan yerler boş bırakılır.

| İndeks | Ne gösterir | Formül | Ayrıntı |
|---|---|---|---|
| NDVI | Bitki yeşilliği | (B08-B04)/(B08+B04) | 10 m |
| NBR | Yanmış alan, yangın etkisi | (B8A-B12)/(B8A+B12) | 20 m |
| NDWI | Su yüzeyi | (B03-B08)/(B03+B08) | 10 m |

## Doğruluk
Haritaları Google Earth Engine'de aynı alan ve aynı günlerle, ayrı yazılmış bir kodla yeniden hesaplayıp piksel piksel karşılaştırdık (`testler/gee_dogrula.py`). Son sürümün sonuçları:

| Harita | Gün | Piksel | Bizim ortanca | Earth Engine | En büyük piksel farkı |
|---|---|---|---|---|---|
| Konya, NDVI, 16 Haziran 2025 | 1 | 9.760 | 0,332 | 0,332 | 0,000 |
| Eğirdir Gölü, NDWI, Haziran 2024 | 10 | 17.559 | 0,412 | 0,412 | 0,000 |
| Marmaris yangın sonrası, NBR, 15 Ağustos - 20 Eylül 2022 | 14 | 4.463 | -0,409 | -0,409 | 0,000 |
| Konya, NDVI, yaz 2024 | 37 | 9.768 | 0,701 | 0,701 | 0,000 |
| Konya, NDVI, 2022 | 102 | 9.768 | 0,359 | 0,359 | 0,022 |

Bu, hesabın doğru yapıldığını gösterir; arazide doğrulama yapılmadı. İki kaynak bazı günlerde farklı uydunun görüntüsünü tutar, o günlerde fark büyüyebilir. Çok karanlık deniz piksellerini eklenti yeşillik ve yangın izi haritasında boş bırakır, Earth Engine ise +1 veya -1 verir. Su haritasında iki taraf da aynı kuralı kullanır.

## Sınırlar
- 1 Ocak 2022 ve sonrası. 25 Ocak - 12 Mart 2022 görüntülerinin çoğu kaynaktaki tutarsızlık yüzünden kullanılmaz.
- En çok 250 km² alan ve bir yıllık dönem.
- Bulut maskesi (SCL) kusursuz değildir; ince bulut ve gölge kalabilir.
- NDVI yeşilliği ölçer, bitkinin türünü söylemez. Düşük NBR yanık olabileceği gibi çıplak toprak veya su da olabilir.
- NDVI ve NBR su üstünde güvenilir değildir: karanlık denizde değerler rastgele dalgalanır, deniz sarı veya yeşil çıkabilir.
- Su haritası açık denizi eksik gösterebilir: güneşin parladığı veya çok karanlık günlerde deniz beyaz ya da kahverengi çıkar, su alanı olduğundan az görünür.
- Büyük alanda düz bir çizgi boyunca ton farkı görülebilir. Uydu karoları ayrı işlendiği için veride vardır; Earth Engine'de de aynı değerler çıkar.
- macOS'ta QGIS 4.4.1 ve 3.44.16 ile denendi. Windows ve Linux'ta, 3.44'ten eski sürümlerde denenmedi.
- 250 km² ve bir yıl, 80 Mbit/s dolayındaki bir bağlantıda yaklaşık 3,5 dakika sürdü ve 2,2 GB veri indirdi. Yavaş bağlantıda çok uzar; kalan süre panelde yazar.

Veri: Copernicus Sentinel-2 L2A, [Element 84 Earth Search](https://earth-search.aws.element84.com/v1) üzerinden. Altlık: © OpenStreetMap katkıcıları. Lisans: GPL-2.0-or-later.
