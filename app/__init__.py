import os
import sys

# Ajouter le dossier parent au path pour l'import de database
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from dotenv import load_dotenv
from flask import Flask
from database.database import db, init_db, ensure_schema

load_dotenv()


def create_app():
    app = Flask(__name__)
    app.secret_key = os.environ.get('SECRET_KEY', "votre_cle_secrete")  # À personnaliser dans .env

    # Initialiser la base de données AVANT d'importer les blueprints
    init_db(app)
    ensure_schema(app)

    # Importer et enregistrer les blueprints APRÈS l'init_db
    from app.views.qa import qa_bp
    app.register_blueprint(qa_bp, url_prefix='/qa')

    return app
