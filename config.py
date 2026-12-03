# config.py
import os
from dotenv import load_dotenv

load_dotenv()

class Config:
    SECRET_KEY = os.environ.get('SECRET_KEY') or 'qa-secret-key'
    UPLOAD_FOLDER = os.path.join(os.path.dirname(__file__), 'uploads')
    MAX_CONTENT_LENGTH = 16 * 1024 * 1024  
    GROQ_API_KEY = os.environ.get('GROQ_API_KEY')
    HUGGINGFACE_TOKEN = os.environ.get('HUGGINGFACE_TOKEN')
    AUDIO_FOLDER = os.path.join(os.path.dirname(__file__), 'app', 'static', 'audio')
    VIDEO_FOLDER = os.path.join(os.path.dirname(__file__), 'app', 'static', 'videos')
    
    # Créer les dossiers si nécessaire
    for folder in [AUDIO_FOLDER, VIDEO_FOLDER]:
        os.makedirs(folder, exist_ok=True)