# run.py - ajoutez ces lignes au début
import os
import warnings

# Ignorer le warning pydub/ffmpeg
warnings.filterwarnings("ignore", category=RuntimeWarning)

# Forcer le chemin de FFmpeg si nécessaire
ffmpeg_path = r"C:\ProgramData\chocolatey\bin"
if ffmpeg_path not in os.environ["PATH"]:
    os.environ["PATH"] += os.pathsep + ffmpeg_path
    print(f"✅ Chemin FFmpeg ajouté : {ffmpeg_path}")

from app import create_app

app = create_app()

if __name__ == '__main__':
    app.run(debug=True, port=5001)