"""Carte mentale hiérarchique d'un document et export PDF vectoriel.

Structure produite (version 3) :
{
  "version": 3,
  "title": "titre court du document",
  "central": "idée centrale en une phrase",
  "branches": [
    {"title": "thème (2 à 6 mots)", "summary": "une phrase", "pages": [3, 4],
     "children": [
        {"title": "sous-idée", "detail": "une phrase", "points": ["définition, formule, exemple…"]}
     ]}
  ],
  "key_terms": ["terme", ...],
  "generated_at": "...", "parts": 3, "truncated": false
}
"""
import math
import os
import re
from datetime import datetime
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import (BaseDocTemplate, Flowable, Frame, KeepTogether, NextPageTemplate, PageBreak,
                                PageTemplate, Paragraph, Spacer, Table, TableStyle)

from database.database import db
from app.models.learning import DocumentAnalysis
from app.services.llm import chat_json, LLMError
from app.services.quiz_service import ServiceError
from app.services.study_assistant import split_parts, MAX_PARTS, MIN_CHARS, INSUFFICIENT
from app.services.summary_pdf import _fonts, _p

CACHE_KIND = 'mindmap'
VERSION = 3  # 3 : nettoyage des étiquettes « summary : » recopiées par le modèle
MAX_BRANCHES = 7
MAX_CHILDREN = 6
MAX_POINTS = 3
MAX_TERMS = 15

# Une couleur par branche (diagramme web et PDF)
PALETTE = ['#4361ee', '#e76f51', '#2a9d8f', '#9b5de5', '#f4a261', '#0096c7', '#d62877']

RULES = (
    "Règles :\n"
    "- Les branches sont les grands thèmes RÉELS du texte, dans l'ordre du document "
    "(pas de branche « Introduction » ou « Conclusion » vide de contenu).\n"
    "- Chaque branche a 2 à 5 sous-idées ; chaque sous-idée a 0 à 3 points précis tirés du texte "
    "(définition, formule avec sa signification, exemple, chiffre, condition).\n"
    "- Titres COURTS : 2 à 6 mots, pas de phrase. « text » : une phrase complète qui explique le titre.\n"
    "- Recopie formules, chiffres et unités EXACTEMENT comme dans le texte (n'ajoute ni unité ni %).\n"
    "- « pages » : numéros des pages ([Page N]) où le thème est traité.\n"
    "- « key_terms » (une seule liste, au niveau racine du JSON, pas dans les branches) : 5 à 10 notions "
    "importantes en mots (ex. « enthalpie »), jamais un symbole seul.\n"
    "- Pas d'emoji, pas de Markdown, pas de « ... ». Reste fidèle au texte, n'invente rien.\n"
)

# Plan PLAT (liste d'éléments avec un niveau) : bien plus fiable pour le modèle qu'un JSON imbriqué ;
# l'arbre est reconstruit côté serveur à partir de l'ordre des éléments.
JSON_FORMAT = (
    'Format JSON : {"title": "titre court du document", "central": "idée centrale en une phrase", '
    '"key_terms": ["notion importante"], '
    '"items": [\n'
    '  {"level": 1, "title": "thème", "text": "phrase qui résume le thème", "pages": [1]},\n'
    '  {"level": 2, "title": "sous-idée du thème", "text": "phrase qui explique la sous-idée"},\n'
    '  {"level": 3, "text": "point précis de la sous-idée"},\n'
    '  {"level": 2, "title": "...", "text": "..."},\n'
    '  {"level": 1, "title": "thème suivant", "text": "...", "pages": [2]}\n'
    ']}\n'
    "Chaque élément de niveau 2 appartient au dernier niveau 1 qui le précède, chaque niveau 3 au dernier niveau 2."
)

_EMOJI = re.compile('[\U0001F000-\U0001FFFF☀-➿️‍]')


# ----------------------------------------------------------------------
# Nettoyage / normalisation
# ----------------------------------------------------------------------
def _clean(text, limit=None):
    text = _EMOJI.sub('', str(text or ''))
    text = re.sub(r'\*\*(.+?)\*\*', r'\1', text)
    text = re.sub(r'^[#\-•*\s]+', '', text)
    # étiquettes recopiées depuis le format demandé (« summary : … », « detail : … »)
    text = re.sub(r'^\s*(summary|résumé|detail|détail|text|texte|point)\s*:\s*', '', text, flags=re.I)
    text = re.sub(r'\.{3,}|…', '', text)
    text = re.sub(r'\s+', ' ', text).strip()
    if limit and len(text) > limit:
        text = text[:limit].rsplit(' ', 1)[0]
    return text


def _key(text):
    return re.sub(r'[^a-z0-9àâäéèêëîïôöùûüç]', '', text.lower())


def _pages(value):
    out = []
    for p in value if isinstance(value, list) else []:
        try:
            p = int(p)
        except (TypeError, ValueError):
            continue
        if p > 0 and p not in out:
            out.append(p)
    return sorted(out)[:8]


def _child(raw):
    if isinstance(raw, str):
        raw = {'title': raw}
    if not isinstance(raw, dict):
        return None
    title = _clean(raw.get('title'), 80)
    if not title:
        return None
    points = [_clean(p, 220) for p in (raw.get('points') or []) if _clean(p)]
    return {'title': title, 'detail': _clean(raw.get('detail'), 300), 'points': points[:MAX_POINTS]}


def _dedupe_children(children):
    seen, out = set(), []
    for c in children:
        if c and _key(c['title']) not in seen:
            seen.add(_key(c['title']))
            out.append(c)
    return out[:MAX_CHILDREN]


def _branch(raw):
    if not isinstance(raw, dict):
        return None
    title = _clean(raw.get('title'), 70)
    children = _dedupe_children([_child(c) for c in (raw.get('children') or [])])
    if not title or not children:
        return None
    return {'title': title, 'summary': _clean(raw.get('summary'), 300),
            'pages': _pages(raw.get('pages')), 'children': children}


def _outline_to_branches(items):
    """Plan plat [{level, title, text, pages}] → branches brutes (normalisées ensuite par _branch)."""
    branches = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        try:
            level = int(it.get('level', 0))
        except (TypeError, ValueError):
            continue
        if level == 1:
            branches.append({'title': it.get('title'), 'summary': it.get('text'), 'pages': it.get('pages'),
                             'children': []})
        elif level == 2 and branches:
            branches[-1]['children'].append({'title': it.get('title') or it.get('text'), 'detail': it.get('text')
                                             if it.get('title') else '', 'points': []})
        elif level == 3 and branches and branches[-1]['children']:
            branches[-1]['children'][-1]['points'].append(it.get('text') or it.get('title'))
    return branches


def _validate_part(data):
    if not any(b['children'] for b in _outline_to_branches(data.get('items'))):
        raise ValueError("plan vide ou mal formé")


# ----------------------------------------------------------------------
# Génération
# ----------------------------------------------------------------------
def _merge_parts(results):
    """Regroupe les branches de plusieurs parties en 4 à 7 thèmes globaux."""
    branches = [b for r in results for b in r['branches']]
    listing = "\n".join(f"[{i}] {b['title']} : {b['summary']}" for i, b in enumerate(branches))
    prompt = (
        "Voici les thèmes extraits, partie par partie, d'un même document. "
        "Regroupe-les en 4 à 7 grands thèmes qui structurent le document entier, dans l'ordre du document. "
        "Chaque indice doit apparaître dans exactement un groupe. Titres de groupe courts (2 à 6 mots).\n"
        'Format JSON : {"title": "titre court du document", "central": "idée centrale du document en une phrase", '
        '"groups": [{"title": "...", "summary": "une phrase", "members": [0, 1]}]}\n\n'
        f"THÈMES :\n{listing}"
    )

    def validate(data):
        if not isinstance(data.get('groups'), list) or not data['groups']:
            raise ValueError("groupes manquants")

    try:
        data = chat_json(prompt, max_tokens=1500, temperature=0.2, validate=validate)
    except LLMError:
        data = None

    if not data:  # repli : on garde les premières branches telles quelles
        return {'title': results[0]['title'], 'central': results[0]['central'], 'branches': branches[:MAX_BRANCHES]}

    used, merged = set(), []
    for g in data['groups'][:MAX_BRANCHES]:
        if not isinstance(g, dict):
            continue
        members = [m for m in (g.get('members') or []) if isinstance(m, int) and 0 <= m < len(branches) and m not in used]
        if not members:
            continue
        used.update(members)
        children, pages = [], []
        # On répartit équitablement les places entre les membres du groupe
        per = max(2, math.ceil(MAX_CHILDREN / len(members)))
        for m in members:
            children += branches[m]['children'][:per]
            pages += branches[m]['pages']
        group = {'title': _clean(g.get('title'), 70) or branches[members[0]]['title'],
                 'summary': _clean(g.get('summary'), 300) or branches[members[0]]['summary'],
                 'pages': _pages(pages), 'children': _dedupe_children(children)}
        merged.append(group)
    for i, b in enumerate(branches):  # indices oubliés par le modèle
        if i not in used and len(merged) < MAX_BRANCHES:
            merged.append(b)
    return {'title': _clean(data.get('title'), 90) or results[0]['title'],
            'central': _clean(data.get('central'), 300) or results[0]['central'],
            'branches': merged}


def _generate(document):
    if len((document.content or '').strip()) < MIN_CHARS:
        raise ServiceError(INSUFFICIENT, 422)

    parts = split_parts(document)
    truncated = len(parts) > MAX_PARTS
    parts = parts[:MAX_PARTS]
    per_part = "4 à 7 branches principales" if len(parts) == 1 else "2 à 3 branches principales"

    results, terms = [], []
    try:
        for i, part in enumerate(parts):
            scope = (f"Ceci est la partie {i + 1} sur {len(parts)} du document : ne traite QUE cette partie.\n"
                     if len(parts) > 1 else "")
            data = chat_json(
                f"Construis la carte mentale de ce texte de cours avec {per_part}.\n{scope}{RULES}{JSON_FORMAT}"
                f"\n\nTEXTE :\n{part}",
                max_tokens=3000, temperature=0.2, validate=_validate_part)
            branches = [b for b in (_branch(x) for x in _outline_to_branches(data.get('items'))) if b]
            if branches:
                results.append({'title': _clean(data.get('title'), 90), 'central': _clean(data.get('central'), 300),
                                'branches': branches})
            terms += [_clean(t, 50) for t in (data.get('key_terms') or []) if len(_clean(t)) >= 3]
    except LLMError as e:
        raise ServiceError(str(e), 503)

    if not results:
        raise ServiceError("Le service d'IA n'a pas produit de carte mentale exploitable. Réessayez.", 502)

    if len(results) == 1:
        tree = {'title': results[0]['title'], 'central': results[0]['central'],
                'branches': results[0]['branches'][:MAX_BRANCHES]}
    else:
        tree = _merge_parts(results)

    seen, key_terms = set(), []
    for t in terms:
        if _key(t) and _key(t) not in seen:
            seen.add(_key(t))
            key_terms.append(t)

    tree.update({
        'version': VERSION,
        'title': tree['title'] or os.path.splitext(document.filename)[0],
        'central': tree['central'] or '',
        'key_terms': key_terms[:MAX_TERMS],
        'colors': PALETTE,
        'generated_at': datetime.now().isoformat(timespec='seconds'),
        'parts': len(parts),
        'truncated': truncated,
    })
    return tree


def get_mindmap(document, force=False):
    cached = DocumentAnalysis.query.filter_by(document_id=document.id, kind=CACHE_KIND).first()
    if cached and not force:
        data = cached.data
        if isinstance(data, dict) and data.get('version') == VERSION:
            return data
    data = _generate(document)
    if not cached:
        cached = DocumentAnalysis(document_id=document.id, kind=CACHE_KIND)
        db.session.add(cached)
    cached.data = data
    db.session.commit()
    return data


# ----------------------------------------------------------------------
# PDF : page 1 = schéma vectoriel (paysage), puis plan détaillé (portrait)
# ----------------------------------------------------------------------
def _lighten(hex_color, amount=0.86):
    c = colors.HexColor(hex_color)
    return colors.Color(c.red + (1 - c.red) * amount, c.green + (1 - c.green) * amount,
                        c.blue + (1 - c.blue) * amount)


def _txt(text):
    """Texte brut pour canvas.drawString (police de secours limitée à cp1252)."""
    text = str(text)
    if _fonts()[0] == 'Helvetica':
        text = text.encode('cp1252', errors='replace').decode('cp1252')
    return text


def _wrap(text, font, size, width, max_lines):
    lines = simpleSplit(_txt(text), font, size, width) or ['']
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and stringWidth(last + ' …', font, size) > width:
            last = last[:-1]
        lines[-1] = last.rstrip() + ' …'
    return lines


class MindMapDiagram(Flowable):
    """Carte mentale dessinée : idée centrale au milieu, branches réparties à gauche et à droite."""

    ROOT_W, BRANCH_W, GAP_X = 150, 112, 28
    LEAF_FS, BRANCH_FS, ROOT_FS = 7.6, 9, 11

    def __init__(self, tree, width, height):
        super().__init__()
        self.tree, self.width, self.height = tree, width, height
        self.regular, self.bold = _fonts()

    def wrap(self, aw, ah):
        return self.width, self.height

    # -- mise en page ---------------------------------------------------
    def _leaf_w(self):
        return self.width / 2 - self.ROOT_W / 2 - self.GAP_X - self.BRANCH_W - self.GAP_X - 4

    POINT_FS = 6.8

    def _measure(self, with_points):
        branches = self.tree.get('branches', [])
        leaf_w = self._leaf_w()
        blocks = []
        for i, b in enumerate(branches):
            b_lines = _wrap(b['title'], self.bold, self.BRANCH_FS, self.BRANCH_W - 14, 3)
            b_h = len(b_lines) * self.BRANCH_FS * 1.2 + 12
            leaves = []
            for c in b['children']:
                lines = _wrap(c['title'], self.bold if with_points else self.regular, self.LEAF_FS, leaf_w - 12, 2)
                points = []
                if with_points:
                    for p in c.get('points', []):
                        points += _wrap('• ' + p, self.regular, self.POINT_FS, leaf_w - 14, 2)
                h = len(lines) * self.LEAF_FS * 1.2 + len(points) * self.POINT_FS * 1.25 + (9 if points else 7)
                leaves.append((lines, points, h))
            leaves_h = sum(leaf[2] for leaf in leaves) + 4 * max(0, len(leaves) - 1)
            blocks.append({'i': i, 'branch': b, 'b_lines': b_lines, 'b_h': b_h, 'leaves': leaves,
                           'h': max(b_h, leaves_h)})
        # Répartition gauche / droite équilibrée en hauteur, ordre conservé (droite puis gauche)
        total = sum(bl['h'] for bl in blocks)
        right, acc = [], 0
        for bl in blocks:
            if acc < total / 2 or not right:
                right.append(bl)
                acc += bl['h']
        left = blocks[len(right):]
        return right, left

    # -- dessin ---------------------------------------------------------
    def _box(self, c, x, y, w, h, fill, stroke, radius=6):
        c.setFillColor(fill)
        c.setStrokeColor(stroke)
        c.roundRect(x, y, w, h, radius, stroke=1, fill=1)

    def _curve(self, c, x1, y1, x2, y2, color, width):
        c.setStrokeColor(color)
        c.setLineWidth(width)
        mx = (x1 + x2) / 2
        p = c.beginPath()
        p.moveTo(x1, y1)
        p.curveTo(mx, y1, mx, y2, x2, y2)
        c.drawPath(p, stroke=1, fill=0)

    def draw(self):
        c = self.canv
        gap_y = 10

        def side_height(sides):
            return max(sum(b['h'] for b in s) + gap_y * max(0, len(s) - 1) for s in sides)

        # Points clés affichés dans le schéma s'il y a la place, sinon seulement les titres
        right, left = self._measure(with_points=True)
        if side_height((right, left or [{'h': 0}])) > self.height:
            right, left = self._measure(with_points=False)
        side_h = side_height((right, left or [{'h': 0}]))
        scale = min(1.0, self.height / side_h) if side_h else 1.0

        cx, cy = self.width / 2, self.height / 2
        c.saveState()
        # mise à l'échelle autour du centre si le contenu dépasse
        c.translate(cx, cy)
        c.scale(scale, scale)
        c.translate(-cx, -cy)

        # idée centrale
        title_lines = _wrap(self.tree.get('title') or 'Document', self.bold, self.ROOT_FS, self.ROOT_W - 18, 4)
        central = self.tree.get('central') or ''
        central_lines = _wrap(central, self.regular, 7.5, self.ROOT_W - 18, 5) if central else []
        root_h = len(title_lines) * self.ROOT_FS * 1.2 + len(central_lines) * 9.5 + (22 if central else 16)
        rx, ry = cx - self.ROOT_W / 2, cy - root_h / 2

        sides = [(right, 1), (left[::-1], -1)]  # lecture dans le sens des aiguilles d'une montre (comme la page web)
        # connecteurs d'abord (sous les boîtes)
        positions = []
        for side, direction in sides:
            h_total = sum(b['h'] for b in side) + gap_y * max(0, len(side) - 1)
            top = cy + h_total / 2
            for bl in side:
                color = colors.HexColor(PALETTE[bl['i'] % len(PALETTE)])
                b_cy = top - bl['h'] / 2
                if direction == 1:
                    bx = cx + self.ROOT_W / 2 + self.GAP_X
                    root_edge = cx + self.ROOT_W / 2
                    b_edge_in, b_edge_out = bx, bx + self.BRANCH_W
                    leaf_x = b_edge_out + self.GAP_X
                else:
                    bx = cx - self.ROOT_W / 2 - self.GAP_X - self.BRANCH_W
                    root_edge = cx - self.ROOT_W / 2
                    b_edge_in, b_edge_out = bx + self.BRANCH_W, bx
                    leaf_x = b_edge_out - self.GAP_X - self._leaf_w()
                self._curve(c, root_edge, cy, b_edge_in, b_cy, color, 2.2)

                leaves_h = sum(leaf[2] for leaf in bl['leaves']) + 4 * max(0, len(bl['leaves']) - 1)
                ly = b_cy + leaves_h / 2
                leaf_boxes = []
                for lines, points, h in bl['leaves']:
                    l_cy = ly - h / 2
                    edge = leaf_x if direction == 1 else leaf_x + self._leaf_w()
                    self._curve(c, b_edge_out, b_cy, edge, l_cy, color, 1.1)
                    leaf_boxes.append((lines, points, leaf_x, ly - h, h))
                    ly -= h + 4
                positions.append((bl, color, bx, b_cy, leaf_boxes, direction))
                top -= bl['h'] + gap_y

        # boîte centrale
        self._box(c, rx, ry, self.ROOT_W, root_h, colors.HexColor('#1e293b'), colors.HexColor('#1e293b'), 10)
        c.setFillColor(colors.white)
        c.setFont(self.bold, self.ROOT_FS)
        y = ry + root_h - 10 - self.ROOT_FS
        for line in title_lines:
            c.drawCentredString(cx, y, line)
            y -= self.ROOT_FS * 1.2
        if central_lines:
            y -= 3
            c.setFont(self.regular, 7.5)
            c.setFillColor(colors.HexColor('#cbd5e1'))
            for line in central_lines:
                c.drawCentredString(cx, y, line)
                y -= 9.5

        # branches et feuilles
        for bl, color, bx, b_cy, leaf_boxes, direction in positions:
            by = b_cy - bl['b_h'] / 2
            self._box(c, bx, by, self.BRANCH_W, bl['b_h'], color, color, 7)
            c.setFillColor(colors.white)
            c.setFont(self.bold, self.BRANCH_FS)
            y = by + bl['b_h'] - 6 - self.BRANCH_FS
            for line in bl['b_lines']:
                c.drawCentredString(bx + self.BRANCH_W / 2, y, line)
                y -= self.BRANCH_FS * 1.2

            light = _lighten(PALETTE[bl['i'] % len(PALETTE)])
            for lines, points, lx, ly, h in leaf_boxes:
                self._box(c, lx, ly, self._leaf_w(), h, light, light, 4)
                c.setFillColor(color)  # liseré coloré côté branche
                bar_x = lx if direction == 1 else lx + self._leaf_w() - 3
                c.rect(bar_x, ly, 3, h, stroke=0, fill=1)
                c.setFillColor(colors.HexColor('#1f2937'))
                c.setFont(self.bold if points else self.regular, self.LEAF_FS)
                y = ly + h - 4 - self.LEAF_FS
                for line in lines:
                    c.drawString(lx + 8, y, line)
                    y -= self.LEAF_FS * 1.2
                if points:
                    y -= 1.5
                    c.setFillColor(colors.HexColor('#475569'))
                    c.setFont(self.regular, self.POINT_FS)
                    for line in points:
                        c.drawString(lx + 10, y, line)
                        y -= self.POINT_FS * 1.25
        c.restoreState()


def build_pdf(tree, document):
    regular, bold = _fonts()
    ink, muted = colors.HexColor('#1f2937'), colors.HexColor('#64748b')
    styles = {
        'maptitle': ParagraphStyle('mt', fontName=bold, fontSize=15, leading=19, textColor=ink),
        'meta': ParagraphStyle('m', fontName=regular, fontSize=8.5, leading=11, textColor=muted, spaceAfter=6),
        'title': ParagraphStyle('t', fontName=bold, fontSize=19, leading=24, textColor=ink, spaceAfter=4),
        'central': ParagraphStyle('c', fontName=regular, fontSize=11, leading=16, textColor=ink),
        'h2': ParagraphStyle('h2', fontName=bold, fontSize=13.5, leading=17, textColor=colors.white),
        'summary': ParagraphStyle('s', fontName=regular, fontSize=10, leading=14, textColor=muted,
                                  spaceBefore=5, spaceAfter=6),
        'h3': ParagraphStyle('h3', fontName=bold, fontSize=11, leading=14.5, textColor=ink, spaceBefore=6,
                             leftIndent=10),
        'detail': ParagraphStyle('d', fontName=regular, fontSize=10, leading=14, textColor=ink, leftIndent=10,
                                 spaceAfter=2),
        'point': ParagraphStyle('p', fontName=regular, fontSize=9.5, leading=13, textColor=ink, leftIndent=26,
                                bulletIndent=16, spaceAfter=1),
        'terms': ParagraphStyle('k', fontName=regular, fontSize=9.5, leading=14, textColor=ink),
    }

    land_w, land_h = landscape(A4)
    margin = 1.3 * cm
    header_h = 1.6 * cm
    diagram_h = land_h - 2 * margin - header_h - 0.8 * cm

    story = [
        Paragraph(_p(f"Carte mentale · {tree.get('title') or document.filename}"), styles['maptitle']),
        Paragraph(_p(f"{document.filename} · générée le "
                     f"{datetime.now().strftime('%d/%m/%Y à %H:%M')} · {len(tree.get('branches', []))} thèmes"),
                  styles['meta']),
        MindMapDiagram(tree, land_w - 2 * margin, diagram_h),
        NextPageTemplate('outline'),
        PageBreak(),
        Paragraph(_p(tree.get('title') or document.filename), styles['title']),
        Paragraph(_p("Plan détaillé de la carte mentale"), styles['meta']),
    ]

    if tree.get('central'):
        box = Table([[Paragraph(_p(tree['central']), styles['central'])]], colWidths=[A4[0] - 4 * cm])
        box.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f1f5f9')),
            ('LINEBEFORE', (0, 0), (0, -1), 3, colors.HexColor('#1e293b')),
            ('LEFTPADDING', (0, 0), (-1, -1), 12), ('RIGHTPADDING', (0, 0), (-1, -1), 12),
            ('TOPPADDING', (0, 0), (-1, -1), 9), ('BOTTOMPADDING', (0, 0), (-1, -1), 9),
        ]))
        story += [Spacer(1, 4), box, Spacer(1, 10)]

    for i, b in enumerate(tree.get('branches', []), start=1):
        color = PALETTE[(i - 1) % len(PALETTE)]
        pages = f"  ·  p. {', '.join(map(str, b['pages']))}" if b.get('pages') else ''
        head = Table([[Paragraph(_p(f"{i}. {b['title']}") + f'<font size="9">{_p(pages)}</font>', styles['h2'])]],
                     colWidths=[A4[0] - 4 * cm])
        head.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor(color)),
            ('LEFTPADDING', (0, 0), (-1, -1), 10), ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ]))
        block = [Spacer(1, 8), head]
        if b.get('summary'):
            block.append(Paragraph(_p(b['summary']), styles['summary']))

        for j, child in enumerate(b['children'], start=1):
            sub = [Paragraph(f'<font color="{color}">{i}.{j}</font>  {_p(child["title"])}', styles['h3'])]
            if child.get('detail'):
                sub.append(Paragraph(_p(child['detail']), styles['detail']))
            sub += [Paragraph(_p(p), styles['point'], bulletText='–') for p in child.get('points', [])]
            if j == 1:  # l'en-tête de branche reste avec sa première sous-idée
                story.append(KeepTogether(block + sub))
            else:
                story.append(KeepTogether(sub))

    if tree.get('key_terms'):
        story += [Spacer(1, 14), Paragraph(_p("Termes clés"), styles['h3']),
                  Paragraph(_p('  ·  '.join(tree['key_terms'])), styles['terms'])]
    if tree.get('truncated'):
        story.append(Paragraph(_p("Document très long : seules les premières parties ont été analysées."),
                               styles['meta']))

    def footer(canvas, doc):
        w, _ = canvas._pagesize
        canvas.saveState()
        canvas.setFont(regular, 8)
        canvas.setFillColor(muted)
        canvas.drawString(margin, 0.8 * cm, _txt("StudyPilot · carte mentale générée par IA : vérifiez avec le document original"))
        canvas.drawRightString(w - margin, 0.8 * cm, f"Page {doc.page}")
        canvas.restoreState()

    buffer = BytesIO()
    pdf = BaseDocTemplate(buffer, pagesize=landscape(A4), title=f"Carte mentale · {tree.get('title') or ''}",
                          author='StudyPilot', subject='Carte mentale')
    map_frame = Frame(margin, margin, land_w - 2 * margin, land_h - 2 * margin, id='map',
                      leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    outline_frame = Frame(2 * cm, 2 * cm, A4[0] - 4 * cm, A4[1] - 4 * cm, id='outline')
    pdf.addPageTemplates([
        PageTemplate(id='map', frames=[map_frame], pagesize=landscape(A4), onPage=footer),
        PageTemplate(id='outline', frames=[outline_frame], pagesize=A4, onPage=footer),
    ])
    pdf.build(story)
    buffer.seek(0)
    return buffer


def pdf_filename(document):
    return f"carte_mentale_{os.path.splitext(document.filename)[0]}.pdf"
