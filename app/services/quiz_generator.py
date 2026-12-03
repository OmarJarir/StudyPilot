"""Générateur de quiz StudyPilot : QCM avec thème et passage source, sortie validée.

Remplace l'import `QuizGenerator` cassé des routes de quiz. Le générateur
`AdvancedQuizGenerator` (advanced_quiz_generator.py) reste utilisé par la page d'export.
"""
import random

from app.services.llm import chat_json
from app.services.passages import normalize

DIFFICULTY_LABELS = {
    'easy': 'facile (questions de compréhension directe)',
    'medium': 'moyenne (compréhension et application)',
    'hard': 'difficile (analyse, cas limites, pièges plausibles)',
    'mixed': 'variée (mélange facile, moyen et difficile)',
}
LETTERS = ['A', 'B', 'C', 'D']
TRUE_FALSE = {'A': 'Vrai', 'B': 'Faux'}


def _too_similar(text, others, threshold=0.7):
    words = set(normalize(text).split())
    if not words:
        return True
    for other in others:
        other_words = set(normalize(other).split())
        if other_words and len(words & other_words) / len(words | other_words) >= threshold:
            return True
    return False


class QuizGenerator:
    def generate(self, index, passages, num_questions=5, difficulty='medium',
                 question_type='multiple_choice', focus_themes=None, avoid_questions=None):
        """Renvoie une liste de questions validées :
        {text, options, correct_answer, theme, source_page, source_excerpt}
        """
        num_questions = max(1, min(int(num_questions), 20))
        avoid_questions = list(avoid_questions or [])
        prompt = self._build_prompt(passages, num_questions, difficulty, question_type,
                                    focus_themes, avoid_questions)

        def validate(data):
            if not isinstance(data.get('questions'), list) or not data['questions']:
                raise ValueError("Liste de questions absente")

        data = chat_json(prompt, max_tokens=min(6000, 450 * num_questions + 500),
                         temperature=0.5, validate=validate)

        questions = []
        seen = list(avoid_questions)
        for raw in data['questions']:
            q = self._clean(raw, question_type, passages, index)
            if not q or _too_similar(q['text'], seen):
                continue
            seen.append(q['text'])
            questions.append(q)
            if len(questions) >= num_questions:
                break
        return questions

    # ------------------------------------------------------------------
    def _build_prompt(self, passages, n, difficulty, question_type, focus_themes, avoid):
        blocks = []
        for k, p in enumerate(passages):
            page = f"page {p['page']}" if p.get('page') else "page inconnue"
            blocks.append(f"[Passage {k} | {page}]\n{p['text']}")
        context = "\n\n".join(blocks)

        if question_type == 'true_false':
            format_rule = ('Chaque question est une AFFIRMATION à juger. "options" vaut exactement '
                           '{"A": "Vrai", "B": "Faux"} et "correct_answer" vaut "A" ou "B".')
        elif question_type == 'mixed':
            format_rule = ('Mélange des QCM à 4 options (A, B, C, D) et des affirmations Vrai/Faux '
                           '(options exactement {"A": "Vrai", "B": "Faux"}).')
        else:
            format_rule = ('Chaque question a exactement 4 options "A", "B", "C", "D", une seule correcte, '
                           'et des distracteurs plausibles tirés du même domaine.')

        focus = ''
        if focus_themes:
            focus = ("Concentre TOUTES les questions sur ces thèmes mal maîtrisés par l'étudiant : "
                     + ", ".join(f"« {t} »" for t in focus_themes) + ".\n")
        avoid_txt = ''
        if avoid:
            listed = "\n".join(f"- {q}" for q in avoid[-40:])
            avoid_txt = f"Ne repose AUCUNE de ces questions déjà posées (ni reformulation proche) :\n{listed}\n"

        return f"""Génère {n} questions de quiz à partir des passages du document ci-dessous.
Difficulté : {DIFFICULTY_LABELS.get(difficulty, DIFFICULTY_LABELS['medium'])}.
{format_rule}
{focus}{avoid_txt}
Règles :
- Chaque question doit pouvoir être répondue avec le document, sans connaissance extérieure.
- "theme" : étiquette courte (1 à 4 mots) de la notion du cours testée, réutilise la même étiquette pour une même notion.
- "passage" : numéro du passage qui justifie la bonne réponse.
- "excerpt" : courte citation EXACTE (une phrase) de ce passage qui justifie la réponse.
- Couvre des notions différentes du document.

Format JSON attendu :
{{"questions": [{{"question": "...", "options": {{"A": "...", "B": "...", "C": "...", "D": "..."}}, "correct_answer": "B", "theme": "...", "passage": 0, "excerpt": "..."}}]}}

PASSAGES :
{context}"""

    def _clean(self, raw, question_type, passages, index):
        if not isinstance(raw, dict):
            return None
        text = str(raw.get('question') or '').strip()
        options = raw.get('options')
        correct = str(raw.get('correct_answer') or '').strip().upper()[:1]
        if not text or not isinstance(options, dict):
            return None
        options = {str(k).strip().upper()[:1]: str(v).strip() for k, v in options.items() if str(v).strip()}

        is_tf = set(options) == {'A', 'B'} and {normalize(v) for v in options.values()} == {'vrai', 'faux'}
        if question_type == 'true_false' or is_tf:
            if correct not in options:
                return None
            correct_text = normalize(options[correct])
            if correct_text not in ('vrai', 'faux'):
                return None
            options = dict(TRUE_FALSE)
            correct = 'A' if correct_text == 'vrai' else 'B'
        else:
            if set(options) != set(LETTERS) or correct not in options:
                return None
            if len({normalize(v) for v in options.values()}) < 4:  # options en double
                return None
            # Mélanger les options : les modèles placent souvent la bonne réponse en A/B
            values = [options[k] for k in LETTERS]
            right = options[correct]
            random.shuffle(values)
            options = dict(zip(LETTERS, values))
            correct = LETTERS[values.index(right)]

        theme = str(raw.get('theme') or '').strip()[:120] or 'Général'
        page, excerpt = self._locate_source(raw, text, options[correct], passages, index)
        return {
            'text': text,
            'options': options,
            'correct_answer': correct,
            'theme': theme[:1].upper() + theme[1:],
            'source_page': page,
            'source_excerpt': excerpt,
        }

    def _locate_source(self, raw, question, answer, passages, index):
        """Page + extrait : on garde la citation du modèle seulement si elle figure vraiment
        dans le passage indiqué ; sinon on la retrouve par TF-IDF."""
        excerpt = str(raw.get('excerpt') or '').strip()
        try:
            k = int(raw.get('passage'))
        except (TypeError, ValueError):
            k = -1
        if 0 <= k < len(passages) and excerpt and len(excerpt) > 15:
            if normalize(excerpt)[:120] in normalize(passages[k]['text']):
                return passages[k].get('page'), excerpt[:400]
        query = f"{question} {answer} {excerpt}"
        found = index.search(query, top_k=1)
        if found:
            return found[0].get('page'), index.best_sentence(found[0]['text'], f"{question} {answer}")
        return None, None
