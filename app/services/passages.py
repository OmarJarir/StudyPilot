"""Recherche de passages (TF-IDF) en conservant le numéro de page."""
import re
import unicodedata
from collections import OrderedDict

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

WORDS_PER_PASSAGE = 150
MIN_CONTENT_CHARS = 200


def normalize(text):
    text = unicodedata.normalize('NFKD', text or '')
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return re.sub(r'\s+', ' ', text.lower()).strip()


def document_pages(document):
    """[(numéro_page | None, texte)] : pages stockées, sinon le texte entier sans page."""
    pages = [(p.page_number, p.text) for p in document.pages if (p.text or '').strip()]
    if pages:
        return pages
    return [(None, document.content or '')]


class PassageIndex:
    def __init__(self, pages):
        self.passages = []
        for page_number, text in pages:
            words = (text or '').split()
            for i in range(0, len(words), WORDS_PER_PASSAGE):
                chunk = ' '.join(words[i:i + WORDS_PER_PASSAGE])
                # éviter les miettes en fin de page : les rattacher au passage précédent
                if (len(chunk.split()) < 25 and self.passages
                        and self.passages[-1]['page'] == page_number):
                    self.passages[-1]['text'] += ' ' + chunk
                elif chunk.strip():
                    self.passages.append({'page': page_number, 'text': chunk})
        self.total_chars = sum(len(p['text']) for p in self.passages)
        self._vectorizer = None
        self._matrix = None
        if self.passages:
            try:
                self._vectorizer = TfidfVectorizer(strip_accents='unicode', lowercase=True)
                self._matrix = self._vectorizer.fit_transform([p['text'] for p in self.passages])
            except ValueError:  # vocabulaire vide (page blanche, symboles uniquement)
                self._vectorizer = None

    @property
    def has_content(self):
        return self.total_chars >= MIN_CONTENT_CHARS and self._vectorizer is not None

    def search(self, query, top_k=3, min_score=0.0):
        if not self._vectorizer or not (query or '').strip():
            return []
        scores = cosine_similarity(self._vectorizer.transform([query]), self._matrix)[0]
        ranked = scores.argsort()[::-1][:top_k]
        return [dict(self.passages[i], index=int(i), score=float(scores[i]))
                for i in ranked if scores[i] > min_score]

    def spread(self, max_chars=12000):
        """Passages répartis sur tout le document (début, milieu, fin)."""
        if not self.passages:
            return []
        avg = max(1, self.total_chars // len(self.passages))
        count = max(1, min(len(self.passages), max_chars // avg))
        step = len(self.passages) / count
        picked = sorted({int(i * step) for i in range(count)})
        return [dict(self.passages[i], index=i) for i in picked]

    def best_sentence(self, passage_text, query, max_len=350):
        """Phrase(s) du passage les plus proches de la requête, pour un extrait court."""
        sentences = [s.strip() for s in re.split(r'(?<=[.!?;:])\s+', passage_text) if len(s.strip()) > 20]
        if not sentences:
            return passage_text[:max_len]
        q_words = set(normalize(query).split())
        best = max(sentences, key=lambda s: len(q_words & set(normalize(s).split())))
        return best[:max_len] + ('…' if len(best) > max_len else '')


_cache = OrderedDict()
_CACHE_SIZE = 40


def get_index(document):
    """Index mis en cache par identifiant de document (le contenu ne change pas)."""
    key = document.id
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    index = PassageIndex(document_pages(document))
    _cache[key] = index
    if len(_cache) > _CACHE_SIZE:
        _cache.popitem(last=False)
    return index
