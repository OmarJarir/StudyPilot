# StudyPilot

Application web Flask d'aide à l'étude : l'étudiant dépose ses cours, TD et TP (PDF, PDF scannés ou photos),
pose des questions sur le document, obtient des résumés et une carte mentale, et s'entraîne grâce à trois
fonctionnalités d'apprentissage :

- **Smart Review** : quiz générés depuis le document et enregistrés, corrigés côté serveur, erreurs expliquées
  par l'IA, reprise des erreurs et révision ciblée des thèmes faibles.
- **Tableau de bord d'apprentissage** : moyenne, évolution des scores, maîtrise par thème et recommandations,
  calculées à partir des tentatives enregistrées.
- **Assistant TD/TP** : fiche de synthèse pour un cours, indices progressifs sans solution pour un TD,
  étapes, checklist et aide sur les messages d'erreur pour un TP.

Projet réalisé à l'ENSIASD Taroudant (module Programmation Python, encadrante : Pr. Basma SAAD) par
Omar JARIR, Ibtissam KERISSENE et Imane BOUALI.

## Technologies

Python, Flask, SQLAlchemy / MySQL, API Groq (modèle de langage), scikit-learn (TF-IDF),
PyMuPDF / pypdf et RapidOCR (lecture et OCR des documents), ReportLab (PDF), gTTS (audio), Chart.js.

## Installation

1. Installer Python 3, un serveur MySQL (par exemple XAMPP) et FFmpeg (résumés audio).
2. Créer un environnement virtuel et installer les dépendances :
   ```
   python -m venv venv
   venv\Scripts\activate
   pip install -r requirements.txt
   ```
3. Créer la base `bd_gestionCours` (script `database/bd.sql` ; pour une base existante,
   appliquer `database/migrations/001_studypilot.sql`).
4. Copier `.env.example` en `.env` et renseigner au minimum `GROQ_API_KEY`.

## Lancement

```
python run.py
```

Puis ouvrir http://127.0.0.1:5001/qa. Les tables manquantes sont créées automatiquement au démarrage.

## Documentation

- `docs/Article_StudyPilot.pdf` : article (gaps, solutions, preuves et mesures).
- `docs/evaluation/` : script de mesure, résultats bruts et documents de démonstration.
