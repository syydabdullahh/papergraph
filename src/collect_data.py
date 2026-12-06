
import json
import os
from pathlib import Path

import requests
from dotenv import load_dotenv

load_dotenv()

api_key = os.getenv("OPENALEX_API_KEY")

if not api_key:
    raise SystemExit("OpenAlex API key not found.")

url = "https://api.openalex.org/works"

params = {
    "api_key": api_key,
    "search": "machine learning",
    "filter": "type:article",
    "per-page": 100
}

print("Collecting research papers from OpenAlex...")

response = requests.get(url, params=params, timeout=60)

if response.status_code == 200:
    data = response.json()
    papers = data["results"]

    output_path = Path(__file__).resolve().parent.parent / "data" / "raw_papers.json"

    output_path.parent.mkdir(parents=True, exist_ok=True)

    with open(output_path, "w", encoding="utf-8") as file:
        json.dump(papers, file, indent=4, ensure_ascii=False)

    print("Dataset collected successfully!")
    print("Total research papers:", len(papers))
    print("Dataset saved to:", output_path)
else:
    print("Data collection failed:", response.status_code)
