# 🎬 Master-Referenz: Die 11 Kuratierten Workflows, Ordner-zu-Video-Skript & Langfilm-Optimierung (`run_movie.sh`)

> **Hardware:** AMD Radeon PRO W7800 (48 GB VRAM) | 64 GB System-RAM | ROCm 6.4  
> **Stand:** November 2026

---

## 📑 Inhaltsverzeichnis
- [🎬 Master-Referenz: Die 11 Kuratierten Workflows, Ordner-zu-Video-Skript \& Langfilm-Optimierung (`run_movie.sh`)](#-master-referenz-die-11-kuratierten-workflows-ordner-zu-video-skript--langfilm-optimierung-run_moviesh)
  - [📑 Inhaltsverzeichnis](#-inhaltsverzeichnis)
  - [1. Neues Tool: Alle Bilder eines Ordners interaktiv zu Videos wandeln (`folder_images_to_videos.py`)](#1-neues-tool-alle-bilder-eines-ordners-interaktiv-zu-videos-wandeln-folder_images_to_videospy)
    - [Starten im Terminal (Interaktiver Modus)](#starten-im-terminal-interaktiver-modus)
    - [Was das Skript Schritt für Schritt bietet:](#was-das-skript-schritt-für-schritt-bietet)
  - [2. Komplett-Übersicht \& Anwendungsfälle der 11 kuratierten Workflows](#2-komplett-übersicht--anwendungsfälle-der-11-kuratierten-workflows)
    - [Ordner 01: Bild \& Gesicht (`01_bild_und_gesicht/`)](#ordner-01-bild--gesicht-01_bild_und_gesicht)
    - [Ordner 02: Video MIT Ton – MiniMax H3 (`02_video_minimax_mit_ton/`)](#ordner-02-video-mit-ton--minimax-h3-02_video_minimax_mit_ton)
    - [Ordner 03: Video OHNE Ton – Alibaba Wan 2.2 Dual-DiT (`03_video_wan22_stumm/`)](#ordner-03-video-ohne-ton--alibaba-wan-22-dual-dit-03_video_wan22_stumm)
  - [3. Längere Filme mit `run_movie.sh` / `auto_movie_maker.py` erstellen](#3-längere-filme-mit-run_moviesh--auto_movie_makerpy-erstellen)
    - [Schritt-für-Schritt Ablauf für einen langen Film:](#schritt-für-schritt-ablauf-für-einen-langen-film)
      - [1. Master-Charakterbilder vorbereiten (Einmalig)](#1-master-charakterbilder-vorbereiten-einmalig)
      - [2. Drehbuch als YAML anlegen (oder Vorlage kopieren)](#2-drehbuch-als-yaml-anlegen-oder-vorlage-kopieren)
      - [3. Film-Produktion starten](#3-film-produktion-starten)
  - [4. Regie- \& Optimierungs-Guide: Flüssige, logische Filme ohne Sprünge oder Charakter-Fehler](#4-regie---optimierungs-guide-flüssige-logische-filme-ohne-sprünge-oder-charakter-fehler)
    - [1. Wann `type: i2v` (Nahtlos) vs. wann `type: ref2v` (Kameraschnitt)?](#1-wann-type-i2v-nahtlos-vs-wann-type-ref2v-kameraschnitt)
    - [2. Die „1 Beat = 1 Shot“-Regel (Verhindert Morphing \& Glitches)](#2-die-1-beat--1-shot-regel-verhindert-morphing--glitches)
    - [3. Kausale Anschluss-Logik (Keine Aktions-Schleifen)](#3-kausale-anschluss-logik-keine-aktions-schleifen)
    - [4. Feste Charakter-DNA in jedem `ref2v`-Shot wiederholen](#4-feste-charakter-dna-in-jedem-ref2v-shot-wiederholen)
    - [5. Smart Reference Isolation bei 2 Charakteren (Verhindert „Face-Bleeding“)](#5-smart-reference-isolation-bei-2-charakteren-verhindert-face-bleeding)
    - [6. Gezieltes Nachbessern einzelner Szenen (`--rerun-scenes`) statt Komplett-Neustart](#6-gezieltes-nachbessern-einzelner-szenen---rerun-scenes-statt-komplett-neustart)
    - [7. Musik- oder Lied-Synchronisation (z. B. *„Guten Morgen Sonnenschein“*)](#7-musik--oder-lied-synchronisation-z-b-guten-morgen-sonnenschein)
  - [5. Verknüpfte Anleitungen \& Vertiefende Dokumente](#5-verknüpfte-anleitungen--vertiefende-dokumente)

---

## 1. Neues Tool: Alle Bilder eines Ordners interaktiv zu Videos wandeln (`folder_images_to_videos.py`)

Das neue Skript **[`scripts/folder_images_to_videos.py`](file:///home/clemi/Projekte/LLM/image-video-setup/scripts/folder_images_to_videos.py)** arbeitet einen beliebigen Ordner voller Fotos ab und verwandelt jedes Bild in ein kurzes Bewegtbild (Standard: 5 Sekunden, statische Kamera ohne Zoom).

### Starten im Terminal (Interaktiver Modus)
```bash
cd /home/clemi/Projekte/LLM/image-video-setup
./comfy_env/bin/python scripts/folder_images_to_videos.py
```
*(Oder mit direkter Ordner-Angabe: `./comfy_env/bin/python scripts/folder_images_to_videos.py /pfad/zu/deinen/fotos`)*

### Was das Skript Schritt für Schritt bietet:
1. **Automatische Foto- & Personenanzahl-Analyse (RetinaFace):**
   * Listet alle Bilder (`.jpg`, `.png`, `.webp`, `.bmp`) im Ordner mit ihrer Original-Auflösung und Orientierung auf.
   * **Erkennt automatisch die Anzahl der Personen** auf jedem Foto mit **RetinaFace (`retinaface_resnet50`)** und wählt automatisch den dazu passenden Statik-Prompt:
     - **1 Person erkannt:** Ruhige Einzelporträt-Animation (Atmen, Blinzeln, leichter Blickwechsel, warmes Lächeln).
     - **2 Personen erkannt:** Natürliche Paar-Interaktion (beide bewegen sich, tauschen einen kurzen herzlichen Blick und ein leichtes Nicken aus und lächeln gemeinsam).
     - **3+ Personen erkannt:** Harmonische Gruppen-Dynamik (alle $N$ Personen bewegen sich natürlich in ihrer Position und interagieren dezent miteinander über Blickkontakt und Lächeln).
     - **Universeller Standard-Prompt (für ComfyUI & Fallback):** Funktioniert für jede beliebige Personenanzahl (`Every person visible in the scene moves naturally... If multiple people are present, they share subtle, harmonious interpersonal interactions...`).
2. **4 Videomodelle & Workflow-Modi (`--engine`):**
   * **[1] Alibaba Wan 2.2 Dual-DiT (`wan22`):** 5s Stumm (~75 Sek. pro Foto), höchste Gesichtstreue bei historischen oder privaten Fotos (Workflow #10).
   * **[2] Alibaba Wan 2.2 Nahtlos-Langvideo (`wan22_long`):** 10s–20s Dual-Segment Last-Frame Handoff ohne Schnitt (Workflow #11).
   * **[3] MiniMax H3 Foto-Animation (`minimax_i2v`):** Dein Foto ist Frame 1 + synchroner Stereo-Ton (Workflow #5).
   * **[4] MiniMax H3 Charakter-Referenz (`minimax_ref2v`):** Deine Person (`<Picture 1>`) in einer neuen Einstellung + Ton (Workflow #7).
3. **Format- & Seitenverhältnis-Anpassung (`--aspect`):**
   * **[1] Auto (Empfohlen):** Erkennt automatisch für jedes Foto das passende Seitenverhältnis (`2:3`, `3:4`, `9:16`, `1:1`, `3:2`, `4:3`, `16:9`), sodass **nichts abgeschnitten** wird.
   * **[2–8] Festes Zielformat:** Erzwingt auf Wunsch ein einheitliches Format für alle Videos.
4. **Auflösung (`0.4`, `0.5`, `0.6`, `0.7` MP), Dauer (`3–10s`) & Sampling-Qualität (`Turbo 4/8 Steps` vs. `Native Cinema 20 Steps`).**
5. **Vorab-Gesichtsschärfung, 1080p Real-ESRGAN Upscaling & Musik-Hinterlegung:**
   * Schärft auf Wunsch alle Gesichter vor der Animation automatisch mit **CodeFormer + GFPGAN v1.4** (Workflow #1).
   * Skaliert auf Wunsch (`--upscale-1080p`) alle Frames direkt mit **Real-ESRGAN 4x+** auf Full-HD hoch (Workflow #9).
   * Hinterlegt auf Wunsch (`--bgm "ComfyUI/input/13 - Guten Morgen Sonnenschein.mp3"`) jedes erzeugte Video direkt per FFmpeg mit einem Lied.
6. **Alle 11 kuratierten Referenzprompts fest integriert (`--list-prompts` / `--ref-prompt 1..11`):**
   * Mit **`./comfy_env/bin/python scripts/folder_images_to_videos.py --list-prompts`** kannst du dir jederzeit alle 11 hinterlegten Referenzprompts im Terminal anzeigen lassen.
7. **Interaktive Bild-für-Bild Prompt- & Einstellungs-Vorschau:**
   Vor dem Start zeigt dir das Skript **für jedes einzelne Bild** die erkannte Personenanzahl, den vorgeschlagenen Prompt und das berechnete Format an. Du kannst pro Bild wählen:
   * `[Enter]` Prompt & Einstellungen für dieses Bild bestätigen
   * `[i]` **Personenanzahl & Interaktions-Modus umschalten** (`1 Person` / `2 Personen Paar-Interaktion` / `3+ Personen Gruppe` / `Universal 1..N`)
   * `[p]` Komplett eigenen Prompt für dieses Bild frei eintippen
   * `[z]` Eine spezifische Handlung oder Interaktion an den aktuellen Prompt anhängen
   * `[r]` Einen der **11 kuratierten Referenzprompts (1–11)** direkt aus der integrierten Bibliothek auswählen
   * `[f]` Seitenverhältnis, Megapixel (`0.4–0.7` MP), Dauer oder 1080p-Upscaling speziell für dieses eine Foto ändern
   * `[m]` Das Videomodell (`Wan 2.2` / `Wan 2.2 Langvideo` / `MiniMax I2V` / `MiniMax Ref2V`) speziell für dieses Foto wechseln
   * `[s]` Dieses Bild überspringen
   * `[a]` Alle restlichen Bilder im Ordner ohne weitere Rückfrage (mit automatischer Personen-Erkennung pro Bild!) abarbeiten

---

## 2. Komplett-Übersicht & Anwendungsfälle der 11 kuratierten Workflows

Alle 23 alten Duplikate wurden entfernt. In ComfyUI (`ComfyUI/user/default/workflows/`) befinden sich jetzt exakt **11 geprüfte Workflows** in **3 Themen-Ordnern**:

### Ordner 01: Bild & Gesicht (`01_bild_und_gesicht/`)

| Nr. | Workflow-Datei | Modelle | Wann nutzt du diesen Workflow? (Anwendungsfall) |
| :-: | :--- | :--- | :--- |
| **1** | **[`01_gesicht_schaerfen_codeformer_gfpgan.json`](file:///home/clemi/Projekte/LLM/image-video-setup/ComfyUI/user/default/workflows/01_bild_und_gesicht/01_gesicht_schaerfen_codeformer_gfpgan.json)** | `codeformer-v0.1.0.pth` + `GFPGANv1.4.pth` | **Vorbereitung für jedes Foto mit Personen (Dauer: ~3 Sek.):** Skaliert ein vorhandenes Foto 1,5x hoch und restauriert Augen, Pupillen, Haare und Hautporen. Verhindert Gesichtsflackern im späteren Video. |
| **2** | **[`02_flux2_text_zu_bild.json`](file:///home/clemi/Projekte/LLM/image-video-setup/ComfyUI/user/default/workflows/01_bild_und_gesicht/02_flux2_text_zu_bild.json)** | `flux2_dev_fp8mixed` + `mistral_3_small` | **Neue Master-Bilder / Hintergründe aus Text erzeugen:** Wenn du kein eigenes Foto hast, sondern einen neuen Charakter oder eine Kulisse als Startbild für ein Video generieren willst. |
| **3** | **[`03_flux2_referenz_bild_fusion.json`](file:///home/clemi/Projekte/LLM/image-video-setup/ComfyUI/user/default/workflows/01_bild_und_gesicht/03_flux2_referenz_bild_fusion.json)** | `flux2_dev_fp8mixed` (`ReferenceLatent` x2) | **Zwei Fotos zu einem neuen Startbild kombinieren (`<Picture 1>` + `<Picture 2>`):** Ideal, um z. B. zwei getrennte Personenfotos oder eine Person + einen neuen Hintergrund in ein gemeinsames Startbild zu setzen. (Auch per CLI nutzbar über [`scripts/run_flux2_ref2i.py`](file:///home/clemi/Projekte/LLM/image-video-setup/scripts/run_flux2_ref2i.py)). |
| **4** | **[`04_flux2_bild_edit_und_upscale.json`](file:///home/clemi/Projekte/LLM/image-video-setup/ComfyUI/user/default/workflows/01_bild_und_gesicht/04_flux2_bild_edit_und_upscale.json)** | `flux2_dev_fp8mixed` (`ReferenceLatent` Edit) | **Vorhandenes Foto per Textbefehl abändern:** Wenn du an einem bestehenden Foto Kleidung, Beleuchtung, Haarfarbe oder Details per Prompt ändern willst, bevor du es animierst. |

---

### Ordner 02: Video MIT Ton – MiniMax H3 (`02_video_minimax_mit_ton/`)

> [!TIP]
> **Ein Workflow für Turbo UND High-Quality:** Jeder dieser 5 Workflows besitzt den Schalter `Enable Turbo Mode` / `Enable Lightning LoRA`. Auf `true` rendert er in **4–8 Steps (~1–2,5 Min.)**, auf `false` in **20 Steps (Kino-Master)**.

| Nr. | Workflow-Datei | Modell & Knoten | Wann nutzt du diesen Workflow? (Anwendungsfall) |
| :-: | :--- | :--- | :--- |
| **5** | **[`01_minimax_foto_animieren_i2v.json`](file:///home/clemi/Projekte/LLM/image-video-setup/ComfyUI/user/default/workflows/02_video_minimax_mit_ton/01_minimax_foto_animieren_i2v.json)** | `minimax_h3_fl2va` (`MiniMaxH3ImageToVideo`) | **⭐ Standard für vorhandene Fotos (mit Ton):** Dein hochgeladenes Foto ist **Frame 1** (`first_frame`) des Videos. Die Personen auf deinem Foto bewegen sich direkt in ihrer Original-Umgebung. Optional kann auch ein `last_frame` (Zielbild) verbunden werden. |
| **6** | **[`02_minimax_text_zu_video_t2v.json`](file:///home/clemi/Projekte/LLM/image-video-setup/ComfyUI/user/default/workflows/02_video_minimax_mit_ton/02_minimax_text_zu_video_t2v.json)** | `minimax_h3_fl2va` (`MiniMaxH3ImageToVideo` ohne Bild) | **Freies Video + Ton nur aus Text:** Für Zwischenszenen (Establishing Shots wie Landschaften, Sonnenaufgang, Stadtszenen), für die kein Foto als Vorlage nötig ist. |
| **7** | **[`03_minimax_charakter_neue_szene_ref2v.json`](file:///home/clemi/Projekte/LLM/image-video-setup/ComfyUI/user/default/workflows/02_video_minimax_mit_ton/03_minimax_charakter_neue_szene_ref2v.json)** | `minimax_h3_ref2va` (`MiniMaxH3ReferenceToVideo`) | **Person(en) aus Foto in einer NEUEN Szene auftreten lassen (`Ref2V`):** Nimmt 1 oder 2 Porträtfotos (`<Picture 1>`, `<Picture 2>`) und lässt diese Personen in einer völlig neuen Umgebung/Kameraperspektive agieren (mit Dialog oder Soundeffekten). |
| **8** | **[`04_minimax_foto_plus_refvideo_ref2vid.json`](file:///home/clemi/Projekte/LLM/image-video-setup/ComfyUI/user/default/workflows/02_video_minimax_mit_ton/04_minimax_foto_plus_refvideo_ref2vid.json)** | `minimax_h3_ref2va` (`LoadImage` + `LoadVideo`) | **Bewegung aus einem Video auf ein Foto übertragen (`Ref2Vid`):** Du gibst ein Personenfoto (`<Picture 1>`) und ein kurzes Referenzvideo (`<Video 1>`) rein. MiniMax übernimmt die Kamerafahrt/Bewegung des Videos für deine Person. |
| **9** | **[`05_minimax_master_1080p_upscale.json`](file:///home/clemi/Projekte/LLM/image-video-setup/ComfyUI/user/default/workflows/02_video_minimax_mit_ton/05_minimax_master_1080p_upscale.json)** | `minimax_h3_ref2va` + `R-ESRGAN 4x+.pth` | **All-in-One Charakter-Video direkt in 1080p Full HD:** Wie Workflow `03`, skaliert aber alle Frames noch vor dem Speichern in VRAM-schonenden 2er-Batches (`per_batch: 2`) mit Real-ESRGAN auf gestochen scharfes Full HD hoch. |

---

### Ordner 03: Video OHNE Ton – Alibaba Wan 2.2 Dual-DiT (`03_video_wan22_stumm/`)

| Nr. | Workflow-Datei | Modell & Knoten | Wann nutzt du diesen Workflow? (Anwendungsfall) |
| :-: | :--- | :--- | :--- |
| **10** | **[`01_wan22_foto_animieren_5s_i2v.json`](file:///home/clemi/Projekte/LLM/image-video-setup/ComfyUI/user/default/workflows/03_video_wan22_stumm/01_wan22_foto_animieren_5s_i2v.json)** | `wan2.2_i2v_high_noise_14B` + `low_noise_14B` (4-Step Turbo) | **⭐ Beste optische Qualität für Einzel-Fotos (Stumm, ~75s):** Wenn du keinen KI-Ton brauchst (oder eigene Musik wie *„Guten Morgen Sonnenschein“* hinterlegst). Durch die Trennung in High-Noise (Bewegung) und Low-Noise (Textur) bleiben Gesichter auf alten Fotos oft noch stabiler als bei MiniMax. |
| **11** | **[`02_wan22_langvideo_20s_i2v.json`](file:///home/clemi/Projekte/LLM/image-video-setup/ComfyUI/user/default/workflows/03_video_wan22_stumm/02_wan22_langvideo_20s_i2v.json)** | `wan2.2_i2v` Dual-DiT + `ImageFromBatch (-1)` Handoff | **Nahtlose Video-Verlängerung (Last-Frame Chaining) direkt in ComfyUI:** Nimmt automatisch das letzte Bild (`batch_index: -1`) aus Abschnitt 1 als Startbild für Abschnitt 2 (mit eigenem Folge-Prompt) und setzt beide verlustfrei zu einem doppelt so langen, durchgehenden Video ohne Schnitt zusammen. |

---

## 3. Längere Filme mit `run_movie.sh` / `auto_movie_maker.py` erstellen

Während ein einzelner ComfyUI-Durchlauf meist **5 Sekunden** (124 Frames) erzeugt, kannst du mit **[`scripts/run_movie.sh`](file:///home/clemi/Projekte/LLM/image-video-setup/scripts/run_movie.sh)** (und dem darunterliegenden Regie-Motor **[`scripts/auto_movie_maker.py`](file:///home/clemi/Projekte/LLM/image-video-setup/scripts/auto_movie_maker.py)**) vollautomatisch **30-Sekunden-, 1-Minuten- oder 5-Minuten-Filme** aus einem YAML-Drehbuch produzieren.

### Schritt-für-Schritt Ablauf für einen langen Film:

#### 1. Master-Charakterbilder vorbereiten (Einmalig)
Schärfe deine Hauptpersonen (1 oder 2 Personen) einmalig mit Workflow `01_gesicht_schaerfen_codeformer_gfpgan.json` und lege sie in `ComfyUI/input/` ab (z. B. `char1_master.png` und `char2_master.png`).

#### 2. Drehbuch als YAML anlegen (oder Vorlage kopieren)
Kopiere die Master-Vorlage **[`configs/template_story_master.yaml`](file:///home/clemi/Projekte/LLM/image-video-setup/configs/template_story_master.yaml)** oder **[`configs/krimi_story_1min_2personen.yaml`](file:///home/clemi/Projekte/LLM/image-video-setup/configs/krimi_story_1min_2personen.yaml)**:
```yaml
title: "Mein Familien- oder Kurzfilm"
master_style: >-
  Natural 1970s vintage 35mm film photography, warm daylight, static or gentle tripod camera,
  authentic skin texture, consistent clothing.
  (<Picture 1> Blonde boy in dark suit with white shirt and dark tie).

scenes:
  - id: 1
    type: i2v          # Startet exakt mit dem Originalfoto!
    action: "Static camera, no zoom. The boy stands still, blinks naturally, and begins to smile warmly."
    audio: "Soft morning breeze and distant birds chirping."

  - id: 2
    type: i2v          # Nimmt automatisch den LETZTEN FRAME von Szene 1 als Startbild (kein Sprung!)
    action: "Static camera, no zoom. Continuing seamlessly, the boy turns his head slightly to the right and nods gently."
    audio: "Gentle outdoor morning atmosphere continues."

  - id: 3
    type: ref2v        # Kameraschnitt (Cut) in eine neue Einstellung mit <Picture 1>
    visible_characters: ["<Picture 1>"]
    action: "Medium close-up from a slightly different angle. <Picture 1> The blonde boy in dark suit walks slowly along the garden path."
    audio: "Soft footsteps on gravel, birds chirping."
```

#### 3. Film-Produktion starten
* **Interaktiv mit Menü (Lüfterprofil, Auflösung, 1080p Real-ESRGAN Upscaling):**
  ```bash
  ./scripts/run_movie.sh
  ```
* **Direkt per Befehlszeile mit eigenen Charakter-Fotos und Drehbuch:**
  ```bash
  ./scripts/run_movie.sh \
    --story configs/mein_drehbuch.yaml \
    --character "ComfyUI/input/1975_merko_facedetailed_hd.png" \
    --output output/mein_film \
    --mp 0.5 \
    --steps 6 \
    --upscale
  ```

---

## 4. Regie- & Optimierungs-Guide: Flüssige, logische Filme ohne Sprünge oder Charakter-Fehler

Damit ein langer Film aus 10, 20 oder 60 Einzelszenen **wie aus einem Guss** wirkt und keine visuellen Brüche, Gliedmaßen-Verformungen oder plötzlichen Kleidungswechsel auftreten, beachte diese **7 goldenen Optimierungs-Regeln**:

### 1. Wann `type: i2v` (Nahtlos) vs. wann `type: ref2v` (Kameraschnitt)?
Das ist der wichtigste Unterschied in deiner YAML-Datei:
* **Willst du KEINEN Schnitt (eine durchgehende Einstellung über 10, 15 oder 20 Sekunden)?**
  $\rightarrow$ Nutze für Folge-Szenen **`type: i2v`**! `auto_movie_maker.py` schneidet dann per FFmpeg automatisch das **exakt letzte Bild (Frame 124)** der vorherigen Szene aus und übergibt es als `first_frame` an die nächste Szene. Dadurch gibt es **0 Pixel Versatz** am Übergang!
  *(Wichtig: Verbinde `i2v`-Folgeszenen immer mit `--hard-cuts`, da eine 0,4s Überblendung (`xfade`) bei identischem Anschluss-Frame wie ein kurzer Doppelbild-Geistereffekt wirkt!)*
* **Willst du einen echten Perspektiv- oder Ortswechsel (Kameraschnitt)?**
  $\rightarrow$ Nutze **`type: ref2v`**! Dadurch ist das Modell nicht an die starre Pixel-Position des letzten Frames gefesselt, sondern holt sich das Aussehen der Person frisch aus deinem Master-Referenzbild (`<Picture 1>`).
  *(Hinweis: Ich habe heute in [`scripts/auto_movie_maker.py`](file:///home/clemi/Projekte/LLM/image-video-setup/scripts/auto_movie_maker.py#L619-L650) einen wichtigen Bug behoben: `build_api_prompt_ref2v` lud dort bisher versehentlich das `fl2va`-Modell statt `minimax_h3_ref2va_int8_convrot.safetensors`. Ab sofort lädt `run_movie.sh` bei `ref2v` das echte `ref2va`-Referenzmodell + 4-Step-LoRA, wodurch die Charakter-Identität zu 100 % erhalten bleibt!)*

### 2. Die „1 Beat = 1 Shot“-Regel (Verhindert Morphing & Glitches)
Packe niemals zwei oder drei aufeinanderfolgende Handlungen in eine einzige 5-Sekunden-Szene (z. B. ❌ *„Er steht auf, geht zur Tür, öffnet sie und winkt“*). Dafür sind 5 Sekunden zu kurz – die KI beschleunigt die Bewegung unnatürlich und verformt Hände/Gesichter.
* ✅ **Richtig:** Jede 5s-Szene beschreibt **nur einen einzigen, ruhigen Moment** (z. B. Szene 1: *„Er blickt auf und lächelt leicht.“*, Szene 2: *„Er hebt langsam die Hand zum Gruß.“*).

### 3. Kausale Anschluss-Logik (Keine Aktions-Schleifen)
Wenn in Szene 1 im Prompt steht *„Der Junge hebt die Kamera ans Auge“*, darf in Szene 2 nicht wieder stehen *„Der Junge hebt die Kamera“* – sonst wiederholt er die Bewegung in einer Endlosschleife.
* ✅ **Richtig:** Szene 2 muss den **Endzustand von Szene 1 als ihren Startzustand** beschreiben: *„Der Junge hält die Kamera bereits vor dem Gesicht, drückt auf den Auslöser und nimmt sie langsam wieder herunter.“*

### 4. Feste Charakter-DNA in jedem `ref2v`-Shot wiederholen
Verlasse dich bei `ref2v` nicht allein auf das Tag `<Picture 1>`, sondern nenne direkt dahinter immer dieselben 4–5 visuellen Kernmerkmale (Kleidungsfarbe, Frisur, Alter):
* ✅ `<Picture 1> (the 7-year-old blonde boy wearing a dark navy suit jacket, white shirt, and dark bow tie)...`
Das verhindert, dass MiniMax bei einer Rücken- oder Seitenansicht plötzlich eine andere Jackenfarbe erfindet.

### 5. Smart Reference Isolation bei 2 Charakteren (Verhindert „Face-Bleeding“)
Wenn du einen Film mit 2 Hauptpersonen (`--character` und `--character2`) drehst, gib in der YAML pro Szene immer `visible_characters: ["<Picture 1>"]` (oder `["<Picture 2>"]` bzw. beide) an.
* **Warum?** Wenn in einer Einstellung nur Person 1 zu sehen ist, koppelt `auto_movie_maker.py` das Referenzbild von Person 2 automatisch ab. So verhindert das Skript, dass Gesichtszüge oder Kleidung von Person 2 in Person 1 „hineinbluten“.

### 6. Gezieltes Nachbessern einzelner Szenen (`--rerun-scenes`) statt Komplett-Neustart
Wenn in einem 12-Szenen-Film 10 Szenen perfekt sind, aber in Szene 4 und 9 eine Hand unnatürlich aussieht:
```bash
./scripts/run_movie.sh --story configs/mein_drehbuch.yaml --output output/mein_film --rerun-scenes 4,9
```
Das Skript löscht und rendert **nur** Szene 4 und 9 mit neuem Seed neu (dauert nur ~3 Minuten) und setzt den gesamten 60s-Film inklusive 1080p-Upscaling sofort wieder zusammen!

### 7. Musik- oder Lied-Synchronisation (z. B. *„Guten Morgen Sonnenschein“*)
Wenn du ein durchgehendes Lied über ein mehrteiliges Video legen willst (wie die hochgeladene Audiodatei `13 - Guten Morgen Sonnenschein.mp3`), ersetze nach dem Lauf von `run_movie.sh` die Tonspur oder mische sie unter:
```bash
ffmpeg -y \
  -i output/mein_film/gesamtfilm_1080p_master.mp4 \
  -i "ComfyUI/input/13 - Guten Morgen Sonnenschein.mp3" \
  -map 0:v:0 -map 1:a:0 \
  -c:v copy -c:a aac -b:a 192k -shortest \
  output/mein_film/gesamtfilm_mit_lied.mp4
```

---

## 5. Verknüpfte Anleitungen & Vertiefende Dokumente

In deinem [`docs/`](file:///home/clemi/Projekte/LLM/image-video-setup/docs)-Ordner findest du alle weiterführenden Spezial-Guides direkt verlinkt:

* 📘 **[Gesamthandbuch & System-Architektur (`01-handbuch-bild-und-video-ki.md`)](file:///home/clemi/Projekte/LLM/image-video-setup/docs/01-handbuch-bild-und-video-ki.md)** – Überblick über das gesamte ComfyUI-ROCm-Setup.
* 📸 **[Perfekte Quellbild-Vorbereitung (`38-perfekte-quellbild-vorbereitung-fuer-ki-video.md`)](file:///home/clemi/Projekte/LLM/image-video-setup/docs/38-perfekte-quellbild-vorbereitung-fuer-ki-video.md)** – Welcher Bildausschnitt, Blickwinkel und Gesichtsausdruck die besten Videos liefert.
* 📐 **[Blaupause: Idealer MiniMax H3 Workflow (`10-leitfaden-idealer-minimax-workflow.md`)](file:///home/clemi/Projekte/LLM/image-video-setup/docs/10-leitfaden-idealer-minimax-workflow.md)** – Erklärung des $17k+5$ Frame-Gitters, EasyCache und Dual-VAE-Decodings.
* 🎬 **[Film-Produktions-Leitfaden & Regie-Settings (`11-film-produktions-leitfaden-settings.md`)](file:///home/clemi/Projekte/LLM/image-video-setup/docs/11-film-produktions-leitfaden-settings.md)** – Kamera-Einstellungen, Multi-Charakter-Regie und Licht-Prompts.
* 🤖 **[Langfilm-Automatisierung mit `auto_movie_maker.py` (`20-anleitung-minimax-h3-long-video-automation.md`)](file:///home/clemi/Projekte/LLM/image-video-setup/docs/20-anleitung-minimax-h3-long-video-automation.md)** – Technische Funktionsweise der Langfilm-Pipeline.
* 🐭 **[Case Study: 15s Storyboard & Prompt-Aufbau (`21-anleitung-kurzfilm-maus-minimax.md`)](file:///home/clemi/Projekte/LLM/image-video-setup/docs/21-anleitung-kurzfilm-maus-minimax.md)** – Praxisbeispiel für aufeinander aufbauende 5s-Prompts.
* ⚡ **[Kompakter Qualitäts-Ablauf & Befehle (`31-optimaler-qualitaets-ablauf-befehle.md`)](file:///home/clemi/Projekte/LLM/image-video-setup/docs/31-optimaler-qualitaets-ablauf-befehle.md)** – Alle Terminal-Befehle inkl. Audio-Mastering und Web-Faststart.
* 🔍 **[KI-Video-Upscaling & Post-Processing (`35-ki-video-upscaling-und-post-processing.md`)](file:///home/clemi/Projekte/LLM/image-video-setup/docs/35-ki-video-upscaling-und-post-processing.md)** – Funktionsweise von `ai_video_upscaler.py` und Real-ESRGAN 4x+ SSAA.
* 🧩 **[Modulare Film-Produktion & Referenzprompt-Optimierung (`39-modulare-film-produktion-und-referenzprompt-optimierung.md`)](file:///home/clemi/Projekte/LLM/image-video-setup/docs/39-modulare-film-produktion-und-referenzprompt-optimierung.md)** – Szenen anhängen, `--rerun-scenes`, `--concat-only` und Kausalketten.
* 📝 **[Drehbuch-Generator Master-Prompt (`configs/drehbuch_generator_master_prompt.md`)](file:///home/clemi/Projekte/LLM/image-video-setup/configs/drehbuch_generator_master_prompt.md)** – Vorlage, um mit einem LLM neue YAML-Drehbücher schreiben zu lassen.
