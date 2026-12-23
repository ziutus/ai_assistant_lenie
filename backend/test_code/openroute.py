from openai import OpenAI
import os
from os import getenv
from dotenv import load_dotenv

from library import prompt_templates
from library.ai import observe_direct_generation

load_dotenv("../.env")

api_key = getenv("OPEN_ROUTER_KEY")

if not api_key:
    print("Błąd: Zmienna środowiskowa 'OPEN_ROUTER_KEY' nie jest ustawiona w pliku .env")
    print("Sprawdź czy plik ../.env zawiera linię: OPEN_ROUTER_KEY=twój_klucz_api")
    exit(1)


# gets API Key from environment variable OPENAI_API_KEY
client = OpenAI(
  base_url="https://openrouter.ai/api/v1",
  api_key= os.environ["OPEN_ROUTER_KEY"],
)

load_dotenv("../.env")


operation = "openrouter_smoke_probe"
model = "anthropic/claude-sonnet-4"
prompt = prompt_templates.resolve_document_analysis_prompt(operation)
with observe_direct_generation(operation, "openrouter", model, prompt.label) as usage:
    completion = client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": [{"type": "text", "text": prompt.user}]}],
    )
    tokens = completion.usage
    usage.update(prompt_tokens=getattr(tokens, "prompt_tokens", None),
                 completion_tokens=getattr(tokens, "completion_tokens", None))

print(completion.choices[0].message.content)
