import httpx
from app.services.rag_service import PolicyAnswer

schema = PolicyAnswer.model_json_schema()

payload = {
    "model": "llama3.2",
    "messages": [
        {
            "role": "system",
            "content": (
                "You answer questions about hospital policy using ONLY "
                "the numbered excerpts provided. "
                "Reply as JSON."
            ),
        },
        {
            "role": "user",
            "content": (
                "Excerpts:\n"
                "[1] (Emergency Triage Policy) "
                "Long waits: When the Emergency waiting time exceeds "
                "60 minutes for NORMAL patients, the charge nurse starts "
                "the fast-track stream for LOW priority patients and "
                "informs the duty manager.\n\n"
                "Question: Why are Emergency department waiting times high, "
                "and what should the charge nurse do?"
            ),
        },
    ],
    "stream": False,
    "format": schema,
    "options": {
        "temperature": 0.1
    },
}

response = httpx.post(
    "http://civicpulse_ollama:11434/api/chat",
    json=payload,
    timeout=30,
)

print("STATUS:", response.status_code)
print("BODY:", response.text)
