from flask import Blueprint, request, jsonify, render_template, send_file, redirect, url_for, session
from app.services import document_reader as reader
from werkzeug.utils import secure_filename
import os
from datetime import datetime
import uuid
from app.services.media_generator import MediaGenerator
import shutil
from app.services.advanced_quiz_generator import AdvancedQuizGenerator
from app.services.pdf_exporter import PDFQuizExporter
from app.services.quiz_validator import QuizValidator
import tempfile

from database.database import db
from app.models.document import Document, DocumentPage, DOC_TYPES
from app.views.access import (login_required, current_student_id, owned_document_or_404, get_engine)

qa_bp = Blueprint('qa', __name__)

UPLOAD_FOLDER = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), 'uploads')
SHORT_TEXT_WARNING = ("Le texte extrait est très court ou vide (page blanche ou image floue ?). "
                      "Le résumé, le quiz et l'assistant seront limités pour ce document.")


@qa_bp.route('/', methods=['GET'])
def index():
    return redirect(url_for('qa.documents'))

@qa_bp.route('/upload', methods=['GET'])
@login_required
def upload():
    return render_template('upload.html')

@qa_bp.route('/upload', methods=['POST'])
@login_required
def upload_pdf():
    """Dépôt d'un PDF (texte ou scanné) ou d'une ou plusieurs images ; OCR si nécessaire."""
    uploads = [f for f in request.files.getlist('file') if f and f.filename]
    if not uploads:
        return jsonify({'error': 'Aucun fichier fourni'}), 400
    if not all(reader.is_accepted(f.filename) for f in uploads):
        return jsonify({'error': f'Formats acceptés : {reader.ACCEPTED_LABEL}.'}), 400

    doc_type = request.form.get('doc_type', 'cours')
    if doc_type not in DOC_TYPES:
        doc_type = 'cours'

    # Extraire le texte page par page (OCR pour les pages scannées et les images)
    try:
        result = reader.read_document([(f.filename, f.read()) for f in uploads])
    except reader.ReadError as e:
        return jsonify({'error': str(e)}), 400
    pages = result['pages']
    text = "\n".join(pages)

    # Les images sont stockées converties en PDF : le nom reflète le contenu réel du fichier
    base = os.path.splitext(secure_filename(uploads[0].filename))[0] or 'document'
    if len(uploads) > 1:
        base += f'_{len(pages)}_pages'
    filename = f'{base}.pdf'

    # L'identifiant en base est l'unique identifiant du document (fichier, quiz, cache...)
    filepath = None
    try:
        doc = Document(filename=filename, content=text, etudiant_id=current_student_id(), doc_type=doc_type)
        db.session.add(doc)
        db.session.flush()
        for number, page_text in enumerate(pages, start=1):
            db.session.add(DocumentPage(document_id=doc.id, page_number=number, text=page_text))
        os.makedirs(UPLOAD_FOLDER, exist_ok=True)
        filepath = os.path.join(UPLOAD_FOLDER, doc.stored_filename)
        with open(filepath, 'wb') as out:
            out.write(result['pdf_bytes'])
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        if filepath and os.path.exists(filepath):
            os.remove(filepath)
        print("Erreur DB:", e)
        return jsonify({'error': "Erreur lors de l'enregistrement du document."}), 500

    response = {'message': 'Document chargé', 'doc_id': doc.id, 'doc_type': doc_type,
                'pages': len(pages), 'ocr_pages': result['ocr_pages']}
    notes = []
    if result['ocr_pages']:
        notes.append(f"{result['ocr_pages']} page(s) lue(s) par reconnaissance de texte (OCR) : "
                     "vérifiez les passages importants avec le document original.")
    if result['ocr_failed']:
        notes.append(f"{result['ocr_failed']} page(s) scannée(s) n'ont pas pu être lues (service OCR indisponible).")
    if result['ocr_skipped']:
        notes.append(f"Document très long : seules les {reader.MAX_OCR_PAGES} premières pages scannées ont été lues.")
    if len(text.strip()) < 200:
        notes.append(SHORT_TEXT_WARNING)
    if result['ocr_failed'] or result['ocr_skipped'] or len(text.strip()) < 200:
        response['warning'] = ' '.join(notes)
    elif notes:
        response['info'] = ' '.join(notes)
    return jsonify(response)

@qa_bp.route('/documents', methods=['GET'])
@login_required
def documents():
    docs = (Document.query.filter_by(etudiant_id=current_student_id())
            .order_by(Document.uploaded_at.desc()).all())
    return render_template('documents.html', documents=docs)

@qa_bp.route('/chat/<int:doc_id>', methods=['GET'])
@login_required
def chat(doc_id):
    doc = owned_document_or_404(doc_id)
    return render_template('qa.html', document=doc)

@qa_bp.route('/pdf/<int:doc_id>', methods=['GET'])
@login_required
def serve_pdf(doc_id):
    doc = owned_document_or_404(doc_id, as_json=True)
    filepath = os.path.join(UPLOAD_FOLDER, doc.stored_filename)
    if not os.path.exists(filepath):
        return "Fichier PDF introuvable", 404
    return send_file(filepath, mimetype='application/pdf')

@qa_bp.route('/ask', methods=['POST'])
@login_required
def ask_question():
    data = request.get_json(silent=True) or {}
    question = (data.get('question') or '').strip()
    if not question:
        return jsonify({'error': 'No question provided'}), 400

    doc = owned_document_or_404(data.get('doc_id'))
    answer = get_engine(doc).get_answer(question, doc.doc_type or 'cours')
    return jsonify({'answer': answer})

# Initialiser le générateur média
media_gen = MediaGenerator()

@qa_bp.route('/summary/perfect_audio/<int:doc_id>', methods=['POST'])
@login_required
def generate_perfect_audio(doc_id):
    """
    NOUVELLE ROUTE PRINCIPALE - Génère un audio parfait
    Utilise generate_perfect_audio_summary pour un texte optimisé
    """
    doc = owned_document_or_404(doc_id)
    data = request.get_json(silent=True) or {}
    summary_type = data.get('type', doc.doc_type or 'cours')
    instructions = data.get('instructions', '')

    qa_engine = get_engine(doc)

    # 1. Générer un résumé SPÉCIALEMENT pour l'audio
    try:
        audio_text = qa_engine.generate_perfect_audio_summary(summary_type, instructions)

        # Vérifier que le texte n'est pas vide
        if not audio_text or len(audio_text.strip()) < 10:
            return jsonify({'error': 'Le résumé audio généré est trop court ou vide'}), 500

        # Log pour debug (optionnel)
        print(f"Texte audio généré ({len(audio_text)} caractères): {audio_text[:200]}...")

    except Exception as e:
        print(f"Erreur génération résumé audio: {str(e)}")
        return jsonify({'error': f'Erreur génération résumé audio: {str(e)}'}), 500

    # 2. Générer l'audio directement (PAS besoin de format_for_speech)
    try:
        audio_path = media_gen.text_to_audio(audio_text, language='fr')

        if not audio_path or not os.path.exists(audio_path):
            return jsonify({'error': 'Échec de génération audio'}), 500

        # Déplacer vers static
        audio_filename = f"perfect_audio_{doc_id}_{uuid.uuid4().hex[:8]}.mp3"
        static_audio_path = os.path.join('app', 'static', 'audio', audio_filename)

        os.makedirs(os.path.dirname(static_audio_path), exist_ok=True)
        shutil.copy2(audio_path, static_audio_path)

        # Nettoyer le temporaire
        if os.path.exists(audio_path):
            os.remove(audio_path)

        audio_url = f"/static/audio/{audio_filename}"

        return jsonify({
            'success': True,
            'audio_url': audio_url,
            'type': summary_type,
            'doc_id': doc_id,
            'message': 'Audio parfait généré avec succès',
            'timestamp': datetime.now().strftime("%H:%M:%S"),
            'text_preview': audio_text[:100] + "..." if len(audio_text) > 100 else audio_text
        })

    except Exception as e:
        print(f"Erreur génération audio: {str(e)}")
        return jsonify({'error': f'Erreur génération audio: {str(e)}'}), 500

@qa_bp.route('/summary/complete/<int:doc_id>', methods=['POST'])
@login_required
def generate_complete_audio(doc_id):
    """
    Route alternative - Utilise l'ancienne méthode (pour compatibilité)
    """
    doc = owned_document_or_404(doc_id)
    data = request.get_json(silent=True) or {}
    summary_type = data.get('type', doc.doc_type or 'cours')
    instructions = data.get('instructions', '')

    qa_engine = get_engine(doc)

    # 1. Générer le résumé (ancienne méthode)
    try:
        if summary_type == 'custom':
            summary = qa_engine.generate_detailed_summary(instructions)
        else:
            summary = qa_engine.ask_for_summary(summary_type)
    except Exception as e:
        return jsonify({'error': f'Erreur génération résumé: {str(e)}'}), 500

    # 2. Formater pour la parole
    formatted_summary = qa_engine.format_for_speech(summary)

    # 3. Générer l'audio
    try:
        audio_path = media_gen.text_to_audio(formatted_summary, language='fr')

        if not audio_path or not os.path.exists(audio_path):
            return jsonify({'error': 'Échec de génération audio'}), 500

        # Déplacer vers static
        audio_filename = f"complete_{doc_id}_{uuid.uuid4().hex[:8]}.mp3"
        static_audio_path = os.path.join('app', 'static', 'audio', audio_filename)

        os.makedirs(os.path.dirname(static_audio_path), exist_ok=True)
        shutil.copy2(audio_path, static_audio_path)

        # Nettoyer le temporaire
        if os.path.exists(audio_path):
            os.remove(audio_path)

        audio_url = f"/static/audio/{audio_filename}"

        return jsonify({
            'success': True,
            'audio_url': audio_url,
            'type': summary_type,
            'doc_id': doc_id,
            'message': 'Audio généré avec succès',
            'timestamp': datetime.now().strftime("%H:%M:%S")
        })

    except Exception as e:
        return jsonify({'error': f'Erreur génération audio: {str(e)}'}), 500

# ========== AUTH & COMPTE ==========

@qa_bp.route('/login', methods=['GET', 'POST'])
def login():
    if session.get('etudiant_id'):
        return redirect(url_for('qa.documents'))
    error = None
    if request.method == 'POST':
        nom_prenom = request.form.get('nom_prenom', '').strip()
        password = request.form.get('password', '').strip()
        email = f"{nom_prenom}@edu.uiz.ac.ma"
        # Import Etudiant model
        from app.models.document import Etudiant
        from werkzeug.security import check_password_hash
        etudiant = Etudiant.query.filter_by(email=email).first()
        if not etudiant or not check_password_hash(etudiant.password, password):
            error = "Email ou mot de passe incorrect"
        else:
            session['etudiant_id'] = etudiant.id
            session['etudiant_nom'] = etudiant.nom
            session['etudiant_prenom'] = etudiant.prenom
            return redirect(url_for('qa.documents'))
    return render_template('login.html', error=error)

@qa_bp.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('qa.login'))

@qa_bp.route('/compte', methods=['GET', 'POST'])
def compte():
    from app.models.document import Etudiant
    from werkzeug.security import generate_password_hash, check_password_hash
    if 'etudiant_id' not in session:
        return redirect(url_for('qa.login'))
    etudiant = Etudiant.query.get(session['etudiant_id'])
    msg = None
    error = None
    if request.method == 'POST':
        # Update personal info
        if 'update_info' in request.form:
            nom = request.form.get('nom', '').strip()
            prenom = request.form.get('prenom', '').strip()
            filiere = request.form.get('filiere', '').strip()
            if not nom or not prenom or not filiere:
                error = "Tous les champs sont obligatoires."
            else:
                etudiant.nom = nom
                etudiant.prenom = prenom
                etudiant.filiere = filiere
                db.session.commit()
                session['etudiant_nom'] = nom
                session['etudiant_prenom'] = prenom
                msg = "Informations mises à jour."
        # Change password
        elif 'update_password' in request.form:
            old_pw = request.form.get('old_password', '')
            new_pw = request.form.get('new_password', '')
            confirm_pw = request.form.get('confirm_password', '')
            if not check_password_hash(etudiant.password, old_pw):
                error = "Ancien mot de passe incorrect."
            elif not new_pw or new_pw != confirm_pw:
                error = "Les nouveaux mots de passe ne correspondent pas."
            else:
                etudiant.password = generate_password_hash(new_pw)
                db.session.commit()
                msg = "Mot de passe changé avec succès."
    return render_template('compte.html', etudiant=etudiant, msg=msg, error=error)

@qa_bp.route('/register', methods=['GET', 'POST'])
def register():
    if session.get('etudiant_id'):
        return redirect(url_for('qa.documents'))
    from app.models.document import Etudiant
    from werkzeug.security import generate_password_hash
    import re
    error = None
    success = None
    if request.method == 'POST':
        cne = request.form.get('cne', '').strip()
        nom = request.form.get('nom', '').strip()
        prenom = request.form.get('prenom', '').strip()
        date_naissance = request.form.get('date_naissance', '').strip()
        filiere = request.form.get('filiere', '').strip()
        nom_prenom = request.form.get('nom_prenom', '').strip()
        password = request.form.get('password', '').strip()
        email = f"{nom_prenom}@edu.uiz.ac.ma"

        # Vérification format nom.prenom
        try:
            birth_date = datetime.strptime(date_naissance, '%Y-%m-%d').date() if date_naissance else None
        except ValueError:
            birth_date = None
            date_naissance = ''
        if '.' not in nom_prenom or not nom_prenom.replace('.', '').isalpha():
            error = "Format du nom/prénom invalide. Utilisez Nom.prenom"
        # Vérification format CNE : 1 lettre + 9 chiffres
        elif not re.fullmatch(r'^[A-Za-z][0-9]{9}$', cne):
            error = "Format du CNE invalide. Exemple : A123456789"
        elif not all([cne, nom, prenom, date_naissance, filiere, password]):
            error = "Tous les champs sont obligatoires."
        elif Etudiant.query.filter_by(email=email).first():
            error = "Cet email existe déjà."
        elif Etudiant.query.filter_by(cne=cne).first():
            error = "Ce CNE existe déjà."
        else:
            hashed_pw = generate_password_hash(password)
            etu = Etudiant(
                cne=cne,
                nom=nom,
                prenom=prenom,
                date_naissance=birth_date,
                filiere=filiere,
                email=email,
                password=hashed_pw
            )
            db.session.add(etu)
            db.session.commit()
            success = "Inscription réussie. Vous pouvez vous connecter."
            return render_template('login.html', error=None, success=success)
    return render_template('inscription.html', error=error)

# ========== GÉNÉRATEUR / EXPORT DE QUIZ (page index.html, inchangée) ==========
adv_quiz_gen = AdvancedQuizGenerator()
pdf_exporter = PDFQuizExporter()
quiz_validator = QuizValidator()

@qa_bp.route('/index', methods=['GET'])
@login_required
def index_page():
    return render_template('index.html')

@qa_bp.route('/generate_quiz', methods=['POST'])
@login_required
def generate_quiz_index():
    """
    Route pour générer un quiz à partir du texte d'un document (page d'export)
    """
    try:
        text = request.form.get('text') or ''
        doc_id = request.form.get('doc_id')
        if doc_id:
            owned_document_or_404(doc_id)
        num_questions = int(request.form.get('num_questions', 10))
        text = text.replace('\x00', '')  # supprime les caractères nuls
        if not text.strip():
            return jsonify({"error": "Texte vide"}), 400

        quiz = adv_quiz_gen.generate_quiz(text, num_questions=num_questions)
        return jsonify({"success": True, "quiz": quiz})

    except Exception as e:
        if getattr(e, 'code', None) == 404:
            raise
        import traceback
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500

@qa_bp.route('/export_quiz', methods=['POST'])
@login_required
def export_quiz_index():
    """
    Route pour exporter le quiz en PDF ou JSON (compatible JS index.html)
    """
    try:
        data = request.json
        quiz_data = data.get('quiz')
        fmt = data.get('format', 'pdf')
        if not quiz_data:
            return jsonify({"error": "Aucune donnée"}), 400

        if fmt == 'pdf':
            pdf_buf = pdf_exporter.export_to_pdf(quiz_data)
            with tempfile.NamedTemporaryFile(delete=False, suffix='.pdf') as tmp:
                tmp.write(pdf_buf.getvalue())
                tmp_path = tmp.name
            return send_file(tmp_path, as_attachment=True, download_name='quiz.pdf', mimetype='application/pdf')
        elif fmt == 'json':
            return jsonify(quiz_data)
        else:
            return jsonify({"error": "Format non supporté"}), 400
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500

@qa_bp.route('/document_text/<int:doc_id>', methods=['GET'])
@login_required
def document_text(doc_id):
    doc = owned_document_or_404(doc_id, as_json=True)
    return jsonify({'text': doc.content or ''})


@qa_bp.route("/mindmap/<int:doc_id>", methods=["GET"])
@login_required
def generate_mindmap(doc_id):
    """Carte mentale hiérarchique (mise en cache ; ?force=1 pour la régénérer)."""
    from app.services import mindmap as mm
    from app.services.quiz_service import ServiceError
    doc = owned_document_or_404(doc_id, as_json=True)
    try:
        return jsonify(mm.get_mindmap(doc, force=request.args.get("force") == "1"))
    except ServiceError as e:
        return jsonify({'error': e.message}), e.status


@qa_bp.route("/mindmap/<int:doc_id>/pdf", methods=["GET"])
@login_required
def mindmap_pdf(doc_id):
    """Export PDF vectoriel : schéma de la carte (paysage) + plan détaillé."""
    from app.services import mindmap as mm
    from app.services.quiz_service import ServiceError
    doc = owned_document_or_404(doc_id, as_json=True)
    try:
        tree = mm.get_mindmap(doc)
    except ServiceError as e:
        return jsonify({'error': e.message}), e.status
    return send_file(mm.build_pdf(tree, doc), mimetype='application/pdf', as_attachment=True,
                     download_name=mm.pdf_filename(doc))


# Routes StudyPilot (Smart Review, tableau de bord, assistant TD/TP) sur le même blueprint
from app.views import learning  # noqa: E402,F401
