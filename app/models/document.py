from database.database import db
from datetime import datetime
from sqlalchemy.dialects.mysql import LONGTEXT

# TEXT MySQL est limité à 64 Ko : les cours longs exigent LONGTEXT
LongText = db.Text().with_variant(LONGTEXT(), 'mysql')

DOC_TYPES = ('cours', 'td', 'tp')
DOC_TYPE_LABELS = {'cours': 'Cours', 'td': 'TD', 'tp': 'TP'}


class Document(db.Model):
    """Modèle pour stocker les documents PDF traités"""
    __tablename__ = 'documents'

    id = db.Column(db.Integer, primary_key=True)
    filename = db.Column(db.String(255), nullable=False)
    content = db.Column(LongText, nullable=False)  # Texte extrait du PDF
    uploaded_at = db.Column(db.DateTime, default=datetime.utcnow)
    etudiant_id = db.Column(db.Integer, db.ForeignKey('etudiant.id'), nullable=False)  # FK vers Etudiant
    # StudyPilot : type du document (cours par défaut pour l'existant)
    doc_type = db.Column(db.String(10), nullable=False, default='cours', server_default='cours')

    questions = db.relationship('Question', backref='document', lazy=True)
    etudiant = db.relationship('Etudiant', backref='documents', lazy=True)
    pages = db.relationship('DocumentPage', backref='document', lazy=True,
                            order_by='DocumentPage.page_number', cascade='all, delete-orphan')

    @property
    def type_label(self):
        return DOC_TYPE_LABELS.get(self.doc_type or 'cours', 'Cours')

    @property
    def stored_filename(self):
        """Nom du fichier sur disque : préfixé par l'identifiant en base (unique)."""
        return f"{self.id}_{self.filename}"


class Question(db.Model):
    """Historique des questions posées (hérité, non utilisé par les routes)"""
    __tablename__ = 'questions'

    id = db.Column(db.Integer, primary_key=True)
    document_id = db.Column(db.Integer, db.ForeignKey('documents.id'), nullable=False)
    question_text = db.Column(db.Text, nullable=False)
    answer_text = db.Column(db.Text)
    asked_at = db.Column(db.DateTime, default=datetime.utcnow)


class Etudiant(db.Model):
    """Modèle pour stocker les informations des étudiants"""
    __tablename__ = 'etudiant'

    id = db.Column(db.Integer, primary_key=True)
    cne = db.Column(db.String(20), unique=True, nullable=False)
    nom = db.Column(db.String(100), nullable=False)
    prenom = db.Column(db.String(100), nullable=False)
    date_naissance = db.Column(db.Date, nullable=False)
    filiere = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(255), unique=True, nullable=False)
    password = db.Column(db.String(255), nullable=False)  # Stocker le hash du mot de passe


class DocumentPage(db.Model):
    """Texte d'un document page par page (liens vers les passages sources)"""
    __tablename__ = 'document_pages'
    __table_args__ = (db.UniqueConstraint('document_id', 'page_number', name='uq_document_page'),)

    id = db.Column(db.Integer, primary_key=True)
    document_id = db.Column(db.Integer, db.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False)
    page_number = db.Column(db.Integer, nullable=False)
    text = db.Column(LongText, nullable=False)
