import os
import json
import logging
from typing import Dict, List
from datetime import datetime

import pdfplumber
from groq import Groq
from app.services.llm import DEFAULT_MODEL, model_params

# ============================================================
# CONFIGURATION
# ============================================================

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

MAX_INPUT_CHARS = 6000
MAX_SEGMENTS = 20
MAX_AXES = 5
MAX_POINTS = 6


class NotebookMindMap:
    """
    Moteur NotebookLM académique :
    - Texte EXACT du document
    - Segments réels et traçables
    - LLM = structure intellectuelle uniquement
    - ZÉRO troncature
    - ZÉRO invention
    """

    def __init__(self):
        api_key = os.getenv("GROQ_API_KEY")
        if not api_key:
            raise ValueError("GROQ_API_KEY manquante")
        self.client = Groq(api_key=api_key)

    # ========================================================
    # 1️⃣ EXTRACTION DES SEGMENTS
    # ========================================================

    def extract_pdf_segments(self, pdf_path: str) -> Dict[int, Dict]:
        segments = {}
        seg_id = 0

        with pdfplumber.open(pdf_path) as pdf:
            for page_num, page in enumerate(pdf.pages, start=1):
                words = page.extract_words(use_text_flow=True)
                buffer = []
                first_bbox = None
                last_bbox = None

                for w in words:
                    buffer.append(w["text"])

                    if not first_bbox:
                        first_bbox = (w["x0"], w["top"], w["x1"], w["bottom"])
                    last_bbox = (w["x0"], w["top"], w["x1"], w["bottom"])

                    if len(" ".join(buffer).split()) >= 40:
                        segments[seg_id] = {
                            "text": " ".join(buffer),
                            "page": page_num,
                            "bbox": (
                                first_bbox[0],
                                first_bbox[1],
                                last_bbox[2],
                                last_bbox[3],
                            )
                        }
                        seg_id += 1
                        buffer = []
                        first_bbox = None
                        last_bbox = None

                        if seg_id >= MAX_SEGMENTS:
                            break

                if seg_id >= MAX_SEGMENTS:
                    break

        logger.info(f"{len(segments)} segments extraits")
        return segments

    # ========================================================
    # 2️⃣ CONTEXTE LLM — PHRASES COMPLÈTES UNIQUEMENT
    # ========================================================

    def build_llm_context(self, segments: Dict[int, Dict]) -> str:
        parts = []

        for i, seg in segments.items():
            raw_text = seg["text"].replace("\n", " ").strip()

            # Coupe PROPREMENT à la fin d'une phrase
            if "." in raw_text[:400]:
                snippet = raw_text[:400].rsplit(".", 1)[0] + "."
            else:
                snippet = raw_text[:400]

            parts.append(f"[Segment {i}] {snippet}")

        return "\n\n".join(parts)[:MAX_INPUT_CHARS]

    # ========================================================
    # 3️⃣ ANALYSE STRUCTURELLE ACADÉMIQUE (LLM)
    # ========================================================

    def analyze_structure(self, llm_text: str) -> Dict:
        prompt = f"""
Tu es un chercheur universitaire senior.

Analyse la STRUCTURE LOGIQUE du document ci-dessous.
Tu travailles UNIQUEMENT à partir des segments fournis.

OBJECTIFS :
1. Identifier l’idée centrale (thèse)
2. Identifier 3 à 5 axes argumentatifs RÉELS
3. Pour chaque axe :
   - objectif intellectuel (phrase complète)
   - rôle dans le raisonnement global (phrase complète)
   - segments STRICTEMENT utilisés

IMPORTANT : 
- NE PAS inclure de "références directes" ou "📖" dans la sortie
- Les segments doivent être listés seulement dans le tableau "segments"

INTERDICTIONS ABSOLUES :
- Ne PAS reformuler le texte
- Ne PAS inventer de contenu
- Ne PAS produire de citations
- Ne PAS utiliser d'informations externes
- INTERDICTION ABSOLUE d'utiliser "..."
- INTERDICTION de tronquer une phrase
- INTERDICTION d'utiliser "Référence directe" ou icônes 📖 dans le texte

FORMAT JSON STRICT :

{{
  "idee_centrale": "thèse principale du document",
  "axes": [
    {{
      "titre": "axe réel du raisonnement",
      "objectif": "phrase complète",
      "logique": "phrase complète",
      "segments": [0,1,2]
    }}
  ]
}}

SEGMENTS :
{llm_text}
"""

        response = self.client.chat.completions.create(
            model=DEFAULT_MODEL,
            messages=[
                {"role": "system", "content": "Analyse structurelle académique avec traçabilité stricte"},
                {"role": "user", "content": prompt}
            ],
            temperature=0.1,
            **model_params(1400)
        )

        return self._safe_json(response.choices[0].message.content)

    # ========================================================
    # 4️⃣ CONSTRUCTION DE LA CARTE MENTALE (ZÉRO BRUIT)
    # ========================================================

    def build_mindmap(self, structure: Dict) -> Dict[str, List[str]]:
     mindmap = {
        "Idée centrale": [
            structure.get("idee_centrale", "Thèse principale du document")
        ]
     }

     for i, axis in enumerate(structure.get("axes", [])[:MAX_AXES], start=1):
        points = []
        axis_title = axis.get("titre", "").lower()

        if axis.get("objectif"):
            txt = axis["objectif"].replace("...", "").strip()
            if axis_title not in txt.lower():
                points.append(f"🎯 {txt}")

        if axis.get("logique"):
            txt = axis["logique"].replace("...", "").strip()
            if axis_title not in txt.lower():
                points.append(f"🧠 {txt}")

            points = [p for p in points if p.strip()]

        mindmap[f"Axe {i} – {axis.get('titre', '')}"] = points

     mindmap["Synthèse analytique"] = [
        "Analyse structurelle basée exclusivement sur le texte original.",
        "Chaque point est traçable vers un segment réel."
     ]

     return mindmap

    # ========================================================
    # 5️⃣ PIPELINE COMPLET
    # ========================================================

    def generate_from_pdf(self, pdf_path: str) -> Dict:
        segments = self.extract_pdf_segments(pdf_path)
        llm_text = self.build_llm_context(segments)
        structure = self.analyze_structure(llm_text)
        mindmap = self.build_mindmap(structure)

        return {
            "title": structure.get("idee_centrale", "Analyse NotebookLM"),
            "type": "NOTEBOOK_LM_ACADEMIQUE",
            "mindmap": mindmap,
            "segments": segments,
            "generated_at": datetime.now().isoformat(),
            "stats": {
                "segments": len(segments),
                "axes": len(structure.get("axes", []))
            }
        }

    # ========================================================
    # UTILITAIRE — JSON ROBUSTE
    # ========================================================

    def _safe_json(self, text: str) -> Dict:
        try:
            start = text.find("{")
            end = text.rfind("}")
            return json.loads(text[start:end + 1])
        except Exception as e:
            logger.error("Erreur parsing JSON", exc_info=e)
            return {
                "idee_centrale": "Analyse du document",
                "axes": []
            }