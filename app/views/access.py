"""Authentification, contrôle de propriété et cache des moteurs Q&R."""
from collections import OrderedDict
from functools import wraps

from flask import abort, flash, jsonify, make_response, redirect, request, session, url_for

from app.models.document import Document
from app.models.learning import Quiz, Attempt


def wants_json():
    return (request.method != 'GET' or request.is_json
            or request.accept_mimetypes.best == 'application/json')


def current_student_id():
    return session.get('etudiant_id')


def login_required(view_func):
    @wraps(view_func)
    def wrapper(*args, **kwargs):
        if not current_student_id():
            if wants_json():
                return jsonify({'error': 'Session expirée : reconnectez-vous.'}), 401
            return redirect(url_for('qa.login'))
        return view_func(*args, **kwargs)
    return wrapper


def _not_found(as_json=None):
    """Réponse « introuvable » identique que la ressource n'existe pas ou appartienne à un autre."""
    if as_json if as_json is not None else wants_json():
        abort(make_response(jsonify({'error': 'Ressource introuvable.'}), 404))
    flash("Ressource introuvable.", 'error')
    abort(redirect(url_for('qa.documents')))


def owned_document_or_404(doc_id, as_json=None):
    try:
        doc_id = int(doc_id)
    except (TypeError, ValueError):
        _not_found(as_json)
    doc = Document.query.filter_by(id=doc_id, etudiant_id=current_student_id()).first()
    if not doc:
        _not_found(as_json)
    return doc


def owned_quiz_or_404(quiz_id, as_json=None):
    quiz = Quiz.query.filter_by(id=quiz_id, etudiant_id=current_student_id()).first()
    if not quiz:
        _not_found(as_json)
    return quiz


def owned_attempt_or_404(attempt_id, as_json=None):
    attempt = Attempt.query.filter_by(id=attempt_id, etudiant_id=current_student_id()).first()
    if not attempt:
        _not_found(as_json)
    return attempt


# Moteurs Q&R reconstruits depuis la base (survivent aux redémarrages, clé = id en base)
_engines = OrderedDict()
_MAX_ENGINES = 20


def get_engine(document):
    from app.services.qa_engine import QAEngine
    engine = _engines.get(document.id)
    if engine is None:
        engine = QAEngine()
        engine.load_document(document.content or '')
        _engines[document.id] = engine
        if len(_engines) > _MAX_ENGINES:
            _engines.popitem(last=False)
    else:
        _engines.move_to_end(document.id)
    return engine
