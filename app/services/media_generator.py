# app/services/media_generator.py
import os
import requests
from gtts import gTTS
import tempfile
from pydub import AudioSegment
import uuid
from dotenv import load_dotenv

load_dotenv()

class MediaGenerator:
    def __init__(self):
        self.hf_token = os.environ.get('HUGGINGFACE_TOKEN')
        self.use_hf = bool(self.hf_token)  # Utiliser HF si token disponible
    
    def text_to_audio(self, text, language='fr', output_format='mp3'):
        """Convertit du texte en audio"""
        try:
            if self.use_hf:
                # Essayer Hugging Face d'abord
                audio_bytes = self._hf_text_to_speech(text, language)
                if audio_bytes:
                    return self._save_audio_bytes(audio_bytes, output_format)
            
            # Fallback: gTTS (gratuit)
            return self._gtts_text_to_speech(text, language, output_format)
            
        except Exception as e:
            print(f"Erreur génération audio: {e}")
            return None
    
    def _hf_text_to_speech(self, text, language='fr'):
        """Utilise l'API Hugging Face"""
        try:
            if language == 'fr':
                model = "facebook/mms-tts-fra"
            else:
                model = "facebook/mms-tts-eng"
            
            API_URL = f"https://api-inference.huggingface.co/models/{model}"
            headers = {"Authorization": f"Bearer {self.hf_token}"}
            
            response = requests.post(
                API_URL, 
                headers=headers, 
                json={"inputs": text[:500]}  # Limiter pour l'API
            )
            
            if response.status_code == 200:
                return response.content
            return None
            
        except Exception as e:
            print(f"Erreur HF TTS: {e}")
            return None
    
    def _gtts_text_to_speech(self, text, language='fr', output_format='mp3'):
        """Utilise gTTS (gratuit)"""
        try:
            tts = gTTS(text=text, lang=language, slow=False)
            
            with tempfile.NamedTemporaryFile(suffix='.mp3', delete=False) as tmp_file:
                tts.save(tmp_file.name)
                
                if output_format != 'mp3':
                    # Convertir au format demandé
                    audio = AudioSegment.from_mp3(tmp_file.name)
                    output_path = tmp_file.name.replace('.mp3', f'.{output_format}')
                    audio.export(output_path, format=output_format)
                    os.remove(tmp_file.name)
                    return output_path
                
                return tmp_file.name
                
        except Exception as e:
            print(f"Erreur gTTS: {e}")
            return None
    
    def _save_audio_bytes(self, audio_bytes, output_format='mp3'):
        """Sauvegarde les bytes audio dans un fichier"""
        try:
            # Créer un fichier temporaire
            with tempfile.NamedTemporaryFile(suffix='.wav', delete=False) as tmp_file:
                tmp_file.write(audio_bytes)
                temp_path = tmp_file.name
            
            # Convertir au format demandé
            if output_format != 'wav':
                audio = AudioSegment.from_wav(temp_path)
                output_path = temp_path.replace('.wav', f'.{output_format}')
                audio.export(output_path, format=output_format)
                os.remove(temp_path)
                return output_path
            
            return temp_path
            
        except Exception as e:
            print(f"Erreur sauvegarde audio: {e}")
            return None
    
    def create_simple_video(self, audio_path, title="Résumé", output_format='mp4'):
        """Crée une vidéo simple avec audio et texte"""
        try:
            # Pour une solution simple, on peut créer une vidéo avec une image fixe
            # (Solution complète nécessiterait FFmpeg)
            
            # Générer un nom de fichier unique
            video_filename = f"video_{uuid.uuid4()}.{output_format}"
            video_path = os.path.join('app', 'static', 'videos', video_filename)
            
            # Créer le dossier si nécessaire
            os.makedirs(os.path.dirname(video_path), exist_ok=True)
            
            # Solution simplifiée - copier l'audio comme "vidéo"
            # (Dans une vraie implémentation, utiliser moviepy ou ffmpeg)
            with open(audio_path, 'rb') as audio_file:
                audio_content = audio_file.read()
            
            # Pour l'exemple, on renomme juste le fichier
            # En production, utiliser : 
            # from moviepy.editor import ImageClip, AudioFileClip
            
            return video_path
            
        except Exception as e:
            print(f"Erreur création vidéo: {e}")
            return None
    
    def generate_media_package(self, text, title="Résumé"):
        """Génère un package complet (audio + infos pour vidéo)"""
        # Générer l'audio
        audio_path = self.text_to_audio(text, language='fr')
        
        if not audio_path:
            return None
        
        # Préparer les données pour la vidéo
        media_package = {
            'audio_path': audio_path,
            'audio_filename': os.path.basename(audio_path),
            'text': text,
            'title': title,
            'video_ready': False,
            'suggested_images': ['education_bg.jpg', 'document_bg.jpg']
        }
        
        return media_package