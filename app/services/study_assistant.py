"""Assistant TD/TP : aide adaptée au type de document (cours, TD, TP)."""
from database.database import db
from app.models.learning import DocumentAnalysis, ChecklistItem
from app.services.llm import chat_json, LLMError
from app.services.passages import document_pages, get_index, normalize
from app.services.quiz_service import ServiceError

PART_CHARS = 12000   # taille d'une partie envoyée au modèle
MAX_PARTS = 12       # garde-fou (~140 000 caractères) ; au-delà l'analyse est signalée partielle
MIN_CHARS = 200

INSUFFICIENT = ("Le contenu de ce document est insuffisant ou illisible (document vide, très court ou image illisible). "
                "L'assistant ne peut pas l'analyser.")


# ----------------------------------------------------------------------
# Découpage du document entier
# ----------------------------------------------------------------------
def split_parts(document):
    """Découpe tout le document en parties étiquetées par page."""
    parts, current = [], ''
    for page, text in document_pages(document):
        text = (text or '').strip()
        if not text:
            continue
        label = f"[Page {page}]\n" if page else ''
        while len(text) > PART_CHARS:  # page énorme : on la coupe
            cut = text.rfind(' ', 0, PART_CHARS)
            cut = cut if cut > 0 else PART_CHARS
            if current:
                parts.append(current)
                current = ''
            parts.append(label + text[:cut])
            text = text[cut:].strip()
        block = label + text
        if current and len(current) + len(block) > PART_CHARS:
            parts.append(current)
            current = ''
        current = f"{current}\n\n{block}" if current else block
    if current:
        parts.append(current)
    return parts


# ----------------------------------------------------------------------
# Prompts par type
# ----------------------------------------------------------------------
PROMPTS = {
    'cours': """Analyse cette partie d'un COURS et extrais-en le contenu structuré.
Format JSON :
{"summary": [{"title": "titre de section", "points": ["idée clé", "..."]}],
 "definitions": [{"term": "...", "definition": "...", "page": 3}],
 "concepts": [{"name": "...", "explanation": "1-2 phrases"}],
 "formulas": [{"formula": "...", "meaning": "ce que la formule exprime", "page": 3}],
 "key_points": ["point essentiel à retenir"]}
Utilise des listes vides si une rubrique est absente. "page" = numéro indiqué par [Page n], sinon null.""",

    'td': """Cette partie provient d'une feuille de TD (travaux dirigés). Identifie CHAQUE exercice.
Pour chacun :
- "number" : numéro de l'exercice tel qu'écrit (ex. "1", "2.a") ;
- "title" : titre court ;
- "statement" : l'énoncé, reformulé fidèlement mais complet (données, questions posées) ;
- "objective" : ce que l'exercice cherche à faire travailler ;
- "steps" : la MÉTHODE découpée en étapes (quoi faire, dans quel ordre), SANS donner les résultats ni la solution ;
- "notions" : notions du cours mobilisées ;
- "page" : numéro indiqué par [Page n], sinon null.
Si un exercice commence dans cette partie et semble coupé, inclus-le quand même avec ce qui est visible.
Format JSON : {"exercises": [{"number": "1", "title": "...", "statement": "...", "objective": "...", "steps": ["..."], "notions": ["..."], "page": 1}]}
Si aucun exercice n'est identifiable, renvoie {"exercises": []}.""",

    'tp': """Cette partie provient d'un sujet de TP (travaux pratiques). Extrais :
- "title" : intitulé du TP (ou "" si absent de cette partie) ;
- "objectives" : objectifs pédagogiques ;
- "prerequisites" : prérequis (connaissances, logiciels, matériel) ;
- "tasks" : les tâches DANS L'ORDRE où l'étudiant doit les réaliser, chacune avec :
  "title", "description" (ce qu'il faut faire concrètement), "tools" (outils/commandes/bibliothèques),
  "notions" ([{"name": "...", "explanation": "explication courte de la notion ou technique"}]),
  "deliverable" (ce qui est attendu à la fin de la tâche, "" sinon), "page" (n de [Page n] ou null) ;
- "deliverables" : livrables finaux à rendre.
Format JSON : {"title": "", "objectives": [], "prerequisites": [], "tasks": [], "deliverables": []}
Si aucune tâche n'est identifiable, renvoie "tasks": [].""",
}


def _as_list(value):
    return value if isinstance(value, list) else []


def _dedupe_strings(items):
    seen, out = set(), []
    for item in items:
        s = str(item).strip()
        if s and normalize(s) not in seen:
            seen.add(normalize(s))
            out.append(s)
    return out


def _merge(kind, results):
    if kind == 'cours':
        merged = {'summary': [], 'definitions': [], 'concepts': [], 'formulas': [], 'key_points': []}
        seen_terms, seen_concepts = set(), set()
        for r in results:
            merged['summary'] += [s for s in _as_list(r.get('summary')) if isinstance(s, dict) and s.get('title')]
            for d in _as_list(r.get('definitions')):
                if isinstance(d, dict) and d.get('term') and normalize(d['term']) not in seen_terms:
                    seen_terms.add(normalize(d['term']))
                    merged['definitions'].append(d)
            for c in _as_list(r.get('concepts')):
                if isinstance(c, dict) and c.get('name') and normalize(c['name']) not in seen_concepts:
                    seen_concepts.add(normalize(c['name']))
                    merged['concepts'].append(c)
            merged['formulas'] += [f for f in _as_list(r.get('formulas')) if isinstance(f, dict) and f.get('formula')]
            merged['key_points'] += _as_list(r.get('key_points'))
        merged['key_points'] = _dedupe_strings(merged['key_points'])
        merged['empty'] = not (merged['summary'] or merged['definitions'] or merged['key_points'])
        return merged

    if kind == 'td':
        exercises, by_key = [], {}
        for r in results:
            for ex in _as_list(r.get('exercises')):
                if not isinstance(ex, dict) or not (ex.get('statement') or ex.get('title')):
                    continue
                key = normalize(str(ex.get('number') or '')) or None
                if key and key in by_key:  # exercice à cheval sur deux parties : garder le plus complet
                    prev = by_key[key]
                    if len(str(ex.get('statement', ''))) > len(str(prev.get('statement', ''))):
                        prev.update({k: v for k, v in ex.items() if k != 'hints'})
                    continue
                ex = {k: ex.get(k) for k in ('number', 'title', 'statement', 'objective', 'steps', 'notions', 'page')}
                ex['steps'] = _dedupe_strings(_as_list(ex['steps']))
                ex['notions'] = _dedupe_strings(_as_list(ex['notions']))
                ex['hints'] = {}
                exercises.append(ex)
                if key:
                    by_key[key] = ex
        return {'exercises': exercises, 'empty': not exercises}

    # tp
    merged = {'title': '', 'objectives': [], 'prerequisites': [], 'tasks': [], 'deliverables': []}
    for r in results:
        merged['title'] = merged['title'] or str(r.get('title') or '').strip()
        merged['objectives'] += _as_list(r.get('objectives'))
        merged['prerequisites'] += _as_list(r.get('prerequisites'))
        merged['deliverables'] += _as_list(r.get('deliverables'))
        for t in _as_list(r.get('tasks')):
            if isinstance(t, dict) and (t.get('title') or t.get('description')):
                t['tools'] = _dedupe_strings(_as_list(t.get('tools')))
                t['notions'] = [n for n in _as_list(t.get('notions')) if isinstance(n, dict) and n.get('name')]
                merged['tasks'].append(t)
    for key in ('objectives', 'prerequisites', 'deliverables'):
        merged[key] = _dedupe_strings(merged[key])
    for i, t in enumerate(merged['tasks']):
        t['key'] = f"task-{i}"
    merged['empty'] = not merged['tasks']
    return merged


# ----------------------------------------------------------------------
# Analyse (conservée en base)
# ----------------------------------------------------------------------
def get_analysis(document, kind):
    return DocumentAnalysis.query.filter_by(document_id=document.id, kind=kind).first()


def analyze(document, kind=None, force=False):
    kind = kind or document.doc_type or 'cours'
    if kind not in PROMPTS:
        raise ServiceError("Type d'analyse inconnu.")
    existing = get_analysis(document, kind)
    if existing and not force:
        return existing

    if len((document.content or '').strip()) < MIN_CHARS:
        raise ServiceError(INSUFFICIENT, 422)

    parts = split_parts(document)
    truncated = len(parts) > MAX_PARTS
    results = []
    try:
        for part in parts[:MAX_PARTS]:
            results.append(chat_json(f"{PROMPTS[kind]}\n\nTEXTE :\n{part}", max_tokens=3500, temperature=0.2))
    except LLMError as e:
        raise ServiceError(str(e), 503)

    data = _merge(kind, results)
    data['truncated'] = truncated
    data['parts'] = min(len(parts), MAX_PARTS)

    if existing:  # régénération : on garde le cours lié
        existing.data = data
        analysis = existing
    else:
        analysis = DocumentAnalysis(document_id=document.id, kind=kind)
        analysis.data = data
        db.session.add(analysis)
    db.session.commit()
    return analysis


def course_references(analysis, course):
    """Pour chaque exercice de TD, passages du cours associé (TF-IDF, sans appel IA)."""
    if not course:
        return {}
    index = get_index(course)
    refs = {}
    for i, ex in enumerate(analysis.data.get('exercises', [])):
        query = " ".join([str(ex.get('title') or ''), str(ex.get('statement') or ''),
                          " ".join(map(str, ex.get('notions') or []))])
        found = index.search(query, top_k=2, min_score=0.05)
        refs[i] = [{'page': p['page'], 'excerpt': index.best_sentence(p['text'], query, 260)} for p in found]
    return refs


# ----------------------------------------------------------------------
# Indices progressifs (TD)
# ----------------------------------------------------------------------
HINT_RULES = {
    1: "Niveau 1 : un simple indice d'orientation (1 à 2 phrases) : quelle notion ou quelle piste regarder. "
       "Ne donne AUCUNE étape de calcul, AUCUN résultat, AUCUNE solution.",
    2: "Niveau 2 : précise la démarche (quelle méthode appliquer, quelle formule ou propriété utiliser, "
       "par où commencer) en 2 à 4 phrases. Ne donne PAS le résultat final ni la solution rédigée.",
    3: "Niveau 3 : guide pas à pas détaillé de la résolution, étape par étape, en expliquant le raisonnement. "
       "Laisse l'étudiant effectuer lui-même le calcul ou l'écriture finale de la dernière étape.",
}


def get_hint(document, analysis, exercise_index, level, course=None):
    exercises = analysis.data.get('exercises', [])
    if not (0 <= exercise_index < len(exercises)):
        raise ServiceError("Exercice introuvable.", 404)
    if level not in HINT_RULES:
        raise ServiceError("Niveau d'indice invalide (1 à 3).")
    ex = exercises[exercise_index]
    hints = ex.get('hints') or {}
    if str(level) in hints:
        return hints[str(level)]
    if level > 1 and str(level - 1) not in hints:
        raise ServiceError("Demandez d'abord l'indice du niveau précédent.")

    query = f"{ex.get('title', '')} {ex.get('statement', '')}"
    context = "\n".join(p['text'][:800] for p in get_index(document).search(query, top_k=2))
    course_ctx = ''
    if course:
        found = get_index(course).search(query, top_k=2, min_score=0.05)
        if found:
            course_ctx = "Extraits du cours associé :\n" + "\n".join(p['text'][:800] for p in found)
    previous = "\n".join(f"Indice {k} déjà donné : {v}" for k, v in sorted(hints.items()))

    prompt = f"""Un étudiant demande de l'aide sur un exercice de TD.
{HINT_RULES[level]}
Ne répète pas les indices déjà donnés : va un cran plus loin.
Exercice {ex.get('number') or ''} — {ex.get('title') or ''}
Énoncé : {ex.get('statement') or ''}
Extrait du TD :
{context}
{course_ctx}
{previous}
Format JSON : {{"hint": "..."}}"""

    def validate(data):
        if not str(data.get('hint') or '').strip():
            raise ValueError("indice vide")

    try:
        hint = str(chat_json(prompt, max_tokens=700 if level == 3 else 300, temperature=0.4,
                             validate=validate)['hint']).strip()
    except LLMError as e:
        raise ServiceError(str(e), 503)

    data = analysis.data
    data['exercises'][exercise_index].setdefault('hints', {})[str(level)] = hint
    analysis.data = data
    db.session.commit()
    return hint


# ----------------------------------------------------------------------
# TP : aide sur une erreur, checklist
# ----------------------------------------------------------------------
def error_help(document, analysis, message, task_index=None):
    message = (message or '').strip()
    if len(message) < 15:
        raise ServiceError("Décrivez davantage votre erreur : collez le message complet et ce que vous faisiez.")
    message = message[:4000]
    task_ctx = ''
    tasks = analysis.data.get('tasks', []) if analysis else []
    if task_index is not None and 0 <= task_index < len(tasks):
        t = tasks[task_index]
        task_ctx = f"Tâche en cours : {t.get('title', '')} — {t.get('description', '')}\nOutils : {', '.join(t.get('tools') or [])}"
    passages = "\n".join(p['text'][:700] for p in get_index(document).search(f"{task_ctx} {message}", top_k=2))

    prompt = f"""Un étudiant rencontre une difficulté pendant un TP. Aide-le à COMPRENDRE et corriger lui-même.
{task_ctx}
Extraits du sujet de TP :
{passages}

Message de l'étudiant :
\"\"\"{message}\"\"\"

Si les informations sont insuffisantes pour diagnostiquer, mets "sufficient": false et pose 1 à 3 questions précises.
Format JSON : {{"sufficient": true, "diagnosis": "ce que signifie l'erreur", "causes": ["cause probable"], "steps": ["étape de correction à essayer"], "questions": []}}"""
    try:
        data = chat_json(prompt, max_tokens=900, temperature=0.3)
    except LLMError as e:
        raise ServiceError(str(e), 503)
    return {
        'sufficient': bool(data.get('sufficient', True)),
        'diagnosis': str(data.get('diagnosis') or ''),
        'causes': _dedupe_strings(_as_list(data.get('causes'))),
        'steps': _dedupe_strings(_as_list(data.get('steps'))),
        'questions': _dedupe_strings(_as_list(data.get('questions'))),
    }


def checklist_state(document, etudiant_id):
    items = ChecklistItem.query.filter_by(document_id=document.id, etudiant_id=etudiant_id).all()
    return {i.task_key: i.checked for i in items}


def set_checklist(document, etudiant_id, analysis, task_key, checked):
    valid = {t.get('key') for t in analysis.data.get('tasks', [])} if analysis else set()
    if task_key not in valid:
        raise ServiceError("Tâche inconnue.", 404)
    item = ChecklistItem.query.filter_by(document_id=document.id, etudiant_id=etudiant_id, task_key=task_key).first()
    if not item:
        item = ChecklistItem(document_id=document.id, etudiant_id=etudiant_id, task_key=task_key)
        db.session.add(item)
    item.checked = bool(checked)
    db.session.commit()
    return checklist_state(document, etudiant_id)
