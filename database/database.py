import os

from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import inspect, text

db = SQLAlchemy()

DEFAULT_DATABASE_URI = 'mysql+pymysql://root:@127.0.0.1:3306/bd_gestionCours'


def init_db(app: Flask):
    # DATABASE_URL permet de pointer vers une autre base (ex. tests) sans toucher au code
    app.config['SQLALCHEMY_DATABASE_URI'] = os.environ.get('DATABASE_URL', DEFAULT_DATABASE_URI)
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {'pool_pre_ping': True}
    db.init_app(app)


def ensure_schema(app: Flask):
    """Crée les tables StudyPilot manquantes et ajoute la colonne doc_type si besoin.

    Filet de sécurité au démarrage : la référence reste database/migrations/001_studypilot.sql.
    Ne modifie jamais une table existante, à part l'ajout de documents.doc_type.
    """
    # Importer les modèles pour qu'ils soient enregistrés dans la métadonnée
    from app.models import document, learning  # noqa: F401

    with app.app_context():
        try:
            inspector = inspect(db.engine)
            if 'documents' in inspector.get_table_names():
                columns = {c['name'] for c in inspector.get_columns('documents')}
                if 'doc_type' not in columns:
                    with db.engine.begin() as conn:
                        conn.execute(text(
                            "ALTER TABLE documents ADD COLUMN doc_type VARCHAR(10) NOT NULL DEFAULT 'cours'"
                        ))
            # create_all ne crée que les tables absentes
            tables = [t for name, t in db.metadata.tables.items() if name != 'questions']
            db.metadata.create_all(db.engine, tables=tables)
        except Exception as e:  # la base peut être indisponible au démarrage
            print(f"⚠️ Vérification du schéma impossible : {e}")
