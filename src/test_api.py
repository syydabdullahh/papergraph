
import os

import requests
from dotenv import load_dotenv

load_dotenv()

api_key = os.getenv("OPENALEX_API_KEY")

url = "https://api.openalex.org/works"

params = {
    "api_key": api_key,
    "search": "machine learning",
    "filter": "type:article",
    "per-page": 3
}

response = requests.get(url, params=params, timeout=30)

if response.status_code == 200:
    print("OpenAlex API connection successful!")

    data = response.json()

    for paper in data["results"]:
        print("OpenAlex ID:", paper["id"])
        print("Title:", paper["title"])
        print("Type:", paper["type"])
        print("Publication Year:", paper["publication_year"])
        print("DOI:", paper["doi"])
        print("Citation Count:", paper["cited_by_count"])

        print("Authors:")
        for authorship in paper["authorships"]:
            print("  -", authorship["author"]["display_name"])

            for institution in authorship["institutions"]:
                print("    Institution:", institution["display_name"])

        print("Research Topics:")
        for topic in paper["topics"]:
            print("  -", topic["display_name"])

        print("Keywords:")
        for keyword in paper["keywords"]:
            print("  -", keyword["display_name"])

        print("Total Referenced Works:", len(paper["referenced_works"]))

        print("First 3 Referenced Works:")
        for reference in paper["referenced_works"][:3]:
            print("  -", reference)

        print("-" * 50)
else:
    print("Connection failed:", response.status_code)
