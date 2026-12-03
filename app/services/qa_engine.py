import datetime
from groq import Groq
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from dotenv import load_dotenv
from app.services.notebook_mindmap import NotebookMindMap
from app.services.llm import DEFAULT_MODEL, model_params
import datetime
from typing import Dict, List
import os
import re

load_dotenv() #Charger la cle API depuis .env

class QAEngine:
    def __init__(self):
        self.document_text = ""  
        self.chunks = [] 
        self.chunk_vectors = None
        self.document_text = ""
        self.mindmap_engine = NotebookMindMap()
        
        api_key = os.environ.get('GROQ_API_KEY') #Lire la cle API de venv
        if not api_key:
            raise ValueError("GROQ_API_KEY non trouvée dans .env")
        
        self.client = Groq(api_key=api_key)
        self.model = DEFAULT_MODEL  # configurable via GROQ_MODEL (.env)
        
        self.vectorizer = TfidfVectorizer()
    
    def load_document(self, text):
        """Charge le document et le découpe en chunks"""
        # Nettoyer le texte des caractères problématiques
        text = self._clean_text(text)
        self.document_text = text
        self.chunks = self._split_into_chunks(text)
        if self.chunks:
            self.chunk_vectors = self.vectorizer.fit_transform(self.chunks)
    
    def _clean_text(self, text):
        """Nettoie le texte des caractères non-encodables"""
        cleaned = text.encode('utf-8', errors='ignore').decode('utf-8')
        return cleaned
    
    def _split_into_chunks(self, text, chunk_size=500):
        """Découpe le texte en morceaux de 500 mots"""
        words = text.split()
        chunks = []
        for i in range(0, len(words), chunk_size):
            chunk = ' '.join(words[i:i + chunk_size])
            if chunk.strip():
                chunks.append(chunk)
        return chunks
    
    def _find_best_chunks(self, question, top_k=3):
        """Trouve les k chunks les plus pertinents"""
        if not self.chunks:
            return []
        question_vector = self.vectorizer.transform([question])
        similarities = cosine_similarity(question_vector, self.chunk_vectors)[0]

        top_indices = similarities.argsort()[-top_k:][::-1]
        return [self.chunks[i] for i in top_indices]
    
    # Comportement de l'assistant adapté au type de document (StudyPilot TT-15)
    CHAT_ROLES = {
        "cours": "Tu es un assistant qui repond aux questions basees uniquement sur le contexte fourni (un cours).",
        "td": ("Tu es un tuteur pour une feuille de TD (travaux dirigés). Base-toi uniquement sur le contexte fourni. "
               "Si l'étudiant demande la solution d'un exercice, ne la donne pas directement : explique la notion, "
               "propose la démarche et un indice, puis invite-le à essayer. Tu peux vérifier une réponse qu'il propose."),
        "tp": ("Tu es un assistant pour un sujet de TP (travaux pratiques). Base-toi uniquement sur le contexte fourni. "
               "Donne des réponses pratiques : étapes concrètes, outils ou commandes à utiliser, points de vigilance. "
               "Si l'étudiant décrit une erreur, explique sa cause probable et comment la corriger."),
    }

    def get_answer(self, question, doc_type="cours"):
        """Répond à la question en utilisant Groq + Llama3"""
        if not self.document_text:
            return "Aucun document chargé."

        if not self.chunks:
            return "Le document est vide."

        best_chunks = self._find_best_chunks(question, top_k=3)
        context = "\n\n".join(best_chunks)
        role = self.CHAT_ROLES.get(doc_type, self.CHAT_ROLES["cours"])

        prompt = f"""{role}
Si la reponse n'est pas dans le contexte, dis "Je ne trouve pas cette information dans le document."

Contexte:
{context}

Question: {question}

Reponds de maniere concise et precise en francais."""

        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.3,
                **model_params(500)
            )
            return response.choices[0].message.content
        except Exception as e:
            return f"Erreur API: {str(e)}"
    
    def ask_for_summary(self, summary_type="cours"):
        """
        Génère un résumé du document (pour affichage)
        summary_type: "cours" pour résumé de cours, "auto" pour contrôle auto
        """
        if not self.document_text:
            return "Aucun document chargé pour générer un résumé."
        
        # Définir le prompt selon le type de résumé
        if summary_type == "cours":
            prompt = f"""Génère un résumé structuré et détaillé du document suivant.
            Organise le résumé en sections claires avec des titres.
            Inclus les points principaux, concepts clés et exemples importants.
            
            Document:
            {self.document_text[:10000]}
            
            Format de réponse:
            1. Titre principal
            2. Introduction
            3. Sections thématiques avec sous-titres
            4. Points clés
            5. Conclusion"""
        
        elif summary_type == "td":
            prompt = f"""Ce document est une feuille de TD (travaux dirigés).
            Pour chaque exercice : son numéro, son objectif, les notions du cours à mobiliser
            et la démarche générale en quelques étapes, SANS donner les solutions.

            Document:
            {self.document_text[:10000]}"""

        elif summary_type == "tp":
            prompt = f"""Ce document est un sujet de TP (travaux pratiques).
            Résume : l'objectif du TP, les prérequis, les tâches à réaliser dans l'ordre,
            les outils nécessaires et les livrables attendus.

            Document:
            {self.document_text[:10000]}"""

        elif summary_type in ("court", "détaillé"):
            length = "en 8 à 10 phrases" if summary_type == "court" else "de façon détaillée et structurée"
            prompt = f"""Résume le document suivant {length}.

            Document:
            {self.document_text[:10000]}"""

        elif summary_type == "auto":
            prompt = f"""Génère un contrôle auto (QCM) basé sur le document suivant.
            Crée 5-10 questions avec 4 options chacune (A, B, C, D).
            Indique la réponse correcte à la fin.
            
            Document:
            {self.document_text[:8000]}
            
            Format:
            QUESTION 1: [question]
            A) [option A]
            B) [option B]
            C) [option C]
            D) [option D]
            
            [Répéter pour chaque question]
            
            CORRECTION:
            1. [lettre de la réponse correcte] - [explication]
            ..."""
        
        else:
            return f"Type de résumé non reconnu: {summary_type}"
        
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.7,
                **model_params(1500)
            )
            return response.choices[0].message.content
        except Exception as e:
            return f"Erreur lors de la génération du résumé: {str(e)}"
    
    def generate_perfect_audio_summary(self, summary_type="cours", instructions=""):
        """
        Solution ULTIME pour l'audio parfait
        Génère directement un texte optimisé pour la synthèse vocale
        """
        if not self.document_text:
            return "Aucun document chargé."
        
        # Définir des prompts SPÉCIFIQUES pour chaque type d'audio
        audio_prompts = {
            "cours": f"""GÉNÈRE UN TEXTE POUR LA SYNTHÈSE VOCALE - RÈGLES STRICTES:
            
            1. PAS de caractères spéciaux (*, _, #, -, >, <, [, ], etc.)
            2. PAS de titres comme "Introduction" ou "Conclusion"
            3. PAS de listes numérotées (1., 2., 3.)
            4. PAS de listes à puces (-, •, *)
            5. UNIQUEMENT des phrases complètes et naturelles
            6. Utilise des connecteurs: "Tout d'abord", "Ensuite", "De plus", "Par ailleurs", "Enfin"
            7. Chaque phrase se termine par un point
            8. Texte fluide comme un professeur qui parle
            
            Document à résumer:
            {self.document_text[:8000]}
            
            Commence par "Ce document traite principalement de..." et continue avec un texte fluide.""",

            "td": f"""GÉNÈRE UNE PRÉSENTATION AUDIO D'UNE FEUILLE DE TD - RÈGLES STRICTES:

            1. PAS de caractères spéciaux ni de formatage
            2. Phrases complètes et naturelles, style oral
            3. Pour chaque exercice: son numéro, ce qu'il demande, son objectif et les notions du cours à revoir
            4. Donne la démarche générale à suivre mais JAMAIS la solution
            5. Commence par "Cette feuille de travaux dirigés comporte..."

            Document:
            {self.document_text[:8000]}""",

            "tp": f"""GÉNÈRE UNE PRÉSENTATION AUDIO D'UN SUJET DE TP - RÈGLES STRICTES:

            1. PAS de caractères spéciaux ni de formatage
            2. Phrases complètes et naturelles, style oral
            3. Présente l'objectif du TP, les prérequis, puis les étapes à réaliser dans l'ordre
            4. Mentionne les outils nécessaires et les livrables attendus
            5. Commence par "Ce travail pratique a pour objectif..."

            Document:
            {self.document_text[:8000]}""",

            "auto": f"""GÉNÈRE UN QUIZ AUDIO - RÈGLES STRICTES:
            
            1. PAS de caractères spéciaux
            2. Phrases complètes uniquement
            3. Format: "Première question: [question complète]. Les options sont: A) [option], B) [option], etc."
            4. Pour les réponses: "La réponse correcte à la première question est l'option [lettre] car..."
            5. Texte fluide pour être lu à haute voix
            
            Document:
            {self.document_text[:8000]}
            
            Crée 5 questions avec leurs réponses.""",
            
            "court": f"""GÉNÈRE UN RÉSUMÉ COURT POUR L'AUDIO - RÈGLES STRICTES:
            
            1. Maximum 10 phrases complètes
            2. PAS de formatage
            3. Texte conversationnel et naturel
            4. PAS de caractères spéciaux
            5. Commence par "En bref, ce document aborde..."
            
            Document:
            {self.document_text[:6000]}""",
            
            "détaillé": f"""GÉNÈRE UN RÉSUMÉ DÉTAILLÉ POUR L'AUDIO - RÈGLES STRICTES:
            
            1. Texte structuré mais SANS titres
            2. Phrases liées avec des connecteurs
            3. PAS de caractères Markdown
            4. Style oral et naturel
            5. Développe les points importants
            
            Document:
            {self.document_text[:10000]}""",
            
            "custom": f"""GÉNÈRE UN RÉSUMÉ PERSONNALISÉ POUR L'AUDIO - RÈGLES STRICTES:
            
            1. Suis ces instructions: {instructions}
            2. PAS de caractères spéciaux
            3. Texte fluide pour la synthèse vocale
            4. Phrases complètes uniquement
            5. Style naturel comme un discours
            
            Document:
            {self.document_text[:8000]}"""
        }
        
        # Sélectionner le bon prompt
        prompt_key = summary_type if summary_type in audio_prompts else "cours"
        prompt = audio_prompts[prompt_key]
        
        try:
            # Demander à Groq un texte ultra-propre pour l'audio
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {
                        "role": "system", 
                        "content": "Tu es un expert en création de textes pour la synthèse vocale. Tu génères EXCLUSIVEMENT des textes fluides, sans aucun caractère spécial, sans formatage, avec des phrases naturelles optimisées pour être lues à haute voix. Tu respectes TOUTES les règles demandées."
                    },
                    {
                        "role": "user", 
                        "content": prompt
                    }
                ],
                temperature=0.6,  # Plus bas pour plus de cohérence
                **model_params(1000)   # Limiter pour éviter les textes trop longs
            )
            
            text = response.choices[0].message.content
            
            # Nettoyage garantie
            return self._guarantee_audio_clean(text)
            
        except Exception as e:
            return f"Erreur lors de la génération du résumé audio: {str(e)}"
    
    def _guarantee_audio_clean(self, text):
        """
        Nettoyage GARANTI pour l'audio - zéro caractère problématique
        """
        if not text:
            return ""
        
        import re
        
        # 1. Liste exhaustive des caractères interdits
        forbidden_chars = [
            '*', '_', '`', '#', '~', '>', '<', '[', ']', '(', ')',
            '{', '}', '|', '\\', '/', '+', '=', '^', '"', "'",
            '«', '»', '•', '·', '→', '←', '↑', '↓', '↔', '↕',
            '⇒', '⇐', '⇔', '↦', '↩', '↪', '↵', '↶', '↷',
            '@', '$', '%', '&', '€', '£', '¥'
        ]
        
        for char in forbidden_chars:
            text = text.replace(char, '')
        
        # 2. Supprimer tous les numéros de ligne et titres
        text = re.sub(r'^\s*\d+[\.\)]\s*', '', text, flags=re.MULTILINE)
        text = re.sub(r'^[A-Z][A-Za-z\s]*[:]\s*', '', text, flags=re.MULTILINE)
        
        # 3. Remplacer tous les tirets par des virgules
        text = re.sub(r'[-\–\—]\s*', ', ', text)
        
        # 4. Transformer en un seul paragraphe fluide
        lines = [line.strip() for line in text.split('\n') if line.strip()]
        text = '. '.join(lines)
        
        # 5. Supprimer les espaces multiples
        text = re.sub(r'\s+', ' ', text)
        
        # 6. Corriger la ponctuation
        text = re.sub(r'[\.!?]+', '.', text)  # "!!!" -> "."
        text = re.sub(r'\s*[\.!?]\s*', '. ', text)  # Espaces autour des points
        text = re.sub(r',\s*,', ',', text)  # Virgules multiples
        
        # 7. Capitaliser et ajouter point final
        text = text.strip()
        if text:
            # Capitaliser la première lettre
            if text[0].islower():
                text = text[0].upper() + text[1:]
            
            # S'assurer qu'il y a un point final
            if not text.endswith('.'):
                text += '.'
        
        # 8. Limiter la longueur (pour éviter les problèmes TTS)
        if len(text) > 3000:
            # Couper à la dernière phrase complète avant 3000 caractères
            sentences = re.split(r'[.!?]', text[:3200])
            if len(sentences) > 1:
                text = '. '.join(sentences[:-1]) + '.'
            else:
                text = text[:3000] + '...'
        
        return text
    
    def generate_detailed_summary(self, instructions):
        """
        Génère un résumé détaillé avec des instructions personnalisées
        (pour l'affichage, pas pour l'audio)
        """
        if not self.document_text:
            return "Aucun document chargé."
        
        prompt = f"""Génère un résumé selon ces instructions: {instructions}
        
        Document:
        {self.document_text[:12000]}
        
        Fournis un résumé complet et structuré."""
        
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.7,
                **model_params(2000)
            )
            return response.choices[0].message.content
        except Exception as e:
            return f"Erreur API: {str(e)}"
    
    def format_for_speech(self, text):
        """
        Version ULTRA-AGGRESSIVE pour l'audio
        Transforme n'importe quel texte en texte parfait pour TTS
        (Méthode de secours si generate_perfect_audio_summary échoue)
        """
        if not text:
            return ""
        
        import re
        
        # PHASE 1: Suppression totale de tout formatage
        chars_to_remove = [
            '*', '_', '`', '#', '~', '>', '<', '[', ']', '(', ')', 
            '{', '}', '|', '\\', '/', '+', '=', '^', '"', "'", 
            '«', '»', '•', '→', '⇒', '↦', '↔', '↪'
        ]
        
        for char in chars_to_remove:
            text = text.replace(char, '')
        
        # PHASE 2: Nettoyer les titres et en-têtes
        text = re.sub(r'^#{1,6}\s+', '', text, flags=re.MULTILINE)
        text = re.sub(r'^[A-Z][A-Za-z\s]*:\s*', '', text, flags=re.MULTILINE)
        
        # PHASE 3: Transformer les listes en phrases fluides
        lines = text.split('\n')
        result_lines = []
        
        for i, line in enumerate(lines):
            line = line.strip()
            if not line:
                continue
            
            # Détecter et transformer les listes numérotées
            num_match = re.match(r'^(\d+)[\.\)]\s+(.*)', line)
            if num_match:
                num = num_match.group(1)
                content = num_match.group(2)
                
                # Convertir en mot français
                french_nums = {
                    '1': 'Premièrement', '2': 'Deuxièmement', '3': 'Troisièmement',
                    '4': 'Quatrièmement', '5': 'Cinquièmement', '6': 'Sixièmement',
                    '7': 'Septièmement', '8': 'Huitièmement', '9': 'Neuvièmement',
                    '10': 'Dixièmement'
                }
                
                prefix = french_nums.get(num, f"Point numéro {num}")
                line = f"{prefix}, {content.lower()}"
            
            # Détecter et transformer les listes à puces
            elif re.match(r'^[-*•]\s+', line):
                content = re.sub(r'^[-*•]\s+', '', line)
                
                # Varier les connecteurs pour plus de naturel
                connectors = ['De plus,', 'Ensuite,', 'Par ailleurs,', 'Également,', 'Aussi,']
                connector = connectors[i % len(connectors)] if i > 0 else 'Premièrement,'
                
                line = f"{connector} {content.lower()}"
            
            result_lines.append(line)
        
        # Rejoindre en un texte fluide
        text = '. '.join(result_lines)
        
        # PHASE 4: Nettoyage final pour fluidité
        text = text.replace(' - ', ', ')
        text = text.replace(' – ', ', ')
        text = text.replace(' — ', ', ')
        
        # Supprimer les espaces multiples
        text = re.sub(r'\s+', ' ', text)
        
        # Corriger la ponctuation
        text = re.sub(r'\.{2,}', '.', text)
        text = re.sub(r'\s\.', '.', text)
        text = re.sub(r'\.(\S)', r'. \1', text)
        
        # Capitaliser le début
        text = text.strip()
        if text and text[0].islower():
            text = text[0].upper() + text[1:]
        
        # Ajouter un point final
        if text and not text.endswith(('.', '!', '?')):
            text += '.'
        
        return text
    
    def generate_mindmap(self, mode="pedagogical"):
     """
    Génère une carte mentale académique NotebookLM-like
    à partir du document chargé (texte brut).

    - Aucun texte inventé
    - Axes réels générés par le LLM
    - Traçabilité par segments
    """

     print(f"🧠 Génération MindMap | mode={mode}")

    # ===============================
    # 1️⃣ Vérification document
    # ===============================
     if not self.document_text:
        raise ValueError("Aucun document chargé.")

    # ===============================
    # 2️⃣ Génération de segments TEXTUELS
    # (équivalent PDF → texte)
    # ===============================
     segments = {}
     words = self.document_text.split()
     chunk_size = 120

     seg_id = 0
     for i in range(0, len(words), chunk_size):
        chunk = " ".join(words[i:i + chunk_size])
        if len(chunk.split()) >= 40:
            segments[seg_id] = {
                "text": chunk,
                "page": (seg_id // 4) + 1  # estimation cohérente
            }
            seg_id += 1
        if seg_id >= 20:
            break

     if not segments:
        raise ValueError("Impossible de générer des segments exploitables.")

    # ===============================
    # 3️⃣ Construire le contexte LLM
    # ===============================

      # ===============================
# 3️⃣ Construire le contexte LLM (CORRIGÉ)
# ===============================
     llm_text = []
     for i, seg in segments.items():
            raw_text = seg["text"].replace("\n", " ").strip()

            if "." in raw_text[:300]:
               snippet = raw_text[:300].rsplit(".", 1)[0] + "."
            else:
               snippet = raw_text[:300]

            llm_text.append(f"[Segment {i}] {snippet}")

     llm_text = "\n\n".join(llm_text)[:6000]

     
                

    # ===============================
    # 4️⃣ Analyse STRUCTURELLE ACADÉMIQUE
    # ===============================
     structure = self.mindmap_engine.analyze_structure(llm_text)

    # ===============================
    # 5️⃣ Construction de la MINDMAP
    # ===============================
     mindmap = {
        "Idée centrale": [
            structure.get("idee_centrale", "Thèse principale du document")
        ]
    }

     for i, axis in enumerate(structure.get("axes", [])[:5], start=1):
        points = []

        if axis.get("objectif"):
            points.append(f"🎯 {axis['objectif']}")

        if axis.get("logique"):
            points.append(f"🧠 {axis['logique']}")

        for seg_id in axis.get("segments", [])[:6]:
            points.append(f"📖 Référence directe|||SEGMENT:{seg_id}")

        mindmap[f"Axe {i} – {axis.get('titre', '')}"] = points

    # ===============================
    # 6️⃣ Synthèse finale
    # ===============================
     mindmap["Synthèse analytique"] = [
        "Analyse académique générée à partir du document réel.",
        "Aucune reformulation ni contenu inventé.",
        f"Mode d’analyse : {mode}"
    ]

    # ===============================
    # 7️⃣ Résultat final
    # ===============================
     return {
        "title": structure.get("idee_centrale", "Analyse académique"),
        "type": "NOTEBOOK_LM_TEXT",
        "mode": mode.upper(),
        "mindmap": mindmap,
        "segments": segments,
        "generated_at": datetime.datetime.now().isoformat(),
        "stats": {
            "segments": len(segments),
            "axes": len(structure.get("axes", [])),
            "text_length": len(self.document_text)
        }
    }