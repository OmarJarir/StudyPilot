"""Mesures M1 à M11 de l'article : exécutées sur une copie de la base de démonstration (client de test Flask).

Usage : python evaluate.py <racine_du_projet> <dossier_demo> <fichier_resultats.json>
<dossier_demo> doit contenir demo.db : une base SQLite où l'étudiant « Demo.Etudiant » a déposé les trois
documents de donnees_demo/ (cours, TD photographié, TP), passé un premier quiz et lancé les analyses TD et TP.
La copie eval.db est créée à chaque exécution : demo.db n'est jamais modifiée. Résultats obtenus : mesures.json.
mesure_indices.py refait la mesure M10 (indices de niveau 1 puis 2) sur eval.db.
"""
import datetime
import json
import os
import shutil
import sys
import time
from collections import Counter

ROOT, DEMO, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, ROOT)
os.chdir(ROOT)
db_path = os.path.join(DEMO, 'eval.db')
shutil.copy(os.path.join(DEMO, 'demo.db'), db_path)
os.environ['DATABASE_URL'] = 'sqlite:///' + db_path.replace('\\', '/')

from werkzeug.security import generate_password_hash  # noqa: E402
from app import create_app  # noqa: E402
from database.database import db  # noqa: E402
from app.models.document import Etudiant, Document  # noqa: E402
from app.models.learning import Quiz, QuizQuestion, Attempt, AttemptAnswer  # noqa: E402
from app.services.passages import normalize, document_pages  # noqa: E402
from app.services.quiz_generator import _too_similar  # noqa: E402
import app.views.qa as qa  # noqa: E402

qa.UPLOAD_FOLDER = os.path.join(DEMO, 'uploads')
app = create_app()
R = {}


def timed(fn):
    t = time.perf_counter(); r = fn(); return r, round(time.perf_counter() - t, 2)


with app.app_context():
    owner = Etudiant.query.filter_by(email='Demo.Etudiant@edu.uiz.ac.ma').first()
    intruder = Etudiant(cne='D139999999', nom='Autre', prenom='Etudiant', date_naissance=datetime.date(2004, 1, 1),
                        filiere='IA', email='Autre.Etudiant@edu.uiz.ac.ma', password=generate_password_hash('x'))
    db.session.add(intruder); db.session.commit()
    owner_id, intruder_id = owner.id, intruder.id

c1, c2 = app.test_client(), app.test_client()
with c1.session_transaction() as s: s['etudiant_id'] = owner_id
with c2.session_transaction() as s: s['etudiant_id'] = intruder_id

# M1 — aucune bonne réponse dans la page de passage
html = c1.get('/qa/quiz/take/1').get_data(as_text=True)
R['M1_page_contient_correct_answer'] = 'correct_answer' in html or 'source_excerpt' in html

# M2 — correction côté serveur : lettre invalide = non répondue, score recalculé
with app.app_context():
    qids = [q.id for q in Quiz.query.get(1).questions]
    correct = {q.id: q.correct_answer for q in Quiz.query.get(1).questions}
forged = {str(i): 'Z' for i in qids}
r = c1.post('/qa/quiz/check', json={'quiz_id': 1, 'user_answers': forged, 'score': 999}).get_json()
with app.app_context():
    chosen = [a.chosen for a in Attempt.query.get(r['attempt_id']).answers]
R['M2_lettres_invalides_score'] = r['score']
R['M2_lettres_invalides_toutes_non_repondues'] = all(c is None for c in chosen)
r = c1.post('/qa/quiz/check', json={'quiz_id': 1, 'user_answers': {str(k): v for k, v in correct.items()}}).get_json()
R['M2_reponses_justes_score'] = f"{r['score']}/{r['total']}"

# M3 — isolement entre étudiants
R['M3_tentative_autre_etudiant'] = c2.get('/qa/attempts/1', headers={'Accept': 'application/json'}).status_code
R['M3_soumission_quiz_autre_etudiant'] = c2.post('/qa/quiz/check', json={'quiz_id': 1, 'user_answers': {}}).status_code
R['M3_assistant_document_autre_etudiant'] = c2.post('/qa/documents/2/analyze', json={}).status_code
R['M3_dashboard_autre_etudiant_quiz'] = c2.get('/qa/dashboard/stats').get_json()['summary']['quiz_count']

# M4/M5 — génération : délai, validité, traçabilité, mélange des options
r, dt = timed(lambda: c1.post('/qa/quiz/generate/1', json={'num_questions': 6, 'difficulty': 'medium', 'question_type': 'multiple_choice'}))
new_quiz = r.get_json()['quiz_id']
R['M5_generation_6_questions_s'] = dt
with app.app_context():
    R['M4_questions_valides_sur_6'] = len(Quiz.query.get(new_quiz).questions)
    doc = Document.query.get(1)
    full = normalize(' '.join(t for _, t in document_pages(doc)))
    qs = (QuizQuestion.query.join(Quiz, Quiz.id == QuizQuestion.quiz_id)
          .filter(Quiz.document_id == 1).all())
    R['M4_questions_analysees'] = len(qs)
    R['M4_avec_page_source'] = sum(1 for q in qs if q.source_page)
    R['M4_extrait_present_dans_document'] = sum(1 for q in qs if q.source_excerpt and normalize(q.source_excerpt.rstrip('…'))[:80] in full)
    R['M4_repartition_bonnes_reponses'] = dict(Counter(q.correct_answer for q in qs))
    texts = [q.text for q in qs]
    R['M4_paires_quasi_doublons'] = sum(1 for i, t in enumerate(texts) if _too_similar(t, texts[:i]))

# M6 — explications : premier appel (IA) puis appel répété (cache)
with app.app_context():
    ids = [q.id for q in Quiz.query.get(new_quiz).questions]
wrong = {str(i): 'A' for i in ids}
att = c1.post('/qa/quiz/check', json={'quiz_id': new_quiz, 'user_answers': wrong}).get_json()['attempt_id']
r1, t1 = timed(lambda: c1.post(f'/qa/attempts/{att}/explain').get_json())
r2, t2 = timed(lambda: c1.post(f'/qa/attempts/{att}/explain').get_json())
with app.app_context():
    errs = sum(1 for a in Attempt.query.get(att).answers if not a.is_correct)
R['M6_erreurs'] = errs
R['M6_explications_generees'] = sum(1 for v in r1['explanations'].values() if v)
R['M6_premier_appel_s'], R['M6_appel_repete_s'] = t1, t2

# M7 — révision ciblée : aucune question déjà posée
with app.app_context():
    before = [q.text for q in QuizQuestion.query.join(Quiz, Quiz.id == QuizQuestion.quiz_id).filter(Quiz.document_id == 1).all()]
r, dt = timed(lambda: c1.post(f'/qa/attempts/{att}/review', json={}).get_json())
with app.app_context():
    rev = Quiz.query.get(r['quiz_id'])
    R['M7_questions_revision'] = len(rev.questions)
    R['M7_quasi_doublons_avec_existantes'] = sum(1 for q in rev.questions if _too_similar(q.text, before))
    R['M7_themes_vises'] = rev.title
R['M7_delai_s'] = dt

# M8 — tableau de bord : moyenne recalculée indépendamment (reprises exclues)
stats = c1.get('/qa/dashboard/stats').get_json()
with app.app_context():
    rows = Attempt.query.filter_by(etudiant_id=owner_id).all()
    scored = [round(100 * a.score / a.total) for a in rows if a.kind != 'retry']
    R['M8_tentatives_total'] = len(rows)
    R['M8_reprises_exclues'] = sum(1 for a in rows if a.kind == 'retry')
    R['M8_moyenne_recalculee'] = round(sum(scored) / len(scored))
R['M8_moyenne_api'] = stats['summary']['average']
R['M8_themes_classes'] = dict(Counter(t['status'] for t in stats['themes']))

# M9/M10/M11 — assistant : cache, ordre des indices, checklist
_, t_cache = timed(lambda: c1.post('/qa/documents/2/analyze', json={'mode': 'td'}))
_, t_tp = timed(lambda: c1.post('/qa/documents/3/analyze', json={'mode': 'tp', 'force': True}))
R['M9_analyse_en_cache_s'], R['M9_analyse_tp_forcee_s'] = t_cache, t_tp
r = c1.post('/qa/documents/2/hint', json={'exercise': 2, 'level': 3})
R['M10_indice_niveau3_sans_niveau1'] = f"{r.status_code} : {r.get_json().get('error')}"
r, t_h = timed(lambda: c1.post('/qa/documents/2/hint', json={'exercise': 2, 'level': 1}))
R['M10_indice_niveau1_s'] = t_h
hint = r.get_json().get('hint', '')
R['M10_longueur_indice_niveau1_mots'] = len(hint.split())
c1.post('/qa/documents/3/checklist', json={'task_key': 'task-0', 'checked': True})
p = c1.post('/qa/documents/3/analyze', json={'mode': 'tp'}).get_json()
R['M11_checklist_persistee'] = p.get('checklist', {}).get('task-0')

json.dump(R, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
print(json.dumps(R, ensure_ascii=False, indent=1))
