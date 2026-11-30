# axial-tools

Herramientas de la tesis, separadas del backend (proyecto `uv` propio, no
agregan dependencias al servicio):

| Modulo | Para que | Plan |
| --- | --- | --- |
| `axial_tools.phantoms` | Volumenes sinteticos con geometria conocida en mm (NIfTI, DICOM, RAW) y sus defectos | C |
| `axial_tools.reference` | Lecturas de referencia **independientes** (nibabel, pydicom, numpy; nunca SimpleITK) | C |
| `axial_tools.run_bench` | Corre la matriz volumen x LOD x modo x configuracion con Playwright en un navegador real | B.4 |
| `axial_tools.ssim` | SSIM de cada captura frente a REF | B.5 |
| `axial_tools.stats` | Tablas 13/14: FPS, carga, SSIM, Friedman + Wilcoxon/Holm, hipotesis | B.5 |
| `axial_tools.datasets` / `upload` | CT abiertos reales: descarga, conversion, subida al backend | datos |
| `axial_tools.validate` | CP-R01, CP-R02, CP-R03 (y CP-F01 con datos reales) en un navegador real | Tabla 11 |

```bash
cd backend-repo/tools
uv sync --extra dev
uv run pytest            # 28 tests: fantasmas, lectores NRRD/PVM/DDS/DICOM, estadistica
uv run ruff check src tests
```

## 1. Fantasmas (C)

```bash
uv run axial-phantoms --out out/phantoms                                   # todo (NIfTI + DICOM + RAW)
uv run axial-phantoms --out ../../volume-renderer-ts/public/phantoms --nifti-only   # para el frontend
```

Las formas se definen en RAS+ (mm) y se rasterizan sobre cualquier grilla, asi
que el mismo objeto sale como NIfTI con distintas orientaciones de
almacenamiento, como serie DICOM (axial o sagital) y como RAW. `manifest.json`
dice para que caso sirve cada archivo y que se espera:

| Archivo | Caso |
| --- | --- |
| `geometrico_aniso.nii.gz` (esfera r = 40 mm, cubo 50 mm, voxel 0,7 x 0,7 x 2,5) | CP-F01, CP-R01 |
| `marcadores_{ras,lps,sagital}.nii.gz` (esfera a la derecha, cubo anterior, cilindro superior) | CP-F10, CP-R02 (las tres deben verse identicas) |
| `nifti_scl.nii.gz` (scl_slope 2, scl_inter -1024) | CP-F03 |
| `nifti_cabecera_danada.nii`, `nifti_truncado.nii.gz` | CP-F02 |
| `dicom/geometrico_axial`, `dicom/marcadores_{axial,sagital}` (sin signo + RescaleIntercept -1024) | CP-F04, CP-F06, CP-F10 |
| `dicom/corte_faltante`, `dicom/espaciado_no_uniforme`, `dicom/cortes_duplicados` | CP-F05 |
| `dicom/mezcla_series`, `dicom/no_ct` | validacion de serie |
| `raw_geometrico_int16_le.raw`, `raw_tamano_incorrecto.raw`, `raw_int16_big_endian.raw` | CP-F07, CP-F08, CP-F09 |
| `torso_{preview,full}.nii.gz` (4 mm / 1 mm, ~24 M voxeles) | probar el arnes sin datos reales (no es anatomico) |

Las salidas van a carpetas ignoradas por git; el script se versiona para que
sean reproducibles. Los tests (`tests/test_phantoms.py`) verifican cada
archivo con las referencias independientes (volumen de la esfera, centroides
de los marcadores en RAS en las tres orientaciones, DICOM == NIfTI voxel a
voxel, defectos realmente presentes).

**Pendiente (E):** convertir los CP-F en tests del monolito
(`tests/validation/test_cp_f*.py`) que corran la canalizacion real sobre estos
fantasmas. Depende de las decisiones abiertas del plan (int16 HU, rechazar o
remuestrear DICOM no uniforme, NIfTI 4D) y de la subida de NIfTI.

## 1b. Datos reales abiertos (`axial-datasets`, `axial-upload`)

```bash
uv run axial-datasets list
uv run axial-datasets fetch --out out/datasets --lods        # descarga (cache) + NIfTI + preview 4 mm / full 1 mm
uv run axial-upload --only tcia_lidc_0001,tcia_pancreas_0051,cabeza_philips_dicom,klacansky_stent
```

Catálogo (`src/axial_tools/datasets.py`, con fuente y licencia de cada uno):

| Id | Región | Formato | Uso |
| --- | --- | --- | --- |
| `tcia_lidc_0001` | tórax | DICOM, 133 cortes (TCIA LIDC-IDRI, CC BY 3.0) | medición vía backend, validación |
| `tcia_pancreas_0051` | abdomen | DICOM, 185 cortes, almacenado LAI (TCIA Pancreas-CT, CC BY 3.0) | medición vía backend, orientación |
| `tcia_cptac_head_cor` | cabeza | DICOM **coronal** real (TCIA CPTAC-AML, CC BY 4.0) | CP-F06 |
| `cabeza_philips_dicom` | cabeza | CT_Philips (HU reales) reescrito como serie DICOM axial | medición vía backend (no hay una serie de cabeza completa pública por la API de TCIA) |
| `slicer_ct_chest`, `niivue_ct_abdo`, `niivue_ct_philips` | tórax / abdomen / cabeza | NRRD / NIfTI en HU | validación local |
| `niivue_ct_pitch`, `niivue_ct_avm` | cabeza | NIfTI no-HU (pitch: afín oblicua) | validación del aviso de oblicuidad |
| `klacansky_stent` | abdomen | RAW uint16 + NHDR (HU + 1024) | RAW con parámetros conocidos (CP-F07), medición |
| `klacansky_pancreas`, `klacansky_vis_male` | — | RAW + NHDR | **su NHDR declara mal los ejes** (el eje de 240/128 cortes figura como L–R): se ven rotados; no usar para orientación |
| `ot_ct_head`, `ot_cadaver`, `ot_ct_chest`, `ot_ct_abdomen` | — | PVM (DDS) de open-terrain | PVM no guarda orientación: se asume RAS y la vista sale arbitraria |

Notas: klacansky solo responde por `http` (el `https` rechaza la conexión) y
open-terrain tiene un certificado `https` que no coincide: ambos se bajan
por `http`. Los lectores NRRD y PVM/DDS son propios (el decodificador DDS se
implementó desde la descripción del formato; tests con un codificador
mínimo escrito según la misma especificación).

**Verificado** (Edge + Intel): en los 15 volúmenes, dims, afín y códigos de
ejes del frontend son idénticos a nibabel y `sampleAt` coincide exacto en 20
vóxeles aleatorios por volumen.

**Bugs del backend encontrados con estos datos y corregidos** (con tests):

1. `load_series` apilaba los cortes en el orden de los archivos: las
   exportaciones de TCIA no están en orden espacial (los dos primeros
   archivos de LIDC están a 70 mm), así que el volumen salía mezclado y con
   el espaciado en z mal (preview de LIDC con 6 cortes en vez de 83). Ahora
   se ordenan por `ImagePositionPatient` proyectada sobre la normal.
2. Plan E.2: la orientación se perdía (dirección identidad siempre). Ahora
   `Volume` lleva `direction`/`origin` y el remuestreo deja el volumen en la
   grilla canónica (dirección identidad de ITK, caja física de la entrada) en
   el mismo `sitk.Resample`. Pancreas-CT (LAI) y la serie coronal de CPTAC se
   ven igual vía backend que leídas de forma independiente.

## 1c. Validacion del renderizado (`axial-validate`, Tabla 11)

```bash
uv run axial-phantoms --out ../../volume-renderer-ts/public/phantoms --nifti-only
uv run axial-validate --base-url http://localhost:5173/ --browser msedge \
    --datasets ../../volume-renderer-ts/public/datasets      # --datasets es opcional
```

Abre la pagina en `?bench=1&mode=api` (solo expone `window.__axial`) y corre:
CP-R01 (tamano aparente con camara ortografica, umbral a media altura,
error <= 2 %), CP-R02 (marcadores guardados en RAS/LPS/sagital: misma imagen
y posiciones correctas), CP-R03 (`sampleAt` == nibabel en 20 voxeles con
`scl_slope`/`scl_inter`; FT en sus puntos de control <= 1/255) y, con
`--datasets`, CP-F01 en cada CT real. Deja `validacion_<navegador>.json`;
correrlo una vez por navegador (Chrome, Firefox, Edge) da la parte
automatizable de la compatibilidad de la Tabla 13 (CP-M01..M05 y CP-R04 son
manuales).

**Verificado** (2026-11-28, Intel): 4/4 casos en Chrome 158, Edge 158 y Firefox 159
(build de Playwright); CP-R01 error maximo 0,65 %. JSON en `out/validacion/`.

## 2. Mediciones (B)

### Requisitos de la maquina

- Frontend servido (`pnpm dev` o `pnpm build && pnpm preview`) y, para
  estudios del backend, el monolito corriendo.
- Navegador **real con ventana** (el script usa `headless=False`). Edge/Chrome
  se usan instalados (`channel`); para Firefox: `uv run playwright install firefox`.
- GPU: en Chrome/Edge el runner la fuerza según el perfil
  (`--force_low_power_gpu` para A, `--force_high_performance_gpu` para B;
  verificado en esta laptop: Intel integrada vs RTX 3050 6 GB). Pasar
  `--expect-gpu Intel` / `--expect-gpu NVIDIA` para cortar si quedó la otra.
  En Firefox no hay bandera: fijarla en *Configuración > Pantalla > Gráficos*
  de Windows. Cada JSON guarda `meta.gpu.renderer` (UNMASKED_RENDERER_WEBGL)
  como evidencia; el script avisa si ve un renderer por software.
- Corriente conectada, modo de alto rendimiento, sin otras aplicaciones.

### Medicion oficial (un solo comando)

```bash
# 1) backend con los estudios: docker compose up -d (en backend-repo) + axial-upload
# 2) build de produccion apuntando al backend, servido en :5199
cd ../../volume-renderer-ts && VITE_AXIAL_API_URL=http://localhost:8000 pnpm build \
    && npx vite preview --port 5199 --strictPort &
# 3) la medicion (~8-9 h, retomable con solo volver a lanzarla)
cd ../backend-repo/tools && bash medicion_oficial.sh
```

`medicion_oficial.sh` corre Chrome A y B con todas las configuraciones (red
local y Fast 4G) y Edge y Firefox A y B con C0/C4 (comparacion entre
navegadores), verificando antes de cada bloque que el backend y el frontend
respondan y que la laptop este enchufada. Para el perfil de Firefox fija la
preferencia de GPU de Windows de su ejecutable (registro
`HKCU\Software\Microsoft\DirectX\UserGpuPreferences`) y la borra al terminar.
Al final corre `axial-stats`.

### Plan y corrida

```jsonc
// bench_plan.json
{
  "base_url": "http://localhost:5173/",
  "api_url": "http://localhost:8000",
  "volumes": [
    {"key": "cabeza", "study": "<uuid>", "lods": ["preview", "full"]},
    {"key": "torax",  "study": "<uuid>", "lods": ["preview", "full"]},
    {"key": "abdomen", "study": "<uuid>", "lods": ["preview", "full"]}
  ],
  "modes": ["load", "fps", "capture"],
  "fps_configs": ["C0", "C1", "C2", "C3", "C4", "C3@1", "C3@2"],
  "fps_reps": 5,
  "load_visits": 10,
  "load_warm": 1,
  "networks": ["local", "fast4g"],
  "capture_configs": "REF,C0,C1,C2,C3,C4,C3@1,C3@2"
}
```

```bash
uv run axial-bench bench_plan.json --browser msedge --profile A --out results/2026-12-01 \
    --email profe@unsa.edu.pe --password ...      # o --token / AXIAL_TOKEN
uv run axial-bench bench_plan.json --browser chrome --profile A --out results/2026-12-01 --only-mode fps
uv run axial-stats results/2026-12-01             # -> results/2026-12-01/analisis/*.csv
```

`--skip-existing` permite retomar una corrida cortada. Para volumenes locales
(sin backend) usar `{"key": ..., "url": "phantoms/x.nii.gz", "lod": "preview"}`.

### Que mide exactamente

- **Carga**: marcas `solicitud -> descargado -> parseado -> textura_subida ->
  primer_fotograma` (el ultimo con sincronizacion de GPU). Cada visita es una
  pagina nueva con 1 carga en frio (`cache: 'no-store'`) + `load_warm` en
  caliente; el analisis descarta la primera visita de cada condicion.
  `bytes` = tamano del `.nii.gz` recibido (es el cuerpo codificado, porque el
  backend sirve el archivo tal cual). `transferSize` de Resource Timing solo
  es distinto de 0 si el backend envia `Timing-Allow-Origin` (origen cruzado).
  Los metadatos del estudio (`GET /estudios/{id}`, para saber si es HU) se
  piden **antes** de la marca `solicitud`.
- **Red limitada**: `"networks": ["local", "fast4g"]` repite las visitas de
  carga con el preset *Fast 4G* de Chrome DevTools aplicado por CDP (descarga
  9 Mbps x 0,9, subida 1,5 Mbps x 0,9, latencia 165 ms; se puede cambiar con
  `"network_profiles"` en el plan). Solo Chromium/Edge. El criterio de
  aceptacion (<= 10 s / 30 s) se evalua solo en red local.
- **FPS**: trayectoria determinista por tiempo (360° en 20 s + acercamiento y
  alejamiento en 10 s), **canvas fijo de 1920 x 1080** con `pixelRatio` 1 (no
  "ventana maximizada": no es comparable entre equipos), fondo negro,
  2 s de calentamiento descartados tras compilar. **Cada fotograma se
  sincroniza con la GPU** (`readPixels` de 1 pixel): sin vsync, el navegador
  encola fotogramas sin esperar a la GPU, el "FPS" pasa a medir solo el envio
  de comandos (~1000 FPS falsos) y la cola termina en un TDR (contexto WebGL
  perdido) -- verificado en Edge con GPU Intel. Durante la trayectoria la app
  se considera "interactuando" (C4 usa Δs = 2).
- **SSIM**: 3 vistas fijas (`volume-renderer-ts/public/bench/views.json`),
  render 1024 x 1024 en reposo (C4 con Δs = 0,5) a un render target, en
  mosaicos de 256 x 256 con sincronizacion por mosaico (la referencia con
  Δs = 0,25 no dispara el TDR). SSIM sobre RGB, ventana uniforme 7 x 7,
  `data_range` 255 (decision fija).

### Estadistica (`axial_tools.stats`)

- Por condicion (volumen x lod x navegador x perfil x config): FPS medio
  (fotogramas / tiempo total), **mediana de FPS** (de los FPS por fotograma,
  juntando las repeticiones; es la que usa la hipotesis), percentil 1 de FPS y
  percentil 99 del tiempo de fotograma (`fps_p1` ≈ 1000 / `frame_ms_p99`),
  minimo, y la mediana/RIC/IC 95 % (bootstrap percentil, 10 000 remuestreos,
  semilla fija) de las medianas por repeticion. Cambio % de la mediana frente
  a C0 de la misma condicion.
- Friedman entre C0..C4 con **un bloque por condicion experimental**
  (volumen, lod, navegador, perfil) y valor = mediana de las 5 repeticiones:
  las repeticiones de una trayectoria determinista no son independientes
  (usarlas como bloques seria pseudo-replicacion). Global y por perfil;
  Wilcoxon por pares con Holm (alfa 0,05). Entre navegadores: bloques =
  (volumen, lod, perfil, config). Cada repeticion es una carga de pagina y el
  orden de las configuraciones rota entre repeticiones (calentamiento).
- `hipotesis.csv` (revision del protocolo, ver
  `intern-talk/revision-protocolo-medicion.md`): decide la mediana de FPS de
  C4 >= 30 en **full con la GPU integrada (perfil A)**, con C0 en la misma
  condicion como contraste, y el SSIM de C4 >= 0,85 **en reposo (C4) y
  durante la interaccion (C4i, Δs 2)** en todas las vistas, calculado en la
  region del volumen. preview/A y full/B quedan como secundarias.
