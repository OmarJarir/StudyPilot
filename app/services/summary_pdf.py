"""Résumé structuré d'un document et export PDF."""
import os
import re
from datetime import datetime
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (KeepTogether, ListFlowable, ListItem, Paragraph, SimpleDocTemplate,
                                Spacer, Table, TableStyle)

from database.database import db
from app.models.learning import DocumentAnalysis
from app.services.llm import chat_json, LLMError
from app.services.quiz_service import ServiceError
from app.services.study_assistant import split_parts, MAX_PARTS, MIN_CHARS, INSUFFICIENT, _dedupe_strings

# Types de résumé proposés dans l'interface → clé de cache (colonne kind : 10 caractères max)
SUMMARY_TYPES = {
    'cours': ('sum_cours', 'Résumé de cours'),
    'td': ('sum_td', 'Résumé de TD'),
    'tp': ('sum_tp', 'Résumé de TP'),
    'court': ('sum_court', 'Résumé court'),
    'détaillé': ('sum_detail', 'Résumé détaillé'),
    'custom': (None, 'Résumé personnalisé'),  # non mis en cache : dépend des instructions
}

INSTRUCTIONS = {
    'cours': "Résumé structuré d'un COURS : une section par grande partie du cours, avec les idées clés, "
             "les définitions importantes et les formules (avec leur signification).",
    'td': "Résumé d'une feuille de TD : une section par exercice, intitulée avec son numéro et son vrai sujet "
          "(par exemple « Exercice 1 — Somme des éléments d'une liste »), avec son objectif, "
          "les notions du cours à revoir et la démarche générale en étapes. Ne donne JAMAIS les solutions.",
    'tp': "Résumé d'un sujet de TP : sections « Objectifs », « Prérequis », « Étapes à réaliser » (dans l'ordre), "
          "« Outils » et « Livrables ».",
    'court': "Résumé COURT : une introduction de 3 à 5 phrases et au plus 3 sections très brèves (2 à 3 puces chacune).",
    'détaillé': "Résumé DÉTAILLÉ : des sections développées, chacune avec 1 à 3 paragraphes explicatifs et des puces "
                "pour les éléments à retenir. Inclus les exemples importants.",
}

JSON_FORMAT = ('Format JSON : {"title": "titre du document", "intro": "introduction (1 paragraphe)", '
               '"sections": [{"heading": "...", "paragraphs": ["..."], "bullets": ["..."]}], '
               '"key_points": ["point essentiel à retenir"]}\n'
               "Texte brut uniquement dans les valeurs (pas de Markdown, pas de **). Listes vides si rien à mettre.")


# ----------------------------------------------------------------------
# Génération du contenu (document entier, par parties)
# ----------------------------------------------------------------------
def _clean(text):
    text = str(text or '').strip()
    text = re.sub(r'\*\*(.+?)\*\*', r'\1', text)
    text = re.sub(r'^#+\s*', '', text)
    return text


def _clean_list(items):
    return [c for c in (_clean(i) for i in (items if isinstance(items, list) else [])) if c]


def _generate(document, summary_type, instructions):
    if len((document.content or '').strip()) < MIN_CHARS:
        raise ServiceError(INSUFFICIENT, 422)
    if summary_type == 'custom':
        rule = f"Résumé personnalisé selon ces consignes de l'étudiant : {instructions}"
    else:
        rule = INSTRUCTIONS[summary_type]

    parts = split_parts(document)
    truncated = len(parts) > MAX_PARTS
    parts = parts[:MAX_PARTS]
    merged = {'title': '', 'intro': '', 'sections': [], 'key_points': []}

    def validate(data):
        if not isinstance(data.get('sections'), list):
            raise ValueError("sections manquantes")

    try:
        for i, part in enumerate(parts):
            scope = (f"Ceci est la partie {i + 1} sur {len(parts)} du document : résume UNIQUEMENT cette partie, "
                     "sans répéter l'introduction générale.\n" if len(parts) > 1 else "")
            data = chat_json(f"{rule}\n{scope}Reste fidèle au texte, n'invente rien.\n{JSON_FORMAT}\n\nTEXTE :\n{part}",
                             max_tokens=3000, temperature=0.3, validate=validate)
            merged['title'] = merged['title'] or _clean(data.get('title'))
            merged['intro'] = merged['intro'] or _clean(data.get('intro'))
            for s in data.get('sections') or []:
                if isinstance(s, dict) and _clean(s.get('heading')):
                    merged['sections'].append({'heading': _clean(s['heading']),
                                               'paragraphs': _clean_list(s.get('paragraphs')),
                                               'bullets': _clean_list(s.get('bullets'))})
            merged['key_points'] += _clean_list(data.get('key_points'))
    except LLMError as e:
        raise ServiceError(str(e), 503)

    merged['key_points'] = _dedupe_strings(merged['key_points'])[:12]
    if not merged['sections'] and not merged['intro']:
        raise ServiceError("Le service d'IA n'a pas produit de résumé exploitable. Réessayez.", 502)
    merged['truncated'] = truncated
    return merged


def get_summary(document, summary_type, instructions='', force=False):
    if summary_type not in SUMMARY_TYPES:
        raise ServiceError("Type de résumé inconnu.")
    instructions = (instructions or '').strip()[:1000]
    if summary_type == 'custom' and not instructions:
        raise ServiceError("Saisissez des instructions pour le résumé personnalisé.")

    cache_kind = SUMMARY_TYPES[summary_type][0]
    cached = DocumentAnalysis.query.filter_by(document_id=document.id, kind=cache_kind).first() if cache_kind else None
    if cached and not force:
        return cached.data

    data = _generate(document, summary_type, instructions)
    if cache_kind:
        if not cached:
            cached = DocumentAnalysis(document_id=document.id, kind=cache_kind)
            db.session.add(cached)
        cached.data = data
        db.session.commit()
    return data


# ----------------------------------------------------------------------
# Rendu PDF
# ----------------------------------------------------------------------
_FONTS = None


def _fonts():
    """Arial (accents, apostrophes typographiques…) si disponible, sinon Helvetica."""
    global _FONTS
    if _FONTS is None:
        font_dir = os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts')
        regular, bold = os.path.join(font_dir, 'arial.ttf'), os.path.join(font_dir, 'arialbd.ttf')
        try:
            pdfmetrics.registerFont(TTFont('SP-Regular', regular))
            pdfmetrics.registerFont(TTFont('SP-Bold', bold))
            _FONTS = ('SP-Regular', 'SP-Bold')
        except Exception:
            _FONTS = ('Helvetica', 'Helvetica-Bold')
    return _FONTS


def _p(text):
    """Texte → Paragraph sûr (le balisage de reportlab est du XML)."""
    text = escape(str(text))
    if _fonts()[0] == 'Helvetica':  # police de secours : limiter à l'encodage Windows-1252
        text = text.encode('cp1252', errors='replace').decode('cp1252')
    return text


def build_pdf(summary, document, type_label):
    regular, bold = _fonts()
    primary = colors.HexColor('#4361ee')
    ink = colors.HexColor('#212529')
    muted = colors.HexColor('#64748b')
    styles = {
        'title': ParagraphStyle('t', fontName=bold, fontSize=20, leading=25, textColor=ink, spaceAfter=4),
        'meta': ParagraphStyle('m', fontName=regular, fontSize=9, leading=12, textColor=muted, spaceAfter=14),
        'h2': ParagraphStyle('h2', fontName=bold, fontSize=13.5, leading=17, textColor=primary, spaceBefore=12, spaceAfter=5),
        'body': ParagraphStyle('b', fontName=regular, fontSize=10.5, leading=15, textColor=ink, spaceAfter=6, alignment=TA_LEFT),
        'bullet': ParagraphStyle('bl', fontName=regular, fontSize=10.5, leading=14.5, textColor=ink),
        'box': ParagraphStyle('bx', fontName=regular, fontSize=10.5, leading=14.5, textColor=ink),
        'boxtitle': ParagraphStyle('bt', fontName=bold, fontSize=11.5, leading=15, textColor=ink, spaceAfter=4),
    }

    def bullets(items):
        return ListFlowable([ListItem(Paragraph(_p(i), styles['bullet']), leftIndent=12) for i in items],
                            bulletType='bullet', start='•', leftIndent=14, bulletFontName=regular,
                            bulletColor=primary, spaceAfter=6)

    story = [
        Paragraph(_p(summary.get('title') or document.filename), styles['title']),
        Paragraph(_p(f"{type_label} · {document.filename} · {document.type_label} · "
                     f"généré le {datetime.now().strftime('%d/%m/%Y à %H:%M')}"), styles['meta']),
    ]
    if summary.get('intro'):
        story.append(Paragraph(_p(summary['intro']), styles['body']))

    if summary.get('key_points'):
        box = [Paragraph(_p("À retenir"), styles['boxtitle'])]
        box += [Paragraph(_p(f"•  {k}"), styles['box']) for k in summary['key_points']]
        table = Table([[box]], colWidths=[A4[0] - 4 * cm])
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#eef2ff')),
            ('LINEBEFORE', (0, 0), (0, -1), 3, primary),
            ('LEFTPADDING', (0, 0), (-1, -1), 12), ('RIGHTPADDING', (0, 0), (-1, -1), 12),
            ('TOPPADDING', (0, 0), (-1, -1), 9), ('BOTTOMPADDING', (0, 0), (-1, -1), 9),
        ]))
        story += [Spacer(1, 6), table, Spacer(1, 4)]

    for s in summary.get('sections', []):
        block = [Paragraph(_p(s['heading']), styles['h2'])]
        block += [Paragraph(_p(p), styles['body']) for p in s.get('paragraphs', [])]
        if s.get('bullets'):
            block.append(bullets(s['bullets']))
        story.append(KeepTogether(block[:2]))  # ne jamais laisser un titre seul en bas de page
        story += block[2:]

    if summary.get('truncated'):
        story.append(Paragraph(_p("Document très long : seules les premières parties ont été résumées."), styles['meta']))

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(regular, 8)
        canvas.setFillColor(muted)
        canvas.drawString(2 * cm, 1.2 * cm, "StudyPilot · résumé généré par IA : vérifiez avec le document original")
        canvas.drawRightString(A4[0] - 2 * cm, 1.2 * cm, f"Page {doc.page}")
        canvas.restoreState()

    buffer = BytesIO()
    pdf = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm, topMargin=2 * cm,
                            bottomMargin=2 * cm, title=summary.get('title') or document.filename,
                            author='StudyPilot', subject=type_label)
    pdf.build(story, onFirstPage=footer, onLaterPages=footer)
    buffer.seek(0)
    return buffer


def pdf_filename(document, summary_type):
    base = os.path.splitext(document.filename)[0]
    suffix = {'détaillé': 'detaille'}.get(summary_type, summary_type)
    return f"resume_{suffix}_{base}.pdf"
