"""Smart Review : quiz persistants, correction côté serveur, reprises, explications, révision."""
import json
from collections import Counter

from database.database import db
from app.models.learning import Quiz, QuizQuestion, Attempt, AttemptAnswer
from app.services.llm import chat_json, LLMError
from app.services.passages import get_index
from app.services.quiz_generator import QuizGenerator


class ServiceError(Exception):
    """Erreur métier avec message destiné à l'étudiant."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


INSUFFICIENT_CONTENT = ("Le contenu de ce document est insuffisant ou illisible (document vide ou image illisible ?) : "
                        "impossible d'en tirer des questions.")


# ----------------------------------------------------------------------
# Création de quiz
# ----------------------------------------------------------------------
def asked_questions(etudiant_id, document_id):
    rows = (db.session.query(QuizQuestion.text)
            .join(Quiz, Quiz.id == QuizQuestion.quiz_id)
            .filter(Quiz.document_id == document_id, Quiz.etudiant_id == etudiant_id)
            .all())
    return [r[0] for r in rows]


def create_quiz(etudiant_id, document, num_questions=5, difficulty='medium', topic=None,
                question_type='multiple_choice', kind='initial', focus_themes=None):
    index = get_index(document)
    if not index.has_content:
        raise ServiceError(INSUFFICIENT_CONTENT, 422)

    queries = list(focus_themes or []) or ([topic] if topic else [])
    if queries:
        passages, seen = [], set()
        for q in queries:
            for p in index.search(q, top_k=4 if len(queries) == 1 else 3):
                if p['index'] not in seen:
                    seen.add(p['index'])
                    passages.append(p)
        if not passages:
            if topic and not focus_themes:
                raise ServiceError(f"Le thème « {topic} » n'apparaît pas dans ce document.", 422)
            passages = index.spread()
        passages.sort(key=lambda p: p['index'])
    else:
        passages = index.spread()

    # Le mode révision ne repose jamais une question déjà posée sur ce document
    avoid = asked_questions(etudiant_id, document.id) if kind == 'revision' else []

    try:
        questions = QuizGenerator().generate(index, passages, num_questions, difficulty,
                                             question_type, focus_themes, avoid)
    except LLMError as e:
        raise ServiceError(str(e), 503)
    if not questions:
        raise ServiceError("Aucune question valide n'a pu être générée. Réessayez.", 502)

    if kind == 'revision':
        title = "Révision : " + ", ".join(focus_themes[:3]) if focus_themes else "Quiz de révision"
    else:
        title = f"Quiz : {topic}" if topic else f"Quiz — {document.filename}"
    quiz = Quiz(document_id=document.id, etudiant_id=etudiant_id, title=title[:255],
                difficulty=difficulty, topic=(topic or None), kind=kind)
    db.session.add(quiz)
    db.session.flush()
    for pos, q in enumerate(questions):
        db.session.add(QuizQuestion(
            quiz_id=quiz.id, position=pos, text=q['text'],
            options_json=json.dumps(q['options'], ensure_ascii=False),
            correct_answer=q['correct_answer'], theme=q['theme'],
            source_page=q['source_page'], source_excerpt=q['source_excerpt']))
    db.session.commit()
    return quiz


# ----------------------------------------------------------------------
# Correction
# ----------------------------------------------------------------------
def missed_question_ids(attempt):
    return [a.question_id for a in attempt.answers if not a.is_correct]


def questions_for(quiz, retry_of=None):
    """Questions d'un passage : tout le quiz, ou exactement les ratées de la tentative d'origine."""
    if retry_of is None:
        return list(quiz.questions)
    missed = set(missed_question_ids(retry_of))
    return [q for q in quiz.questions if q.id in missed]


def public_questions(questions):
    """Questions envoyées au navigateur : jamais la bonne réponse avant soumission."""
    return [{'id': q.id, 'question': q.text, 'options': q.options, 'theme': q.theme} for q in questions]


def submit_attempt(etudiant_id, quiz, answers, retry_of=None):
    """Calcule le score à partir des seules données en base et enregistre la tentative."""
    questions = questions_for(quiz, retry_of)
    if not questions:
        raise ServiceError("Aucune question à corriger pour cette tentative.")
    answers = answers if isinstance(answers, dict) else {}

    if retry_of is not None:
        kind = 'retry'
    else:
        kind = 'revision' if quiz.kind == 'revision' else 'full'
    attempt = Attempt(quiz_id=quiz.id, etudiant_id=etudiant_id, score=0, total=len(questions),
                      kind=kind, parent_attempt_id=retry_of.id if retry_of else None)
    db.session.add(attempt)
    db.session.flush()

    score = 0
    for q in questions:
        chosen = answers.get(str(q.id))
        chosen = str(chosen).strip().upper()[:1] if chosen else None
        if chosen not in q.options:
            chosen = None
        correct = chosen == q.correct_answer
        score += int(correct)
        answer = AttemptAnswer(attempt_id=attempt.id, question_id=q.id, chosen=chosen, is_correct=correct)
        if not correct:
            answer.explanation = _reusable_explanation(q.id, chosen)
        db.session.add(answer)
    attempt.score = score
    db.session.commit()
    return attempt


def _reusable_explanation(question_id, chosen):
    """Même question, même choix : l'explication déjà générée reste valable (cohérence + coût)."""
    previous = (AttemptAnswer.query
                .filter(AttemptAnswer.question_id == question_id,
                        AttemptAnswer.chosen.is_(None) if chosen is None else AttemptAnswer.chosen == chosen,
                        AttemptAnswer.explanation.isnot(None))
                .first())
    return previous.explanation if previous else None


def correction_items(attempt):
    """Détail de la correction, sans appel à l'IA."""
    by_question = {a.question_id: a for a in attempt.answers}
    items = []
    for q in attempt.quiz.questions:
        a = by_question.get(q.id)
        if not a:
            continue
        status = 'correct' if a.is_correct else ('unanswered' if a.chosen is None else 'incorrect')
        items.append({
            'question_id': q.id, 'position': len(items) + 1, 'text': q.text, 'options': q.options,
            'correct_answer': q.correct_answer, 'chosen': a.chosen, 'status': status, 'theme': q.theme,
            'source_page': q.source_page, 'source_excerpt': q.source_excerpt,
            'explanation': a.explanation_data,
        })
    return items


# ----------------------------------------------------------------------
# Explications (uniquement pour les erreurs, puis conservées)
# ----------------------------------------------------------------------
def explain_attempt(attempt, batch_size=8):
    pending = [a for a in attempt.answers if not a.is_correct and not a.explanation]
    if not pending:
        return 0
    index = get_index(attempt.quiz.document)
    done = 0
    for start in range(0, len(pending), batch_size):
        batch = pending[start:start + batch_size]
        blocks = []
        for a in batch:
            q = a.question
            context = q.source_excerpt or ''
            extra = index.search(f"{q.text} {q.options.get(q.correct_answer, '')}", top_k=1)
            if extra:
                context = f"{context}\n{extra[0]['text'][:900]}"
            opts = "\n".join(f"  {k}) {v}" for k, v in q.options.items())
            chosen = f"{a.chosen}) {q.options.get(a.chosen, '')}" if a.chosen else "aucune (non répondue)"
            blocks.append(f"[id {a.id}]\nQuestion : {q.text}\nOptions :\n{opts}\n"
                          f"Réponse de l'étudiant : {chosen}\n"
                          f"Bonne réponse : {q.correct_answer}) {q.options.get(q.correct_answer, '')}\n"
                          f"Extrait du cours :\n{context}")
        prompt = (
            "Pour chaque erreur de quiz ci-dessous, explique à l'étudiant :\n"
            "- \"why_wrong\" : pourquoi SA réponse est fausse (chaîne vide si non répondue) ;\n"
            "- \"why_right\" : pourquoi la bonne réponse est juste, en t'appuyant sur l'extrait du cours.\n"
            "2 à 4 phrases claires par champ, ton bienveillant, sans inventer hors de l'extrait.\n"
            "Une entrée par erreur, dans le même ordre ; \"id\" reprend EXACTEMENT le nombre indiqué dans [id N].\n"
            'Format : {"explanations": [{"id": N, "why_wrong": "...", "why_right": "..."}]}\n\n'
            + "\n\n".join(blocks))

        def validate(data):
            if not isinstance(data.get('explanations'), list):
                raise ValueError("explanations manquant")

        data = chat_json(prompt, max_tokens=350 * len(batch) + 200, validate=validate)
        entries = [e for e in data['explanations'] if isinstance(e, dict)]
        by_id = {}
        for e in entries:
            try:
                by_id[int(e.get('id'))] = e
            except (TypeError, ValueError):
                continue
        # Identifiants non repris par le modèle : on associe par position si le compte correspond
        if not any(a.id in by_id for a in batch) and len(entries) == len(batch):
            by_id = {a.id: e for a, e in zip(batch, entries)}
        for a in batch:
            e = by_id.get(a.id)
            if e and str(e.get('why_right') or '').strip():
                a.explanation = json.dumps({'why_wrong': str(e.get('why_wrong') or '').strip(),
                                            'why_right': str(e['why_right']).strip()}, ensure_ascii=False)
                done += 1
        db.session.commit()
    return done


# ----------------------------------------------------------------------
# Mode révision
# ----------------------------------------------------------------------
def weak_themes_of_attempt(attempt):
    errors = Counter(a.question.theme for a in attempt.answers if not a.is_correct)
    return [theme for theme, _ in errors.most_common()]


def create_revision_quiz(etudiant_id, attempt, themes=None):
    themes = [t for t in (themes or []) if str(t).strip()][:5] or weak_themes_of_attempt(attempt)[:5]
    if not themes:
        raise ServiceError("Aucun thème à réviser : toutes les réponses sont justes.")
    num = min(10, max(4, 2 * len(themes)))
    return create_quiz(etudiant_id, attempt.quiz.document, num_questions=num,
                       difficulty=attempt.quiz.difficulty or 'medium', kind='revision', focus_themes=themes)
