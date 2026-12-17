# Toshkent 3D Xarita Loyihasi — Kontekst va Texnik Reja

## 1. Loyiha maqsadi
- **Vazifa:** Toshkent shahrining bir qismini imkon qadar **realistik** 3D modellashtirish (binolar, yo‘llar, chorrahalar, bordyurlar, daraxtlar, ko‘cha detallari va yoritish).
- **Boshlang‘ich hajm:** Birdaniga katta tuman emas, avval **~300×300 m yoki 500×500 m** sinov hududi (1–2 ta asosiy chorraha va uning atrofidagi bloklar).
- **Tasdiqlangan parametrlar:**
  1. **Yakuniy maqsad:** Vebsaytda **3D Tiles (tileset)** texnologiyasi asosida chiqariladigan **`.glb`** (glTF 2.0 binary, Y-Up, Draco compression + `tileset.json` ENU-to-ECEF `transform`).
  2. **Sinov hududi:** Toshkent shahar **Amir Temur xiyoboni** markazidan (`41.311081, 69.279737`) **50 m radius** (`100×100 m` kvadrat tile `[-50, +50]` m, `config.json` orqali osongina o‘zgartiriladi).

## 2. Qat'iy cheklovlar (ISHLATILMASIN)
- **Blosm** va **Blender GIS** add-onlari ishlatilmasin.
- **Google Earth / Maps Models Importer / RenderDoc** ishlatilmasin (chunki Google Earth’da Toshkent uchun 3D fotogrammetriya qatlami yo‘q).
- Dron skanerlash asosiy yo‘l sifatida taklif qilinmasin (shahar hududida rasmiy ruxsat cheklovlari sababli).

## 3. Tanlangan arxitektura (Gibrid yondashuv)
- **Xarita skeleti:** OpenStreetMap ma'lumotlarini Python (`osmnx`, `geopandas`, `shapely`, `pyproj`) orqali yuklab olish: `building`, `highway`, `landuse`/`leisure`, `waterway`/`natural=water`.
- **Proyeksiya va koordinatalar:**
  - `EPSG:4326` (WGS84) → **`EPSG:32642` (UTM Zone 42N, metrli proyeksiya)**.
  - Barcha koordinatalardan tanlangan bbox markazining `(x0, y0)` qiymatini ayirib, sahnani Blender’da **`(0, 0, 0)`** markaz atrofida joylashtirish (floating-point jitter oldini olish uchun).
- **Relyef va taglik:** Copernicus DEM yoki SRTM GeoTIFF (`rasterio`, `numpy`) + yuqori aniqlikdagi sun'iy yo‘ldosh rasmi (masalan, Esri World Imagery / Mapbox / Sentinel-2; tijoriy loyihalarda litsenziyasini tekshirish).
- **Qavatlar va fasad referenslari:** Yandex Maps va 2GIS panoramalari (OSM’da yetishmayotgan `building:levels` / `height` ma'lumotlarini vizual tekshirish uchun).
- **Yo‘llar:** `shapely` (`buffer`) yoki Blender Geometry Nodes (`Curve to Mesh`), 15–20 sm bordyur, plitkali trotuar, qo‘lda tozalangan chorrahalar, PBR asfalt shayderi (`Noise Texture` orqali rang va `Roughness` o‘zgarishlari, shina izlari, yamoqlar).
- **3 darajali bino tizimi:**
  - **Tier 1 (Hero, 1–3 ta asosiy bino):** Qo‘lda modellashtirish, **`fSpy` + `Project from View`** (panorama fotosuratidan kamera perspektivasi + alohida `Roughness`/refleksiya/normal maska) yoki murakkab shakllar uchun Image-to-3D AI (masalan, Tripo 3D / Meshy) dan olib Blender’da topologiyasini tozalash.
  - **Tier 2 (O‘rta masofa bloklari):** Toshkentga xos 4–5 ta modulli fasad shabloni (9 qavatli panel uy, 4–5 qavatli g‘ishtli/suvoqli uy, oynali biznes-markaz, 1–2 qavatli mahalla hovli, 1-qavat savdo vitrinalari/konditsioner/parpet) + **Geometry Nodes**.
  - **Tier 3 (Uzoq fon):** Oddiy ekstruziya + **parallax interior** shaderi (yoki fasad atlasi) va yengil PBR tom.
- **Muhit, detallar va yoritish:** Geometry Nodes / Geo-Scatter orqali daraxtlar (chinor, terak, manzarali butalar), ko‘cha chiroqlari, svetoforlar, panjaralar, o‘rindiqlar, mashinalar (oq rangli yengil avtomobillar ulushi ko‘proq). Cycles renderda **`Sky Texture (Nishita)`** + **`AgX`** color management (uzun soyali "golden hour"ga yaqin burchak va yengil `Dust`).
- **Tavsiya etilgan kutubxonalar/vositalar:** Poly Haven / ambientCG (CC0 PBR), BlenderKit, Bagapie (ixtiyoriy), fSpy.

## 4. Papkalar tuzilishi
```text
tashkent_3d/
├── 01_raw_data/        # Xom OSM GeoJSON, DEM/heightmap, sun'iy yo'ldosh rasmi
├── 02_processed/       # EPSG:32642 (UTM) ga o'tkazilgan tozalangan fayllar
├── 03_references/      # Yandex/2GIS panorama skrinshotlari va fSpy (.fspy) fayllari
├── 04_textures_pbr/    # Asfalt, g'isht, beton, plitka (Poly Haven / ambientCG)
├── 05_assets/          # Modulli deraza, balkon, daraxt, mashina, chiroq (.blend)
├── 06_scripts/         # Python skriptlari (yuklash va Blender'ga import)
├── 07_scenes/          # Asosiy Blender fayllari (v01_blockout.blend, v02_roads_terrain.blend...)
└── 08_exports/         # Tayyor renderlar yoki veb uchun .glb fayllar
```

## 5. Python va Blender sozlamalari
- **Python paketlari (alohida venv):**
  ```bash
  pip install osmnx geopandas shapely pyproj rasterio numpy matplotlib
  ```
- **Blender LTS sahna sozlamalari:** `Metric`, `Unit Scale = 1.0`, `Clip Start = 0.5 m`, `Clip End = 5000–10000 m`.
- **Blender Outliner kolleksiyalari:**
  - `00_REF_Satellite` (taglik rasm `Z = -0.05 m`)
  - `01_Terrain`
  - `02_Roads_Sidewalks`
  - `03_Buildings_Tier1_Hero`
  - `04_Buildings_Tier2_Modular`
  - `05_Buildings_Tier3_BG`
  - `06_Water_Parks`
  - `07_Props_Trees`
  - `08_Lights_Cameras`

## 6. Joriy holat (Chek-list)
- [x] 1. Yakuniy maqsadni aniqlash (veb tileset uchun `.glb`)
- [x] 2. Sinov hududi koordinatalarini tanlash (Amir Temur xiyoboni markazi `41.311081, 69.279737`, 50 m radius)
- [x] 3. `tashkent_3d` papkalar tuzilmasini yaratish
- [ ] 4. Yandex Maps va 2GIS dan fasad va qavat referens rasmlarini yig‘ish
- [x] 5. Python GIS kutubxonalari (`requirements.txt`, `.venv`) va skriptlarni tayyorlash *(Blender LTS va fSpy lokal kompyuterda o‘rnatiladi)*
- [ ] 6. Poly Haven / ambientCG dan asosiy PBR teksturalarni yuklab olish
- [ ] 7. `fetch_osm.py` ni ishga tushirib, OSM qatlamlarini `EPSG:32642` (UTM) ga o‘tkazib, `(0, 0, 0)` markazga keltirish
- [ ] 8. `import_to_blender.py` orqali Blender kolleksiyalarini tuzib, `v01_blockout.blend` va test `.glb` + `tileset.json` ni tekshirish
- [ ] 9. Bordyur, trotuar, chorraha va PBR asfalt shayderini sozlash
- [ ] 10. 1–3 ta Hero obyektni (masalan, Amir Temur haykali / atrofdagi bino) fSpy yoki qo‘lda modellashtirib joylashtirish
- [ ] 11. Toshkent tipik modullari bilan Geometry Nodes orqali Tier 2 bloklarni yig‘ish
- [ ] 12. Daraxtlar, chiroqlar, PBR baking va yakuniy `.glb` + `tileset.json` eksportini vebsaytda tekshirish

## 7. Keyingi amaliy qadam
Lokal kompyuterda:
1. `.venv` yaratib `pip install -r requirements.txt` bajarish.
2. `python tashkent_3d/06_scripts/fetch_osm.py` orqali Amir Temur xiyoboni OSM ma'lumotlarini yuklash.
3. `blender --background --python tashkent_3d/06_scripts/import_to_blender.py -- --export-glb` orqali `v01_blockout.blend` hamda `08_exports/` ichida test `.glb` + `tileset.json` yaratish.
