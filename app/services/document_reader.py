"""Lecture des documents déposés : PDF (texte natif ou scanné) et images, avec OCR si nécessaire.

- PDF : le texte natif est extrait par PyMuPDF. Une page sans texte mais contenant une image
  (page scannée, photo collée) est rendue en image puis lue par OCR.
- Images : chaque image (ou chaque page d'un TIFF) est lue par OCR et l'ensemble est converti
  en PDF, pour que la visionneuse et le reste de l'application fonctionnent sans changement.

Deux moteurs d'OCR (variable OCR_ENGINE dans .env) :
- « auto » (défaut) : RapidOCR en local (rapide, sans quota, hors ligne) ; les pages lues avec une
  confiance faible (écriture manuscrite, photo floue) sont relues par le modèle de vision Groq.
- « local » : RapidOCR uniquement.     - « groq » : modèle de vision Groq uniquement
  (soumis au quota de l'API : quelques pages par minute en offre gratuite).
"""
import base64
import io
import os
import re
import threading
import time

from PIL import Image, ImageOps, ImageSequence

from app.services.llm import LLMError, _get_client

IMAGE_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tif', '.tiff'}
ACCEPTED_EXTENSIONS = {'.pdf'} | IMAGE_EXTENSIONS
ACCEPTED_LABEL = 'PDF, PNG, JPG, WEBP, TIFF ou BMP'

OCR_ENGINE = os.environ.get('OCR_ENGINE', 'auto').lower()
VISION_MODEL = os.environ.get('GROQ_VISION_MODEL', 'qwen/qwen3.8-27b')
MIN_NATIVE_CHARS = 50   # en dessous, une page qui contient une image est considérée comme scannée
OCR_DPI = 200           # résolution du rendu des pages scannées
MAX_SIDE = 2000         # côté maximal d'une page passée à l'OCR
MAX_OCR_PAGES = 40      # garde-fou sur la durée du dépôt
LOW_CONFIDENCE = 0.75   # confiance moyenne locale sous laquelle on tente la relecture Groq
MAX_RATE_WAIT = 30      # attente maximale (s) imposée par le quota Groq avant d'abandonner

OCR_PROMPT = (
    "Tu es un moteur d'OCR. Transcris fidèlement TOUT le texte visible sur cette page de document "
    "(cours, TD, TP, notes manuscrites), dans l'ordre de lecture.\n"
    "- Conserve la langue, les accents, la ponctuation, les retours à la ligne et la numérotation.\n"
    "- Écris les formules en texte simple (ex. : ΔU = W + Q, x^2, racine(x), a/b).\n"
    "- Tableau : une ligne par rangée, cellules séparées par « | ».\n"
    "- N'ajoute aucun commentaire, aucune explication, aucun Markdown.\n"
    "- Mot illisible : [illisible]. Aucune écriture sur l'image : réponds exactement [AUCUN TEXTE]."
)


class ReadError(Exception):
    """Document illisible, avec un message destiné à l'étudiant."""


def is_accepted(filename):
    return os.path.splitext(filename or '')[1].lower() in ACCEPTED_EXTENSIONS


def is_image(filename):
    return os.path.splitext(filename or '')[1].lower() in IMAGE_EXTENSIONS


def _prepare(img):
    """Image en RVB (transparence → fond blanc), réduite à MAX_SIDE."""
    if img.mode not in ('RGB', 'L'):
        rgba = img.convert('RGBA')
        img = Image.new('RGB', rgba.size, 'white')
        img.paste(rgba, mask=rgba.split()[-1])
    img = img.convert('RGB')  # copie : l'image d'origine n'est pas modifiée
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    return img


# ----------------------------------------------------------------------
# Moteur local : RapidOCR (modèles PP-OCRv5 sur onnxruntime)
# ----------------------------------------------------------------------
_local_engine = None
_local_lock = threading.Lock()


def _local():
    """Moteur RapidOCR partagé, ou None s'il n'est pas installé."""
    global _local_engine
    if _local_engine is None:
        try:
            from rapidocr import RapidOCR
        except ImportError:
            _local_engine = False
        else:
            _local_engine = RapidOCR()
    return _local_engine or None


def _is_upside_down(engine, arr, boxes, samples=7):
    """Vote sur l'orientation des plus longues lignes détectées (classifieur 0°/180° de RapidOCR).

    RapidOCR redresse chaque ligne mais pas l'ordre des lignes : une page scannée à l'envers
    donnerait un texte lu de bas en haut.
    """
    votes = 0
    for box in sorted(boxes, key=lambda b: b[:, 0].max() - b[:, 0].min(), reverse=True)[:samples]:
        x0, y0 = box.min(0).astype(int).clip(0)
        x1, y1 = box.max(0).astype(int)
        if x1 - x0 < 20 or y1 - y0 < 8:
            continue
        out = engine(arr[y0:y1, x0:x1], use_det=False, use_cls=True, use_rec=False)
        label = str(out.cls_res[0][0]) if getattr(out, 'cls_res', None) else '0'
        votes += 1 if label == '180' else -1
    return votes > 0


def ocr_local(img):
    """(texte, confiance moyenne 0-1) ; ('', 0) si aucun texte détecté."""
    import numpy as np
    engine = _local()
    arr = np.array(img)
    with _local_lock:  # un moteur partagé, une page à la fois (onnxruntime parallélise déjà)
        result = engine(arr, use_det=True, use_cls=True, use_rec=True)
        if result.boxes is not None and len(result.boxes) and _is_upside_down(engine, arr, result.boxes):
            arr = np.ascontiguousarray(arr[::-1, ::-1])  # rotation de 180°
            result = engine(arr, use_det=True, use_cls=True, use_rec=True)
    lines = [t.strip() for t in (result.txts or ()) if t and t.strip()]
    if not lines:
        return '', 0.0
    return '\n'.join(lines), float(sum(result.scores) / len(result.scores))


# ----------------------------------------------------------------------
# Moteur distant : modèle de vision Groq
# ----------------------------------------------------------------------
def _to_data_url(img):
    for quality in (85, 70, 55):  # limite de l'API : 4 Mo encodés
        buf = io.BytesIO()
        img.save(buf, 'JPEG', quality=quality, optimize=True)
        if buf.tell() < 2_800_000:
            break
    return 'data:image/jpeg;base64,' + base64.b64encode(buf.getvalue()).decode()


def _clean_ocr(text):
    text = re.sub(r'<think>.*?</think>', '', text or '', flags=re.S)
    text = re.sub(r'^```[a-z]*\s*|\s*```$', '', text.strip())
    if text.strip().upper().strip('[]. ') == 'AUCUN TEXTE':
        return ''
    return text.replace('\x00', '').strip()


def ocr_groq(img, attempts=4):
    """Texte d'une image via le modèle de vision Groq, en respectant les attentes du quota."""
    client = _get_client().with_options(max_retries=0)
    url = _to_data_url(img)
    last = None
    for _ in range(attempts):
        try:
            response = client.chat.completions.create(
                model=VISION_MODEL, temperature=0, max_tokens=4000,
                messages=[{'role': 'user', 'content': [
                    {'type': 'text', 'text': OCR_PROMPT},
                    {'type': 'image_url', 'image_url': {'url': url}},
                ]}])
            return _clean_ocr(response.choices[0].message.content)
        except Exception as e:
            last = e
            if 'RateLimit' not in type(e).__name__:
                continue
            # « Please try again in 13.7s » : on attend si c'est raisonnable
            match = re.search(r'try again in ([\d.]+)s', str(e))
            wait = float(match.group(1)) + 0.5 if match else 10
            if wait > MAX_RATE_WAIT:
                break
            time.sleep(wait)
    if last is not None and 'RateLimit' in type(last).__name__:
        raise LLMError("Le quota du service de lecture d'images est atteint. Réessayez dans une minute.") from last
    raise LLMError("La lecture de la page par le modèle de vision a échoué.") from last


# ----------------------------------------------------------------------
# Choix du moteur pour une page
# ----------------------------------------------------------------------
def ocr_page(img):
    """Renvoie (texte, moteur utilisé). Lève LLMError seulement si aucun moteur n'a pu lire la page."""
    img = _prepare(img)
    use_local = OCR_ENGINE in ('auto', 'local') and _local() is not None
    if use_local:
        text, confidence = ocr_local(img)
        if OCR_ENGINE == 'local' or (confidence >= LOW_CONFIDENCE and text):
            return text, 'local'
        # page difficile (manuscrit, photo floue) : relecture par le modèle de vision si possible
        try:
            better = ocr_groq(img)
            return (better, 'groq') if len(better) >= len(text) * 0.5 else (text, 'local')
        except LLMError:
            return text, 'local'
    if OCR_ENGINE == 'local':
        raise LLMError("OCR local indisponible : installez les paquets rapidocr et onnxruntime.")
    return ocr_groq(img), 'groq'


def _ocr_pages(images):
    """OCR de plusieurs pages ; renvoie (textes, nombre d'échecs). Une page en échec reste vide."""
    texts, failed, last_error = [], 0, None
    for img in images:
        try:
            texts.append(ocr_page(img)[0])
        except LLMError as e:
            texts.append('')
            failed += 1
            last_error = e
    return texts, failed, last_error


# ----------------------------------------------------------------------
# Lecture
# ----------------------------------------------------------------------
def _clean_native(text):
    return (text or '').replace('\x00', '').strip()


def _open_pdf_pymupdf(data):
    """PyMuPDF : meilleure extraction et rendu exact de la page entière."""
    import pymupdf
    try:
        doc = pymupdf.open(stream=data, filetype='pdf')
    except Exception as e:
        raise ReadError("Impossible de lire ce PDF (fichier corrompu ?).") from e
    if doc.needs_pass:
        raise ReadError("Ce PDF est protégé par un mot de passe.")
    texts = [_clean_native(page.get_text()) for page in doc]
    has_image = [bool(page.get_images()) for page in doc]

    def page_image(index):
        pix = doc[index].get_pixmap(dpi=OCR_DPI)
        return Image.frombytes('RGB', (pix.width, pix.height), pix.samples)
    return texts, has_image, page_image, doc.close


def _open_pdf_pypdf(data):
    """pypdf (100 % Python) : utilisé si PyMuPDF est indisponible, par exemple quand Windows
    (Smart App Control) bloque sa bibliothèque compilée. Une page scannée étant en pratique une
    image intégrée, on envoie à l'OCR la plus grande image de la page."""
    from pypdf import PdfReader
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(''):
            raise ReadError("Ce PDF est protégé par un mot de passe.")
        pages = list(reader.pages)
    except ReadError:
        raise
    except Exception as e:
        raise ReadError("Impossible de lire ce PDF (fichier corrompu ?).") from e

    texts, has_image = [], []
    for page in pages:
        try:
            texts.append(_clean_native(page.extract_text()))
        except Exception:
            texts.append('')
        try:
            has_image.append(len(page.images) > 0)
        except Exception:
            has_image.append(False)

    def page_image(index):
        best = None
        for img in pages[index].images:
            try:
                pil = img.image
            except Exception:  # format d'image non décodable
                continue
            if best is None or pil.width * pil.height > best.width * best.height:
                best = pil
        return best
    return texts, has_image, page_image, lambda: None


_pdf_backend = None


def _open_pdf(data):
    global _pdf_backend
    if _pdf_backend is None:
        try:
            import pymupdf  # noqa: F401
            _pdf_backend = _open_pdf_pymupdf
        except (ImportError, OSError):
            _pdf_backend = _open_pdf_pypdf
    return _pdf_backend(data)


def _read_pdf(data):
    pages, has_image, page_image, close = _open_pdf(data)
    to_ocr = [i for i, text in enumerate(pages) if len(text) < MIN_NATIVE_CHARS and has_image[i]]
    skipped = max(0, len(to_ocr) - MAX_OCR_PAGES)
    to_ocr = to_ocr[:MAX_OCR_PAGES]

    failed, last_error = 0, None
    for index in to_ocr:  # page par page : une seule image en mémoire à la fois
        img = page_image(index)
        if img is None:
            failed += 1
            last_error = last_error or LLMError("Image de la page illisible.")
            continue
        texts, f, err = _ocr_pages([img])
        failed += f
        last_error = err or last_error
        # on garde le texte natif s'il était plus riche (ex. en-tête seul + image vide)
        if len(texts[0]) > len(pages[index]):
            pages[index] = texts[0]
    close()

    if to_ocr and failed == len(to_ocr) and not any(pages):
        raise ReadError(str(last_error))
    return {'pages': pages, 'pdf_bytes': data, 'ocr_pages': len(to_ocr) - failed,
            'ocr_failed': failed, 'ocr_skipped': skipped}


def _open_images(files):
    images = []
    for name, data in files:
        try:
            img = Image.open(io.BytesIO(data))
            for frame in ImageSequence.Iterator(img):  # TIFF multipage
                images.append(ImageOps.exif_transpose(frame.copy()))  # photos de téléphone tournées
        except Exception as e:
            raise ReadError(f"Image illisible : {name}") from e
    if not images:
        raise ReadError("Aucune image exploitable.")
    if len(images) > MAX_OCR_PAGES:
        raise ReadError(f"Trop de pages : {MAX_OCR_PAGES} images au maximum par document.")
    return images


def _images_to_pdf(images):
    pages = []
    for img in images:
        page = _prepare(img)  # copie RVB : ne modifie pas les images d'origine
        pages.append(page)
    buf = io.BytesIO()
    pages[0].save(buf, 'PDF', save_all=True, append_images=pages[1:], resolution=200)
    return buf.getvalue()


def _read_images(files):
    images = _open_images(files)
    texts, failed, last_error = _ocr_pages(images)
    if failed == len(images):
        raise ReadError(str(last_error))
    return {'pages': texts, 'pdf_bytes': _images_to_pdf(images), 'ocr_pages': len(images) - failed,
            'ocr_failed': failed, 'ocr_skipped': 0}


def read_document(files):
    """files : liste de (nom, octets) — un PDF, ou une ou plusieurs images.

    Renvoie {pages: [texte par page], pdf_bytes: PDF à stocker, ocr_pages, ocr_failed, ocr_skipped}.
    """
    if len(files) == 1 and not is_image(files[0][0]):
        return _read_pdf(files[0][1])
    if not all(is_image(name) for name, _ in files):
        raise ReadError("Déposez un seul PDF, ou une ou plusieurs images.")
    return _read_images(files)
