import os
import re
import json
import requests
from dotenv import load_dotenv
from typing import List, Dict
from app.services.llm import DEFAULT_MODEL, model_params

load_dotenv()

class AdvancedQuizGenerator:
    def __init__(self):
        self.api_key = os.getenv("GROQ_API_KEY")
        if not self.api_key:
            raise ValueError("❌ GROQ_API_KEY non définie")

        self.url = "https://api.groq.com/openai/v1/chat/completions"
        self.headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }

        # Modèle ACTUEL recommandé par Groq
        self.model = DEFAULT_MODEL

    # ===============================
    # PUBLIC
    # ===============================
    def generate_quiz(self, text: str, num_questions: int = 10):
        segments = self.split_text(text)

        questions = []
        for segment in segments:
            if len(questions) >= num_questions:
                break

            qcm = self.generate_mcq(segment)
            if qcm:
                questions.append(qcm)

        return {
            "title": "Quiz généré automatiquement",
            "questions": questions,
            "metadata": {
                "total_questions": len(questions),
                "estimated_duration": len(questions) * 60
            }
        }

    # ===============================
    # TEXT PROCESSING
    # ===============================
    def split_text(self, text: str) -> List[str]:
        sentences = re.split(r'[.!?]', text)
        clean = [s.strip() for s in sentences if len(s.strip()) > 60]
        return clean[:30]

    # ===============================
    # QCM GENERATION
    # ===============================
    def generate_mcq(self, context: str) -> Dict:
        prompt = (
            "À partir du texte suivant, génère UN QCM au format JSON STRICT.\n"
            "Contraintes :\n"
            "- 1 seule question\n"
            "- 4 choix\n"
            "- UNE SEULE bonne réponse\n"
            "- JSON uniquement, sans texte autour\n\n"
            "FORMAT ATTENDU :\n"
            "{\n"
            "  \"question\": \"... ?\",\n"
            "  \"choices\": [\"A\", \"B\", \"C\", \"D\"],\n"
            "  \"correct_index\": 1\n"
            "}\n\n"
            f"TEXTE:\n{context}"
        )

        payload = {
            "model": self.model,
            "messages": [
                {"role": "user", "content": prompt}
            ],
            "temperature": 0.4,
            **model_params(250)
        }

        try:
            response = requests.post(
                self.url,
                headers=self.headers,
                json=payload,
                timeout=30
            )

            if response.status_code != 200:
                print("🔴 STATUS:", response.status_code)
                print("🔴 RESPONSE:", response.text)
                return None

            data = response.json()
            raw = data["choices"][0]["message"]["content"]

            # Nettoyage JSON
            json_text = self.extract_json(raw)
            qcm_data = json.loads(json_text)

            answers = []
            for i, choice in enumerate(qcm_data["choices"]):
                answers.append({
                    "text": choice,
                    "is_correct": i == qcm_data["correct_index"]
                })

            return {
                "text": qcm_data["question"],
                "type": "mcq",
                "answers": answers,
                "difficulty": "moyen",
                "points": 1
            }

        except Exception as e:
            print("❌ Erreur génération QCM:", e)
            return None

    # ===============================
    # UTILS
    # ===============================
    def extract_json(self, text: str) -> str:
        """
        Extrait le JSON même si le modèle ajoute du texte
        """
        match = re.search(r'\{.*\}', text, re.S)
        if not match:
            raise ValueError("JSON non trouvé dans la réponse IA")
        return match.group(0)
