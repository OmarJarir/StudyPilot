"""Routes StudyPilot : Smart Review, tableau de bord, assistant TD/TP.

Les routes restent légères : la logique est dans app/services/.
"""
from flask import jsonify, redirect, render_template, request, url_for, flash

from app.models.document import Document
from app.models.learning import Quiz
from app.services import quiz_service, stats_service, study_assistant
from app.services.llm import LLMError
from app.services.quiz_service import ServiceError
from app.views.access import (login_required, current_student_id, owned_document_or_404,
                              owned_quiz_or_404, owned_attempt_or_404)
from app.views.qa import qa_bp


def _error(e):
    return jsonify({'error': e.message}), e.status


# ======================================================================
# SMART REVIEW
# ======================================================================
@qa_bp.route('/quiz/<int:doc_id>', methods=['GET'])
@login_required
def quiz_page(doc_id):
    """Page de configuration du quiz"""
    doc = owned_document_or_404(doc_id)
    return render_template('quiz_setup.html', doc_id=doc.id, document=doc)


@qa_bp.route('/quiz/generate/<int:doc_id>', methods=['POST'])
@login_required
def generate_quiz(doc_id):
    """Génère un quiz, l'enregistre en base et renvoie son identifiant"""
    doc = owned_document_or_404(doc_id)
    data = request.get_json(silent=True) or {}
    try:
        num_questions = int(data.get('num_questions') or 5)
    except (TypeError, ValueError):
        num_questions = 5
    difficulty = data.get('difficulty') if data.get('difficulty') in ('easy', 'medium', 'hard', 'mixed') else 'medium'
    question_type = data.get('question_type') if data.get('question_type') in (
        'multiple_choice', 'true_false', 'mixed') else 'multiple_choice'
    topic = (data.get('topic') or '').strip()[:255] or None
    try:
        quiz = quiz_service.create_quiz(current_student_id(), doc, num_questions, difficulty, topic, question_type)
    except ServiceError as e:
        return _error(e)
    return jsonify({'success': True, 'quiz_id': quiz.id, 'doc_id': doc.id,
                    'redirect': url_for('qa.take_quiz', quiz_id=quiz.id)})


@qa_bp.route('/quiz/quick/<int:doc_id>', methods=['POST'])
@login_required
def quick_quiz(doc_id):
    """Quiz rapide : 5 questions, difficulté moyenne"""
    doc = owned_document_or_404(doc_id)
    try:
        quiz = quiz_service.create_quiz(current_student_id(), doc, 5, 'medium')
    except ServiceError as e:
        return _error(e)
    return jsonify({'success': True, 'quiz_id': quiz.id, 'redirect': url_for('qa.take_quiz', quiz_id=quiz.id)})


@qa_bp.route('/quiz/start/<int:doc_id>', methods=['GET'])
@login_required
def start_quiz(doc_id):
    """Compatibilité : ouvre le dernier quiz enregistré pour ce document"""
    doc = owned_document_or_404(doc_id)
    quiz = (Quiz.query.filter_by(document_id=doc.id, etudiant_id=current_student_id())
            .order_by(Quiz.created_at.desc(), Quiz.id.desc()).first())
    if not quiz:
        flash("Aucun quiz disponible. Générez-en un d'abord.", 'warning')
        return redirect(url_for('qa.quiz_page', doc_id=doc.id))
    return redirect(url_for('qa.take_quiz', quiz_id=quiz.id))


@qa_bp.route('/quiz/take/<int:quiz_id>', methods=['GET'])
@login_required
def take_quiz(quiz_id):
    """Passage d'un quiz (complet, ou reprise des erreurs avec ?retry_of=<tentative>)"""
    quiz = owned_quiz_or_404(quiz_id)
    retry_of = None
    if request.args.get('retry_of'):
        retry_of = owned_attempt_or_404(request.args.get('retry_of', type=int))
        if retry_of.quiz_id != quiz.id:
            return redirect(url_for('qa.take_quiz', quiz_id=quiz.id))
    questions = quiz_service.questions_for(quiz, retry_of)
    if not questions:
        flash("Aucune question à reprendre : score parfait !", 'success')
        return redirect(url_for('qa.attempt_detail', attempt_id=retry_of.id))
    labels = {'easy': 'Facile', 'medium': 'Moyen', 'hard': 'Difficile', 'mixed': 'Mixte'}
    quiz_data = {
        'quiz_id': quiz.id,
        'quiz_title': ("Reprise des erreurs — " if retry_of else "") + quiz.title,
        'questions': quiz_service.public_questions(questions),
        'retry_of': retry_of.id if retry_of else None,
        'metadata': {'difficulty': labels.get(quiz.difficulty, quiz.difficulty),
                     'topic': quiz.topic or ('Révision' if quiz.kind == 'revision' else 'Général'),
                     'kind': quiz.kind},
    }
    return render_template('quiz.html', quiz_data=quiz_data, doc_id=quiz.document_id, document=quiz.document)


@qa_bp.route('/quiz/check', methods=['POST'])
@login_required
def check_quiz_answers():
    """Reçoit l'identifiant du quiz et les réponses ; le serveur corrige et enregistre la tentative"""
    data = request.get_json(silent=True) or {}
    try:
        quiz_id = int(data.get('quiz_id'))
    except (TypeError, ValueError):
        return jsonify({'error': 'Quiz non précisé'}), 400
    quiz = owned_quiz_or_404(quiz_id)
    retry_of = None
    if data.get('retry_of'):
        retry_of = owned_attempt_or_404(data.get('retry_of'))
        if retry_of.quiz_id != quiz.id:
            return jsonify({'error': 'Tentative incohérente avec ce quiz'}), 400
    try:
        attempt = quiz_service.submit_attempt(current_student_id(), quiz, data.get('user_answers') or {}, retry_of)
    except ServiceError as e:
        return _error(e)
    return jsonify({'success': True, 'attempt_id': attempt.id, 'score': attempt.score, 'total': attempt.total,
                    'percentage': attempt.percentage,
                    'redirect': url_for('qa.attempt_detail', attempt_id=attempt.id)})


@qa_bp.route('/attempts/<int:attempt_id>', methods=['GET'])
@login_required
def attempt_detail(attempt_id):
    """Correction détaillée (sans appel à l'IA)"""
    attempt = owned_attempt_or_404(attempt_id)
    items = quiz_service.correction_items(attempt)
    has_review_parent = attempt.kind == 'retry'
    return render_template('attempt.html', attempt=attempt, quiz=attempt.quiz, document=attempt.quiz.document,
                           items=items, errors=sum(1 for i in items if i['status'] != 'correct'),
                           pending_explanations=sum(1 for i in items if i['status'] != 'correct' and not i['explanation']),
                           weak_themes=quiz_service.weak_themes_of_attempt(attempt),
                           is_retry=has_review_parent)


@qa_bp.route('/attempts/<int:attempt_id>/explain', methods=['POST'])
@login_required
def attempt_explain(attempt_id):
    """Génère (une seule fois) les explications des erreurs, puis les renvoie"""
    attempt = owned_attempt_or_404(attempt_id)
    error = None
    try:
        quiz_service.explain_attempt(attempt)
    except LLMError as e:
        error = str(e)
    explanations = {i['question_id']: i['explanation'] for i in quiz_service.correction_items(attempt)
                    if i['status'] != 'correct'}
    payload = {'success': error is None, 'explanations': explanations}
    if error:
        payload['error'] = error
    return jsonify(payload), (200 if error is None else 503)


@qa_bp.route('/attempts/<int:attempt_id>/retry', methods=['POST'])
@login_required
def attempt_retry(attempt_id):
    """Reprise : exactement les questions ratées de la tentative"""
    attempt = owned_attempt_or_404(attempt_id)
    if not quiz_service.missed_question_ids(attempt):
        return jsonify({'error': 'Score parfait : aucune question à reprendre.'}), 400
    return jsonify({'success': True,
                    'redirect': url_for('qa.take_quiz', quiz_id=attempt.quiz_id, retry_of=attempt.id)})


@qa_bp.route('/attempts/<int:attempt_id>/review', methods=['POST'])
@login_required
def attempt_review(attempt_id):
    """Mode révision : nouvelles questions sur les thèmes mal maîtrisés"""
    attempt = owned_attempt_or_404(attempt_id)
    data = request.get_json(silent=True) or {}
    themes = data.get('themes') if isinstance(data.get('themes'), list) else None
    try:
        quiz = quiz_service.create_revision_quiz(current_student_id(), attempt, themes)
    except ServiceError as e:
        return _error(e)
    return jsonify({'success': True, 'quiz_id': quiz.id, 'redirect': url_for('qa.take_quiz', quiz_id=quiz.id)})


# ======================================================================
# TABLEAU DE BORD
# ======================================================================
@qa_bp.route('/dashboard', methods=['GET'])
@login_required
def dashboard():
    has_documents = Document.query.filter_by(etudiant_id=current_student_id()).first() is not None
    return render_template('dashboard.html', has_documents=has_documents)


@qa_bp.route('/dashboard/stats', methods=['GET'])
@login_required
def dashboard_stats():
    # L'étudiant vient toujours de la session, jamais d'un paramètre du navigateur
    return jsonify(stats_service.dashboard_stats(current_student_id()))


# ======================================================================
# ASSISTANT TD/TP
# ======================================================================
def _analysis_payload(doc, analysis):
    payload = {'kind': analysis.kind, 'data': analysis.data,
               'updated_at': (analysis.updated_at or analysis.created_at).isoformat(timespec='minutes')}
    if analysis.kind == 'td':
        course = _linked_course(analysis)
        payload['linked_course'] = {'id': course.id, 'filename': course.filename} if course else None
        payload['course_refs'] = study_assistant.course_references(analysis, course) if course else {}
    if analysis.kind == 'tp':
        payload['checklist'] = study_assistant.checklist_state(doc, current_student_id())
    return payload


def _linked_course(analysis):
    if not analysis.linked_course_id:
        return None
    return Document.query.filter_by(id=analysis.linked_course_id, etudiant_id=current_student_id()).first()


def _require_analysis(doc, kind):
    analysis = study_assistant.get_analysis(doc, kind)
    if not analysis:
        raise ServiceError("Lancez d'abord l'analyse du document.", 409)
    return analysis


@qa_bp.route('/summary/pdf/<int:doc_id>', methods=['POST'])
@login_required
def summary_pdf(doc_id):
    """Génère (ou reprend du cache) un résumé structuré et le renvoie en PDF"""
    from flask import send_file
    from app.services import summary_pdf as sp
    doc = owned_document_or_404(doc_id)
    data = request.get_json(silent=True) or {}
    summary_type = data.get('type') or (doc.doc_type or 'cours')
    try:
        summary = sp.get_summary(doc, summary_type, data.get('instructions', ''), force=bool(data.get('force')))
    except ServiceError as e:
        return _error(e)
    pdf = sp.build_pdf(summary, doc, sp.SUMMARY_TYPES[summary_type][1])
    return send_file(pdf, mimetype='application/pdf', as_attachment=True,
                     download_name=sp.pdf_filename(doc, summary_type))


@qa_bp.route('/documents/<int:doc_id>/assistant', methods=['GET'])
@login_required
def assistant_page(doc_id):
    doc = owned_document_or_404(doc_id)
    kind = request.args.get('mode') if request.args.get('mode') in study_assistant.PROMPTS else (doc.doc_type or 'cours')
    analysis = study_assistant.get_analysis(doc, kind)
    courses = []
    if kind == 'td':
        courses = (Document.query.filter(Document.etudiant_id == current_student_id(), Document.id != doc.id,
                                         Document.doc_type == 'cours')
                   .order_by(Document.uploaded_at.desc()).all())
    return render_template('assistant.html', document=doc, kind=kind, courses=courses,
                           initial=_analysis_payload(doc, analysis) if analysis else None)


@qa_bp.route('/documents/<int:doc_id>/analyze', methods=['POST'])
@login_required
def analyze_document(doc_id):
    doc = owned_document_or_404(doc_id)
    data = request.get_json(silent=True) or {}
    kind = data.get('mode') if data.get('mode') in study_assistant.PROMPTS else (doc.doc_type or 'cours')
    try:
        analysis = study_assistant.analyze(doc, kind, force=bool(data.get('force')))
    except ServiceError as e:
        return _error(e)
    return jsonify(_analysis_payload(doc, analysis))


@qa_bp.route('/documents/<int:doc_id>/hint', methods=['POST'])
@login_required
def exercise_hint(doc_id):
    doc = owned_document_or_404(doc_id)
    data = request.get_json(silent=True) or {}
    try:
        analysis = _require_analysis(doc, 'td')
        hint = study_assistant.get_hint(doc, analysis, int(data.get('exercise', -1)), int(data.get('level', 1)),
                                        _linked_course(analysis))
    except (TypeError, ValueError):
        return jsonify({'error': 'Paramètres invalides'}), 400
    except ServiceError as e:
        return _error(e)
    return jsonify({'hint': hint, 'level': int(data.get('level', 1))})


@qa_bp.route('/documents/<int:doc_id>/link-course', methods=['POST'])
@login_required
def link_course(doc_id):
    doc = owned_document_or_404(doc_id)
    data = request.get_json(silent=True) or {}
    try:
        analysis = _require_analysis(doc, 'td')
    except ServiceError as e:
        return _error(e)
    course_id = data.get('course_id')
    if course_id:
        course = owned_document_or_404(course_id)
        if course.id == doc.id:
            return jsonify({'error': 'Choisissez un autre document que ce TD.'}), 400
        analysis.linked_course_id = course.id
    else:
        analysis.linked_course_id = None
    from database.database import db
    db.session.commit()
    return jsonify(_analysis_payload(doc, analysis))


@qa_bp.route('/documents/<int:doc_id>/checklist', methods=['POST'])
@login_required
def update_checklist(doc_id):
    doc = owned_document_or_404(doc_id)
    data = request.get_json(silent=True) or {}
    try:
        analysis = _require_analysis(doc, 'tp')
        state = study_assistant.set_checklist(doc, current_student_id(), analysis,
                                              str(data.get('task_key') or ''), data.get('checked'))
    except ServiceError as e:
        return _error(e)
    return jsonify({'checklist': state})


@qa_bp.route('/documents/<int:doc_id>/error-help', methods=['POST'])
@login_required
def tp_error_help(doc_id):
    doc = owned_document_or_404(doc_id)
    data = request.get_json(silent=True) or {}
    task_index = data.get('task')
    try:
        task_index = int(task_index) if task_index not in (None, '') else None
        result = study_assistant.error_help(doc, study_assistant.get_analysis(doc, 'tp'),
                                            data.get('message'), task_index)
    except (TypeError, ValueError):
        return jsonify({'error': 'Paramètres invalides'}), 400
    except ServiceError as e:
        return _error(e)
    return jsonify(result)
