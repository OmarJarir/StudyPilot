"""Accès centralisé au modèle Llama (API Groq) avec sortie JSON validée."""
import json
import os
import re

from dotenv import load_dotenv

load_dotenv()

# Modèle unique pour toute l'application, modifiable via GROQ_MODEL dans .env.
# (llama-3.3-70b-versatile et llama-3.1-8b-instant ne sont plus disponibles sur Groq.)
DEFAULT_MODEL = os.environ.get('GROQ_MODEL', 'openai/gpt-oss-120b')


def model_params(max_tokens=None):
    """Paramètres propres au modèle. Les modèles gpt-oss raisonnent avant de répondre :
    effort réduit, et marge de jetons pour que le raisonnement n'ampute pas la réponse."""
    params = {}
    if 'gpt-oss' in DEFAULT_MODEL:
        params['reasoning_effort'] = 'low'
        if max_tokens:
            params['max_tokens'] = max_tokens + 800
    elif max_tokens:
        params['max_tokens'] = max_tokens
    return params

BASE_SYSTEM = (
    "Tu es StudyPilot, un assistant pédagogique pour des étudiants en ingénierie. "
    "Tu réponds toujours en français. Tu restes strictement fidèle au document fourni : "
    "si une information n'y figure pas, tu le dis au lieu d'inventer. "
    "Tu réponds UNIQUEMENT avec un objet JSON valide, sans texte autour."
)


class LLMError(Exception):
    """Erreur du service d'IA, avec un message lisible par l'étudiant."""


_client = None


def _get_client():
    global _client
    if _client is None:
        api_key = os.environ.get('GROQ_API_KEY')
        if not api_key:
            raise LLMError("Le service d'IA n'est pas configuré (clé GROQ_API_KEY manquante).")
        from groq import Groq
        _client = Groq(api_key=api_key, timeout=60.0, max_retries=1)
    return _client


def _extract_json(raw):
    raw = (raw or '').strip()
    try:
        return json.loads(raw)
    except ValueError:
        pass
    match = re.search(r'\{.*\}', raw, re.S)
    if not match:
        raise ValueError("Aucun JSON dans la réponse")
    return json.loads(match.group(0))


def chat_json(prompt, system=None, max_tokens=2000, temperature=0.3, attempts=2, validate=None):
    """Envoie un prompt et renvoie le JSON décodé.

    `validate(data)` peut lever ValueError pour rejeter une sortie mal formée :
    un nouvel essai est alors tenté, puis une LLMError est levée.
    """
    client = _get_client()
    messages = [
        {"role": "system", "content": system or BASE_SYSTEM},
        {"role": "user", "content": prompt},
    ]
    last_error = None
    for _ in range(max(1, attempts)):
        try:
            response = client.chat.completions.create(
                model=DEFAULT_MODEL,
                messages=messages,
                temperature=temperature,
                response_format={"type": "json_object"},
                **model_params(max_tokens),
            )
            data = _extract_json(response.choices[0].message.content)
            if not isinstance(data, dict):
                raise ValueError("La réponse n'est pas un objet JSON")
            if validate:
                validate(data)
            return data
        except ValueError as e:  # sortie invalide : on réessaie
            last_error = e
            continue
        except Exception as e:  # réseau, quota, délai dépassé...
            name = type(e).__name__
            if 'json_validate_failed' in str(e):  # JSON mal formé refusé par Groq : sortie invalide, on réessaie
                last_error = e
                continue
            if 'RateLimit' in name:
                raise LLMError("Le service d'IA est momentanément saturé. Réessayez dans une minute.") from e
            if 'Timeout' in name:
                raise LLMError("Le service d'IA n'a pas répondu à temps. Réessayez.") from e
            raise LLMError("Le service d'IA est indisponible pour le moment. Réessayez plus tard.") from e
    raise LLMError("La réponse du service d'IA était inexploitable. Réessayez.") from last_error
