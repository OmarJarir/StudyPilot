import requests
import os

HF_API_URL = "https://api-inference.huggingface.co/models/mrm8488/t5-base-finetuned-question-generation-ap"

headers = {
    "Authorization": f"Bearer {os.getenv('HF_API_TOKEN')}"
}

def generate_question(text: str) -> str:
    payload = {
        "inputs": f"generate question: {text}"
    }

    response = requests.post(HF_API_URL, headers=headers, json=payload, timeout=30)

    if response.status_code != 200:
        raise RuntimeError("Erreur Hugging Face API")

    return response.json()[0]["generated_text"]
