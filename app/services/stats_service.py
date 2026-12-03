"""Tableau de bord : statistiques calculées uniquement à partir des tentatives enregistrées."""
from collections import defaultdict

from database.database import db
from app.models.document import Document
from app.models.learning import Quiz, QuizQuestion, Attempt, AttemptAnswer
from app.services.passages import normalize

# Règles de gestion (section 3.2 du cahier des charges)
MIN_ANSWERS_PER_THEME = 3   # en dessous, un thème n'est pas classé
WEAK_BELOW = 0.5            # taux de réussite < 50 % → thème faible
STRONG_FROM = 0.75          # taux de réussite ≥ 75 % → thème fort

KIND_LABELS = {'full': 'Quiz complet', 'retry': 'Reprise des erreurs', 'revision': 'Révision'}


def _pct(score, total):
    return round(100 * score / total) if total else 0


def dashboard_stats(etudiant_id):
    rows = (db.session.query(Attempt, Quiz, Document)
            .join(Quiz, Quiz.id == Attempt.quiz_id)
            .join(Document, Document.id == Quiz.document_id)
            .filter(Attempt.etudiant_id == etudiant_id)
            .order_by(Attempt.submitted_at.asc(), Attempt.id.asc())
            .all())

    attempts = []
    for attempt, quiz, doc in rows:
        attempts.append({
            'id': attempt.id, 'date': attempt.submitted_at.isoformat(timespec='minutes'),
            'quiz_title': quiz.title, 'document': doc.filename, 'document_id': doc.id,
            'doc_type': doc.doc_type or 'cours', 'kind': attempt.kind,
            'kind_label': KIND_LABELS.get(attempt.kind, attempt.kind),
            'score': attempt.score, 'total': attempt.total, 'percentage': _pct(attempt.score, attempt.total),
            'errors': attempt.total - attempt.score, 'parent_attempt_id': attempt.parent_attempt_id,
        })

    # Les reprises ne portent que sur les questions ratées : elles fausseraient la moyenne
    scored = [a for a in attempts if a['kind'] != 'retry']
    summary = {
        'quiz_count': len(scored),
        'attempt_count': len(attempts),
        'average': round(sum(a['percentage'] for a in scored) / len(scored)) if scored else None,
        'best': max((a['percentage'] for a in scored), default=None),
    }
    timeline = [{'date': a['date'], 'percentage': a['percentage'], 'label': a['quiz_title'],
                 'attempt_id': a['id']} for a in scored]

    themes = _theme_stats(etudiant_id)
    return {
        'summary': summary,
        'timeline': timeline,
        'attempts': list(reversed(attempts)),
        'themes': themes,
        'thresholds': {'min_answers': MIN_ANSWERS_PER_THEME, 'weak_below': int(WEAK_BELOW * 100),
                       'strong_from': int(STRONG_FROM * 100)},
        'recommendations': _recommendations(attempts, themes),
    }


def _theme_stats(etudiant_id):
    rows = (db.session.query(QuizQuestion.theme, QuizQuestion.source_page, AttemptAnswer.is_correct,
                             Attempt.id, Attempt.submitted_at, Document.filename)
            .join(AttemptAnswer, AttemptAnswer.question_id == QuizQuestion.id)
            .join(Attempt, Attempt.id == AttemptAnswer.attempt_id)
            .join(Quiz, Quiz.id == QuizQuestion.quiz_id)
            .join(Document, Document.id == Quiz.document_id)
            .filter(Attempt.etudiant_id == etudiant_id)
            .order_by(Attempt.submitted_at.asc())
            .all())

    groups = defaultdict(lambda: {'name': None, 'total': 0, 'correct': 0, 'missed_pages': defaultdict(set),
                                  'last_missed_attempt': None})
    for theme, page, is_correct, attempt_id, _, filename in rows:
        g = groups[normalize(theme or 'Général')]
        g['name'] = g['name'] or (theme or 'Général')
        g['total'] += 1
        if is_correct:
            g['correct'] += 1
        else:
            g['last_missed_attempt'] = attempt_id
            if page:
                g['missed_pages'][filename].add(page)

    result = []
    for g in groups.values():
        rate = g['correct'] / g['total']
        if g['total'] < MIN_ANSWERS_PER_THEME:
            status = 'insufficient'
        elif rate < WEAK_BELOW:
            status = 'weak'
        elif rate >= STRONG_FROM:
            status = 'strong'
        else:
            status = 'average'
        result.append({
            'name': g['name'], 'total': g['total'], 'correct': g['correct'], 'rate': round(100 * rate),
            'status': status, 'last_missed_attempt': g['last_missed_attempt'],
            'missed_pages': [{'document': doc, 'pages': sorted(pages)} for doc, pages in g['missed_pages'].items()],
        })
    result.sort(key=lambda t: (t['rate'], -t['total']))
    return result


def _recommendations(attempts, themes):
    recs = []
    for t in [t for t in themes if t['status'] == 'weak'][:3]:
        reread = "; ".join(f"{m['document']} p. {', '.join(map(str, m['pages']))}" for m in t['missed_pages'])
        recs.append({
            'kind': 'weak_theme',
            'title': f"Retravailler « {t['name']} »",
            'text': f"{t['rate']} % de réussite sur {t['total']} réponses (seuil : {int(WEAK_BELOW * 100)} %)."
                    + (f" Relisez : {reread}." if reread else ""),
            'action': {'type': 'review', 'attempt_id': t['last_missed_attempt'], 'themes': [t['name']],
                       'label': 'Questions de révision'} if t['last_missed_attempt'] else None,
        })

    retried = {a['parent_attempt_id'] for a in attempts if a['parent_attempt_id']}
    pending = [a for a in reversed(attempts) if a['kind'] != 'retry' and a['errors'] > 0 and a['id'] not in retried]
    if pending:
        a = pending[0]
        recs.append({
            'kind': 'retry',
            'title': f"Refaire vos {a['errors']} erreur{'s' if a['errors'] > 1 else ''}",
            'text': f"« {a['quiz_title']} » ({a['percentage']} %) : vous n'avez pas encore repris les questions ratées.",
            'action': {'type': 'retry', 'attempt_id': a['id'], 'label': 'Refaire les erreurs'},
        })

    unclassified = [t['name'] for t in themes if t['status'] == 'insufficient']
    if unclassified:
        shown = ", ".join(unclassified[:4]) + ("…" if len(unclassified) > 4 else "")
        recs.append({
            'kind': 'more_data',
            'title': "Pas encore assez de réponses",
            'text': f"Thèmes non classés (moins de {MIN_ANSWERS_PER_THEME} réponses) : {shown}.",
            'action': None,
        })
    return recs
