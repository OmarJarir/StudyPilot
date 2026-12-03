"""Modèles StudyPilot : quiz persistants, tentatives, analyses de documents, checklist TP."""
import json
from datetime import datetime

from database.database import db
from app.models.document import LongText


class Quiz(db.Model):
    __tablename__ = 'quizzes'

    id = db.Column(db.Integer, primary_key=True)
    document_id = db.Column(db.Integer, db.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False, index=True)
    etudiant_id = db.Column(db.Integer, db.ForeignKey('etudiant.id'), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    title = db.Column(db.String(255), nullable=False, default='Quiz')
    difficulty = db.Column(db.String(20), nullable=False, default='medium')
    topic = db.Column(db.String(255))
    kind = db.Column(db.String(20), nullable=False, default='initial')  # initial | revision

    document = db.relationship('Document', lazy=True)
    questions = db.relationship('QuizQuestion', backref='quiz', lazy=True,
                                order_by='QuizQuestion.position', cascade='all, delete-orphan')


class QuizQuestion(db.Model):
    __tablename__ = 'quiz_questions'

    id = db.Column(db.Integer, primary_key=True)
    quiz_id = db.Column(db.Integer, db.ForeignKey('quizzes.id', ondelete='CASCADE'), nullable=False, index=True)
    position = db.Column(db.Integer, nullable=False)
    text = db.Column(db.Text, nullable=False)
    options_json = db.Column(db.Text, nullable=False)  # {"A": "...", "B": "..."}
    correct_answer = db.Column(db.String(1), nullable=False)
    theme = db.Column(db.String(120), nullable=False, default='Général')
    source_page = db.Column(db.Integer)
    source_excerpt = db.Column(db.Text)

    @property
    def options(self):
        try:
            return json.loads(self.options_json)
        except (TypeError, ValueError):
            return {}


class Attempt(db.Model):
    __tablename__ = 'attempts'

    id = db.Column(db.Integer, primary_key=True)
    quiz_id = db.Column(db.Integer, db.ForeignKey('quizzes.id', ondelete='CASCADE'), nullable=False, index=True)
    etudiant_id = db.Column(db.Integer, db.ForeignKey('etudiant.id'), nullable=False, index=True)
    submitted_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    score = db.Column(db.Integer, nullable=False)
    total = db.Column(db.Integer, nullable=False)
    kind = db.Column(db.String(20), nullable=False, default='full')  # full | retry | revision
    parent_attempt_id = db.Column(db.Integer, db.ForeignKey('attempts.id'))

    quiz = db.relationship('Quiz', lazy=True)
    answers = db.relationship('AttemptAnswer', backref='attempt', lazy=True, cascade='all, delete-orphan')

    @property
    def percentage(self):
        return round(100 * self.score / self.total) if self.total else 0


class AttemptAnswer(db.Model):
    __tablename__ = 'attempt_answers'
    __table_args__ = (db.UniqueConstraint('attempt_id', 'question_id', name='uq_attempt_question'),)

    id = db.Column(db.Integer, primary_key=True)
    attempt_id = db.Column(db.Integer, db.ForeignKey('attempts.id', ondelete='CASCADE'), nullable=False, index=True)
    question_id = db.Column(db.Integer, db.ForeignKey('quiz_questions.id', ondelete='CASCADE'), nullable=False)
    chosen = db.Column(db.String(1))  # None = non répondu
    is_correct = db.Column(db.Boolean, nullable=False, default=False)
    explanation = db.Column(db.Text)  # JSON {"why_wrong": ..., "why_right": ...}

    question = db.relationship('QuizQuestion', lazy=True)

    @property
    def explanation_data(self):
        if not self.explanation:
            return None
        try:
            return json.loads(self.explanation)
        except ValueError:
            return {'why_right': self.explanation}


class DocumentAnalysis(db.Model):
    __tablename__ = 'document_analyses'
    __table_args__ = (db.UniqueConstraint('document_id', 'kind', name='uq_document_analysis'),)

    id = db.Column(db.Integer, primary_key=True)
    document_id = db.Column(db.Integer, db.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False)
    kind = db.Column(db.String(10), nullable=False)  # cours | td | tp
    content = db.Column(LongText, nullable=False)  # JSON structuré
    linked_course_id = db.Column(db.Integer, db.ForeignKey('documents.id', ondelete='SET NULL'))
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    @property
    def data(self):
        try:
            return json.loads(self.content)
        except (TypeError, ValueError):
            return {}

    @data.setter
    def data(self, value):
        self.content = json.dumps(value, ensure_ascii=False)


class ChecklistItem(db.Model):
    __tablename__ = 'tp_checklist'
    __table_args__ = (db.UniqueConstraint('document_id', 'etudiant_id', 'task_key', name='uq_checklist_task'),)

    id = db.Column(db.Integer, primary_key=True)
    document_id = db.Column(db.Integer, db.ForeignKey('documents.id', ondelete='CASCADE'), nullable=False)
    etudiant_id = db.Column(db.Integer, db.ForeignKey('etudiant.id'), nullable=False)
    task_key = db.Column(db.String(50), nullable=False)
    checked = db.Column(db.Boolean, nullable=False, default=False)
